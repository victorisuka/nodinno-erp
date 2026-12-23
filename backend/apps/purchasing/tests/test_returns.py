"""Retours et avoirs fournisseurs (Achats, section 9 ; lot A-L8)."""
# ruff: noqa: F811 — la fixture `alpha` vient des tests des commandes.

import datetime
from decimal import Decimal
from uuid import uuid4

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import DatabaseError, transaction
from django.urls import reverse

from apps.core.context import tenant_context
from apps.core.models import AuditLog, DomainEvent, Establishment, Notification
from apps.core.services import roles
from apps.core.services.legal_entities import VersionConflict
from apps.inventory.models import StockBatch, StockMovement
from apps.inventory.services import counts, movements, warehouses
from apps.purchasing.manifest import blockers
from apps.purchasing.models import (
    PurchaseCreditNote,
    PurchaseReturn,
    PurchaseReturnCredit,
    PurchaseTax,
)
from apps.purchasing.services import (
    credit_facts,
    credit_notes,
    follow,
    invoice_facts,
    invoices,
    lists,
    orders,
    progress,
    receipts,
    reports,
    returns,
    suppliers,
)
from apps.socle.models import ExchangeRate
from apps.socle.services import money

from .test_invoices import PDF, asked, fresh, gaps, matched, on, step
from .test_orders import (  # noqa: F401
    _role,
    act,
    alpha,
    line,
    now,
    sent,
)
from .test_receipts import cost, level, received, setting, undo
from .test_suppliers import article, colleague, headers, refused, second, sold, supplier

pytestmark = pytest.mark.django_db
D = Decimal
DAY = datetime.timedelta(days=1)


def started(tenant, receipt, **options):
    return returns.create(
        establishment_id=tenant.establishment.pk,
        receipt_id=receipt.pk,
        operation_id=options.pop("operation_id", None) or uuid4(),
        **options,
    )


def latest(row):
    return PurchaseReturn.objects.get(pk=row.pk)


def written(tenant, receipt, *figures, outcome="avoir", **options):
    """Une quantité, ou les champs de la ligne, par ligne de la réception ; zéro : aucune."""
    row, rows = started(tenant, receipt), []
    for source, figure in zip(receipt.lines.order_by("position"), figures, strict=True):
        values = figure if isinstance(figure, dict) else {"quantity": D(str(figure))}
        if values["quantity"]:
            rows.append({"receipt_line_id": source.pk, "reason": "qualite", **values})
    return returns.update(row.pk, expected_version=1, lines=rows, outcome=outcome, **options)


def validate(row):
    return returns.validate(row.pk, expected_version=latest(row).version)


def given(tenant, receipt, *figures, **options):
    return validate(written(tenant, receipt, *figures, **options))


def cancel(row, reason="Le camion est reparti sans"):
    return returns.reverse(row.pk, expected_version=latest(row).version, reason=reason)


def payable(tenant, *lines, credits=None, **options):
    invoice = matched(tenant, *lines, **options)
    wanted = [row for kinds in credits or [] for row in asked(invoice, *kinds)]
    return step(invoices.approve, invoice, credits=wanted or None)


def noted(tenant, invoice, total, number="AV-1", kind="autre", source=None, **options):
    options.setdefault("credited_on", tenant.today)
    options.setdefault("total_tax", D(0))
    return credit_notes.create(
        establishment_id=tenant.establishment.pk,
        invoice_id=invoice.pk,
        kind=kind,
        return_id=source.pk if source else None,
        supplier_number=number,
        total=D(str(total)),
        **options,
    )


def checked(note):
    version = PurchaseCreditNote.objects.get(pk=note.pk).version
    return credit_notes.approve(note.pk, expected_version=version)


def due(invoice):
    return credit_facts.balance(fresh(invoice)).due


def awaited(tenant):
    return credit_facts.expected(Establishment.objects.get(pk=tenant.establishment.pk))


def state(order):
    return progress.state(orders.current_of(order), progress.accepted([order.pk]))


# Sortie de stock.


