"""Remises et offerts (section 6.3 ; lot V-L7)."""

import random
import uuid
from decimal import Decimal

import pytest
from django.db import DatabaseError, transaction
from django.urls import reverse

from apps.core.models import AuditLog, DomainEvent
from apps.pos import pdf
from apps.pos.models import Bill, BillLine, LineDiscount
from apps.pos.services import bills, discounts, orders, reports
from apps.socle import pdf as socle_pdf
from apps.socle.services import cash, customers
from apps.socle.services.taxes import reduced

from .test_bills import ask, boss, pay, served, setting, till, total  # noqa: F401 (fixture)
from .test_orders import add, alpha, begin, waiter  # noqa: F401 (fixture)
from .test_preparation import (  # noqa: F401 (fixture)
    cancel,
    kitchen,
    line_of,
    person,
    refused,
    send,
    tablet,
)
from .test_shifts import day, shut

pytestmark = pytest.mark.django_db
D = Decimal


def chief(tenant, cap=None, **options):
    return boss(tenant, **{"discount_cap": cap, "may_offer": True, **options})


def version(order):
    return orders.orders().get(pk=order.pk).version


def reduce(order, dish, actor, **options):
    options.setdefault("reason", "Attente trop longue")
    line = line_of(order, dish)
    return discounts.discount_line(line.pk, actor=actor, expected_version=version(order), **options)


def offer(order, dish, actor, **options):
    options.setdefault("reason", "Geste commercial")
    line = line_of(order, dish)
    return discounts.offer(line.pk, actor=actor, expected_version=version(order), **options)


def cut(bill, order, actor, **options):
    options.setdefault("reason", "Client fidèle")
    return discounts.discount_bill(bill.pk, actor=actor, expected_version=version(order), **options)


def open_bills(order):
    return [b for b in bills.of(order) if b.status == "ouverte"]


# Sur une ligne.


def test_a_line_discount_reaches_the_invoice(till):  # noqa: F811
    order = served(till, (till.dish, 2), (till.drink, 1))
    reduce(order, till.dish, chief(till), percent=D(10))
    assert total(order) == D("25.50")  # 25 - 2,50 + 3.
    (bill,) = ask(order, till)
    line = bill.lines.get(position=1)
    assert (line.label, line.total) == ("Poulet (remise 10 %)", D("22.50"))
    assert line.total_ht + D(line.taxes[0]["amount"]) == line.total
    # La facture montre le prix, la remise et le net : ils s'accordent.
    assert line.unit_ht * 2 - line.discount_ht == pytest.approx(line.total_ht, abs=D("0.01"))
    done = pay(bill, till)
    billed = done.invoice.lines.get(position=1)
    assert (done.invoice.total, billed.discount_amount) == (D("25.50"), line.discount_ht)
    assert billed.discount_amount == D("2.15")
    rows, _ = socle_pdf._rows(done.invoice)
    assert rows[0][3] == D("2.15") and rows[1][3] == 0
    # Au nom d'un client ensuite, la facture garde sa remise.
    named = customers.create(kind="personne", first_name="Hélène", last_name="K")
    again = bills.reissue(bill.pk, actor=boss(till), customer_id=named.pk)
    assert again.invoice.lines.get(position=1).discount_amount == D("2.15")


def test_the_ceiling_of_the_role_decides(till):  # noqa: F811
    order = served(till, (till.dish, 1))
    server, ten = boss(till, discount_cap=D(0)), chief(till, D(10))
    refused("ACCORD_REQUIS", reduce, order, till.dish, server, percent=D(5))
    refused("ACCORD_REQUIS", reduce, order, till.dish, ten, percent=D(11))
    refused("ACCORD_REQUIS", reduce, order, till.dish, ten, amount=D("1.50"))
    refused("REMISE_AU_DELA_PLAFOND", reduce, order, till.dish, server, percent=D(50), approver=ten)
    refused("MOTIF_OBLIGATOIRE", reduce, order, till.dish, ten, percent=D(10), reason=" ")
    refused("REMISE_INVALIDE", reduce, order, till.dish, ten, percent=D(10), amount=D(1))
    refused("REMISE_INVALIDE", reduce, order, till.dish, chief(till), amount=D(13))
    # 10 % de 12,50 fait 1,25 : juste au plafond.
    reduce(order, till.dish, server, percent=D(10), approver=ten)
    row = LineDiscount.objects.get()
    assert (row.approved_by_id, row.amount) == (ten.user_id, D("1.25"))
    assert AuditLog.objects.get(action="order_line.discount").after["reason"] == row.reason
    refused("LIGNE_REMISEE", reduce, order, till.dish, ten, percent=D(5))
    discounts.withdraw(row.pk, actor=server, expected_version=version(order))
    assert total(order) == D("12.50")
    reduce(order, till.dish, ten, amount=D(1))
    assert total(order) == D("11.50")


