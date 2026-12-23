"""Réceptions : contrôle, entrée en stock, coût et contrepassation (Achats, section 7 ; A-L4)."""
# ruff: noqa: F811 — la fixture `alpha` vient des tests des commandes.

import datetime
import io
from decimal import Decimal
from uuid import uuid4

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import DatabaseError, transaction
from django.urls import reverse
from PIL import Image

from apps.core.context import tenant_context
from apps.core.errors_identity import Refused
from apps.core.models import AuditLog, DomainEvent, Notification
from apps.core.services import parameters, roles
from apps.core.services.legal_entities import VersionConflict
from apps.inventory.models import StockItem, StockLevel, StockMovement
from apps.inventory.services import counts, items, movements, warehouses
from apps.purchasing.models import (
    PurchaseOrderSending,
    PurchaseReceipt,
    PurchaseReceiptLine,
    PurchaseTax,
)
from apps.purchasing.services import (
    lists,
    order_facts,
    orders,
    progress,
    receipts,
    suppliers,
)
from apps.socle.models import ExchangeRate
from apps.socle.services import money

from .test_orders import (  # noqa: F401
    _role,
    act,
    alpha,
    answer,
    approved,
    keyed,
    line,
    now,
    ordered,
    sent,
)
from .test_suppliers import article, colleague, headers, refused, second, sold

pytestmark = pytest.mark.django_db
D = Decimal
DAY = datetime.timedelta(days=1)


def opened(tenant, order, **options):
    return receipts.create(
        establishment_id=tenant.establishment.pk,
        order_id=order.pk,
        operation_id=options.pop("operation_id", None) or uuid4(),
        **options,
    )


def again(receipt):
    return PurchaseReceipt.objects.get(pk=receipt.pk)


def fill(receipt, *figures, **options):
    """Une saisie par ligne de la réception : un nombre livré, ou les champs de la ligne."""
    rows = []
    for row, figure in zip(receipt.lines.order_by("position"), figures, strict=True):
        values = figure if isinstance(figure, dict) else {"delivered": figure}
        rows.append({"line_key": row.line_key, **values})
    return receipts.update(
        receipt.pk, expected_version=again(receipt).version, lines=rows, **options
    )


def close(receipt, **options):
    return receipts.validate(receipt.pk, expected_version=again(receipt).version, **options)


def received(tenant, order, *figures, **options):
    receipt = opened(tenant, order)
    fill(receipt, *figures)
    return close(receipt, **options)


def undo(receipt, reason="Erreur de saisie"):
    return receipts.reverse(receipt.pk, expected_version=again(receipt).version, reason=reason)


def level(item):
    return items.total(item)


def cost(item):
    return StockItem.objects.get(pk=item.pk).average_cost


def setting(tenant, name, value):
    parameters.update(
        "etablissement", values={f"purchasing.{name}": value}, establishment=tenant.establishment
    )


# Entrée en stock et avancement.


def test_a_check_does_not_touch_the_stock_until_it_is_validated(alpha):
    order = sent(alpha, line(alpha.rice, 2, 10))
    receipt = fill(opened(alpha, order), 2, delivery_note=" BL-7 ")
    assert (receipt.number, receipt.status, receipt.delivery_note) == ("", "en_controle", "BL-7")
    assert level(alpha.rice) == 0 and not StockMovement.objects.exists()
    done = close(receipt)
    assert done.status == "validee" and done.number.startswith("BR-")
    # Deux sacs de 25 kg à 10 le sac : 50 kg à 0,40.
    assert level(alpha.rice) == 50 and cost(alpha.rice) == D("0.4")
    movement = StockMovement.objects.get()
    assert (movement.reference, movement.source_type) == (done.number, "goods_receipt")
    assert done.lines.get().stock_movement == movement
    assert now(order).status == "soldee"
    assert DomainEvent.objects.filter(kind="purchasing.goods_received").count() == 1
    assert AuditLog.objects.filter(action="goods_receipt.validate").exists()


def test_partial_deliveries_then_the_order_closes_itself(alpha):
    order = sent(alpha, line(alpha.rice, 4, 10))
    received(alpha, order, 1)
    version = orders.current_of(order)
    assert progress.state(version, progress.accepted([order.pk])) == "partielle"
    assert order_facts.incoming([alpha.rice.pk]) == {alpha.rice.pk: D(75)}
    assert now(order).status == "envoyee"
    received(alpha, order, 3)
    assert now(order).status == "soldee" and level(alpha.rice) == 100
    assert order_facts.incoming([alpha.rice.pk]) == {}


