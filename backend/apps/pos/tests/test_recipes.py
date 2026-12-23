"""Recettes, coût matière et sorties de stock (EF-POS-06, EF-INV-08 et 12 ; lot V-L10)."""

import uuid
from decimal import Decimal

import pytest
from django.urls import reverse

from apps.core.models import EventDelivery, Notification
from apps.core.services import domain_events, modules
from apps.core.services.legal_entities import VersionConflict
from apps.inventory.models import StockMovement
from apps.inventory.services import items as articles
from apps.inventory.services import warehouses
from apps.inventory.tests.test_stock import activate as activate_stock
from apps.inventory.tests.test_stock import article, buy
from apps.pos.models import RecipeLine, Station
from apps.pos.services import bills, discounts, menu, orders, recipes, stations

from .test_bills import ask, boss, pay, served, till  # noqa: F401 (fixture)
from .test_menu import group, here, item, refused
from .test_orders import add, alpha, begin, waiter  # noqa: F401 (fixture)
from .test_preparation import cancel, kitchen, line_of, manager, send  # noqa: F401 (fixture)
from .test_rooms import charge, guest, undo  # noqa: F401 (fixture)

pytestmark = pytest.mark.django_db
D = Decimal


def row(stock_item, quantity=None, unit=""):
    quantity = None if quantity is None else D(str(quantity))
    return {"stock_item_id": stock_item.pk, "quantity": quantity, "unit": unit}


def recipe(dish, *rows):
    version = type(dish).objects.get(pk=dish.pk).version
    recipes.set_item(dish.pk, expected_version=version, lines=list(rows))


def choice(option, *rows):
    option.group.refresh_from_db()
    recipes.set_option(option.pk, expected_version=option.group.version, lines=list(rows))


def larder(tenant):
    """Poulet 300 g et un oignon par plat ; une bouteille par Primus."""
    activate_stock(tenant)
    tenant.meat = article(tenant, "POU", "Poulet cru")
    tenant.onion = article(tenant, "OIG", "Oignon", "piece")
    tenant.bottle = article(tenant, "PRI", "Primus 72 cl", "piece")
    buy(tenant, tenant.meat, 10, 4)
    buy(tenant, tenant.onion, 20, "0.10")
    buy(tenant, tenant.bottle, 24, 1)
    recipe(tenant.dish, row(tenant.meat, 300, "g"), row(tenant.onion, 1))
    recipe(tenant.drink, row(tenant.bottle, 1))
    return tenant


@pytest.fixture
def store(till):  # noqa: F811
    return larder(till)


def left(*rows):
    domain_events.deliver()
    assert not EventDelivery.objects.exclude(last_error="").exists()
    return tuple(articles.get(r.pk).total for r in rows)


def test_a_paid_order_takes_its_ingredients(store):
    order = served(store, (store.dish, 2), (store.drink, 3))
    assert left(store.meat) == (D(10),)
    (bill,) = ask(order, store)
    pay(bill, store)
    assert left(store.meat, store.onion, store.bottle) == (D("9.4"), D(18), D(21))
    out = StockMovement.objects.get(item=store.meat, kind="vente")
    assert (out.unit_cost, out.reason) == (D(4), f"Commande n° {order.number}")
    # Livré deux fois, l'événement n'a pas de second effet.
    EventDelivery.objects.update(acknowledged_at=None)
    assert left(store.meat, store.bottle) == (D("9.4"), D(21))


def test_a_split_order_leaves_once_when_the_last_part_is_paid(store):
    parts = ask(served(store, (store.dish, 1)), store, "egale", count=3)
    pay(parts[0], store)
    assert left(store.meat) == (D(10),)
    for part in parts[1:]:
        pay(part, store)
    assert left(store.meat) == (D("9.7"),)


