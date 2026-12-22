"""Plan de salle et commandes (spécifications du POS, section 4 ; lot V-L2)."""

import uuid
from decimal import Decimal

import pytest
from django.db import DatabaseError, transaction
from django.urls import reverse

from apps.core.context import tenant_context
from apps.core.errors_identity import PermissionRefused
from apps.core.models import AuditLog, DomainEvent, OutboxEvent, User
from apps.core.services import modules, parameters
from apps.core.services.legal_entities import VersionConflict
from apps.pos.models import Order, OrderLine, Table
from apps.pos.services import floor, menu, orders, outlets
from apps.socle.services import cash, taxes

from .test_menu import activate, category, group, here, item, outlet, refused, register

pytestmark = pytest.mark.django_db
PLAN = [
    {
        "name": "Terrasse",
        "tables": [
            {"number": "1", "seats": 4, "shape": "carree", "x": 0, "y": 0},
            {"number": "2", "seats": 2, "shape": "ronde", "x": 3, "y": 0},
        ],
    }
]


@pytest.fixture
def alpha(tenants):
    tenant = tenants[0]
    with tenant_context(organisation_id=tenant.organisation.id, user_id=tenant.user.id):
        activate(tenant)
        tenant.drawer = register(tenant)
        tenant.place = outlet(tenant, register_ids=[tenant.drawer.pk])
        tenant.session = cash.open(tenant.drawer.pk, user_id=tenant.user.pk)
        tenant.place = floor.save(tenant.place.pk, expected_version=1, areas=PLAN)
        tenant.table = Table.objects.get(number="1")
        yield tenant


def boss(tenant):
    return orders.Actor(user_id=tenant.user.pk, sees_all=True, may_price=True)


def waiter(name="Léa"):
    user = User.objects.create(first_name=name, last_name="N", email=f"{uuid.uuid4()}@x.test")
    return orders.Actor(user_id=user.pk)  # Sans adhésion, comme une personne de l'assistance.


def begin(tenant, actor=None, **options):
    options = {"table_id": tenant.table.pk, "covers": 2, "key": str(uuid.uuid4()), **options}
    return orders.open_order(
        outlet_id=tenant.place.pk, actor=actor or boss(tenant), **options, **here(tenant)
    )


def add(order, actor, dish, **options):
    options.setdefault("operation_id", uuid.uuid4())
    return orders.add_line(order.pk, actor=actor, item_id=dish.pk, **options)


# Plan de salle (4.1).


def test_tables_can_swap_numbers_and_never_overlap(alpha):
    area = floor.plan(alpha.place)[0]
    first, second = area["tables"]
    rows = [
        {"id": first.pk, "number": "2", "seats": 4, "shape": "carree", "x": 0, "y": 0},
        {"id": second.pk, "number": "1", "seats": 2, "shape": "ronde", "x": 3, "y": 0},
    ]

    def save(tables, version=2):
        areas = [{"id": area["id"], "name": "Terrasse", "tables": tables}]
        return floor.save(alpha.place.pk, expected_version=version, areas=areas)

    save(rows)
    assert Table.objects.get(pk=first.pk).number == "2"
    with pytest.raises(VersionConflict):
        save(rows)
    refused("PLAN_INVALIDE", save, [rows[0], {**rows[1], "x": 1}], 3)
    refused("PLAN_INVALIDE", save, [rows[0], {**rows[1], "number": "2"}], 3)
    refused("PLAN_INVALIDE", save, [{**rows[0], "x": 23}], 3)
    refused("PLAN_INVALIDE", save, [{**rows[0], "id": uuid.uuid4()}], 3)


def test_a_table_in_use_stays_on_the_plan(alpha):
    order = begin(alpha)
    empty = [{"name": "Terrasse", "tables": []}]
    refused("TABLE_OCCUPEE", floor.save, alpha.place.pk, expected_version=2, areas=empty)
    refused("ELEMENT_UTILISE", outlets.set_archived, alpha.place.pk, True)
    orders.cancel(order.pk, actor=boss(alpha), expected_version=1)
    # L'identifiant absent, la zone est nouvelle ; l'ancienne et ses tables s'archivent.
    floor.save(alpha.place.pk, expected_version=2, areas=empty)
    assert set(Table.objects.values_list("status", flat=True)) == {"archive"}
    refused("TABLE_INCONNUE", begin, alpha)


# Ouverture (4.3).