def test_a_return_takes_the_goods_out_at_their_entry_cost(alpha):
    received(alpha, sent(alpha, line(alpha.rice, 4, 10)), 4)
    receipt = received(alpha, sent(alpha, line(alpha.rice, 4, 30)), 4)
    assert (level(alpha.rice), cost(alpha.rice)) == (200, D("0.8"))
    row = written(alpha, receipt, 4)
    assert (row.number, row.status, level(alpha.rice)) == ("", "brouillon", 200)
    row = validate(row)
    assert row.number.startswith("RF-") and row.validated_by_id == alpha.user.id
    # Le coût moyen redevient celui d'avant cette livraison.
    assert (level(alpha.rice), cost(alpha.rice)) == (100, D("0.4"))
    movement = StockMovement.objects.get(source_type="supplier_return")
    assert (movement.kind, movement.quantity, movement.unit_cost) == ("entree", -100, D("1.2"))
    assert movement.reference == row.number and "qualité" in movement.reason
    assert (row.lines.get().value, row.lines.get().stock_movement) == (120, movement)
    event = DomainEvent.objects.get(kind="purchasing.goods_returned")
    assert (event.payload["value"], event.payload["outcome"]) == ("120.00", "avoir")
    assert AuditLog.objects.filter(action="supplier_return.validate").exists()
    # Le même envoi reçu deux fois ne sort rien de plus.
    returns.validate(row.pk, expected_version=1)
    assert level(alpha.rice) == 100


def test_never_more_than_what_was_accepted_or_is_there(alpha):
    receipt = received(alpha, sent(alpha, line(alpha.rice, 4, 10)), 4)
    given(alpha, receipt, 3)
    assert returns.offered(receipt)[0]["left"] == 1
    refused("QUANTITE_DEPASSEE", given, alpha, receipt, 2)
    movements.record(
        establishment_id=alpha.establishment.pk,
        operation_id=uuid4(),
        kind="sortie",
        warehouse_id=receipt.lines.get().warehouse_id,
        lines=[{"item_id": alpha.rice.pk, "quantity": 10}],
        reason="Cuisine",
    )
    # Même là où le stock peut passer sous zéro : on ne rend pas ce qu'on n'a plus.
    from apps.core.services import parameters

    parameters.update(
        "etablissement",
        values={"inventory.allow_negative": True},
        establishment=alpha.establishment,
    )
    refused("STOCK_INSUFFISANT", given, alpha, receipt, 1)
    assert PurchaseReturn.objects.filter(status="valide").count() == 1
    # Une partie d'un sac se compte dans l'unité de stock.
    row = given(alpha, receipt, {"quantity": D(15), "by_stock_unit": True})
    assert (row.lines.get().factor, level(alpha.rice)) == (1, 0)
    assert returns.offered(receipt)[0]["left"] == D("0.4")


def test_what_a_return_needs_before_it_leaves(alpha):
    order = sent(alpha, line(alpha.rice, 4, 10))
    receipt = received(alpha, order, 4)
    key = uuid4()
    row = started(alpha, receipt, operation_id=key)
    assert started(alpha, receipt, operation_id=key).pk == row.pk
    refused("RETOUR_VIDE", validate, row)
    refused("QUANTITE_INVALIDE", written, alpha, receipt, -1)
    refused("MOTIF_REQUIS", given, alpha, receipt, {"quantity": D(1), "reason": ""})
    refused("DATE_INVALIDE", written, alpha, receipt, 1, returned_on=alpha.today + DAY)
    refused("DATE_INVALIDE", written, alpha, receipt, 1, returned_on=alpha.today - DAY)
    with pytest.raises(VersionConflict):
        returns.update(row.pk, expected_version=9, note="x")
    assert blockers(alpha.establishment.pk)
    for draft in PurchaseReturn.objects.all():
        returns.delete(draft.pk)
    assert not PurchaseReturn.objects.exists()
    undo(receipt)
    refused("RECEPTION_NON_VALIDEE", started, alpha, receipt)