def test_what_is_refused_stays_expected(alpha):
    order = sent(alpha, line(alpha.rice, 4, 10))
    receipt = opened(alpha, order)
    refused("QUANTITE_INVALIDE", fill, receipt, {"delivered": 1, "refused": 2})
    refused("QUANTITE_INVALIDE", fill, receipt, {"delivered": -1})
    fill(receipt, {"delivered": 4, "refused": 1})
    refused("MOTIF_REQUIS", close, receipt)
    fill(receipt, {"delivered": 4, "refused": 1, "refusal_reason": "casse"})
    done = close(receipt)
    assert done.lines.get().accepted == 3
    assert level(alpha.rice) == 75 and now(order).status == "envoyee"
    # La livraison suivante propose la ligne pour ce qui manque.
    following = opened(alpha, order)
    assert receipts.receivable_lines(following, blind=False)[0]["remaining"] == 1


def test_everything_refused_leaves_the_stock_alone(alpha):
    order = sent(alpha, line(alpha.rice, 1, 10))
    done = received(alpha, order, {"delivered": 1, "refused": 1, "refusal_reason": "qualite"})
    assert done.status == "validee" and not StockMovement.objects.exists()
    assert now(order).status == "envoyee"


def test_only_an_approved_order_is_received(alpha):
    refused("COMMANDE_NON_APPROUVEE", opened, alpha, ordered(alpha))
    order = approved(alpha, line(alpha.rice, 1, 10))
    received(alpha, order, 1)
    sending = PurchaseOrderSending.objects.get()
    assert (sending.channel, sending.status) == ("livree_sans_envoi", "envoye")
    refused("COMMANDE_NON_APPROUVEE", opened, alpha, order)


def test_an_empty_check_is_refused(alpha):
    receipt = opened(alpha, sent(alpha))
    refused("RECEPTION_VIDE", close, receipt)
    fill(receipt, 0)
    refused("RECEPTION_VIDE", close, receipt)


def test_a_line_left_out_stays_expected(alpha):
    oil = article(alpha, "HUILE", unit="L")
    order = sent(alpha, line(alpha.rice, 1, 10), line(oil, 5, 2))
    done = received(alpha, order, 1, None)
    assert done.lines.count() == 1 and now(order).status == "envoyee"
    assert [r["remaining"] for r in receipts.receivable_lines(done, blind=False)] == [0, 5]


def test_a_service_line_is_noted_without_stock(alpha):
    place = lists.departments(alpha.establishment.pk)[0]
    free = {
        "label": "Dépannage",
        "department_id": place.pk,
        "quantity": D(1),
        "unit_price": D(50),
    }
    order = sent(alpha, free)
    received(alpha, order, 1)
    assert not StockMovement.objects.exists() and now(order).status == "soldee"


# Même envoi, concurrence et reprise.


def test_the_same_request_twice_gives_one_entry(alpha):
    order, key = sent(alpha, line(alpha.rice, 2, 10)), uuid4()
    first, twin = (opened(alpha, order, operation_id=key) for _ in range(2))
    assert first.pk == twin.pk
    fill(first, 2)
    version = again(first).version
    for _ in range(2):
        receipts.validate(first.pk, expected_version=version)
    assert StockMovement.objects.count() == 1 and level(alpha.rice) == 50


def test_two_checks_together_never_exceed_the_order(alpha):
    order = sent(alpha, line(alpha.rice, 4, 10))
    one, two = opened(alpha, order), opened(alpha, order)
    fill(one, 3)
    fill(two, 3)
    close(one)
    refused("TOLERANCE_DEPASSEE", close, two)
    assert level(alpha.rice) == 75
    fill(two, 1)
    close(two)
    assert now(order).status == "soldee"


def test_another_check_keeps_the_order_open(alpha):
    order = sent(alpha, line(alpha.rice, 1, 10))
    one, two = opened(alpha, order), opened(alpha, order)
    fill(one, 1)
    close(one)
    assert now(order).status == "envoyee"
    receipts.delete(two.pk)
    assert now(order).status == "soldee"