def test_options_add_and_removals_take_away(store):
    extra = group(store, name="Supplément", options=[{"name": "Double poulet", "price": 5}])
    without = group(store, name="Sans", kind="retrait", names=("Sans oignon",), minimum=0)
    menu.update_item(
        store.dish.pk,
        expected_version=type(store.dish).objects.get(pk=store.dish.pk).version,
        group_ids=[extra.pk, without.pk],
    )
    double, plain = extra.options.get(), without.options.get()
    refused("QUANTITE_INVALIDE", choice, double, row(store.meat))
    choice(double, row(store.meat, "0.25", "kg"))
    choice(plain, row(store.onion, 5))
    assert RecipeLine.objects.get(option=plain).quantity is None  # Il enlève tout.
    order = served(store, (store.dish, 2, {"option_ids": [double.pk, plain.pk]}))
    pay(ask(order, store)[0], store)
    assert left(store.meat, store.onion) == (D("8.9"), D(20))


def test_an_offered_dish_leaves_the_stock(store):
    order, actor = served(store, (store.dish, 1), (store.drink, 1)), boss(store, may_offer=True)
    line = line_of(order, store.dish)
    version = orders.orders().get(pk=order.pk).version
    discounts.offer(line.pk, actor=actor, expected_version=version, reason="Attente")
    pay(ask(order, store)[0], store)
    assert left(store.meat, store.bottle) == (D("9.7"), D(23))


def test_a_cancelled_dish_is_lost_only_once_prepared(store):
    order = served(store, (store.dish, 3), (store.drink, 1))
    actor = manager(store)
    cancel(order, line_of(order, store.dish), actor, quantity=1, prepared=False)
    assert left(store.meat) == (D(10),)
    cancel(order, line_of(order, store.dish), actor, quantity=1, prepared=True)
    assert left(store.meat) == (D("9.7"),)
    assert StockMovement.objects.get(item=store.meat, kind="perte").quantity == D("-0.3")
    pay(ask(order, store)[0], store)
    assert left(store.meat) == (D("9.4"),)


def test_a_refund_returns_to_stock_only_when_asked(store):
    order = served(store, (store.dish, 1), (store.drink, 2))
    bill = pay(ask(order, store)[0], store)
    drinks = bill.lines.get(line__item=store.drink)
    options = {"actor": boss(store), "reason": "Bouteille non ouverte"}
    one = [{"line_id": drinks.pk, "quantity": 1}]
    bills.refund(bill.pk, key="a", lines=one, restock=True, **options)
    assert left(store.bottle) == (D(23),)
    bills.refund(bill.pk, key="b", lines=one, **options)
    assert left(store.bottle, store.meat) == (D(23), D("9.7"))


def test_a_sale_is_never_refused_for_lack_of_stock(store):
    order = served(store, (store.drink, 30))
    pay(ask(order, store)[0], store)
    assert left(store.bottle) == (D(0),)
    assert StockMovement.objects.get(item=store.bottle, kind="vente").shortage == 6
    assert Notification.objects.filter(kind="stock.missing").count() == 1


def test_each_station_takes_from_its_own_warehouse(kitchen):  # noqa: F811
    larder(kitchen)
    cellar = warehouses.create(name="Cave", **here(kitchen))
    version = Station.objects.get(pk=kitchen.bar.pk).version
    refused(
        "DEPOT_INCONNU",
        stations.update,
        kitchen.bar.pk,
        expected_version=version,
        warehouse_id=uuid.uuid4(),
    )
    stations.update(kitchen.bar.pk, expected_version=version, warehouse_id=cellar.pk)
    refused("ELEMENT_UTILISE", warehouses.set_archived, cellar.pk, True)
    buy(kitchen, kitchen.bottle, 5, 1, place=cellar)
    order, actor = begin(kitchen), boss(kitchen)
    add(order, actor, kitchen.drink, quantity=2)
    add(order, actor, kitchen.dish)
    order = send(order, actor)
    cancel(order, line_of(order, kitchen.drink), actor, prepared=True)
    cancel(order, line_of(order, kitchen.dish), actor, prepared=True)
    left()
    taken = dict(StockMovement.objects.filter(kind="perte").values_list("item__code", "warehouse"))
    default = warehouses.serving(kitchen.establishment.pk).pk
    assert taken == {"PRI": cellar.pk, "POU": default, "OIG": default}


