"""Partage, encaissement, ticket, facture au nom et remboursement (section 6 ; lot V-L4)."""

import random
import threading
import uuid
from decimal import Decimal

import pytest
from django.core import mail
from django.db import DatabaseError, connections, transaction
from django.urls import reverse

from apps.core.context import tenant_context
from apps.core.models import DomainEvent
from apps.core.services import parameters
from apps.pos.models import Bill, BillLine, BillRefund, Order
from apps.pos.services import bills, orders, outlets
from apps.socle.models import Invoice, Payment, Tax
from apps.socle.services import cash, credit, customers, money, payments

from .test_menu import activate, category, here, item, outlet, register
from .test_orders import add, alpha, begin, waiter  # noqa: F401 (fixture)
from .test_preparation import cancel, line_of, manager, person, refused, send

pytestmark = pytest.mark.django_db
D = Decimal


def way(tenant, code, kind, currency="USD", **options):
    return payments.add_method(
        code=code, name=code, kind=kind, currency=currency, **options, **here(tenant)
    )


@pytest.fixture
def till(alpha):  # noqa: F811
    """Une carte simple, des espèces et une carte bancaire."""
    alpha.food = category(alpha)
    alpha.dish = item(alpha, name="Poulet", category_id=alpha.food.pk, price="12.50")
    alpha.drink = item(alpha, name="Primus", category_id=alpha.food.pk, price=3)
    alpha.cash = way(alpha, "ESP", "especes")
    return alpha


def setting(tenant, key, value):
    parameters.update("etablissement", values={key: value}, establishment=tenant.establishment)


def boss(tenant, **options):
    held = {"sees_all": True, "may_cancel": True, "may_refund": True, "may_price": True}
    return orders.Actor(user_id=tenant.user.pk, **{**held, **options})


def served(tenant, *dishes, **options):
    """Commande envoyée ; chaque plat est (article, quantité, options de ligne)."""
    order, actor = begin(tenant, **options), boss(tenant)
    for dish, quantity, *rest in dishes:
        add(order, actor, dish, quantity=quantity, **(rest[0] if rest else {}))
    return send(order, actor)


def ask(order, tenant, mode="complete", **options):
    version = orders.orders().get(pk=order.pk).version
    order = bills.create(
        order.pk, actor=boss(tenant), expected_version=version, mode=mode, **options
    )
    return [bill for bill in bills.of(order) if bill.status == "ouverte"]


def pay(bill, tenant, *rows, key=None, **options):
    rows = rows or [{"method_id": tenant.cash.pk}]
    options.setdefault("actor", boss(tenant))
    return bills.settle(bill.pk, key=key or str(uuid.uuid4()), payments_=rows, **options)


def total(order):
    return orders.summary(orders.orders().get(pk=order.pk))["total"]


# Taxes et partage (6.2, RG-ADD-02 et 03).


def test_a_price_with_tax_is_taken_apart(till):
    """La TVA de la RDC s'ajoute d'habitude : ici elle est extraite du prix affiché."""
    assert Tax.objects.get(code="TVA16").mode == "ajoutee"
    order = served(till, (till.dish, 2))
    (bill,) = ask(order, till)
    assert (bill.total, bill.total_ht) == (D(25), D("21.55"))
    (tax,) = bill.lines.get().taxes
    assert (tax["code"], tax["rate"], tax["amount"]) == ("TVA16", "16.0000", "3.45")
    settled = pay(bill, till)
    invoice = settled.invoice
    assert (invoice.total, invoice.total_ht, invoice.total_tax) == (D(25), D("21.55"), D("3.45"))


def test_a_price_without_tax_gets_it_added(till):
    setting(till, "pos.prices_include_tax", False)
    order = served(till, (till.dish, 2))
    (bill,) = ask(order, till)
    assert (bill.total_ht, bill.total) == (D(25), D(29)) == (D(25), total(order))


