"""Lots datés, sortie du premier à périmer et alertes (EF-INV-01 et 07 ; RG-REC-05)."""

import uuid
from datetime import timedelta

import pytest
from django.db import DatabaseError, transaction
from django.db.models import Sum
from django.urls import reverse

from apps.core.models import AuditLog, Notification
from apps.core.services import parameters
from apps.core.services.legal_entities import VersionConflict
from apps.inventory.models import StockBatch, StockLevel, StockMovementBatch
from apps.inventory.services import batches, counts, items, movements

from .test_stock import D, alpha, article, buy, here, move, refused  # noqa: F401

pytestmark = pytest.mark.django_db


@pytest.fixture
def dairy(alpha):  # noqa: F811
    """Du lait suivi, et la journée d'exploitation."""
    alpha.milk = article(alpha, "LAIT", "Lait", "l", tracks_expiry=True)
    alpha.today = batches.today_of(alpha.establishment.pk)
    return alpha


def receive(tenant, quantity, days, *, lot="", item=None, **options):
    dated = {"expires_on": tenant.today + timedelta(days=days), "lot": lot}
    row = {"unit_price": D(1), **dated}
    return move(tenant, "entree", (item or tenant.milk, quantity, row), **options)[0]


def left(tenant, place=None, item=None):
    """{jours restants: quantité}, None pour le stock sans date. Vérifie au passage que les lots
    ne dépassent jamais la quantité du dépôt."""
    place, item = place or tenant.store, item or tenant.milk
    found = {
        (row.expires_on - tenant.today).days: row.quantity
        for row in StockBatch.objects.filter(item=item, warehouse=place, quantity__gt=0)
    }
    level = StockLevel.objects.filter(item=item, warehouse=place).first()
    undated = max(level.quantity if level else 0, 0) - sum(found.values())
    assert undated >= 0
    return {**found, None: undated} if undated else found


def sell(tenant, quantity, source):
    return movements.settle(
        source_type="order_line",
        source_id=source,
        wanted={tenant.milk.pk: (None, D(quantity))},
        **here(tenant),
    )


def test_an_entry_gives_a_date_and_refuses_what_is_expired(dairy):
    refused("PEREMPTION_OBLIGATOIRE", buy, dairy, dairy.milk, 1, 1)
    refused("PEREMPTION_PASSEE", receive, dairy, 1, -1)
    # Date proche : acceptée seulement si on le confirme ; encore bon le jour même.
    refused("PEREMPTION_PROCHE", receive, dairy, 1, 7)
    receive(dairy, 1, 0, confirm_expiry=True)
    receive(dairy, 4, 8, lot=" A12 ")
    assert left(dairy) == {0: 1, 8: 4}
    assert StockBatch.objects.get(quantity=4).lot == "A12"
    rice = article(dairy)
    refused("ARTICLE_SANS_SUIVI", receive, dairy, 1, 30, item=rice)
    buy(dairy, rice, 2, 1)
    assert not rice.batches.exists()


def test_every_close_date_of_a_delivery_is_told_at_once(dairy):
    cream = article(dairy, "CREME", "Crème", "l", tracks_expiry=True)
    soon = {"unit_price": D(1), "expires_on": dairy.today + timedelta(days=2)}
    text = refused(
        "PEREMPTION_PROCHE", move, dairy, "entree", (dairy.milk, 1, soon), (cream, 1, soon)
    )
    assert "Lait" in text and "Crème" in text and items.total(cream) == 0


def test_a_delivery_may_hold_several_batches_of_an_item(dairy):
    def line(days, lot=""):
        when = dairy.today + timedelta(days=days)
        return (dairy.milk, 2, {"unit_price": D(1), "expires_on": when, "lot": lot})

    operation = uuid.uuid4()
    move(dairy, "entree", line(20), line(30), line(20, "B"), operation_id=operation)
    again = move(dairy, "entree", line(20), line(30), line(20, "B"), operation_id=operation)
    assert len(again) == 3 and items.total(dairy.milk) == 6  # Renvoyé : compté une fois.
    refused("ARTICLE_EN_DOUBLE", move, dairy, "entree", line(20), line(20))


def test_the_first_to_expire_goes_first_but_never_what_is_expired(dairy):
    receive(dairy, 5, 30)
    receive(dairy, 5, 10)
    spoiled = receive(dairy, 3, 9).batches.get().batch
    StockBatch.objects.filter(pk=spoiled.pk).update(expires_on=dairy.today - timedelta(days=1))
    move(dairy, "sortie", (dairy.milk, 6))
    assert left(dairy) == {-1: 3, 30: 4}
    # Une vente qui n'a plus que du périmé le prend : ce qui est vendu est vendu.
    sell(dairy, 5, uuid.uuid4())
    assert left(dairy) == {-1: 2}