def test_a_stock_error_leaves_nothing_behind(alpha, monkeypatch):
    oil = article(alpha, "HUILE", unit="L")
    order = sent(alpha, line(alpha.rice, 1, 10), line(oil, 5, 2))
    receipt = opened(alpha, order)
    fill(receipt, 1, 5)
    written = movements.Book.write

    def broken(book, item, *args, **options):
        if item.pk == oil.pk:
            raise RuntimeError("panne")
        return written(book, item, *args, **options)

    monkeypatch.setattr(movements.Book, "write", broken)
    with pytest.raises(RuntimeError), transaction.atomic():
        close(receipt)
    assert again(receipt).status == "en_controle" and again(receipt).number == ""
    assert level(alpha.rice) == 0 and not StockMovement.objects.exists()


def test_a_stale_screen_is_refused(alpha):
    receipt = opened(alpha, sent(alpha))
    fill(receipt, 1)
    with pytest.raises(VersionConflict):
        receipts.update(receipt.pk, expected_version=1, delivery_note="x")


# Surplus.


def test_without_a_tolerance_any_surplus_needs_a_manager(alpha):
    order = sent(alpha, line(alpha.rice, 2, 10))
    receipt = opened(alpha, order)
    fill(receipt, 2)
    refused(
        "ACCORD_INUTILE",
        receipts.ask,
        receipt.pk,
        expected_version=again(receipt).version,
    )
    fill(receipt, 3)
    assert "au plus 2 Sac" in refused("TOLERANCE_DEPASSEE", close, receipt)
    fill(receipt, {"delivered": 60, "by_stock_unit": True})
    assert "au plus 50 kg" in refused("TOLERANCE_DEPASSEE", close, receipt)
    fill(receipt, 3)
    done = close(receipt, excess_reason="Offert par le fournisseur")
    assert done.excess_reason == "Offert par le fournisseur" and level(alpha.rice) == 75
    trace = AuditLog.objects.get(action="goods_receipt.validate")
    assert trace.after["excess"] == "Offert par le fournisseur"


def test_a_manager_is_told_once_about_a_surplus(alpha):
    roles.create_role(actor=None, name="Chef", permissions={"goods_receipt.exceed": None})
    chief = colleague(alpha, _role("Chef").code, name="chef")
    receipt = opened(alpha, sent(alpha, line(alpha.rice, 2, 10)))
    fill(receipt, 3)
    for _ in range(2):
        receipts.ask(receipt.pk, expected_version=again(receipt).version)
    assert again(receipt).excess_asked
    told = Notification.objects.filter(kind="receipt.excess", membership_id=chief.pk)
    assert told.count() == 1
    # Une saisie corrigée retire la demande.
    fill(receipt, 2)
    assert not again(receipt).excess_asked


def test_a_tolerance_counts_every_delivery(alpha):
    setting(alpha, "receipt_tolerance_percent", 5)
    meat = article(alpha, "POULET")
    order = sent(alpha, line(meat, 20, 3))
    received(alpha, order, 10)
    receipt = opened(alpha, order)
    fill(receipt, "11.001")
    assert "au plus 11 kg" in refused("TOLERANCE_DEPASSEE", close, receipt)
    fill(receipt, 11)
    close(receipt)
    assert level(meat) == 21 and now(order).status == "soldee"


def test_a_weighed_item_has_its_own_tolerance(alpha):
    setting(alpha, "receipt_weighed_tolerance_percent", 10)
    meat = article(alpha, "POULET")
    sold(alpha, alpha.seller, meat, is_weighed=True)
    order = sent(alpha, line(meat, 10, 3), line(alpha.rice, 1, 10))
    receipt = opened(alpha, order)
    fill(receipt, 11, 2)
    text = refused("TOLERANCE_DEPASSEE", close, receipt)
    assert "Riz" in text and "Poulet" not in text


def test_a_blind_receipt_does_not_tell_what_was_ordered(alpha):
    setting(alpha, "blind_receipt", True)
    receipt = opened(alpha, sent(alpha, line(alpha.rice, 2, 10)))
    fill(receipt, 3)
    text = refused("TOLERANCE_DEPASSEE", close, receipt)
    assert "2" not in text and "au plus" not in text
    row = receipts.receivable_lines(receipt, blind=True)[0]
    assert (row["ordered"], row["remaining"]) == (None, None)


# Unités, dépôts, dates, température.