def test_a_validated_return_is_frozen(alpha):
    receipt = received(alpha, sent(alpha, line(alpha.rice, 4, 10)), 4)
    row = given(alpha, receipt, 1)
    refused("RETOUR_FIGE", returns.update, row.pk, expected_version=row.version, note="x")
    refused("RETOUR_FIGE", returns.delete, row.pk)
    rows = PurchaseReturn.objects.filter(pk=row.pk)
    for change in (
        lambda: rows.update(note="x"),
        lambda: rows.update(status="brouillon"),
        lambda: row.lines.update(quantity=2),
        lambda: row.lines.all().delete(),
    ):
        with pytest.raises(DatabaseError), transaction.atomic():
            change()
    # La réception ne se contrepasse plus tant que le retour vaut.
    refused("RECEPTION_RETOURNEE", undo, receipt)
    cancel(row)
    assert undo(receipt).status == "contrepassee"


def test_the_lot_of_the_delivery_leaves_and_comes_back(alpha):
    milk = article(alpha, "Lait", tracks_expiry=True, unit="litre")
    sold(alpha, alpha.seller, milk)
    order = sent(alpha, line(milk, 10, 2))
    near, far = alpha.today + 60 * DAY, alpha.today + 90 * DAY
    first = received(alpha, order, {"delivered": 4, "lot": "A", "expires_on": near})
    late = received(alpha, now(order), {"delivered": 6, "lot": "B", "expires_on": far})
    lots = lambda: dict(StockBatch.objects.values_list("lot", "quantity"))  # noqa: E731
    row = given(alpha, late, 5)
    assert lots() == {"A": 4, "B": 1}  # Le premier à périmer reste.
    cancel(row)
    assert lots() == {"A": 4, "B": 6} and level(milk) == 10
    assert cost(milk) == 2 and first.lines.get().lot == "A"


def test_goods_moved_to_another_place_leave_from_there(alpha):
    receipt = received(alpha, sent(alpha, line(alpha.rice, 4, 10)), 4)
    source = receipt.lines.get().warehouse
    bar = warehouses.create(establishment_id=alpha.establishment.pk, name="Bar")
    refused("STOCK_INSUFFISANT", given, alpha, receipt, {"quantity": D(1), "warehouse_id": bar.pk})
    movements.record(
        establishment_id=alpha.establishment.pk,
        operation_id=uuid4(),
        kind="transfert",
        warehouse_id=source.pk,
        target_id=bar.pk,
        lines=[{"item_id": alpha.rice.pk, "quantity": 50}],
    )
    found = {row["name"]: row["quantity"] for row in returns.offered(receipt)[0]["stocks"]}
    assert found == {source.name: 50, "Bar": 50}
    row = written(alpha, receipt, {"quantity": D(2), "warehouse_id": bar.pk})
    assert returns.place_uses(bar) and not returns.place_uses(source)
    count = counts.open_count(establishment_id=alpha.establishment.pk, warehouse_id=bar.pk)
    refused("DEPOT_EN_INVENTAIRE", validate, row)
    counts.cancel(count.pk, reason="Plus tard")
    validate(row)
    assert level(alpha.rice) == 50


# Avoir ou facture à venir.


def test_goods_not_invoiced_yet_are_no_longer_to_invoice(alpha):
    order = sent(alpha, line(alpha.rice, 10, 40))
    receipt = received(alpha, order, 10)
    row = given(alpha, receipt, 2)
    assert not PurchaseReturnCredit.objects.exists() and not awaited(alpha)
    # Un avoir ne rend pas la quantité à livrer.
    assert now(order).status == "soldee" and state(order) == "complete"
    place = {"supplier_id": alpha.seller.pk, "currency": alpha.main}
    found = invoice_facts.offered(alpha.establishment.pk, **place)
    assert found["orders"][0]["lines"][0]["left"] == 8
    assert matched(alpha, on(order, 8, 40)).status == "saisie"
    late = matched(alpha, on(order, 2, 40), number="F-2")
    assert gaps(late) == {(1, "quantite"): (80, True)}
    cancel(row)
    assert fresh(late).status == "saisie"