def test_a_chosen_batch_leaves_first(dairy):
    receive(dairy, 5, 10)
    late = receive(dairy, 5, 30).batches.get().batch
    (loss,) = move(dairy, "perte", (dairy.milk, 2, {"batch_id": late.pk}), reason="Bidon percé")
    assert left(dairy) == {10: 5, 30: 3}
    assert batches.of_movements([loss])[loss.pk][0]["quantity"] == 2
    text = refused("LOT_INSUFFISANT", move, dairy, "sortie", (dairy.milk, 4, {"batch_id": late.pk}))
    assert "Il reste 3 l" in text
    wrong = (dairy.milk, 1, {"batch_id": late.pk})
    refused("LOT_INCONNU", move, dairy, "sortie", wrong, place=dairy.kitchen)


def test_batches_follow_a_transfer_and_come_back(dairy):
    receive(dairy, 2, 10, lot="A")
    receive(dairy, 5, 30)
    out, _ = move(dairy, "transfert", (dairy.milk, 4), target_id=dairy.kitchen.pk)
    assert left(dairy) == {30: 3}
    assert left(dairy, dairy.kitchen) == {10: 2, 30: 2}
    move(dairy, "sortie", (dairy.milk, 1), place=dairy.kitchen)
    receive(dairy, 1, 50, place=dairy.kitchen)
    movements.reverse(out.pk, reason="Mauvais dépôt")
    # Le dépôt d'origine retrouve ce que l'autre a vraiment rendu.
    assert left(dairy, dairy.kitchen) == {}
    assert left(dairy) == {10: 1, 30: 5, 50: 1}


def test_a_correction_and_a_return_give_the_dates_back(dairy):
    entry = receive(dairy, 5, 10)
    receive(dairy, 5, 30)
    (out,) = move(dairy, "sortie", (dairy.milk, 7))
    movements.reverse(out.pk, reason="Erreur")
    assert left(dairy) == {10: 5, 30: 5}
    movements.reverse(entry.pk, reason="Pas livré")
    assert left(dairy) == {30: 5}
    receive(dairy, 5, 10)
    sale = uuid.uuid4()
    sell(dairy, 6, sale)
    sell(dairy, 4, sale)  # Ligne réduite : la date la plus lointaine revient d'abord.
    assert left(dairy) == {10: 1, 30: 5}
    sell(dairy, 0, sale)
    assert left(dairy) == {10: 5, 30: 5}


def test_batches_never_exceed_a_stock_that_was_negative(dairy):
    parameters.update(
        "etablissement",
        values={"inventory.allow_negative": True},
        establishment=dairy.establishment,
    )
    sell(dairy, 4, uuid.uuid4())
    receive(dairy, 10, 30)
    assert left(dairy) == {30: 6}


def test_a_count_takes_from_batches_and_leaves_extra_undated(dairy):
    receive(dairy, 5, 10)

    def counted(quantity):
        sheet = counts.open_count(warehouse_id=dairy.store.pk, **here(dairy))
        counts.save_lines(sheet.pk, [{"item_id": dairy.milk.pk, "counted": D(quantity)}])
        sheet = counts.submit(sheet.pk)
        counts.validate(sheet.pk, expected_version=sheet.version)

    counted(3)
    assert left(dairy) == {10: 3}
    counted(4)
    assert left(dairy) == {10: 3, None: 1}


def test_a_stock_from_before_is_dated_afterwards(dairy):
    rice = article(dairy)
    buy(dairy, rice, 10, 1)
    rice = items.update(rice.pk, expected_version=rice.version, tracks_expiry=True)
    assert left(dairy, item=rice) == {None: 10}
    where = {"item_id": rice.pk, "warehouse_id": dairy.store.pk, **here(dairy)}
    soon, later = dairy.today + timedelta(days=5), dairy.today + timedelta(days=60)
    batches.date_stock(quantity=D(4), expires_on=soon, **where)
    batch = batches.date_stock(quantity=D(3), expires_on=later, lot="B", **where)
    refused("STOCK_INSUFFISANT", batches.date_stock, quantity=D(4), expires_on=soon, **where)
    assert left(dairy, item=rice) == {5: 4, 60: 3, None: 3}
    # Le stock sans date est le plus ancien : il part d'abord.
    move(dairy, "sortie", (rice, 4))
    assert left(dairy, item=rice) == {5: 3, 60: 3}
    # Une date mal saisie se corrige ; deux lots devenus identiques se rejoignent.
    with pytest.raises(VersionConflict):
        batches.correct(batch.pk, expected_version=batch.version - 1, expires_on=soon)
    batches.correct(batch.pk, expected_version=batch.version, expires_on=soon)
    assert left(dairy, item=rice) == {5: 6}
    assert AuditLog.objects.filter(action="stock_batch.edit").count() == 1
    # Suivi arrêté : plus de dates, le stock ne bouge pas.
    items.update(rice.pk, expected_version=rice.version, tracks_expiry=False)
    assert left(dairy, item=rice) == {None: 6}
    refused("ARTICLE_SANS_SUIVI", batches.date_stock, quantity=D(1), expires_on=soon, **where)


