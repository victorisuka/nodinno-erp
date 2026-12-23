"""Inventaire physique (EF-INV-06, RG-INV-04)."""

import uuid
from decimal import Decimal

import pytest
from django.db import DatabaseError, transaction
from django.urls import reverse

from apps.core.models import AuditLog, Notification
from apps.core.services.legal_entities import VersionConflict
from apps.inventory.models import PendingSettlement, StockCount, StockMovement
from apps.inventory.services import counts, items, movements, warehouses

from .test_stock import alpha, article, buy, here, move, refused, state  # noqa: F401 (fixture)

pytestmark = pytest.mark.django_db
D = Decimal


@pytest.fixture
def store(alpha):  # noqa: F811
    """10 kg de riz à 2, 12 bières à 1, dans la réserve."""
    alpha.rice, alpha.beer = article(alpha), article(alpha, "PRI", "Primus", "piece")
    buy(alpha, alpha.rice, 10, 2)
    buy(alpha, alpha.beer, 12, 1)
    return alpha


def start(tenant, place=None):
    return counts.open_count(warehouse_id=(place or tenant.store).pk, **here(tenant))


def found(count, *rows):
    lines = [
        {
            "item_id": item.pk,
            "counted": None if n is None else D(str(n)),
            "note": note[0] if note else "",
        }
        for item, n, *note in rows
    ]
    return counts.save_lines(count.pk, lines)


def finish(count):
    return counts.validate(count.pk, expected_version=counts.submit(count.pk).version)


def sell(tenant, item, quantity, source=None, place=None):
    return movements.settle(
        source_type="order_line",
        source_id=source or uuid.uuid4(),
        wanted={item.pk: (place, D(quantity))},
        reason="Commande n° 1",
        **here(tenant),
    )


def test_only_gaps_become_movements(store):
    count = start(store)
    assert (count.number, count.lines.count()) == (1, 2)
    found(count, (store.rice, "8.5", "Sac percé"), (store.beer, 12))
    assert state(store.rice)[0] == 10  # Rien ne bouge avant la validation.
    finish(count)
    assert (state(store.rice), state(store.beer)) == ((D("8.5"), D(2)), (D(12), D(1)))
    (gap,) = StockMovement.objects.filter(kind="inventaire")
    assert (gap.quantity, gap.unit_cost, gap.balance) == (D("-1.5"), D(2), D("8.5"))
    assert (gap.reason, gap.source_id) == ("Inventaire n° 1 : Sac percé", count.pk)
    refused("MOUVEMENT_INVALIDE", movements.reverse, gap.pk, reason="x")
    assert AuditLog.objects.filter(action="stock_count.validate").exists()
    assert start(store).number == 2


def test_an_article_not_counted_keeps_its_quantity_but_zero_empties_it(store):
    count = start(store)
    refused("COMPTAGE_VIDE", counts.submit, count.pk)
    found(count, (store.rice, 3), (store.beer, 0))
    found(count, (store.rice, None))
    finish(count)
    assert (state(store.rice)[0], state(store.beer)[0]) == (D(10), D(0))
    assert Notification.objects.filter(kind="stock.missing").exists()


def test_an_article_found_by_surprise_is_added(store):
    oil = article(store, "HUI", "Huile", "l")
    count = start(store)
    assert not count.lines.filter(item=oil).exists()
    found(count, (oil, 3))
    refused("ELEMENT_UTILISE", items.set_archived, oil.pk, True)
    refused("UNITE_UTILISEE", items.update, oil.pk, expected_version=1, unit="cl")
    finish(count)
    assert state(oil) == (D(3), None)  # Sans achat, il n'a pas de coût.
    refused("ARTICLE_INCONNU", found, start(store), (store.store, 1))


def test_the_warehouse_waits_but_the_others_do_not(store):
    move(store, "transfert", (store.beer, 4), target_id=store.kitchen.pk)
    count = start(store)
    refused("INVENTAIRE_OUVERT", start, store)
    message = refused("DEPOT_EN_INVENTAIRE", move, store, "sortie", (store.rice, 1))
    assert "Réserve" in message
    refused("DEPOT_EN_INVENTAIRE", buy, store, store.rice, 1, 1)
    back = {"target_id": store.store.pk, "place": store.kitchen}
    refused("DEPOT_EN_INVENTAIRE", move, store, "transfert", (store.beer, 1), **back)
    entry = StockMovement.objects.get(item=store.rice)
    refused("DEPOT_EN_INVENTAIRE", movements.reverse, entry.pk, reason="x")
    move(store, "sortie", (store.beer, 1), place=store.kitchen)
    warehouses.update(store.kitchen.pk, expected_version=1, is_default=True)
    assert "inventaire" in refused(
        "ELEMENT_UTILISE", warehouses.set_archived, count.warehouse_id, True
    )
    counts.cancel(count.pk, reason="Erreur")
    move(store, "sortie", (store.rice, 1))