def test_an_invoice_in_hand_is_compared_again(alpha):
    order = sent(alpha, line(alpha.rice, 10, 40))
    receipt = received(alpha, order, 10)
    invoice = matched(alpha, on(order, 10, 40))
    given(alpha, receipt, 2)
    assert gaps(fresh(invoice)) == {(1, "quantite"): (80, True)}
    invoice = step(invoices.approve, fresh(invoice), credits=asked(invoice, "quantite"))
    # Un seul avoir attendu, celui de la facture : le retour n'en ajoute pas un second.
    assert [(row["kind"], row["left"]) for row in awaited(alpha)] == [("ecart", 80)]
    assert due(invoice) == 320


def test_goods_already_invoiced_wait_for_a_credit(alpha):
    tax = lists.create(PurchaseTax, name="TVA", rate=16, recoverable=True)
    order = sent(alpha, line(alpha.rice, 10, 40, tax_id=tax.pk))
    receipt = received(alpha, order, 10)
    invoice = payable(alpha, on(order, 10, 40, tax_id=tax.pk), total=464, total_tax=64)
    accountant = roles.create_role(
        actor=None, name="Compta", permissions={"supplier_invoice.create": None}
    )
    lea = colleague(alpha, (accountant or _role("Compta")).code, name="lea")
    row = given(alpha, receipt, 3)
    credit = PurchaseReturnCredit.objects.get()
    assert (credit.quantity, credit.amount) == (75, D("139.20"))
    assert credit.return_line.purchase_return_id == row.pk
    assert Notification.objects.filter(
        membership=lea, kind="supplier_return.credit_expected"
    ).exists()
    found = awaited(alpha)[0]
    assert (found["kind"], found["return_number"], found["days"]) == ("retour", row.number, 0)
    assert due(invoice) == D("324.80")
    # Rien n'est facturable : la quantité rendue reste sur la facture, que l'avoir corrige.
    again = matched(alpha, on(order, 3, 40), number="F-2")
    assert gaps(again)[(1, "quantite")] == (120, True)
    with pytest.raises(DatabaseError), transaction.atomic():
        PurchaseReturnCredit.objects.update(amount=1)
    cancel(row)
    assert not awaited(alpha) and due(invoice) == 464


def test_a_later_delivery_is_invoiced_in_full(alpha):
    """L'avoir corrige la première facture ; la livraison suivante se facture sans déduction."""
    order = sent(alpha, line(alpha.rice, 20, 40))
    receipt = received(alpha, order, 10)
    payable(alpha, on(order, 10, 40))
    given(alpha, receipt, 2)
    received(alpha, now(order), 10)
    assert matched(alpha, on(order, 10, 40), number="F-2").status == "saisie"
    assert awaited(alpha)[0]["left"] == 80


def test_a_return_partly_invoiced_is_split(alpha):
    order = sent(alpha, line(alpha.rice, 10, 40))
    receipt = received(alpha, order, 10)
    first = payable(alpha, on(order, 6, 40))
    given(alpha, receipt, 5)
    # Quatre sacs pas encore facturés, puis un seul à créditer.
    assert awaited(alpha)[0]["left"] == 40 and due(first) == 200
    assert gaps(matched(alpha, on(order, 1, 40), number="F-2"))[(1, "quantite")] == (40, True)
    given(alpha, receipt, 5)
    assert sum(row["left"] for row in awaited(alpha)) == 240 and due(first) == 0


def test_the_credit_goes_to_the_invoice_of_that_delivery(alpha):
    order = sent(alpha, line(alpha.rice, 20, 40))
    old = received(alpha, order, 10)
    first = payable(alpha, on(order, 10, 40))
    received(alpha, now(order), 10)
    payable(alpha, on(order, 10, 40), number="F-2")
    given(alpha, old, 2)
    assert [row["invoice_id"] for row in awaited(alpha)] == [first.pk]