def test_a_carton_may_be_counted_in_stock_units(alpha):
    order = sent(alpha, line(alpha.rice, 2, 10))
    done = received(alpha, order, {"delivered": "48.5", "by_stock_unit": True})
    row = done.lines.get()
    assert (row.unit, row.factor, level(alpha.rice)) == ("", 1, D("48.5"))
    assert cost(alpha.rice) == D("0.4") and now(order).status == "envoyee"


def test_a_line_goes_to_the_chosen_place(alpha):
    cellar = warehouses.create(establishment_id=alpha.establishment.pk, name="Chambre froide")
    order = sent(alpha, line(alpha.rice, 1, 10))
    receipt = opened(alpha, order)
    fill(receipt, {"delivered": 1, "warehouse_id": cellar.pk})
    refused("ELEMENT_UTILISE", warehouses.set_archived, cellar.pk, True)
    close(receipt)
    assert StockLevel.objects.get(warehouse=cellar).quantity == 25


def test_a_place_being_counted_keeps_the_check_waiting(alpha):
    order = sent(alpha, line(alpha.rice, 1, 10))
    receipt = opened(alpha, order)
    fill(receipt, 1)
    counts.open_count(
        establishment_id=alpha.establishment.pk, warehouse_id=receipt.lines.get().warehouse_id
    )
    refused("DEPOT_EN_INVENTAIRE", close, receipt)
    assert again(receipt).status == "en_controle" and receipt.lines.get().delivered == 1


def test_dates_are_asked_refused_or_confirmed(alpha):
    milk = article(alpha, "LAIT", unit="L", tracks_expiry=True)
    order = sent(alpha, line(milk, 10, 1))
    receipt = opened(alpha, order)
    fill(receipt, 10)
    refused("PEREMPTION_OBLIGATOIRE", close, receipt)
    fill(receipt, {"delivered": 10, "expires_on": alpha.today - DAY})
    refused("PEREMPTION_PASSEE", close, receipt)
    fill(receipt, {"delivered": 10, "expires_on": alpha.today + DAY, "lot": " L1 "})
    refused("PEREMPTION_PROCHE", close, receipt)
    close(receipt, confirm_expiry=True)
    batch = milk.batches.get()
    assert (batch.lot, batch.quantity, batch.expires_on) == ("L1", 10, alpha.today + DAY)


def test_one_line_arrives_in_two_batches(alpha):
    milk = article(alpha, "LAIT", unit="L", tracks_expiry=True)
    order = sent(alpha, line(milk, 10, 1))
    receipt = opened(alpha, order)
    key = receipt.lines.get().line_key
    receipts.update(
        receipt.pk,
        expected_version=1,
        lines=[
            {"line_key": key, "delivered": 6, "expires_on": alpha.today + 30 * DAY},
            {"line_key": key, "delivered": 5, "expires_on": alpha.today + 60 * DAY},
        ],
    )
    refused("TOLERANCE_DEPASSEE", close, receipt)
    done = close(receipt, excess_reason="Accepté")
    assert milk.batches.count() == 2 and level(milk) == 11
    assert StockMovement.objects.count() == 2
    undo(done)
    assert level(milk) == 0 and not milk.batches.filter(quantity__gt=0).exists()


def test_a_cold_item_needs_its_temperature_when_the_hotel_asks(alpha):
    fish = article(alpha, "POISSON")
    sold(alpha, alpha.seller, fish, is_cold=True)
    order = sent(alpha, line(fish, 5, 4), line(alpha.rice, 1, 10))
    receipt = opened(alpha, order)
    fill(receipt, 5, 1)
    setting(alpha, "receipt_temperature", True)
    text = refused("TEMPERATURE_REQUISE", close, receipt)
    assert "Poisson" in text and "Riz" not in text
    fill(receipt, {"delivered": 5, "temperature": D("-18.5")}, 1)
    done = close(receipt)
    assert done.lines.get(stock_item=fish).temperature == D("-18.5")


def test_the_day_is_between_the_order_and_today(alpha):
    order = sent(alpha)
    refused("DATE_INVALIDE", opened, alpha, order, received_on=alpha.today + DAY)
    refused("DATE_INVALIDE", opened, alpha, order, received_on=alpha.today - DAY)


# Coût d'entrée.


def test_the_cost_is_net_per_stock_unit(alpha):
    """Un carton de quatre bidons de 5 L à 40 : 20 L à 2."""
    oil = article(alpha, "HUILE", unit="L", purchase_unit="Carton", purchase_factor=D(20))
    received(alpha, sent(alpha, line(oil, 1, 40)), 1)
    assert (level(oil), cost(oil)) == (20, 2)
    received(alpha, sent(alpha, line(oil, 1, 80, discount_percent=D(25))), 1)
    assert (level(oil), cost(oil)) == (40, D("2.5"))


