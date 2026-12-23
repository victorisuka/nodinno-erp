"""Menus composés et prix par période (sections 3.4 et 3.5 ; lot V-L7)."""

import random
import uuid
from datetime import datetime
from decimal import Decimal

import pytest

from apps.pos.models import OrderMenu
from apps.pos.services import menu, orders, set_menus

from .test_bills import ask, boss, pay, way
from .test_menu import category, group, here, item, outlet
from .test_orders import add, alpha, begin, waiter  # noqa: F401 (fixture)
from .test_preparation import cancel, kitchen, refused, send  # noqa: F401 (fixture)

pytestmark = pytest.mark.django_db
D = Decimal


@pytest.fixture
def lunch(kitchen):  # noqa: F811
    """Menu du midi à 20 : plat (12,50) ou poisson (supplément 3), puis boisson (3)."""
    kitchen.cash = way(kitchen, "ESP", "especes")
    kitchen.fish = item(kitchen, name="Capitaine", category_id=kitchen.dish.category_id, price=18)
    kitchen.menus = category(kitchen, name="Menus")
    kitchen.lunch = menu.create_item(
        name="Menu du midi",
        category_id=kitchen.menus.pk,
        price=20,
        is_menu=True,
        steps=[
            {
                "name": "Plat",
                "course": "plat",
                "choices": [
                    {"item_id": kitchen.dish.pk},
                    {"item_id": kitchen.fish.pk, "supplement": D(3)},
                ],
            },
            {"name": "Boisson", "choices": [{"item_id": kitchen.drink.pk}]},
        ],
        **here(kitchen),
    )
    return kitchen


def compose(order, tenant, *dishes, **options):
    steps = list(menu.with_steps(menu.items()).get(pk=tenant.lunch.pk).steps.all())
    options.setdefault("operation_id", uuid.uuid4())
    options.setdefault(
        "choices",
        [
            {"step_id": step.pk, "item_id": dish.pk}
            for step, dish in zip(steps, dishes, strict=False)
        ],
    )
    return set_menus.add(order.pk, actor=boss(tenant), item_id=tenant.lunch.pk, **options)


def test_shares_are_exact(kitchen):  # noqa: F811
    rng = random.Random(3)  # noqa: S311
    for _ in range(300):
        price = D(rng.randint(0, 9999)) / 100
        weights = [D(rng.randint(0, 900)) / 100 for _ in range(rng.randint(1, 6))]
        parts = set_menus.shares(price, weights, "USD")
        assert sum(parts) == price and min(parts) >= 0
    assert set_menus.shares(D(10), [0, 0, 0], "USD") == [D("3.33"), D("3.34"), D("3.33")]


def test_a_menu_reaches_each_station_at_its_own_price(lunch):
    order = begin(lunch)
    operation = uuid.uuid4()
    compose(order, lunch, lunch.dish, lunch.drink, operation_id=operation, quantity=2)
    compose(order, lunch, lunch.dish, lunch.drink, operation_id=operation, quantity=2)
    first, second = order.lines.order_by("created_at")
    assert (first.unit_price, second.unit_price) == (D("16.13"), D("3.87"))
    assert (first.course, second.course, first.menu.name) == ("plat", "", "Menu du midi")
    assert orders.summary(orders.orders().get(pk=order.pk))["total"] == D(40)
    send(order, boss(lunch))
    assert set(order.tickets.values_list("station__name", flat=True)) == {"Cuisine", "Bar"}
    (bill,) = ask(order, lunch)
    assert "Menu du midi" in bill.lines.get(position=1).label
    assert pay(bill, lunch).invoice.total == D(40)


def test_choices_are_checked(lunch):
    order = begin(lunch)
    refused("ETAPE_MANQUANTE", compose, order, lunch, lunch.dish)
    refused("ARTICLE_INCONNU", compose, order, lunch, lunch.bread, lunch.drink)
    stale = [{"step_id": uuid.uuid4(), "item_id": lunch.dish.pk}]
    refused("MENU_MODIFIE", compose, order, lunch, choices=stale)
    refused("MENU_A_COMPOSER", add, order, boss(lunch), lunch.lunch)
    menu.set_availability(lunch.fish.pk, sold_out=True)
    refused("ARTICLE_EPUISE", compose, order, lunch, lunch.fish, lunch.drink)
    assert not order.lines.exists() and not OrderMenu.objects.exists()