def test_a_discounted_line_does_not_grow(till):  # noqa: F811
    """Une unité de plus n'hérite pas de la remise ; une unité annulée rend sa part."""
    order, actor = begin(till), chief(till)
    add(order, actor, till.dish, quantity=2)
    reduce(order, till.dish, actor, amount=D(5))
    line = line_of(order, till.dish)
    refused(
        "LIGNE_REMISEE",
        orders.update_line,
        line.pk,
        actor=actor,
        expected_version=version(order),
        quantity=9,
    )
    add(order, actor, till.dish)
    assert order.lines.count() == 2 and total(order) == D("32.50")
    send(order, actor)
    cancel(order, line, actor, quantity=1)
    assert total(order) == D("22.50")  # 12,50 - 2,50 + 12,50.


def test_prices_without_tax_are_discounted_before_tax(till):  # noqa: F811
    setting(till, "pos.prices_include_tax", False)
    order = served(till, (till.dish, 2))
    reduce(order, till.dish, chief(till), percent=D(20))
    totals = orders.summary(orders.orders().get(pk=order.pk))
    assert (totals["subtotal"], totals["tax"], totals["total"]) == (D(20), D("3.20"), D("23.20"))


# Offert.


def test_an_offered_dish_is_served_but_not_sold(till):  # noqa: F811
    order = served(till, (till.dish, 2), (till.drink, 1))
    refused("ACCORD_REQUIS", offer, order, till.dish, boss(till))
    refused(
        "OFFERT_REFUSE", offer, order, till.dish, boss(till), approver=boss(till, may_offer=False)
    )
    refused("QUANTITE_INVALIDE", offer, order, till.dish, chief(till), quantity=3)
    offer(order, till.dish, chief(till), quantity=1)
    assert total(order) == D("15.50")
    line = line_of(order, till.dish)
    refused("LIGNE_OFFERTE", cancel, order, line, boss(till), quantity=2)
    (bill,) = ask(order, till)
    assert [row.quantity for row in bill.lines.order_by("position")] == [1, 1]
    # Ni deux fois offert, ni offert et payé : la base le garantit aussi.
    with pytest.raises(DatabaseError), transaction.atomic():
        BillLine.objects.filter(bill=bill).update(quantity=2)
    pay(bill, till)
    order.refresh_from_db()
    assert order.status == "cloturee"
    (sale,) = day(till)["sales"]
    assert sale["total"] == "15.50"
    (row,) = day(till)["discounts"]
    assert (row["kind"], row["amount"], row["reason"]) == ("offert", "12.50", "Geste commercial")
    closed = DomainEvent.objects.get(kind="order.closed")
    assert [x["quantity"] for x in closed.payload["offered"]] == [1]


def test_everything_offered_closes_without_invoice(till):  # noqa: F811
    order = served(till, (till.dish, 1))
    refused(
        "RESTE_A_PAYER", bills.finish, order.pk, actor=boss(till), expected_version=version(order)
    )
    offer(order, till.dish, chief(till))
    refused("RIEN_A_PAYER", ask, order, till)
    done = bills.finish(order.pk, actor=boss(till), expected_version=version(order))
    assert done.status == "cloturee" and not Bill.objects.exists()