def test_only_a_tax_that_is_not_recovered_enters_the_cost(alpha):
    kept = lists.create(PurchaseTax, name="Perdue", rate=D(10), recoverable=False)
    back = lists.create(PurchaseTax, name="Rendue", rate=D(10), recoverable=True)
    oil = article(alpha, "HUILE", unit="L")
    salt = article(alpha, "SEL")
    received(
        alpha,
        sent(alpha, line(oil, 10, 2, tax_id=kept.pk), line(salt, 10, 2, tax_id=back.pk)),
        10,
        10,
    )
    assert (cost(oil), cost(salt)) == (D("2.2"), D(2))


def test_fees_are_shared_by_value_and_never_lost(alpha):
    oil, salt = article(alpha, "HUILE", unit="L"), article(alpha, "SEL")
    order = sent(
        alpha,
        line(oil, 3, 10),
        line(salt, 3, 20),
        line(alpha.rice, 1, 10),
        fees=[{"kind": "transport", "amount": D(10)}],
    )
    received(alpha, order, 1, 1, 1)
    received(alpha, order, 1, 1)
    received(alpha, order, 1, 1)
    assert now(order).status == "soldee"
    rows = PurchaseReceiptLine.objects.all()
    assert sum(rows.values_list("fees", flat=True)) == 10
    assert sum(rows.values_list("value", flat=True)) == 110
    heavy = sum(rows.filter(stock_item=salt).values_list("fees", flat=True))
    light = sum(rows.filter(stock_item=oil).values_list("fees", flat=True))
    assert abs(heavy - 2 * light) <= D("0.03")


def test_a_reversed_receipt_gives_its_fees_back(alpha):
    order = sent(alpha, line(alpha.rice, 2, 10), fees=[{"kind": "transport", "amount": D(5)}])
    first = received(alpha, order, 1)
    assert first.lines.get().fees == D("2.5")
    undo(first)
    done = received(alpha, order, 2)
    assert done.lines.get().fees == 5


def test_the_cost_is_converted_or_the_check_waits(alpha):
    other = "CDF" if alpha.main == "USD" else "USD"
    order = approved_abroad(alpha, other)
    receipt = opened(alpha, order)
    fill(receipt, 1)
    ExchangeRate.objects.all().delete()
    with pytest.raises(Refused), transaction.atomic():
        close(receipt)
    assert again(receipt).status == "en_controle"
    money.add_rate(source=alpha.main, target=other, rate=D(2000))
    done = close(receipt)
    assert done.base_currency == alpha.main and done.lines.get().value == D(5)
    assert cost(alpha.rice) == D("0.2")


def approved_abroad(tenant, currency):
    money.add_rate(source=tenant.main, target=currency, rate=D(1000))
    order = ordered(tenant, line(tenant.rice, 1, 10000), currency=currency)
    act(orders.submit, order)
    answer(tenant, order)
    return now(order)


# Contrepassation.


def test_a_reversal_takes_the_stock_back_at_the_same_cost(alpha):
    received(alpha, sent(alpha, line(alpha.rice, 1, 10)), 1)
    order = sent(alpha, line(alpha.rice, 1, 20))
    done = received(alpha, order, 1)
    assert cost(alpha.rice) == D("0.6")
    refused("MOTIF_REQUIS", undo, done, " ")
    undo(done)
    assert level(alpha.rice) == 25 and cost(alpha.rice) == D("0.4")
    assert now(order).status == "envoyee" and now(order).closing_reason == ""
    assert DomainEvent.objects.filter(kind="purchasing.receipt_reversed").count() == 1
    refused("RECEPTION_FIGEE", undo, done)
    # Tout peut être reçu de nouveau.
    received(alpha, order, 1)
    assert now(order).status == "soldee"


def test_a_reversal_needs_the_stock_to_be_there(alpha):
    done = received(alpha, sent(alpha, line(alpha.rice, 1, 10)), 1)
    movements.record(
        establishment_id=alpha.establishment.pk,
        kind="sortie",
        operation_id=uuid4(),
        lines=[{"item_id": alpha.rice.pk, "quantity": D(20)}],
        warehouse_id=done.lines.get().warehouse_id,
        reason="Cuisine",
    )
    refused("STOCK_INSUFFISANT", undo, done)
    assert again(done).status == "validee"


