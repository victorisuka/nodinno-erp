"""Articles, dépôts, mouvements et coût moyen (cahier des charges, 7.1 ; lot V-L10)."""

import datetime
import uuid
from decimal import Decimal

import pytest
from django.db import DatabaseError, transaction
from django.urls import reverse

from apps.core.context import tenant_context
from apps.core.errors_identity import Refused
from apps.core.models import AuditLog, Establishment, Notification
from apps.core.services import modules, parameters
from apps.core.services.legal_entities import VersionConflict
from apps.inventory.models import StockLevel, StockMovement, Warehouse
from apps.inventory.services import items, movements, units, warehouses

pytestmark = pytest.mark.django_db
D = Decimal


def activate(tenant):
    modules.subscribe("inventory", starts_on=datetime.date(2020, 1, 1))
    modules.activate(tenant.establishment.pk, "inventory")
    tenant.store = Warehouse.objects.get(establishment=tenant.establishment)


@pytest.fixture
def alpha(tenants):
    tenant = tenants[0]
    with tenant_context(organisation_id=tenant.organisation.id, user_id=tenant.user.id):
        activate(tenant)
        tenant.kitchen = warehouses.create(name="Cuisine", **here(tenant))
        yield tenant


def here(tenant):
    return {"establishment_id": tenant.establishment.pk}


def refused(expected, call, *args, **kwargs):
    with pytest.raises(Refused) as error:
        call(*args, **kwargs)
    assert error.value.detail.code == expected
    return str(error.value.detail)


def article(tenant, code="RIZ", name="Riz", unit="kg", **options):
    return items.create(code=code, name=name, unit=unit, **options, **here(tenant))


def move(tenant, kind, *lines, place=None, **options):
    rows = [
        {"item_id": item.pk, "quantity": D(str(quantity)), **(rest[0] if rest else {})}
        for item, quantity, *rest in lines
    ]
    options.setdefault("operation_id", uuid.uuid4())
    if kind in ("sortie", "perte"):
        options.setdefault("reason", "Service")
    place = place or tenant.store
    return movements.record(kind=kind, warehouse_id=place.pk, lines=rows, **options, **here(tenant))


def buy(tenant, item, quantity, price, **options):
    return move(tenant, "entree", (item, quantity, {"unit_price": D(str(price))}), **options)


def state(item):
    fresh = items.get(item.pk)
    return fresh.total, fresh.average_cost


def test_average_cost_follows_each_entry(alpha):
    rice = article(alpha)
    buy(alpha, rice, 10, 2)
    buy(alpha, rice, 30, 4)
    assert state(rice) == (D(40), D("3.5"))
    move(alpha, "sortie", (rice, 20))
    assert state(rice) == (D(20), D("3.5"))  # Sortir ne change pas le coût.
    out = StockMovement.objects.get(kind="sortie")
    assert (out.quantity, out.unit_cost, out.balance) == (D(-20), D("3.5"), D(20))
    buy(alpha, rice, 20, "4.5")
    assert state(rice) == (D(40), D(4))


def test_buying_by_the_case_with_delivery_costs(alpha):
    """RG-INV-05 : les frais se répartissent selon la valeur."""
    beer = article(alpha, "PRI", "Primus", "piece", purchase_unit="Casier", purchase_factor=D(12))
    rice = article(alpha)
    move(
        alpha,
        "entree",
        (beer, 2, {"packaged": True, "unit_price": D(15)}),
        (rice, 10, {"unit_price": D(1)}),
        fees=D(4),
    )
    assert state(beer) == (D(24), D("1.375"))  # (30 + 3) / 24
    assert state(rice) == (D(10), D("1.1"))  # (10 + 1) / 10
    case = {"packaged": True, "unit_price": D(1)}
    refused("CONVERSION_INVALIDE", move, alpha, "entree", (rice, 1, case))
    refused("PRIX_INVALIDE", move, alpha, "entree", (rice, 1))


def test_stock_never_goes_below_zero_unless_allowed(alpha):
    """RG-INV-01."""
    rice = article(alpha)
    buy(alpha, rice, "1.5", 2)
    message = refused("STOCK_INSUFFISANT", move, alpha, "sortie", (rice, 2))
    assert "1,5 kg de Riz dans Réserve" in message
    assert state(rice)[0] == D("1.5")
    parameters.update(
        "etablissement",
        values={"inventory.allow_negative": True},
        establishment=alpha.establishment,
    )
    move(alpha, "sortie", (rice, 2))
    assert state(rice) == (D("-0.5"), D(2))
    buy(alpha, rice, 10, 3)  # Le stock négatif n'a pas de valeur à moyenner.
    assert state(rice) == (D("9.5"), D(3))