def test_a_supplement_and_an_option_add_to_the_menu(lunch):
    sauces = group(lunch, name="Sauce", options=[{"name": "Pili-pili", "price": D(1)}])
    menu.update_item(lunch.fish.pk, expected_version=lunch.fish.version, group_ids=[sauces.pk])
    order = begin(lunch)
    steps = list(menu.with_steps(menu.items()).get(pk=lunch.lunch.pk).steps.all())
    chosen = [
        {
            "step_id": steps[0].pk,
            "item_id": lunch.fish.pk,
            "option_ids": [sauces.options.get().pk],
        },
        {"step_id": steps[1].pk, "item_id": lunch.drink.pk},
    ]
    compose(order, lunch, choices=chosen)
    assert orders.summary(orders.orders().get(pk=order.pk))["total"] == D(24)


def test_a_menu_is_removed_whole_then_cancelled_piece_by_piece(lunch):
    order, actor = begin(lunch), boss(lunch)
    compose(order, lunch, lunch.dish, lunch.drink)
    line = order.lines.first()
    version = orders.orders().get(pk=order.pk).version
    refused(
        "LIGNE_DE_MENU",
        orders.update_line,
        line.pk,
        actor=actor,
        expected_version=version,
        quantity=3,
    )
    sold = OrderMenu.objects.get()
    set_menus.remove(sold.pk, actor=actor, expected_version=version)
    assert not order.lines.exists() and not OrderMenu.objects.exists()
    compose(order, lunch, lunch.dish, lunch.drink)
    send(order, actor)
    version = orders.orders().get(pk=order.pk).version
    sold = OrderMenu.objects.get()
    refused("LIGNE_DEJA_ENVOYEE", set_menus.remove, sold.pk, actor=actor, expected_version=version)
    cancel(order, order.lines.get(item=lunch.drink), actor)
    assert orders.summary(orders.orders().get(pk=order.pk))["total"] == D("16.13")


def test_a_menu_keeps_its_rules(lunch):
    def change(**fields):
        now = menu.items().get(pk=lunch.lunch.pk)
        return menu.update_item(now.pk, expected_version=now.version, **fields)

    refused("MENU_INVALIDE", change, steps=[])
    nested = [{"name": "Plat", "choices": [{"item_id": lunch.lunch.pk}]}]
    refused("ARTICLE_INCONNU", change, steps=nested)
    refused("PRIX_OBLIGATOIRE", change, price=None)
    refused("ELEMENT_UTILISE", menu.set_item_archived, lunch.fish.pk, True)
    # La carte change : la commande garde son prix.
    order = begin(lunch)
    compose(order, lunch, lunch.dish, lunch.drink)
    change(price=D(30))
    assert orders.summary(orders.orders().get(pk=order.pk))["total"] == D(20)


# Prix par lieu et par période (3.5).


def at(day, clock):
    return datetime.fromisoformat(f"2026-12-{day:02d}T{clock}")


def test_the_price_follows_place_and_time(kitchen):  # noqa: F811
    bar = outlet(kitchen, code="BAR", name="Bar", kind="bar")
    happy = {"days": [1, 2, 3, 4, 5], "start": "17:00", "end": "19:00", "price": D(2)}
    beer = menu.update_item(
        kitchen.drink.pk,
        expected_version=kitchen.drink.version,
        price_rules=[
            {"outlet_id": bar.pk, "price": D(4)},
            {**happy, "outlet_id": bar.pk},
        ],
    )
    # Le 21 décembre 2026 est un lundi.
    assert menu.price_at(beer, bar.pk, at(21, "16:59")) == 4
    assert menu.price_at(beer, bar.pk, at(21, "17:00")) == 2
    assert menu.price_at(beer, bar.pk, at(21, "18:59")) == 2
    assert menu.price_at(beer, bar.pk, at(21, "19:00")) == 4
    assert menu.price_at(beer, bar.pk, at(26, "18:00")) == 4  # Samedi.
    assert menu.price_at(beer, kitchen.place.pk, at(21, "18:00")) == 3
    twice = [{**happy, "outlet_id": bar.pk}, {**happy, "outlet_id": bar.pk, "start": "18:00"}]
    refused(
        "PRIX_CHEVAUCHES",
        menu.update_item,
        beer.pk,
        expected_version=beer.version,
        price_rules=twice,
    )


def test_a_line_keeps_the_price_of_its_entry(kitchen, monkeypatch):  # noqa: F811
    happy = {"days": [1, 2, 3, 4, 5, 6, 7], "start": "17:00", "end": "19:00", "price": D(2)}
    menu.update_item(kitchen.drink.pk, expected_version=kitchen.drink.version, price_rules=[happy])
    order, clock = begin(kitchen), {"now": at(21, "18:59")}
    monkeypatch.setattr(orders, "local_now", lambda _: clock["now"])
    add(order, boss(kitchen), kitchen.drink)
    clock["now"] = at(21, "19:01")
    add(order, boss(kitchen), kitchen.drink)
    lines = order.lines.order_by("created_at")
    assert [(line.quantity, line.unit_price) for line in lines] == [(1, D(2)), (1, D(3))]