def test_a_price_already_disputed_is_not_credited_twice(alpha):
    order = sent(alpha, line(alpha.rice, 10, 40))
    receipt = received(alpha, order, 10)
    invoice = payable(alpha, on(order, 10, 42), credits=[["prix"]])
    given(alpha, receipt, 5)
    # Vingt d'écart de prix, puis cinq sacs au prix dû.
    assert sorted((row["kind"], row["left"]) for row in awaited(alpha)) == [
        ("ecart", 20),
        ("retour", 200),
    ]
    assert due(invoice) == 200


# Remplacement.


def test_a_replacement_reopens_the_order(alpha):
    order = sent(alpha, line(alpha.rice, 10, 40))
    receipt = received(alpha, order, 10)
    invoice = payable(alpha, on(order, 10, 40))
    assert now(order).status == "soldee"
    row = given(alpha, receipt, 2, outcome="remplacement")
    assert now(order).status == "envoyee" and state(order) == "partielle"
    assert not awaited(alpha) and due(invoice) == 400
    again = received(alpha, now(order), 2)
    assert now(order).status == "soldee" and level(alpha.rice) == 250
    assert cost(alpha.rice) == D("1.6")
    # Le remplacement est déjà payé avec la première facture.
    assert gaps(matched(alpha, on(order, 2, 40), number="F-2"))[(1, "quantite")] == (80, True)
    refused("REMPLACEMENT_RECU", cancel, row)
    undo(again)
    cancel(row)
    assert now(order).status == "soldee" and level(alpha.rice) == 250


def test_fees_follow_the_goods_out_and_back(alpha):
    fees = [{"kind": "transport", "amount": D(50)}]
    order = sent(alpha, line(alpha.rice, 10, 40), fees=fees)
    receipt = received(alpha, order, 10)
    assert cost(alpha.rice) == D("1.8")
    given(alpha, receipt, 4, outcome="remplacement")
    again = received(alpha, now(order), 4)
    assert again.lines.get().fees == 20 and cost(alpha.rice) == D("1.8")


def test_an_order_closed_without_the_replacement_waits_for_a_credit(alpha):
    order = sent(alpha, line(alpha.rice, 10, 40))
    receipt = received(alpha, order, 10)
    invoice = payable(alpha, on(order, 10, 40))
    row = given(alpha, receipt, 2, outcome="remplacement")
    act(orders.close, now(order), reason="Plus en stock chez lui")
    assert [(r["return_id"], r["left"]) for r in awaited(alpha)] == [(row.pk, 80)]
    assert due(invoice) == 320
    refused("RETOUR_VIDE", given, alpha, receipt, 0)


def test_a_surplus_given_back_is_not_ordered_again(alpha):
    setting(alpha, "receipt_tolerance_percent", 20)
    order = sent(alpha, line(alpha.rice, 10, 40))
    receipt = received(alpha, order, 12)
    invoice = payable(alpha, on(order, 12, 40))
    given(alpha, receipt, 2, outcome="remplacement")
    assert now(order).status == "soldee" and due(invoice) == 400


# Avoirs reçus.


def test_a_credit_lowers_what_is_due_once_checked(alpha):
    order = sent(alpha, line(alpha.rice, 10, 40))
    receipt = received(alpha, order, 10)
    invoice = payable(alpha, on(order, 10, 40))
    row = given(alpha, receipt, 2)
    note = noted(alpha, invoice, 50, number=" av  1 ", kind="retour", source=row)
    assert (note.supplier_number, note.status) == ("AV 1", "saisi")
    # Saisi, il ne change encore rien (RG-RET-06).
    assert awaited(alpha)[0]["left"] == 80
    refused("AVOIR_ENREGISTRE", cancel, row)
    note = checked(note)
    assert (note.status, note.approved_by_id, note.exchange_rate) == ("controle", alpha.user.id, 1)
    assert awaited(alpha)[0]["left"] == 30 and due(invoice) == 320
    checked(noted(alpha, invoice, 30, number="AV-2", kind="retour", source=row))
    assert not awaited(alpha) and due(invoice) == 320
    # Un geste commercial n'était pas attendu : il s'ajoute.
    checked(noted(alpha, invoice, 20, number="AV-3"))
    assert due(invoice) == 300
    assert invoice_facts.schedule(alpha.establishment)["rows"][0]["amount"] == 300
    payload = DomainEvent.objects.filter(kind="purchasing.supplier_credit_note_approved").last()
    assert payload.payload["currency"] == alpha.main