def test_opening_needs_an_open_register_and_numbers_the_day(alpha):
    first = begin(alpha)
    second = begin(alpha, table_id=None, covers=None)
    assert (first.number, second.number) == (1, 2)
    assert (first.mode, second.mode, second.table_id) == ("sur_place", "comptoir", None)
    assert first.session_id == alpha.session.pk
    assert DomainEvent.objects.filter(kind="order.opened").count() == 2
    assert OutboxEvent.objects.filter(kind="order.changed").exists()
    refused(
        "COUVERTS_OBLIGATOIRES",
        begin,
        alpha,
        table_id=Table.objects.get(number="2").pk,
        covers=None,
    )

    outlets.update(alpha.place.pk, expected_version=2, register_ids=[])
    refused("AUCUNE_CAISSE_OUVERTE", begin, alpha, table_id=None)


def test_opening_twice_with_the_same_key_gives_one_order(alpha):
    assert begin(alpha, key="k1").pk == begin(alpha, key="k1").pk
    assert Order.objects.count() == 1
    refused("CLE_OBLIGATOIRE", begin, alpha, key="")


def test_a_busy_table_is_joined_or_shared(alpha):
    first = begin(alpha)
    refused("TABLE_OCCUPEE", begin, alpha)
    second = begin(alpha, share=True)
    assert second.table_id == first.table_id and second.pk != first.pk


def test_the_order_goes_to_the_right_register(alpha):
    """Décision C8 : celle du serveur, sinon la seule ouverte, sinon il choisit."""
    lea = waiter()
    assert begin(alpha, lea).session_id == alpha.session.pk
    other = register(alpha, "C2")
    outlets.update(alpha.place.pk, expected_version=2, register_ids=[alpha.drawer.pk, other.pk])
    paul = waiter("Paul")
    second = cash.open(other.pk, user_id=paul.user_id)
    counter = {"table_id": None}
    refused("CAISSE_A_CHOISIR", begin, alpha, lea, **counter)
    assert begin(alpha, lea, session_id=second.pk, **counter).session_id == second.pk
    assert begin(alpha, paul, **counter).session_id == second.pk
    assert begin(alpha, **counter).session_id == alpha.session.pk
    refused("CAISSE_INCONNUE", begin, alpha, lea, session_id=uuid.uuid4(), **counter)


# Droits (RG-CMD-07).


def test_a_waiter_only_works_on_their_own_orders(alpha):
    lea, paul, dish = waiter(), waiter("Paul"), item(alpha)
    order = begin(alpha, lea)
    assert orders.get(order.pk, lea).pk == order.pk
    assert orders.get(order.pk, boss(alpha)).pk == order.pk
    for call in (
        lambda: orders.get(order.pk, paul),
        lambda: add(order, paul, dish),
        lambda: orders.cancel(order.pk, actor=paul, expected_version=1),
    ):
        with pytest.raises(PermissionRefused):
            call()


# Saisie (4.4).


def test_the_same_tap_sent_twice_counts_once(alpha):
    order, me, dish = begin(alpha), boss(alpha), item(alpha)
    tap = uuid.uuid4()
    add(order, me, dish, operation_id=tap)
    add(order, me, dish, operation_id=tap)
    assert OrderLine.objects.get().quantity == 1
    add(order, me, dish)
    assert OrderLine.objects.get().quantity == 2  # Un second geste s'ajoute à la même ligne.
    add(order, me, dish, note="bien cuit")
    add(order, me, dish, guest=1)
    assert OrderLine.objects.count() == 3
    refused("CONVIVE_INCONNU", add, order, me, dish, guest=3)
    other = begin(alpha, table_id=None)
    refused("DOUBLON", add, other, me, dish, operation_id=tap)


def test_required_options_and_their_price(alpha):
    cooking = group(alpha, minimum=1, maximum=1)
    extra = group(alpha, "Suppléments", options=[{"name": "Fromage", "price": "1.50"}])
    dish = item(alpha, group_ids=[cooking.pk, extra.pk])
    order, me = begin(alpha), boss(alpha)
    rare, medium = cooking.options.order_by("position")
    cheese = extra.options.get()
    refused("OPTION_OBLIGATOIRE", add, order, me, dish)
    refused("OPTION_EN_TROP", add, order, me, dish, option_ids=[rare.pk, medium.pk])
    refused("OPTION_INCONNUE", add, order, me, dish, option_ids=[rare.pk, uuid.uuid4()])
    order = add(order, me, dish, option_ids=[rare.pk, cheese.pk], quantity=2)
    detail = orders.summary(order)
    assert [o.name for o in detail["lines"][0]["options"]] == ["Bleu", "Fromage"]
    assert detail["total"] == Decimal("28.00")

    # Le supplément change de prix : la ligne garde le sien, même corrigée (V4).
    menu.update_group(
        extra.pk, expected_version=1, options=[{"id": cheese.pk, "name": "Fromage", "price": "9"}]
    )
    line = OrderLine.objects.get()
    order = orders.update_line(
        line.pk, actor=me, expected_version=order.version, option_ids=[medium.pk, cheese.pk]
    )
    assert orders.summary(order)["total"] == Decimal("28.00")