def test_a_hundred_random_splits_add_up(till):
    dice = random.Random(4)  # noqa: S311
    prices = ["0.01", "0.02", "3.33", "9.99", "12.50", "0.05"]
    dishes = [
        item(till, name=f"P{i}", category_id=till.food.pk, price=price)
        for i, price in enumerate(prices)
    ]
    for tour in range(100):
        if tour % 10 == 0:
            rows = [
                (dish, dice.randint(1, 5), {"guest": dice.choice([None, 1, 2, 3])})
                for dish in dice.sample(dishes, dice.randint(1, 6))
            ]
            order = served(till, *rows, covers=3, share=True)
        mode = dice.choice(["egale", "convive", "article"])
        options = {}
        if mode == "egale":
            options = {"count": dice.randint(1, 12)}
        elif mode == "article":
            line = order.lines.order_by("?").first()
            half = D(line.quantity) / dice.choice([1, 2, 4])
            options = {"parts": [[{"line_id": line.pk, "quantity": half}]]}
        parts = ask(order, till, mode, **options)
        assert sum(bill.total for bill in parts) == total(order)
        for line in order.lines.all():
            rows = BillLine.objects.filter(line=line, bill__in=[b.pk for b in parts])
            assert sum(row.quantity for row in rows) == line.quantity
        for bill in parts:
            for row in bill.lines.all():
                assert row.total >= 0
                taxed = sum(D(tax["amount"]) for tax in row.taxes)
                assert row.total_ht + taxed == row.total


def test_equal_parts_stay_close_and_the_last_takes_the_gap(till):
    order = served(till, (till.dish, 1), (till.drink, 1), (till.drink, 1, {"note": "x"}))
    parts = [bill.total for bill in ask(order, till, "egale", count=4)]
    assert sum(parts) == D("18.50")
    assert max(parts) - min(parts) <= D("0.02")


def test_each_guest_pays_their_own_and_a_share_of_the_rest(till):
    order = served(till, (till.dish, 1, {"guest": 1}), (till.drink, 1))
    first, second = ask(order, till, "convive")
    assert [(b.guest, b.total) for b in (first, second)] == [(1, D(14)), (2, D("1.50"))]
    pay(first, till)
    # Le premier a payé : le reste revient au second, même après un nouveau partage.
    (rest,) = ask(order, till, "convive")
    assert (rest.guest, rest.total) == (2, D("1.50"))
    refused(
        "COMMANDE_PARTIELLEMENT_REGLEE",
        orders.cancel,
        order.pk,
        actor=boss(till),
        expected_version=orders.orders().get(pk=order.pk).version,
        reason="x",
    )
    refused("LIGNE_REGLEE", cancel, order, line_of(order, till.dish), manager(till))


def test_a_line_is_billed_once(till):
    order = served(till, (till.dish, 2))
    line = order.lines.get()
    twice = [[{"line_id": line.pk, "quantity": 2}], [{"line_id": line.pk, "quantity": 1}]]
    refused("QUANTITE_INVALIDE", ask, order, till, "article", parts=twice)
    (bill,) = ask(order, till)
    row = bill.lines.get()
    with pytest.raises(DatabaseError), transaction.atomic():
        BillLine.objects.create(bill=bill, line=line, position=2, label="x", quantity=1,
                                unit_ht=1, total_ht=1, total=1)  # fmt: skip
    with pytest.raises(DatabaseError), transaction.atomic():
        BillLine.objects.filter(pk=row.pk).update(total=1)


# Note (6.1).


def test_a_note_is_dropped_when_the_order_changes(till):
    order = served(till, (till.dish, 1))
    (bill,) = ask(order, till)
    assert orders.open_in(till.place).get().billed
    content, name = bills.note(bill.pk, boss(till))
    assert (content[:4], name) == (b"%PDF", "Note-1.pdf")
    add(order, boss(till), till.drink)
    assert not orders.open_in(till.place).get().billed
    assert Bill.objects.get().status == "annulee"
    refused("LIGNES_NON_ENVOYEES", ask, order, till)  # RG-ADD-04.
    with pytest.raises(DatabaseError), transaction.atomic():
        Bill.objects.update(status="ouverte")