def test_a_room_charge_reversed_does_not_take_twice(guest):  # noqa: F811
    larder(guest)
    order = served(guest, (guest.dish, 1), (guest.drink, 1))
    (bill,) = ask(order, guest)
    charge(bill, guest)
    assert left(guest.meat) == (D("9.7"),)
    undo(bill, guest)
    (again,) = [b for b in bills.of(orders.orders().get(pk=order.pk)) if b.status == "ouverte"]
    pay(again, guest)
    assert left(guest.meat, guest.bottle) == (D("9.7"), D(23))


def test_without_the_stock_module_nothing_moves(till):  # noqa: F811
    pay(ask(served(till, (till.dish, 1)), till)[0], till)
    domain_events.deliver()
    assert not EventDelivery.objects.filter(acknowledged_at=None).exists()
    assert not StockMovement.objects.exists()
    assert recipes.book(till.establishment.pk)["active"] is False
    refused("STOCK_INACTIF", recipe, till.dish)


def test_the_stock_module_can_be_switched_off(store):
    modules.read_only(store.establishment.pk, "inventory")
    pay(ask(served(store, (store.dish, 1)), store)[0], store)
    assert left(store.meat) == (D(10),)


def test_cost_and_margin_follow_the_purchase_price(store):
    """EF-INV-12 : 1,30 de matière pour un plat à 12,50 taxes comprises, 10,78 hors taxes."""

    def dish():
        rows = recipes.book(store.establishment.pk)["items"]
        return next(r for r in rows if r["id"] == store.dish.pk)

    found = dish()
    assert (found["cost"], found["price_ht"]) == (D("1.30"), D("10.78"))
    assert (found["margin"], found["ratio"]) == (D("9.48"), D("12.1"))
    buy(store, store.meat, 10, 6)  # Le coût moyen passe à 5.
    assert dish()["cost"] == D("1.60")
    salt = article(store, "SEL", "Sel")
    recipe(store.dish, row(store.meat, 300, "g"), row(salt, 5, "g"))
    found = dish()
    assert (found["complete"], found["cost"], found["margin"]) == (False, D("1.50"), None)


def test_recipes_are_checked_and_protect_the_stock(store):
    oil = article(store, "HUI", "Huile", "l")
    refused("UNITE_INVALIDE", recipe, store.dish, row(oil, 5, "g"))
    refused("QUANTITE_INVALIDE", recipe, store.dish, row(oil, 0))
    refused("ARTICLE_EN_DOUBLE", recipe, store.dish, row(oil, 1), row(oil, 2))
    refused("ARTICLE_INCONNU", recipe, store.dish, row(store.dish, 1))
    with pytest.raises(VersionConflict):
        recipes.set_item(store.dish.pk, expected_version=99, lines=[])
    recipe(store.dish, row(oil, 5, "cl"))
    message = refused("ELEMENT_UTILISE", articles.set_archived, oil.pk, True)
    assert "dans la recette de Poulet" in message
    refused("UNITE_UTILISEE", articles.update, oil.pk, expected_version=1, unit="cl")
    combo = item(
        store,
        name="Menu midi",
        category_id=store.food.pk,
        is_menu=True,
        steps=[{"name": "Plat", "choices": [{"item_id": store.dish.pk}]}],
    )
    refused("RECETTE_IMPOSSIBLE", recipe, combo, row(oil, 1))


def test_recipe_routes(store, client):
    client.force_login(store.user)
    headers = {
        "X-Organisation-Id": str(store.organisation.id),
        "X-Establishment-Id": str(store.establishment.pk),
    }
    body = client.get(reverse("pos-recipe-list"), headers=headers).json()
    dish = next(r for r in body["items"] if r["id"] == str(store.dish.pk))
    assert (dish["cost"], dish["margin"], dish["ratio"]) == ("1.30", "9.48", "12.1")
    assert body["stock_items"][0]["units"]
    changed = client.put(
        reverse("pos-item-recipe", args=[store.dish.pk]),
        {"version": dish["version"], "lines": [{**dish["lines"][0], "quantity": "150"}]},
        content_type="application/json",
        headers=headers,
    )
    assert changed.status_code == 200, changed.content
    dish = next(r for r in changed.json()["items"] if r["id"] == str(store.dish.pk))
    assert dish["cost"] == "0.60"
    setup = client.get(reverse("pos-setup"), headers=headers).json()
    assert [p["name"] for p in setup["stock_places"]] == ["Réserve"]