def test_price_name_and_taxes_are_copied(alpha):
    taxes.create_tax(code="TVA", name="TVA", kind="pourcentage", mode="incluse", value="16")
    dish = item(alpha)
    order = add(begin(alpha), boss(alpha), dish)
    menu.update_item(dish.pk, expected_version=1, name="Autre", price="99")
    line = OrderLine.objects.get()
    assert (line.name, line.unit_price) == ("Poulet", Decimal("12.50"))
    assert [(t["code"], Decimal(t["rate"])) for t in line.taxes] == [("TVA", 16), ("TVA16", 16)]
    assert orders.summary(order)["total"] == Decimal("12.50")
    add(order, boss(alpha), dish)  # Même article, autre prix : une autre ligne.
    assert OrderLine.objects.count() == 2


def test_prices_without_tax_show_the_tax_apart(alpha):
    parameters.update(
        "etablissement", values={"pos.prices_include_tax": False}, establishment=alpha.establishment
    )
    order = add(begin(alpha), boss(alpha), item(alpha, price="10"))
    detail = orders.summary(order)
    assert (detail["subtotal"], detail["tax"], detail["total"]) == (
        10,
        Decimal("1.60"),
        Decimal("11.60"),
    )


def test_sold_out_and_remaining_quantity(alpha):
    order, me, dish = begin(alpha), boss(alpha), item(alpha)
    menu.set_availability(dish.pk, sold_out=False, remaining_quantity=2)
    order = add(order, me, dish, quantity=2)
    refused("ARTICLE_EPUISE", add, order, me, dish)
    line = OrderLine.objects.get()
    refused(
        "ARTICLE_EPUISE",
        orders.update_line,
        line.pk,
        actor=me,
        expected_version=order.version,
        quantity=3,
    )
    menu.set_availability(dish.pk, sold_out=True)
    orders.update_line(line.pk, actor=me, expected_version=order.version, quantity=1)
    refused("ARTICLE_EPUISE", add, order, me, dish)


def test_an_item_sold_elsewhere_is_refused_here(alpha):
    bar = outlet(alpha, code="BAR")
    dish = item(alpha, outlet_ids=[bar.pk])
    refused("ARTICLE_INDISPONIBLE", add, begin(alpha), boss(alpha), dish)
    assert orders.sale_menu(alpha.place)["items"] == []
    assert [i.pk for i in orders.sale_menu(bar)["items"]] == [dish.pk]


def test_open_price_needs_the_permission(alpha):
    lea, me = waiter(), boss(alpha)
    dishes = category(alpha)
    fixed = item(alpha, category_id=dishes.pk)
    fish = item(alpha, "Poisson", category_id=dishes.pk, price=None, open_price=True)
    order = begin(alpha, lea)
    refused("PRIX_FIXE", add, order, me, fixed, unit_price="1")
    refused("PRIX_OBLIGATOIRE", add, order, me, fish)
    with pytest.raises(PermissionRefused):
        add(order, lea, fish, unit_price="22")
    refused("PRIX_INVALIDE", add, order, me, fish, unit_price="1.005")
    add(order, me, fish, unit_price="22")
    assert OrderLine.objects.get().unit_price == 22
    assert AuditLog.objects.filter(action="order.open_price").count() == 1


def test_two_terminals_on_the_same_order(alpha):
    """RG-CMD-06 : corriger demande la version à jour ; ajouter n'écrase rien."""
    order, me, dish = begin(alpha), boss(alpha), item(alpha)
    add(order, me, dish)
    add(order, me, dish)
    line = OrderLine.objects.get()
    with pytest.raises(VersionConflict):
        orders.update_line(line.pk, actor=me, expected_version=1, quantity=9)
    order = orders.remove_line(line.pk, actor=me, expected_version=3)
    assert (order.version, OrderLine.objects.count()) == (4, 0)