def test_a_goodwill_credit_does_not_replace_the_one_expected(alpha):
    order = sent(alpha, line(alpha.rice, 10, 40))
    receipt = received(alpha, order, 10)
    invoice = payable(alpha, on(order, 10, 42), credits=[["prix"]])
    row = given(alpha, receipt, 1)
    checked(noted(alpha, invoice, 60))
    assert sorted(r["left"] for r in awaited(alpha)) == [20, 40]
    checked(noted(alpha, invoice, 20, number="AV-2", kind="ecart"))
    checked(noted(alpha, invoice, D("39.99"), number="AV-3", kind="retour", source=row))
    # Un centime d'arrondi n'est pas une dette.
    assert not awaited(alpha) and due(invoice) == D("300.01")


def test_credits_never_exceed_the_invoice(alpha):
    order = sent(alpha, line(alpha.rice, 10, 40))
    receipt = received(alpha, order, 10)
    invoice = payable(alpha, on(order, 10, 40))
    refused("AVOIR_SUPERIEUR_FACTURE", noted, alpha, invoice, 401)
    note = noted(alpha, invoice, 300)
    refused("AVOIR_SUPERIEUR_FACTURE", noted, alpha, invoice, 101, number="AV-2")
    refused("AVOIR_EN_DOUBLE", noted, alpha, invoice, 1, number="av-1")
    refused("NUMERO_OBLIGATOIRE", noted, alpha, invoice, 1, number=" ")
    refused("MONTANT_INVALIDE", noted, alpha, invoice, 0, number="X")
    refused("MONTANT_INVALIDE", noted, alpha, invoice, 1, number="X", total_tax=D(2))
    refused("DATE_INVALIDE", noted, alpha, invoice, 1, number="X", credited_on=alpha.today + DAY)
    refused("DATE_INVALIDE", noted, alpha, invoice, 1, number="X", credited_on=alpha.today - DAY)
    refused("CHOIX_INCONNU", noted, alpha, invoice, 1, number="X", kind="ecart")
    refused("CHOIX_INCONNU", noted, alpha, invoice, 1, number="X", kind="retour")
    free = given(alpha, receipt, 1)
    cancel(free)
    refused("CHOIX_INCONNU", noted, alpha, invoice, 1, number="X", kind="retour", source=free)
    credit_notes.update(note.pk, expected_version=1, total=D(400))
    checked(note)
    # Toute couverte, elle quitte l'échéancier et ne se règle pas.
    assert invoice_facts.schedule(alpha.establishment)["rows"] == []
    refused(
        "RIEN_A_PAYER",
        step,
        invoices.record_payment,
        invoice,
        paid_on=alpha.today,
        method="especes",
    )
    opened = matched(alpha, on(order, 1, 40), number="F-2")
    refused("FACTURE_NON_CONTROLEE", noted, alpha, opened, 1, number="X")


def test_a_checked_credit_is_final(alpha):
    order = sent(alpha, line(alpha.rice, 10, 40))
    received(alpha, order, 10)
    invoice = payable(alpha, on(order, 10, 40))
    note = noted(alpha, invoice, 40)
    credit_notes.attach(note.pk, PDF)
    credit_notes.delete(note.pk)
    note = checked(noted(alpha, invoice, 40))
    refused("AVOIR_FIGE", credit_notes.update, note.pk, expected_version=2, note="x")
    refused("AVOIR_FIGE", credit_notes.delete, note.pk)
    refused("AVOIR_FIGE", credit_notes.attach, note.pk, PDF)
    rows = PurchaseCreditNote.objects.filter(pk=note.pk)
    for change in (lambda: rows.update(total=1), lambda: rows.update(status="saisi"), rows.delete):
        with pytest.raises(DatabaseError), transaction.atomic():
            change()