# Encaissement (6.4).


def test_settling_issues_pays_and_closes(till):
    order = served(till, (till.dish, 2))
    (bill,) = ask(order, till)
    row = {"method_id": till.cash.pk, "tendered": 30}
    settled = pay(bill, till, row, key="k1")
    assert (settled.status, settled.invoice.status) == ("reglee", "soldee")
    assert settled.invoice.customer.walk_in_establishment_id == till.establishment.pk
    (paid,) = bills.money_in(settled)
    assert (paid["amount"], paid["tendered"], paid["change"]) == (D(25), "30.00", "5.00")
    assert cash.expected(till.session)["USD"] == D(25)
    order.refresh_from_db()
    assert order.status == "cloturee"
    begin(till)  # La table est libre.
    kinds = set(DomainEvent.objects.values_list("kind", flat=True))
    assert {"bill.settled", "order.closed"} <= kinds
    # Le même envoi reçu deux fois ; puis un autre (RG-ADD-07).
    assert pay(bill, till, row, key="k1").invoice_id == settled.invoice_id
    refused("ADDITION_DEJA_REGLEE", pay, bill, till, row)
    assert Payment.objects.filter(origin_type="pos_bill").count() == 1
    with pytest.raises(DatabaseError), transaction.atomic():
        Bill.objects.filter(pk=bill.pk).update(total=1)


def test_several_methods_and_currencies(till):
    money.add_rate(source="USD", target="CDF", rate=2850)
    francs = way(till, "FC", "especes", "CDF")
    card = way(till, "VISA", "carte")
    cash.update_register(till.drawer.pk, currencies=["USD", "CDF"])
    order = served(till, (till.dish, 2))
    (bill,) = ask(order, till)
    first = {"method_id": card.pk, "amount": 10}
    refused("REFERENCE_OBLIGATOIRE", pay, bill, till, first)
    first["reference"] = "A-77"
    refused("RESTE_A_PAYER", pay, bill, till, first)
    refused("MONTANT_TROP_ELEVE", pay, bill, till, {"method_id": till.cash.pk, "amount": 26})
    # Rien n'est resté des refus : ni facture, ni paiement, ni part réglée.
    assert Bill.objects.get().status == "ouverte"
    assert not Invoice.objects.filter(origin_type="pos_bill").exists()
    assert not Payment.objects.filter(origin_type="pos_bill").exists()
    change = {"method_id": francs.pk, "tendered": 50000, "change_currency": "USD"}
    settled = pay(bill, till, first, change)
    _, paid = bills.money_in(settled)
    assert (paid["amount"], paid["currency"]) == (D(42750), "CDF")
    assert (paid["change"], paid["change_currency"]) == ("2.54", "USD")
    assert settled.invoice.status == "soldee"


def test_only_someone_with_an_open_drawer_collects(till):
    order = served(till, (till.dish, 1))
    (bill,) = ask(order, till)
    other = waiter("Max")
    collector = orders.Actor(user_id=other.user_id, sees_all=True)
    refused("CAISSE_FERMEE", pay, bill, till, actor=collector)
    assert bills.collection(bill.pk, collector)["register_name"] is None
    assert bills.collection(bill.pk, boss(till))["register_name"] == "Caisse C1"


def test_the_counter_pays_before_the_kitchen(till):
    outlets.update(till.place.pk, expected_version=till.place.version, pay_first=True)
    order, actor = begin(till, table_id=None, covers=None), boss(till)
    add(order, actor, till.dish)
    refused("A_PAYER_AVANT", send, order, actor)
    (bill,) = ask(order, till)
    assert order.lines.get().status == "saisie"
    pay(bill, till)
    assert order.lines.get().status in ("envoyee", "servie")
    # À une table, rien ne change.
    seated = begin(till)
    add(seated, actor, till.dish)
    send(seated, actor)