def test_cancelling_needs_a_reason_once_something_is_entered(alpha):
    order, me = begin(alpha), boss(alpha)
    order = add(order, me, item(alpha))
    modules.read_only(alpha.establishment.pk, "pos")
    refused("OPERATIONS_EN_COURS", modules.deactivate, alpha.establishment.pk, "pos")
    refused("MOTIF_OBLIGATOIRE", orders.cancel, order.pk, actor=me, expected_version=2)
    order = orders.cancel(order.pk, actor=me, expected_version=2, reason="Clients partis")
    assert (order.status, order.cancel_reason) == ("annulee", "Clients partis")
    refused("COMMANDE_FERMEE", orders.set_covers, order.pk, actor=me, expected_version=3, covers=3)
    begin(alpha)  # La table est libre de nouveau.


def test_favourites_come_from_the_orders_of_the_place(alpha):
    dishes = category(alpha)
    one, two = (item(alpha, name, category_id=dishes.pk) for name in ("Riz", "Pondu"))
    order, me = begin(alpha), boss(alpha)
    add(order, me, one)
    add(order, me, two, quantity=5)
    assert orders.popular(alpha.place) == [two.pk, one.pk]


def test_the_database_refuses_a_foreign_order(alpha, tenants):
    order = begin(alpha)
    other = tenants[1]
    with (
        tenant_context(organisation_id=other.organisation.id, user_id=other.user.id),
        pytest.raises(DatabaseError),
        transaction.atomic(),
    ):
        Order.objects.create(
            establishment=other.establishment,
            outlet_id=order.outlet_id,
            number=9,
            session_id=order.session_id,
            server=other.user,
            business_date=order.business_date,
            mode="comptoir",
            currency="USD",
            prices_include_tax=True,
            opened_at=order.opened_at,
            idempotency_key="x",
        )
        with transaction.get_connection().cursor() as cursor:
            cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")


def test_an_order_through_the_api(client, alpha):
    dish = item(alpha)
    client.force_login(alpha.user)
    headers = {
        "X-Organisation-Id": str(alpha.organisation.id),
        "X-Establishment-Id": str(alpha.establishment.pk),
    }

    def call(method, name, body=None, args=(), query="", **extra):
        response = getattr(client, method)(
            reverse(f"pos-{name}", args=args) + query,
            data=body,
            content_type="application/json",
            headers={**headers, **extra},
        )
        return response.status_code, response.json()

    place = str(alpha.place.pk)
    status, plan = call("get", "floor-plan", args=[place])
    assert (status, [t["number"] for t in plan["areas"][0]["tables"]]) == (200, ["1", "2"])
    status, plan = call("put", "floor-plan", {"version": 2, "areas": plan["areas"]}, [place])
    assert (status, plan["version"]) == (200, 3)
    status, sale = call("get", "sale-menu", args=[place])
    assert (status, sale["items"][0]["name"], sale["popular"]) == (200, "Poulet", [])

    body = {"outlet_id": place, "table_id": str(alpha.table.pk), "covers": 2}
    status, order = call("post", "order-list", body, **{"Idempotency-Key": "abc"})
    assert (status, order["table_number"], order["total"]) == (201, "1", "0.00")
    status, service = call("get", "service", args=[place])
    assert service["orders"][0]["accessible"] and service["sessions"][0]["mine"]

    tap = {"operation_id": str(uuid.uuid4()), "item_id": str(dish.pk), "quantity": 2}
    status, order = call("post", "line-list", tap, [order["id"]])
    line = order["lines"][0]
    assert (status, line["amount"], order["total"]) == (200, "25.00", "25.00")
    status, order = call("patch", "line", {"version": 2, "quantity": 1}, [line["id"]])
    assert (status, order["total"]) == (200, "12.50")
    status, error = call("delete", "line", args=[line["id"]], query="?version=1")
    assert (status, error["code"]) == (409, "VERSION_DEPASSEE")
    status, order = call("delete", "line", args=[line["id"]], query="?version=3")
    assert (status, order["lines"]) == (200, [])
    status, order = call("patch", "order", {"version": 4, "covers": 3}, [order["id"]])
    assert (status, order["covers"]) == (200, 3)
    status, order = call("post", "order-cancel", {"version": 5}, [order["id"]])
    assert (status, order["status"]) == (200, "annulee")