def test_after_the_payment_a_credit_is_owed_by_the_supplier(alpha):
    order = sent(alpha, line(alpha.rice, 10, 40))
    receipt = received(alpha, order, 10)
    invoice = payable(alpha, on(order, 10, 42), credits=[["prix"]])
    pay = {"paid_on": alpha.today, "method": "especes"}
    invoice = step(invoices.record_payment, invoice, **pay)
    assert invoice.paid_amount == 400
    checked(noted(alpha, invoice, 20, kind="ecart"))
    # Déjà déduit du règlement : rien à rendre.
    assert credit_facts.balance(fresh(invoice)).refund == 0
    row = given(alpha, receipt, 2)
    checked(noted(alpha, invoice, 80, number="AV-2", kind="retour", source=row))
    assert credit_facts.balance(fresh(invoice)).refund == 80
    invoice = step(invoices.cancel_payment, invoice, reason="Erreur")
    assert invoice.paid_amount is None and due(invoice) == 320
    assert step(invoices.record_payment, invoice, **pay).paid_amount == 320


def test_a_credit_keeps_the_rate_of_its_day(alpha):
    other = "CDF" if alpha.main != "CDF" else "USD"
    ExchangeRate.objects.all().delete()
    money.add_rate(source=other, target=alpha.main, rate=D("0.5"))
    order = sent(alpha, line(alpha.rice, 10, 40), currency=other)
    receipt = received(alpha, order, 10)
    invoice = payable(alpha, on(order, 10, 40), currency=other)
    row = given(alpha, receipt, 2)
    # Le retour garde le coût d'entrée, l'avoir le taux de sa date.
    assert (row.lines.get().value, row.base_currency) == (40, alpha.main)
    assert (awaited(alpha)[0]["left"], awaited(alpha)[0]["currency"]) == (80, other)
    money.add_rate(source=other, target=alpha.main, rate=D("0.6"))
    note = checked(noted(alpha, invoice, 80, kind="retour", source=row))
    assert (note.exchange_rate, note.base_currency) == (D("0.6"), alpha.main)


def test_two_supplier_cards_merge_with_their_credits(alpha):
    other = supplier(alpha, "Bracongo")
    order = sent(alpha, line(alpha.rice, 10, 40))
    received(alpha, order, 10)
    invoice = payable(alpha, on(order, 10, 40))
    note = checked(noted(alpha, invoice, 40))
    suppliers.merge(other.pk, alpha.seller.pk)
    assert PurchaseCreditNote.objects.get(pk=note.pk).supplier_id == other.pk


# Suivre.


def test_the_board_and_the_reports_follow(alpha):
    order = sent(alpha, line(alpha.rice, 10, 40))
    receipt = received(alpha, order, 10)
    payable(alpha, on(order, 6, 40))
    row = given(alpha, receipt, 5)
    place = {"start": alpha.today, "end": alpha.today}
    found = reports.of_period(alpha.establishment.pk, **place)
    # Les achats nets des retours égalent les entrées du stock.
    entries = sum(m.quantity * m.unit_cost for m in StockMovement.objects.filter(kind="entree"))
    assert found["purchases"]["total"] == entries == 200
    assert found["purchases"]["items"][0]["quantity"] == 125
    assert found["not_invoiced"] == []
    assert found["credits"][0]["left"] == 40
    seller = found["suppliers"][0]
    assert (seller["credits"], seller["credit_days"]) == (1, 0)
    assert follow.board(alpha.establishment.pk)["credits"][0]["return_number"] == row.number
    assert reports.workbook(alpha.establishment.pk, found)["content"]
    cancel(row)
    found = reports.of_period(alpha.establishment.pk, **place)
    assert found["purchases"]["total"] == 400 and found["credits"] == []
    assert found["not_invoiced"][0]["quantity"] == 4


# Routes.