def test_what_is_settled_is_no_longer_reduced(till):  # noqa: F811
    order = served(till, (till.dish, 2), (till.drink, 1))
    line = line_of(order, till.dish)
    first, _ = ask(order, till, "article", parts=[[{"line_id": line.pk, "quantity": D(1)}]])
    pay(first, till)
    refused("LIGNE_REGLEE", reduce, order, till.dish, chief(till), percent=D(5))
    refused("LIGNE_REGLEE", offer, order, till.dish, chief(till))
    with pytest.raises(DatabaseError), transaction.atomic():
        LineDiscount.objects.create(
            line=line,
            kind="offert",
            quantity=2,
            amount=0,
            reason="x",
            requested_by=till.user,
            session=till.session,
            business_date=order.business_date,
        )
    offer(order, till.drink, chief(till))
    (rest,) = ask(order, till)
    assert rest.total == D("12.50")


def test_cancelling_the_order_withdraws_its_discounts(till):  # noqa: F811
    order = served(till, (till.dish, 1), (till.drink, 1))
    reduce(order, till.dish, chief(till), percent=D(10))
    offer(order, till.drink, chief(till))
    orders.cancel(order.pk, actor=chief(till), expected_version=version(order), reason="Départ")
    assert not LineDiscount.objects.filter(withdrawn_at=None).exists()
    assert day(till)["discounts"] == []


# Sur une part.


def test_a_bill_discount_keeps_the_other_parts(till):  # noqa: F811
    order = served(till, (till.dish, 2), (till.drink, 1))  # 28.
    first, second = ask(order, till, "egale", count=2)
    cut(first, order, chief(till), percent=D(10))
    first, second = open_bills(order)
    assert (first.total, first.discount, second.total) == (D("12.60"), D("1.40"), D(14))
    paid = pay(first, till)
    assert paid.invoice.total == D("12.60")
    hidden = sum(row.discount_amount for row in paid.invoice.lines.all())
    assert hidden == pytest.approx(D("1.40") / D("1.16"), abs=D("0.03"))
    # Le reste ne récupère ni la remise, ni la taxe d'avant.
    (rest,) = ask(order, till)
    assert rest.total == D(14)
    tax = sum(D(t["amount"]) for row in rest.lines.all() for t in row.taxes)
    assert tax == pytest.approx(D(14) - D(14) / D("1.16"), abs=D("0.02"))
    pay(rest, till)
    (sale,) = day(till)["sales"]
    assert sale["total"] == "26.60"
    (row,) = day(till)["discounts"]
    assert (row["item"], row["amount"], row["percent"]) == ("", "1.40", "10")
    assert pdf.render_ticket(bills.readable(first.pk, boss(till)), [], duplicate=False)


def test_a_new_bill_discount_replaces_the_old_one(till):  # noqa: F811
    order = served(till, (till.dish, 2))
    (bill,) = ask(order, till)
    cut(bill, order, chief(till), percent=D(50))
    (bill,) = open_bills(order)
    cut(bill, order, chief(till), amount=D(5))
    (bill,) = open_bills(order)
    assert (bill.total, bill.discount) == (D(20), D(5))
    cut(bill, order, boss(till), percent=D(0))
    (bill,) = open_bills(order)
    assert (bill.total, bill.discount, bill.total_ht) == (D(25), D(0), D("21.55"))
    assert pay(bill, till).invoice.lines.get().discount_amount == 0


def test_two_discounts_do_not_slip_under_the_ceiling(till):  # noqa: F811
    order, ten = served(till, (till.dish, 2)), chief(till, D(10))
    reduce(order, till.dish, ten, percent=D(10))
    (bill,) = ask(order, till)
    refused("ACCORD_REQUIS", cut, bill, order, ten, percent=D(5))
    cut(bill, order, ten, percent=D(5), approver=chief(till))
    (bill,) = open_bills(order)
    assert bill.total == D("21.37")  # 22,50 - 1,13.


def test_a_bill_reduced_to_nothing_needs_no_invoice(till):  # noqa: F811
    order = served(till, (till.dish, 1))
    (bill,) = ask(order, till)
    cut(bill, order, chief(till), percent=D(100), reason="Plat manqué")
    (bill,) = open_bills(order)
    done = bills.settle(bill.pk, actor=waiter_of(till), key=str(uuid.uuid4()))
    assert (done.invoice_id, done.reason, done.order.status) == (None, "Plat manqué", "cloturee")