def test_a_sale_during_the_count_leaves_after_it(store):
    count, source = start(store), uuid.uuid4()
    assert sell(store, store.beer, 2, source) == []
    assert sell(store, store.beer, 3, source) == []  # Dernière demande seule retenue.
    assert movements.sourced("order_line", source)
    assert (state(store.beer)[0], PendingSettlement.objects.count()) == (D(12), 1)
    found(count, (store.beer, 11))
    finish(count)
    assert state(store.beer)[0] == 8  # 11 comptées, puis 3 vendues.
    assert sell(store, store.beer, 3, source) == []
    sale = StockMovement.objects.get(kind="vente")
    assert (sale.quantity, sale.reason) == (D(-3), "Commande n° 1")
    assert not PendingSettlement.objects.exists()


def test_a_cancelled_count_changes_nothing_but_releases_the_sales(store):
    count = start(store)
    found(count, (store.beer, 1))
    sell(store, store.beer, 2)
    refused("MOTIF_OBLIGATOIRE", counts.cancel, count.pk, reason=" ")
    counts.cancel(count.pk, reason="Mauvais dépôt")
    assert state(store.beer)[0] == 10
    refused("INVENTAIRE_FIGE", counts.cancel, count.pk, reason="x")


def test_a_sale_waits_for_its_own_warehouse_only(store):
    move(store, "transfert", (store.beer, 4), target_id=store.kitchen.pk)
    first, second = start(store), start(store, store.kitchen)
    sell(store, store.beer, 1, place=store.kitchen.pk)
    counts.cancel(first.pk, reason="x")
    assert state(store.beer)[0] == 12
    counts.cancel(second.pk, reason="x")
    assert state(store.beer)[0] == 11


def test_the_manager_sees_the_gaps_then_decides(store):
    count = start(store)
    found(count, (store.rice, 9))
    refused("INVENTAIRE_FIGE", counts.validate, count.pk, expected_version=1)
    counts.submit(count.pk)
    assert Notification.objects.filter(kind="stock.count_ready").exists()
    refused("INVENTAIRE_FIGE", found, count, (store.rice, 8))
    counts.reopen(count.pk, expected_version=2)
    found(count, (store.rice, 8))
    counts.submit(count.pk)
    with pytest.raises(VersionConflict):  # L'écran montrait le premier comptage.
        counts.validate(count.pk, expected_version=2)
    counts.validate(count.pk, expected_version=4)
    assert state(store.rice)[0] == 8


def test_a_closed_count_is_frozen_in_the_database(store):
    count = start(store)
    found(count, (store.rice, 9))
    finish(count)
    for change in (
        lambda: StockCount.objects.update(reason="x"),
        lambda: count.lines.update(counted=1),
        lambda: count.lines.first().delete(),
    ):
        with pytest.raises(DatabaseError), transaction.atomic():
            change()


def test_count_routes(store, client):
    client.force_login(store.user)
    client.defaults |= {
        "HTTP_X_ORGANISATION_ID": str(store.organisation.id),
        "HTTP_X_ESTABLISHMENT_ID": str(store.establishment.pk),
    }

    def call(method, name, body=None, args=()):
        path = reverse(f"inventory-count{name}", args=args)
        response = getattr(client, method)(path, body, content_type="application/json")
        assert response.status_code in (200, 201), response.content
        return response.json()

    sheet = call("post", "-list", {"warehouse_id": str(store.store.pk)})
    pk = [sheet["id"]]
    # À l'aveugle : la feuille ne dit pas ce qui est attendu.
    assert {(line["expected"], line["gap"]) for line in sheet["lines"]} == {(None, None)}
    lines = [{"item_id": str(store.rice.pk), "counted": "9.5", "note": "Vrac"}]
    line = call("put", "-lines", {"lines": lines}, pk)["lines"]
    assert [r["counted"] for r in line if r["code"] == "RIZ"] == ["9.500000"]
    sell(store, store.beer, 1)
    seen = call("post", "-submit", {}, pk)
    (rice,) = (r for r in seen["lines"] if r["code"] == "RIZ")
    assert (rice["expected"], rice["gap"], rice["value"]) == ("10.000000", "-0.500000", "-1.00")
    assert (seen["status"], seen["waiting"], bool(rice["counted_by"])) == ("a_valider", 1, True)
    done = call("post", "-validate", {"version": seen["version"]}, pk)
    assert (done["status"], done["waiting"]) == ("valide", 0)
    history = client.get(reverse("inventory-movement-list")).json()["results"]
    by = {row["kind"]: bool(row["by"]) for row in history}
    assert by == {"vente": False, "inventaire": True, "entree": True}
    buy(store, store.rice, 10, 8)
    (rice,) = (r for r in call("get", "", args=pk)["lines"] if r["code"] == "RIZ")
    assert rice["value"] == "-1.00"  # Le coût d'alors, pas celui d'aujourd'hui.
    assert call("get", "-list")["results"][0]["warehouse_name"] == "Réserve"