def test_the_same_sending_counts_once_and_a_failure_writes_nothing(alpha):
    rice, oil = article(alpha), article(alpha, "HUI", "Huile", "l")
    key = uuid.uuid4()
    first = buy(alpha, rice, 5, 2, operation_id=key)
    assert [m.pk for m in buy(alpha, rice, 5, 2, operation_id=key)] == [m.pk for m in first]
    assert state(rice)[0] == 5
    refused("STOCK_INSUFFISANT", move, alpha, "perte", (rice, 1), (oil, 1))
    assert state(rice)[0] == 5
    refused("MOTIF_OBLIGATOIRE", move, alpha, "perte", (rice, 1), reason=" ")
    refused("ARTICLE_EN_DOUBLE", move, alpha, "perte", (rice, 1), (rice, 1))
    refused("MOUVEMENT_INVALIDE", move, alpha, "vente", (rice, 1))
    refused("QUANTITE_INVALIDE", move, alpha, "perte", (rice, 0))


def test_transfer_moves_without_changing_the_value(alpha):
    rice = article(alpha)
    buy(alpha, rice, 10, 2)
    refused("DEPOT_INCONNU", move, alpha, "transfert", (rice, 4), target_id=alpha.store.pk)
    out, into = move(alpha, "transfert", (rice, 4), target_id=alpha.kitchen.pk)
    levels = dict(StockLevel.objects.values_list("warehouse__name", "quantity"))
    assert levels == {"Réserve": D(6), "Cuisine": D(4)}
    assert state(rice) == (D(10), D(2))
    movements.reverse(into.pk, reason="Erreur")
    assert StockLevel.objects.get(warehouse=alpha.kitchen).quantity == 0
    refused("MOUVEMENT_CORRIGE", movements.reverse, out.pk, reason="Encore")


def test_a_movement_is_corrected_by_its_opposite(alpha):
    """RG-INV-02 : la base refuse aussi la modification."""
    rice = article(alpha)
    buy(alpha, rice, 10, 2)
    (wrong,) = buy(alpha, rice, 10, 20)
    assert state(rice) == (D(20), D(11))
    refused("MOTIF_OBLIGATOIRE", movements.reverse, wrong.pk, reason="")
    (back,) = movements.reverse(wrong.pk, reason="Prix au carton")
    assert (back.quantity, back.kind, back.reverses_id) == (D(-10), "entree", wrong.pk)
    assert state(rice) == (D(10), D(2))  # Comme si l'erreur n'avait pas eu lieu.
    refused("MOUVEMENT_INVALIDE", movements.reverse, back.pk, reason="x")
    # Entrée déjà entamée : le bon mouvement d'abord, puis l'inverse du mauvais.
    beer = article(alpha, "PRI", "Primus", "piece")
    (wrong_price,) = buy(alpha, beer, 12, 10)
    move(alpha, "sortie", (beer, 1))
    message = refused("STOCK_INSUFFISANT", movements.reverse, wrong_price.pk, reason="Prix")
    assert "il reste 11 pièce(s) de Primus" in message
    buy(alpha, beer, 12, 1)
    movements.reverse(wrong_price.pk, reason="Prix")
    assert state(beer)[0] == 11
    assert AuditLog.objects.filter(action="stock_movement.reverse").exists()
    for change in (lambda: StockMovement.objects.update(quantity=1), wrong.delete):
        with pytest.raises(DatabaseError), transaction.atomic():
            change()


def test_the_unit_and_the_archive_depend_on_use(alpha):
    rice = article(alpha, code=" riz ")
    assert rice.code == "RIZ"
    refused("CODE_EXISTANT", article, alpha)
    rice = items.update(rice.pk, expected_version=1, unit="g", alert_threshold=D(3))
    with pytest.raises(VersionConflict):
        items.update(rice.pk, expected_version=1, name="x")
    refused("CONVERSION_INVALIDE", items.update, rice.pk, expected_version=2, purchase_unit="Sac")
    buy(alpha, rice, 5, 1)
    refused("UNITE_UTILISEE", items.update, rice.pk, expected_version=2, unit="kg")
    refused("ELEMENT_UTILISE", items.set_archived, rice.pk, True)
    move(alpha, "perte", (rice, 5))
    assert items.set_archived(rice.pk, True).status == "archive"
    refused("ARTICLE_INCONNU", buy, alpha, rice, 1, 1)
    assert items.set_archived(rice.pk, False).status == "actif"