def test_each_step_is_announced_once(dairy):
    receive(dairy, 5, 8)
    slow = article(dairy, "FARINE", "Farine", tracks_expiry=True, expiry_alert_days=30)
    receive(dairy, 5, 20, item=slow, confirm_expiry=True)

    def told(kind):
        rows = Notification.objects.filter(membership=dairy.membership, kind=kind)
        return [row.params["items"] for row in rows.order_by("created_at")]

    batches.remind()
    batches.remind()
    assert told("stock.expiring") == ["Farine"]
    parameters.update(
        "etablissement",
        values={"inventory.expiry_alert_days": 10},
        establishment=dairy.establishment,
    )
    batches.remind()
    assert told("stock.expiring") == ["Farine", "Lait"] and told("stock.expired") == []
    StockBatch.objects.filter(item=dairy.milk).update(expires_on=dairy.today - timedelta(days=1))
    batches.remind()
    batches.remind()
    assert told("stock.expired") == ["Lait"]


def test_what_a_movement_took_never_changes(dairy):
    receive(dairy, 5, 8)
    for change in (lambda r: r.update(quantity=1), lambda r: r.delete()):
        with pytest.raises(DatabaseError), transaction.atomic():
            change(StockMovementBatch.objects.all())
    total = StockMovementBatch.objects.aggregate(n=Sum("quantity"))["n"]
    assert total == 5


def test_the_screen_lists_batches_then_what_has_no_date(dairy, client):
    client.force_login(dairy.user)
    head = {
        "X-Organisation-Id": str(dairy.organisation.id),
        "X-Establishment-Id": str(dairy.establishment.pk),
    }

    def call(method, name, body=None, args=(), status=200):
        response = getattr(client, method)(
            reverse(name, args=args), body, content_type="application/json", headers=head
        )
        assert response.status_code == status, response.content
        return response.json()

    milk, store = str(dairy.milk.pk), str(dairy.store.pk)
    wanted = {
        "operation_id": str(uuid.uuid4()),
        "kind": "entree",
        "warehouse_id": store,
        "lines": [
            {
                "item_id": milk,
                "quantity": "5",
                "unit_price": "2",
                "lot": "A",
                "expires_on": str(dairy.today + timedelta(days=3)),
            }
        ],
    }
    assert (
        call("post", "inventory-movement-list", wanted, status=409)["code"] == "PEREMPTION_PROCHE"
    )
    (row,) = call("post", "inventory-movement-list", {**wanted, "confirm_expiry": True}, status=201)
    assert row["batches"][0]["lot"] == "A"
    body = call("get", "inventory-batch-list")
    assert [(r["state"], r["value"]) for r in body["rows"]] == [("proche", "10.00")]
    (item,) = call("get", "inventory-item-list")["items"]
    assert (item["expiry_state"], item["next_expiry"]) == (
        "proche",
        str(dairy.today + timedelta(days=3)),
    )
    change = {"version": body["rows"][0]["version"], "expires_on": "2099-01-01", "lot": "A"}
    body = call("patch", "inventory-batch", change, args=[body["rows"][0]["id"]])
    assert [r["state"] for r in body["rows"]] == ["bon"]
    StockBatch.objects.update(quantity=2)
    body = call("get", "inventory-batch-list")
    assert [(r["state"], r["quantity"]) for r in body["rows"]] == [
        ("bon", "2.000000"),
        ("sans_date", "3.000000"),
    ]
    dated = {"item_id": milk, "warehouse_id": store, "quantity": "3", "expires_on": "2099-01-01"}
    assert len(call("post", "inventory-batch-list", dated, status=201)["rows"]) == 2