def test_the_whole_path_through_the_routes(alpha, client):
    order = sent(alpha, line(alpha.rice, 10, 40))
    receipt = received(alpha, order, 10)
    invoice = payable(alpha, on(order, 10, 40))
    client.force_login(alpha.user)
    options = {"content_type": "application/json", "headers": headers(alpha)}
    data = {"receipt_id": str(receipt.pk), "operation_id": str(uuid4())}
    made = client.post(reverse("purchasing-return-list"), data, **options)
    assert made.status_code == 201, made.json()
    body = made.json()
    assert body["offered"][0]["left"] == "10.000000"
    here = {"pk": body["id"]}
    source = body["offered"][0]["receipt_line_id"]
    lines = [{"receipt_line_id": source, "quantity": "2", "reason": "casse"}]
    body = client.patch(
        reverse("purchasing-return", kwargs=here), {"version": 1, "lines": lines}, **options
    ).json()
    body = client.post(
        reverse("purchasing-return-validate", kwargs=here), {"version": body["version"]}, **options
    ).json()
    assert (body["status"], body["value"], body["credits"][0]["left"]) == (
        "valide",
        "80.00",
        "80.00",
    )
    slip = client.get(reverse("purchasing-return-pdf", kwargs=here), headers=headers(alpha))
    assert slip.status_code == 200 and slip.content.startswith(b"%PDF")
    seen = client.get(
        reverse("purchasing-receipt", kwargs={"pk": receipt.pk}), headers=headers(alpha)
    ).json()
    assert seen["returnable"] and seen["returns"][0]["number"] == body["number"]
    data = {
        "invoice_id": str(invoice.pk),
        "kind": "retour",
        "return_id": body["id"],
        "supplier_number": "AV-1",
        "credited_on": alpha.today.isoformat(),
        "total": "80",
        "total_tax": "0",
    }
    note = client.post(reverse("purchasing-credit-note-list"), data, **options).json()
    there = {"pk": note["id"]}
    file = {"file": SimpleUploadedFile("a.pdf", PDF, "application/pdf")}
    path = reverse("purchasing-credit-note-file", kwargs=there)
    assert client.post(path, file, headers=headers(alpha)).status_code == 200
    assert client.get(path, headers=headers(alpha)).content == PDF
    note = client.post(
        reverse("purchasing-credit-note-approve", kwargs=there), {"version": 2}, **options
    ).json()
    assert (note["status"], note["return_number"]) == ("controle", body["number"])
    found = client.get(
        reverse("purchasing-invoice", kwargs={"pk": invoice.pk}), headers=headers(alpha)
    ).json()
    assert (found["credited"], found["awaited"], found["payable"]) == ("80.00", "0.00", "320.00")
    assert (
        client.get(reverse("purchasing-credit-note-expected"), headers=headers(alpha)).json() == []
    )
    for name in ("purchasing-return-list", "purchasing-credit-note-list"):
        assert client.get(reverse(name) + "?q=av", headers=headers(alpha)).status_code == 200


def test_the_storekeeper_sees_no_price(alpha, client):
    receipt = received(alpha, sent(alpha, line(alpha.rice, 10, 40)), 10)
    row = given(alpha, receipt, 2)
    role = roles.create_role(actor=None, name="Quai", permissions={"supplier_return.create": None})
    member = colleague(alpha, (role or _role("Quai")).code, name="paul")
    client.force_login(member.user)
    path = reverse("purchasing-return", kwargs={"pk": row.pk})
    assert client.get(path, headers=headers(alpha)).json()["value"] is None
    denied = client.get(reverse("purchasing-credit-note-list"), headers=headers(alpha))
    assert denied.status_code == 403


def test_another_establishment_does_not_see_the_return(alpha, client):
    receipt = received(alpha, sent(alpha, line(alpha.rice, 10, 40)), 10)
    row = given(alpha, receipt, 2)
    place = second(alpha)
    client.force_login(alpha.user)
    path = reverse("purchasing-return", kwargs={"pk": row.pk})
    assert client.get(path, headers=headers(place)).status_code == 404
    with tenant_context(organisation_id=alpha.organisation.id, user_id=alpha.user.id):
        assert receipts.of_place(place.establishment.pk).count() == 0