def test_a_dish_removed_after_a_note_leaves_a_trace(till):
    outlets.update(till.place.pk, expected_version=till.place.version, pay_first=True)
    order, actor = begin(till, table_id=None, covers=None), boss(till)
    add(order, actor, till.dish)
    ask(order, till)
    line = order.lines.get()
    version = orders.orders().get(pk=order.pk).version
    orders.remove_line(line.pk, actor=actor, expected_version=version)
    assert (order.lines.get().status, total(order)) == ("annulee", 0)
    refused("RIEN_A_PAYER", ask, order, till)


def test_nothing_to_pay_needs_a_reason_and_an_agreement(till):
    free = item(till, name="Eau", category_id=till.food.pk, price=0)
    (bill,) = ask(served(till, (free, 1)), till)
    refused("MOTIF_OBLIGATOIRE", bills.settle, bill.pk, actor=boss(till), key="a")
    alone = boss(till, may_cancel=False)
    refused("ACCORD_REQUIS", bills.settle, bill.pk, actor=alone, key="a", reason="Offert")
    settled = bills.settle(bill.pk, actor=boss(till), key="a", reason="Offert")
    assert (settled.invoice_id, settled.order.status) == (None, "cloturee")


def test_cancelling_the_unpaid_rest_closes_the_order(till):
    order = served(till, (till.dish, 1), (till.drink, 1))
    line = line_of(order, till.dish)
    first, _ = ask(order, till, "article", parts=[[{"line_id": line.pk, "quantity": 1}]])
    pay(first, till)
    cancel(order, line_of(order, till.drink), manager(till))
    assert Order.objects.get(pk=order.pk).status == "cloturee"
    assert set(order.bills.values_list("status", flat=True)) == {"reglee", "annulee"}


# Rester dû (6.6 et 14.3).


def test_a_company_signs_within_its_limit(till):
    company = customers.create(
        kind="societe", company_name="Mines", credit_limit=20, currency="USD"
    )
    order = served(till, (till.dish, 2))
    (bill,) = ask(order, till)
    options = {"actor": boss(till), "on_account": True}
    refused("COMPTE_CREDIT_ABSENT", bills.settle, bill.pk, key="a", **options)
    options["customer_id"] = company.pk
    refused("PLAFOND_ATTEINT", bills.settle, bill.pk, key="a", **options)
    partly = [{"method_id": till.cash.pk, "amount": 10}]
    settled = bills.settle(bill.pk, key="a", payments_=partly, **options)
    assert (settled.left_due, settled.invoice.status) == (True, "partiellement_reglee")
    assert credit.situation(company)["exposure"] == D(15)


def test_a_customer_gone_without_paying_leaves_a_debt(till):
    (bill,) = ask(served(till, (till.dish, 1)), till)
    options = {"key": "a", "reason": "Parti sans payer"}
    refused(
        "PERMISSION_REFUSEE", bills.settle, bill.pk, actor=boss(till, may_refund=False), **options
    )
    settled = bills.settle(bill.pk, actor=boss(till), **options)
    assert settled.left_due and payments.balance_due(settled.invoice) == D("12.50")


# Ticket, facture au nom, envoi (6.5).


def test_the_second_ticket_is_a_duplicate(till, monkeypatch):
    from apps.pos import pdf

    (bill,) = ask(served(till, (till.dish, 1)), till)
    refused("ADDITION_NON_REGLEE", bills.ticket, bill.pk, boss(till))
    pay(bill, till)
    seen, draw = [], pdf.render_ticket

    def spy(row, paid, *, duplicate):
        seen.append(duplicate)
        return draw(row, paid, duplicate=duplicate)

    monkeypatch.setattr(pdf, "render_ticket", spy)
    for _ in range(2):
        content, _ = bills.ticket(bill.pk, boss(till))
        assert content[:4] == b"%PDF"
        assert content.count(b"/Type /Page\n") == 1  # Une seule bande de papier.
    assert seen == [False, True]