def test_the_stock_screen_does_not_undo_a_receipt(alpha):
    received(alpha, sent(alpha, line(alpha.rice, 1, 10)), 1)
    refused("MOUVEMENT_INVALIDE", movements.reverse, StockMovement.objects.get().pk, reason="x")


def test_a_reversed_receipt_leaves_the_price_history(alpha):
    first = received(alpha, sent(alpha, line(alpha.rice, 1, 10)), 1)
    second_ = received(alpha, sent(alpha, line(alpha.rice, 1, 30)), 1)

    def last():
        order = ordered(alpha, line(alpha.rice, 1, 10))
        return order_facts.last_paid(order.establishment_id, [alpha.rice.pk], but=order)[
            alpha.rice.pk
        ]

    assert last().price == D("1.2")
    undo(second_)
    assert last().price == first.lines.get().net_price == D("0.4")


def test_a_validated_receipt_is_frozen_in_the_database(alpha):
    done = received(alpha, sent(alpha, line(alpha.rice, 1, 10)), 1)
    refused("RECEPTION_FIGEE", fill, done, 2)
    refused("RECEPTION_FIGEE", receipts.delete, done.pk)
    for change in (
        lambda: PurchaseReceipt.objects.filter(pk=done.pk).update(delivery_note="x"),
        lambda: PurchaseReceipt.objects.filter(pk=done.pk).update(status="en_controle"),
        lambda: PurchaseReceiptLine.objects.filter(receipt=done).update(accepted=2, delivered=2),
        lambda: PurchaseReceiptLine.objects.filter(receipt=done).delete(),
    ):
        with pytest.raises(DatabaseError), transaction.atomic():
            change()


# La commande et ses réceptions.


def test_an_order_with_receipts_is_closed_not_cancelled(alpha):
    order = sent(alpha, line(alpha.rice, 2, 10))
    receipt = opened(alpha, order)
    refused("RECEPTION_EN_COURS", act, orders.cancel, order, reason="x")
    refused("RECEPTION_EN_COURS", act, orders.close, order, reason="x")
    fill(receipt, 1)
    close(receipt)
    refused("COMMANDE_RECUE", act, orders.cancel, order, reason="x")
    act(orders.close, order, reason="Le reste n'arrivera pas")
    assert order_facts.incoming([alpha.rice.pk]) == {}


def test_a_new_version_covers_what_is_received(alpha):
    order = sent(alpha, line(alpha.rice, 4, 10))
    act(orders.revise, order)
    rows = keyed(orders.open_of(order))

    def rewrite(quantity):
        act(orders.update, order, lines=[{**rows[0], "quantity": D(quantity)}])

    rewrite(2)
    act(orders.submit, order)
    # Trois sacs arrivent pendant le circuit : la version en vigueur sert, puis tout se revoit.
    received(alpha, order, 3)
    with pytest.raises(Refused) as error, transaction.atomic():
        answer(alpha, order)
    assert error.value.detail.code == "QUANTITE_DEJA_RECUE"
    answer(alpha, order, "refuse", "Trois sacs sont là")
    refused("QUANTITE_DEJA_RECUE", act, orders.submit, order)
    rewrite(3)
    act(orders.submit, order)
    answer(alpha, order)
    assert now(order).status == "soldee"


def test_archived_item_and_blocked_supplier_are_still_received(alpha):
    order = sent(alpha, line(alpha.rice, 1, 10))
    StockItem.objects.filter(pk=alpha.rice.pk).update(status="archive")
    alpha.seller.refresh_from_db()
    suppliers.block(alpha.seller.pk, reason="Litige")
    received(alpha, order, 1)
    assert level(alpha.rice) == 25


def test_the_same_delivery_note_is_pointed_out(alpha):
    first = opened(alpha, sent(alpha))
    fill(first, 1, delivery_note="BL-9")
    twin = fill(opened(alpha, sent(alpha)), 1, delivery_note="bl-9")
    assert receipts.duplicates(twin) == [first]
    receipts.delete(first.pk)
    assert receipts.duplicates(twin) == []