def waiter_of(tenant):
    return orders.Actor(user_id=tenant.user.pk, sees_all=True)


def test_random_discounts_always_add_up(till):  # noqa: F811
    """Part par part : hors taxe + taxes = total, et remise + total = total d'avant."""
    rng = random.Random(7)  # noqa: S311
    for _ in range(12):
        order = served(till, (till.dish, rng.randint(1, 5)), (till.drink, rng.randint(1, 7)))
        if rng.random() < 0.5:
            reduce(order, till.drink, chief(till), percent=D(rng.randint(1, 99)))
        whole = total(order)
        count = rng.randint(1, 4)
        ask(order, till, "egale", count=count)
        for rank in range(count):
            bill = open_bills(order)[rank]
            cut(bill, order, chief(till), percent=D(rng.randint(1, 99)))
        given = D(0)
        for bill in open_bills(order):
            assert sum(row.total for row in bill.lines.all()) == bill.total
            for row in bill.lines.all():
                assert row.total_ht + sum(D(t["amount"]) for t in row.taxes) == row.total
                assert min(row.total, row.total_ht, row.discount, row.discount_ht) >= 0
            given += bill.discount
        assert given + sum(b.total for b in open_bills(order)) == whole
        orders.cancel(order.pk, actor=chief(till), expected_version=version(order), reason="x")


def test_a_fixed_tax_does_not_follow_the_discount(till):  # noqa: F811
    rows = [
        {"code": "V", "kind": "pourcentage", "amount": "1.60"},
        {"code": "F", "kind": "montant_fixe", "amount": "0.40"},
    ]

    def taxes(before, after):
        done = reduced(rows, D(before), D(after), "USD")
        return [row["amount"] for row in done], [row["full"] for row in done]

    assert taxes(12, 6) == (["0.77", "0.40"], ["1.60", "0.40"])
    assert taxes(12, 0)[0] == ["0", "0"]


# Accord et rapports.


def test_a_server_discounts_only_with_a_pin(tablet, client):  # noqa: F811
    order = begin(tablet, orders.Actor(user_id=tablet.lea.user.pk))
    add(order, boss(tablet), tablet.dish)
    client.force_login(tablet.lea.user)
    headers = {
        "X-Organisation-Id": str(tablet.organisation.pk),
        "X-Establishment-Id": str(tablet.establishment.pk),
        "X-Terminal-Key": tablet.key,
    }

    def post(name, body):
        line = line_of(order, tablet.dish)
        url = reverse(name, args=[line.pk])
        body = {"version": version(order), "reason": "Froid", **body}
        return client.post(url, body, content_type="application/json", headers=headers)

    agreement = {"approval": {"pin_id": str(tablet.max.pin.pk), "pin": "9173"}}
    answer = post("pos-line-discount", {"percent": "10"})
    assert (answer.status_code, answer.json()["code"]) == (403, "ACCORD_REQUIS")
    # Chef de salle : plafond à zéro tant que l'organisation ne l'a pas fixé.
    answer = post("pos-line-discount", {"percent": "10", **agreement})
    assert answer.json()["code"] == "REMISE_AU_DELA_PLAFOND"
    assert post("pos-line-offer", {}).status_code == 403
    answer = post("pos-line-offer", agreement)
    assert answer.status_code == 200, answer.content
    (line,) = answer.json()["lines"]
    assert line["discount"]["approved_by_name"] == "Max N"
    assert (line["amount"], answer.json()["total"]) == ("0.00", "0.00")


def test_a_validated_register_keeps_its_discounts(till):  # noqa: F811
    order = served(till, (till.dish, 1), (till.drink, 1))
    offer(order, till.drink, chief(till))
    pay(ask(order, till)[0], till)
    max_ = person(till, "Max", "directeur")
    cash.start_closing(till.session.pk, user_id=till.user.pk)
    session = shut(till.session, till.user, max_.user)
    report = reports.of_session(session)
    assert [row["item"] for row in report["discounts"]] == ["Primus"]
    pdf_, _ = reports.document(till.establishment.pk, report)
    assert pdf_.startswith(b"%PDF")