def test_there_is_always_one_default_warehouse(alpha):
    refused("ELEMENT_UTILISE", warehouses.set_archived, alpha.store.pk, True)
    refused("CODE_EXISTANT", warehouses.create, name="Cuisine", **here(alpha))
    warehouses.update(alpha.kitchen.pk, expected_version=1, is_default=True)
    assert Warehouse.objects.get(is_default=True) == alpha.kitchen
    warehouses.set_archived(alpha.store.pk, True)
    assert warehouses.serving(alpha.establishment.pk, alpha.store.pk) == alpha.kitchen
    refused("DEPOT_INCONNU", warehouses.known, alpha.establishment.pk, alpha.store.pk)


def test_warning_once_when_the_threshold_is_crossed(alpha):
    rice = article(alpha, alert_threshold=D(5))
    buy(alpha, rice, 10, 1)
    move(alpha, "sortie", (rice, 5))
    move(alpha, "sortie", (rice, 1))
    assert Notification.objects.filter(kind="stock.low").count() == 1
    move(alpha, "sortie", (rice, 4))
    note = Notification.objects.get(kind="stock.missing")
    assert note.params == {"item": "Riz", "quantity": "0", "unit": "kg"}


def test_another_module_settles_only_the_gap(alpha):
    """EF-INV-08 : rejouée, la même demande n'a pas d'autre effet."""
    rice, source = article(alpha), uuid.uuid4()
    buy(alpha, rice, 3, 2)

    def settle(quantity):
        return movements.settle(
            source_type="order_line",
            source_id=source,
            wanted={rice.pk: (None, D(quantity))},
            **here(alpha),
        )

    assert len(settle(2)) == 1
    assert settle(2) == []
    (more,) = settle(5)  # Il en reste 1 : la vente passe, le manque est noté.
    assert (more.quantity, more.shortage, state(rice)[0]) == (D(-1), D(2), D(0))
    assert settle(5) == []
    (back,) = settle(1)  # Quatre de moins : deux n'étaient jamais sorties.
    assert (back.kind, back.quantity, back.shortage) == ("retour", D(2), D(-2))
    (rest,) = movements.settle(source_type="order_line", source_id=source, wanted={}, **here(alpha))
    assert (rest.quantity, state(rice)) == (D(1), (D(3), D(2)))


def test_tiny_quantities_settle_once(alpha):
    salt, source = article(alpha, "SEL", "Sel"), uuid.uuid4()
    buy(alpha, salt, 1, 1)
    third = {salt.pk: (None, D(1) / 3)}
    options = {"source_type": "order_line", "source_id": source, **here(alpha)}
    assert len(movements.settle(wanted=third, **options)) == 1
    assert movements.settle(wanted=third, **options) == []


def test_units_convert_within_their_kind():
    assert units.convert(250, "g", "kg") == D("0.25")
    assert units.convert(75, "cl", "l") == D("0.75")
    assert units.compatible("piece") == ["piece"]
    refused("UNITE_INVALIDE", units.convert, 1, "g", "l")


def test_a_module_activated_before_the_warehouses_gets_one(alpha):
    Warehouse.objects.filter(establishment=alpha.establishment).delete()
    assert warehouses.serving(alpha.establishment.pk).name == "Réserve"


def test_routes(alpha, client):
    client.force_login(alpha.user)
    client.defaults |= {
        "HTTP_X_ORGANISATION_ID": str(alpha.organisation.id),
        "HTTP_X_ESTABLISHMENT_ID": str(alpha.establishment.pk),
    }

    def post(path, body):
        return client.post(path, body, content_type="application/json")

    created = post(
        reverse("inventory-item-list"),
        {"code": "RIZ", "name": "Riz", "unit": "kg", "alert_threshold": "5"},
    )
    assert created.status_code == 201, created.content
    item = created.json()
    assert (item["quantity"], item["value"], item["low"]) == ("0.000000", "0.00", True)
    body = {
        "operation_id": str(uuid.uuid4()),
        "kind": "entree",
        "warehouse_id": str(alpha.store.pk),
        "lines": [{"item_id": item["id"], "quantity": "10", "unit_price": "1.255"}],
    }
    entry = post(reverse("inventory-movement-list"), body)
    assert entry.status_code == 201, entry.content
    (row,) = entry.json()
    assert (row["value"], row["reversible"], bool(row["by"])) == ("12.55", True, True)
    listing = client.get(reverse("inventory-item-list")).json()
    assert (listing["value"], listing["currency"]) == ("12.55", "USD")
    assert listing["items"][0]["levels"][0]["warehouse_name"] == "Réserve"
    back = post(reverse("inventory-movement-reverse", args=[row["id"]]), {"reason": "x"})
    assert back.status_code == 201
    history = client.get(reverse("inventory-movement-list"), {"item": item["id"]}).json()
    assert [r["reversed"] for r in history["results"]] == [False, True]
    assert not any(r["reversible"] for r in history["results"])
    assert Establishment.objects.get(pk=alpha.establishment.pk).main_currency == "USD"