def test_an_invoice_in_a_name_moves_no_money(till):
    (bill,) = ask(served(till, (till.dish, 2)), till)
    first = pay(bill, till).invoice
    again = bills.reissue(bill.pk, actor=boss(till), customer_id=till.customer.pk)
    first.refresh_from_db()
    assert (first.status, again.invoice.status) == ("annulee", "soldee")
    assert again.invoice.customer_id == till.customer.pk
    assert (again.invoice.total, again.invoice.total_ht) == (first.total, first.total_ht)
    assert cash.expected(till.session)["USD"] == D(25)
    assert payments.by_origin("pos_bill", bill.pk)[0].status == "affecte"
    refused(
        "FACTURE_NOMINATIVE", bills.reissue, bill.pk, actor=boss(till), customer_id=till.customer.pk
    )
    # Un remboursement porte ensuite sur la nouvelle facture ; l'argent est rendu.
    refund = {"actor": boss(till), "key": "r", "reason": "Plat froid"}
    refused("CREDIT_IMPOSSIBLE", bills.refund, bill.pk, give_back=False, **refund)
    bills.refund(bill.pk, **refund)
    assert cash.expected(till.session)["USD"] == 0


def test_the_invoice_leaves_by_email(till):
    (bill,) = ask(served(till, (till.dish, 1)), till)
    pay(bill, till)
    refused("EMAIL_OBLIGATOIRE", bills.send_invoice, bill.pk, actor=boss(till))
    bills.send_invoice(bill.pk, actor=boss(till), email="table3@exemple.test")
    assert bills.deliver() == 1
    (message,) = [m for m in mail.outbox if m.to == ["table3@exemple.test"]]
    assert message.attachments[0][0].endswith(".pdf")


# Remboursement (6.7, RG-ADD-08).


def test_a_refund_credits_and_gives_back(till):
    (bill,) = ask(served(till, (till.dish, 2), (till.drink, 1)), till)
    pay(bill, till)
    row = bill.lines.get(line__item=till.dish)
    options = {"actor": boss(till), "reason": "Plat froid"}
    one = [{"line_id": row.pk, "quantity": 1}]
    refused("MOTIF_OBLIGATOIRE", bills.refund, bill.pk, actor=boss(till), key="r", reason=" ")
    done, pending = bills.refund(bill.pk, key="r", lines=one, **options)
    assert (done.credit_note.total, done.given_back, pending) == (D("12.50"), True, False)
    assert cash.expected(till.session)["USD"] == D("15.50")
    # Reçue deux fois, la demande ne rend l'argent qu'une fois.
    assert bills.refund(bill.pk, key="r", lines=one, **options)[0].pk == done.pk
    assert bills.credited(bills.readable(bill.pk, boss(till))) == {row.position: 1}
    two = [{"line_id": row.pk, "quantity": 2}]
    refused("AVOIR_SUPERIEUR_FACTURE", bills.refund, bill.pk, key="s", lines=two, **options)
    bills.refund(bill.pk, key="t", restock=True, **options)
    assert cash.expected(till.session)["USD"] == 0
    event = DomainEvent.objects.filter(kind="bill.refunded").latest("occurred_at")
    assert event.payload["restock"] and len(event.payload["items"]) == 2
    with pytest.raises(DatabaseError), transaction.atomic():
        BillRefund.objects.filter(pk=done.pk).update(reason="x")


def test_credit_stays_with_a_named_customer(till):
    (bill,) = ask(served(till, (till.dish, 1)), till)
    pay(bill, till, customer_id=till.customer.pk)
    bills.refund(bill.pk, actor=boss(till), key="r", reason="Geste", give_back=False)
    (paid,) = payments.by_origin("pos_bill", bill.pk)
    assert payments.available(paid) == D("12.50")


def test_a_big_refund_waits_for_someone_else(till):
    setting(till, "socle.refund_approval_threshold", 10)
    (bill,) = ask(served(till, (till.dish, 1)), till)
    pay(bill, till)
    _, pending = bills.refund(bill.pk, actor=boss(till), key="r", reason="Erreur")
    assert pending and cash.expected(till.session)["USD"] == D("12.50")