def test_a_buyer_who_receives_is_traced_or_refused(alpha):
    order = sent(alpha, line(alpha.rice, 2, 10))
    assert received(alpha, order, 1).by_buyer
    setting(alpha, "buyer_may_receive", False)
    refused("RECEPTION_PAR_ACHETEUR", opened, alpha, order)
    with tenant_context(organisation_id=alpha.organisation.id, user_id=alpha.boss.user_id):
        assert not received(alpha, order, 1).by_buyer
    assert Notification.objects.filter(kind="receipt.validated").count() == 1


# Par l'API.


def picture():
    made = io.BytesIO()
    Image.new("RGB", (40, 40), "white").save(made, "PNG")
    return SimpleUploadedFile("bl.png", made.getvalue(), content_type="image/png")


def test_the_whole_path_by_the_api(alpha, client):
    client.force_login(alpha.user)
    head = headers(alpha)
    order = sent(alpha, line(alpha.rice, 2, 10))

    def url(name, *args):
        return reverse(f"purchasing-{name}", args=args)

    def call(verb, path, body=None):
        response = getattr(client, verb)(path, body, content_type="application/json", headers=head)
        assert response.status_code < 300, response.content
        return response.json()

    [row] = call("get", url("delivery-list"))["results"]
    assert (row["number"], row["received"], row["checking_id"]) == (order.number, "aucune", None)
    made = call(
        "post", url("receipt-list"), {"order_id": str(order.pk), "operation_id": str(uuid4())}
    )
    assert call("get", url("delivery-list"))["results"][0]["checking_id"] == made["id"]
    assert made["by_buyer"] and D(made["order_lines"][0]["remaining"]) == 2
    key = made["order_lines"][0]["line_key"]
    made = call(
        "patch",
        url("receipt", made["id"]),
        {
            "version": made["version"],
            "delivery_note": "BL-1",
            "lines": [{"line_key": key, "delivered": "2"}],
        },
    )
    pdf = client.get(url("receipt-pdf", made["id"]), headers=head)
    assert pdf.content.startswith(b"%PDF-")
    photo = client.post(url("receipt-photo", made["id"]), {"file": picture()}, headers=head)
    assert photo.json()["photo_type"] == "image/jpeg"
    shot = client.get(url("receipt-photo", made["id"]), headers=head)
    assert "attachment" in shot["Content-Disposition"]
    made = call("post", url("receipt-validate", made["id"]), {"version": photo.json()["version"]})
    assert made["status"] == "validee" and D(made["value"]) == 20
    [listed] = call("get", url("receipt-list") + "?q=bl-1&status=validee")["results"]
    assert listed["number"] == made["number"]
    shown = call("get", url("order", order.pk))
    assert shown["received"] == "complete" and shown["receipts"][0]["number"] == made["number"]
    assert D(shown["versions"][0]["lines"][0]["received"]) == 2
    made = call(
        "post", url("receipt-reverse", made["id"]), {"version": made["version"], "reason": "x"}
    )
    assert made["status"] == "contrepassee"


def test_a_storekeeper_receives_without_seeing_prices(alpha, client):
    roles.create_role(actor=None, name="Quai", permissions={"goods_receipt.create": None})
    member = colleague(alpha, _role("Quai").code, name="quai")
    order = sent(alpha, line(alpha.rice, 1, 10))
    receipt = opened(alpha, order)
    fill(receipt, 2)
    client.force_login(member.user)
    head = headers(alpha)

    def validate(**body):
        return client.post(
            reverse("purchasing-receipt-validate", args=[receipt.pk]),
            {"version": again(receipt).version, **body},
            content_type="application/json",
            headers=head,
        )

    assert validate().json()["code"] == "TOLERANCE_DEPASSEE"
    assert validate(excess_reason="Moi").json()["code"] == "DROIT_INSUFFISANT"
    fill(receipt, 1)
    done = validate()
    assert done.status_code == 200, done.content
    body = done.json()
    assert body["value"] is None
    for name in ("net_price", "fees", "unit_cost", "value"):
        assert body["lines"][0][name] is None
    back = client.post(
        reverse("purchasing-receipt-reverse", args=[receipt.pk]),
        {"version": body["version"], "reason": "x"},
        content_type="application/json",
        headers=head,
    )
    assert back.status_code == 403


def test_a_receipt_belongs_to_its_establishment(alpha, client):
    client.force_login(alpha.user)
    receipt = opened(alpha, sent(alpha))
    place = second(alpha)
    response = client.get(reverse("purchasing-receipt", args=[receipt.pk]), headers=headers(place))
    assert response.status_code == 404