# Concurrence.


@pytest.mark.django_db(transaction=True)
def test_two_terminals_settle_the_same_part(tenants):
    tenant = tenants[0]
    with tenant_context(organisation_id=tenant.organisation.id, user_id=tenant.user.id):
        activate(tenant)
        drawer = register(tenant)
        tenant.place = outlet(tenant, register_ids=[drawer.pk])
        tenant.session = cash.open(drawer.pk, user_id=tenant.user.pk)
        dish = item(tenant)
        tenant.cash = way(tenant, "ESP", "especes")
        order = orders.open_order(
            outlet_id=tenant.place.pk, actor=boss(tenant), key="x", **here(tenant)
        )
        add(order, boss(tenant), dish)
        send(order, boss(tenant))
        (bill,) = ask(order, tenant)
    barrier, results = threading.Barrier(2), []

    def attempt():
        try:
            barrier.wait()
            with tenant_context(organisation_id=tenant.organisation.id, user_id=tenant.user.id):
                pay(bill, tenant)
                results.append("ok")
        except Exception as error:  # noqa: BLE001
            codes = getattr(error, "get_codes", None)
            results.append(codes() if codes else repr(error))
        finally:
            connections.close_all()

    threads = [threading.Thread(target=attempt) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert sorted(results) == ["ADDITION_DEJA_REGLEE", "ok"]
    with tenant_context(organisation_id=tenant.organisation.id):
        assert Payment.objects.filter(origin_type="pos_bill").count() == 1
        assert Invoice.objects.filter(origin_type="pos_bill").count() == 1


# Par l'API, avec les droits de chacun.


def test_who_may_ask_collect_and_refund(client, till):
    order = served(till, (till.dish, 1))
    base = {
        "X-Organisation-Id": str(till.organisation.id),
        "X-Establishment-Id": str(till.establishment.pk),
    }

    def call(method, name, body=None, args=(), **extra):
        response = getattr(client, method)(
            reverse(f"pos-{name}", args=args),
            data=body,
            content_type="application/json",
            headers={**base, **extra},
        )
        if response["Content-Type"] == "application/pdf":
            return response.status_code, response.content
        return response.status_code, response.json()

    lea = person(till, "Léa", "serveur")
    Order.objects.filter(pk=order.pk).update(server_id=lea.user.pk)
    client.force_login(lea.user)
    version = Order.objects.get(pk=order.pk).version
    body = {"version": version, "mode": "egale", "count": 2}
    status, shown = call("post", "order-bills", body, [order.pk])
    assert (status, [b["total"] for b in shown["bills"]]) == (200, ["6.2500", "6.2500"])
    pk = shown["bills"][0]["id"]
    assert call("post", "bill-note", {}, [pk])[1][:4] == b"%PDF"
    key = {"Idempotency-Key": "api-1"}
    assert call("post", "bill-settle", {}, [pk], **key)[0] == 403
    client.force_login(till.user)
    _, choice = call("get", "bill-collection", args=[pk])
    assert [m["name"] for m in choice["methods"]] == ["Carte", "ESP"]
    assert choice["methods"][1]["due"] == "6.25"
    body = {"payments": [{"method_id": str(till.cash.pk), "tendered": "10"}]}
    status, paid = call("post", "bill-settle", body, [pk], **key)
    assert (status, paid["payments"][0]["change"], paid["customer_name"]) == (200, "3.75", "")
    _, rows = call("get", "bill-list", {"q": paid["invoice_number"]})
    assert [row["id"] for row in rows] == [pk]
    assert call("get", "bill-list", {"q": "zzz"})[1] == []
    _, found = call("get", "customer-list", {"q": "client"})
    assert [row["id"] for row in found] == [str(till.customer.pk)]
    client.force_login(lea.user)
    assert call("post", "bill-refund", {"reason": "x"}, [pk], **key)[0] == 403
    assert call("get", "bill", args=[pk])[0] == 200
