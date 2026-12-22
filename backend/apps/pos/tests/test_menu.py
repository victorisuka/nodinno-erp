"""Points de vente, terminaux et carte (spécifications du POS, section 3 ; lot V-L1)."""

import datetime
import io
from decimal import Decimal

import pytest
from django.db import DatabaseError, transaction
from django.urls import reverse
from PIL import Image

from apps.core.context import tenant_context
from apps.core.errors_identity import Refused
from apps.core.models import AuditLog, DomainEvent, StoredFile
from apps.core.services import modules
from apps.core.services.legal_entities import VersionConflict
from apps.pos.models import MenuItem, Outlet, Station, Terminal
from apps.pos.services import menu, outlets, stations, terminals
from apps.socle.services import cash, taxes

pytestmark = pytest.mark.django_db
DAY = datetime.timedelta(days=1)


def activate(tenant):
    modules.subscribe("pos", starts_on=datetime.date(2020, 1, 1))
    modules.activate(tenant.establishment.pk, "pos")


@pytest.fixture
def alpha(tenants):
    tenant = tenants[0]
    with tenant_context(organisation_id=tenant.organisation.id, user_id=tenant.user.id):
        activate(tenant)
        yield tenant


def refused(expected, call, *args, **kwargs):
    with pytest.raises(Refused) as error:
        call(*args, **kwargs)
    assert error.value.detail.code == expected
    return str(error.value.detail)


def here(tenant):
    return {"establishment_id": tenant.establishment.pk}


def outlet(tenant, code="REST", **options):
    values = {"name": "Restaurant", "kind": "salle", **options}
    return outlets.create(code=code, **values, **here(tenant))


def category(tenant, name="Plats", **options):
    return menu.create_category(
        name=name, **{"sales_family": "restauration", **options}, **here(tenant)
    )


def item(tenant, name="Poulet", **options):
    if "category_id" not in options:
        options["category_id"] = category(tenant).pk
    return menu.create_item(name=name, **{"price": "12.50", **options}, **here(tenant))


def group(tenant, name="Cuisson", names=("Bleu", "À point"), **options):
    rows = options.pop("options", [{"name": n} for n in names])
    return menu.create_group(name=name, options=rows, **options, **here(tenant))


def register(tenant, code="C1"):
    return cash.add_register(code=code, name=f"Caisse {code}", currency="USD", **here(tenant))


# Points de vente et postes (3.1).


def test_activation_brings_stations_once(alpha):
    assert set(Station.objects.values_list("name", flat=True)) == {"Bar", "Cuisine"}
    stations.defaults(alpha.establishment.pk)
    assert Station.objects.count() == 2


def test_outlet_code_services_and_registers(alpha):
    drawer = register(alpha)
    night = [
        {"name": "Midi", "start": "11:00", "end": "15:00"},
        {"name": "Nuit", "start": "22:00", "end": "02:00"},
    ]
    place = outlet(alpha, services=night, register_ids=[drawer.pk])
    assert outlets.register_ids(place) == [str(drawer.pk)]
    refused("CODE_EXISTANT", outlet, alpha, code="rest")
    overlap = [*night, {"name": "Tard", "start": "01:00", "end": "03:00"}]
    refused("HORAIRE", outlets.update, place.pk, expected_version=1, services=overlap)
    refused(
        "CAISSE_INCONNUE",
        outlets.update,
        place.pk,
        expected_version=1,
        register_ids=[alpha.customer.pk],
    )
    edited = outlets.update(place.pk, expected_version=1, name="Salle", register_ids=[])
    assert (edited.name, outlets.register_ids(edited)) == ("Salle", [])
    with pytest.raises(VersionConflict):
        outlets.update(place.pk, expected_version=1, name="Autre")


def test_a_used_station_is_not_archived(alpha):
    kitchen = Station.objects.get(name="Cuisine")
    dishes = category(alpha, station_id=kitchen.pk)
    assert "Plats" in refused("ELEMENT_UTILISE", stations.set_archived, kitchen.pk, True)
    menu.set_category_archived(dishes.pk, True)
    stations.set_archived(kitchen.pk, True)
    refused("ELEMENT_UTILISE", menu.set_category_archived, dishes.pk, False)
    refused("POSTE_ARCHIVE", category, alpha, name="Autres", station_id=kitchen.pk)


# Terminaux (14.5).


def test_terminal_pairing_code_works_once(alpha):
    place = outlet(alpha)
    tablet, code = terminals.create(outlet_id=place.pk, name="Tablette 1", **here(alpha))
    assert code.replace("-", "") not in str(Terminal.objects.values().get(pk=tablet.pk))
    refused("CODE_INVALIDE", terminals.pair, alpha.establishment.pk, "AAAA-AAAA")
    paired, key = terminals.pair(alpha.establishment.pk, code.lower())
    assert paired.status == "actif"
    assert key not in str(Terminal.objects.values().get(pk=tablet.pk))
    assert terminals.identify(alpha.establishment.pk, key).pk == tablet.pk
    refused("CODE_INVALIDE", terminals.pair, alpha.establishment.pk, code)
    refused("TERMINAL_INCONNU", terminals.identify, alpha.establishment.pk, "autre")
    for row in AuditLog.objects.filter(action__startswith="terminal."):
        assert key not in str(row.after) and code not in str(row.after)


def test_an_expired_code_is_refused_and_a_new_key_replaces_the_old(alpha):
    tablet, code = terminals.create(outlet_id=outlet(alpha).pk, name="T1", **here(alpha))
    Terminal.objects.update(pairing_expires_at=datetime.datetime(2020, 1, 1, tzinfo=datetime.UTC))
    refused("CODE_INVALIDE", terminals.pair, alpha.establishment.pk, code)
    _, code = terminals.renew_code(tablet.pk)
    _, first = terminals.pair(alpha.establishment.pk, code)
    _, code = terminals.renew_code(tablet.pk)
    assert terminals.identify(alpha.establishment.pk, first)
    _, second = terminals.pair(alpha.establishment.pk, code)
    refused("TERMINAL_INCONNU", terminals.identify, alpha.establishment.pk, first)
    assert terminals.identify(alpha.establishment.pk, second)


def test_a_revoked_terminal_is_locked_out_for_good(alpha):
    place = outlet(alpha)
    tablet, code = terminals.create(outlet_id=place.pk, name="T1", **here(alpha))
    _, key = terminals.pair(alpha.establishment.pk, code)
    assert "T1" in refused("ELEMENT_UTILISE", outlets.set_archived, place.pk, True)
    _, code = terminals.renew_code(tablet.pk)
    terminals.revoke(tablet.pk)
    refused("TERMINAL_REVOQUE", terminals.identify, alpha.establishment.pk, key)
    refused("CODE_INVALIDE", terminals.pair, alpha.establishment.pk, code)
    refused("TERMINAL_REVOQUE", terminals.renew_code, tablet.pk)
    terminals.create(outlet_id=place.pk, name="T1", **here(alpha))  # Le nom redevient libre.


def test_terminal_register_belongs_to_its_outlet(alpha):
    drawer, other = register(alpha), register(alpha, "C2")
    place = outlet(alpha, register_ids=[drawer.pk])
    refused(
        "CAISSE_INCONNUE",
        terminals.create,
        outlet_id=place.pk,
        name="T1",
        register_id=other.pk,
        **here(alpha),
    )
    terminals.create(outlet_id=place.pk, name="T1", register_id=drawer.pk, **here(alpha))
    refused("CAISSE_UTILISEE", outlets.update, place.pk, expected_version=1, register_ids=[])


# Options (3.3).


def test_option_group_rules(alpha):
    refused("GROUPE_INVALIDE", group, alpha, minimum=3)
    refused("GROUPE_INVALIDE", group, alpha, minimum=2, maximum=1)
    refused("GROUPE_INVALIDE", group, alpha, options=[])
    refused("OPTION_EN_DOUBLE", group, alpha, names=("Bleu", "bleu"))
    refused("GROUPE_INVALIDE", group, alpha, kind="retrait", minimum=1)
    refused("PRIX_INVALIDE", group, alpha, kind="retrait", options=[{"name": "Oignon", "price": 1}])
    refused("PRIX_INVALIDE", group, alpha, options=[{"name": "Fromage", "price": "1.005"}])
    cheese = group(alpha, name="Suppléments", options=[{"name": "Fromage", "price": "1.50"}])
    refused("PRIX_INVALIDE", menu.update_group, cheese.pk, expected_version=1, kind="retrait")


def test_a_removed_option_is_archived_and_the_order_follows_the_list(alpha):
    cooking = group(alpha, names=("Bleu", "Saignant", "À point"), minimum=1, maximum=1)
    blue, rare, medium = cooking.options.order_by("position")
    rows = [{"id": medium.pk, "name": "À point"}, {"id": blue.pk, "name": "Très bleu"}]
    menu.update_group(cooking.pk, expected_version=1, options=rows)
    active = cooking.options.filter(status="actif").order_by("position")
    assert [o.name for o in active] == ["À point", "Très bleu"]
    rare.refresh_from_db()
    assert rare.status == "archive"
    refused(
        "OPTION_INCONNUE",
        menu.update_group,
        cooking.pk,
        expected_version=2,
        options=[{"id": rare.pk, "name": "Saignant"}],
    )


# Articles (3.2) et règles de gestion (3.6).


def test_item_defaults_and_duplicate(alpha):
    dish = item(alpha, name="Poulet à la moambe et son riz parfumé maison")
    assert dish.short_name == "Poulet à la moambe et son riz "[:30]
    assert dish.price == Decimal("12.50")
    refused("CODE_EXISTANT", item, alpha, name=dish.name, category_id=dish.category_id)
    refused("PRIX_INVALIDE", item, alpha, name="A", price="1.999", category_id=dish.category_id)
    refused("PRIX_INVALIDE", item, alpha, name="A", price="-1", category_id=dish.category_id)
    refused("FAMILLE_INCONNUE", category, alpha, name="X", sales_family="inconnue")


def test_an_item_keeps_its_group_order_and_outlets(alpha):
    cooking, sides = group(alpha), group(alpha, name="Accompagnement", names=("Riz", "Frites"))
    place = outlet(alpha)
    dish = item(alpha, group_ids=[sides.pk, cooking.pk], outlet_ids=[place.pk])
    links = dish.group_links.order_by("position")
    assert [link.group_id for link in links] == [sides.pk, cooking.pk]
    assert [link.outlet_id for link in dish.outlet_links.all()] == [place.pk]
    assert "Poulet" in refused("ELEMENT_UTILISE", menu.set_group_archived, cooking.pk, True)
    dish = menu.update_item(dish.pk, expected_version=1, group_ids=[cooking.pk], outlet_ids=[])
    assert (dish.group_links.count(), dish.outlet_links.count()) == (1, 0)
    menu.set_group_archived(sides.pk, True)


def test_a_menu_entry_is_archived_and_comes_back_only_complete(alpha):
    dish = item(alpha)
    refused("ELEMENT_UTILISE", menu.set_category_archived, dish.category_id, True)
    menu.set_item_archived(dish.pk, True)
    menu.set_category_archived(dish.category_id, True)
    refused("ELEMENT_UTILISE", menu.set_item_archived, dish.pk, False)
    refused("FAMILLE_ARCHIVEE", item, alpha, name="Riz", category_id=dish.category_id)
    menu.set_category_archived(dish.category_id, False)
    assert menu.set_item_archived(dish.pk, False).status == "actif"


def test_an_item_without_price_cannot_be_sold_and_missing_tax_only_warns(alpha):
    state = menu.SaleState(alpha.establishment.pk)
    dishes = category(alpha)
    assert state.blockers(item(alpha, price=None, category_id=dishes.pk)) == ["sans_prix"]
    free = item(alpha, name="Plat du jour", price=None, open_price=True, category_id=dishes.pk)
    assert state.blockers(free) == []
    assert state.untaxed("restauration") is False
    taxes.update_tax(alpha.tax.pk, families=["hebergement"])
    assert menu.SaleState(alpha.establishment.pk).untaxed("restauration") is True


def test_sold_out_lasts_until_the_next_operating_day(alpha):
    dish = item(alpha)
    day = menu.today(alpha.establishment.pk)
    dish = menu.set_availability(dish.pk, sold_out=True)
    dish = menu.set_availability(dish.pk, sold_out=True)
    assert menu.availability(dish, day) == (True, None)
    assert menu.availability(dish, day + DAY) == (False, None)
    assert dish.version == 1
    # Un seul événement : la seconde pression n'annonce rien de nouveau.
    assert DomainEvent.objects.filter(kind="menu_item.sold_out", producer="pos").count() == 1
    dish = menu.set_availability(dish.pk, sold_out=True, until_further_notice=True)
    assert menu.availability(dish, day + 30 * DAY) == (True, None)
    dish = menu.set_availability(dish.pk, sold_out=False, remaining_quantity=3)
    assert menu.availability(dish, day) == (False, 3)
    assert menu.availability(dish, day + DAY) == (False, None)
    dish = menu.set_availability(dish.pk, sold_out=False, remaining_quantity=0)
    assert menu.availability(dish, day)[0] is True


@pytest.mark.parametrize(
    ("moment", "expected"),
    [
        ("2026-12-21T07:00", True),  # Lundi.
        ("2026-12-21T11:00", False),
        ("2026-12-22T08:00", False),
        ("2026-12-25T23:30", True),  # Vendredi soir…
        ("2026-12-26T01:59", True),  # …jusqu'au samedi matin.
        ("2026-12-26T23:30", False),
        ("2026-12-25T01:00", False),
    ],
)
def test_sale_hours_may_cross_midnight(moment, expected):
    hours = [
        {"days": [1], "start": "07:00", "end": "11:00"},
        {"days": [5], "start": "22:00", "end": "02:00"},
    ]
    at = datetime.datetime.fromisoformat(moment)
    assert menu.in_hours(MenuItem(hours=hours), at) is expected


def picture(kind="PNG"):
    output = io.BytesIO()
    Image.new("RGB", (1600, 900), "red").save(output, kind)
    return output.getvalue()


def test_photo_is_redrawn_and_the_old_one_erased(alpha, settings, tmp_path):
    settings.FILE_STORAGE_ROOT = tmp_path
    dish = menu.set_photo(item(alpha).pk, picture())
    first = dish.photo_id
    dish = menu.set_photo(dish.pk, picture("JPEG"))
    assert (dish.photo.content_type, dish.version) == ("image/jpeg", 1)
    assert not StoredFile.objects.filter(pk=first).exists()
    refused("IMAGE_INVALIDE", menu.set_photo, dish.pk, b"<svg/>")
    assert menu.set_photo(dish.pk, None).photo_id is None


# Isolation, droits et API.


def test_database_refuses_a_foreign_reference(tenants):
    alpha, beta = tenants
    with tenant_context(organisation_id=beta.organisation.id, user_id=beta.user.id):
        foreign = Outlet.objects.create(
            establishment=beta.establishment, code="X", name="X", kind="bar"
        )
    with tenant_context(organisation_id=alpha.organisation.id, user_id=alpha.user.id):
        assert not Outlet.unscoped.filter(pk=foreign.pk).exists()
        with pytest.raises(DatabaseError), transaction.atomic():
            Terminal.objects.create(
                establishment=alpha.establishment, outlet_id=foreign.pk, name="T"
            )
            with transaction.get_connection().cursor() as cursor:
                cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")


def test_menu_through_the_api(client, tenants):
    tenant = tenants[0]
    with tenant_context(organisation_id=tenant.organisation.id, user_id=tenant.user.id):
        activate(tenant)
    client.force_login(tenant.user)
    headers = {
        "X-Organisation-Id": str(tenant.organisation.id),
        "X-Establishment-Id": str(tenant.establishment.pk),
    }

    def call(method, name, body=None, args=(), **extra):
        response = getattr(client, method)(
            reverse(f"pos-{name}", args=args),
            data=body,
            content_type="application/json",
            headers={**headers, **extra},
        )
        return response.status_code, response.json() if response.content else None

    status, setup = call("get", "setup")
    assert (status, setup["currency"], setup["prices_include_tax"]) == (200, "USD", True)
    kitchen = next(s for s in call("get", "station-list")[1] if s["name"] == "Cuisine")
    body = {"name": "Plats", "sales_family": "restauration", "station_id": kitchen["id"]}
    status, dishes = call("post", "category-list", body)
    assert (status, dishes["station_name"]) == (201, "Cuisine")
    status, dish = call(
        "post",
        "menu-item-list",
        {"name": "Poulet", "category_id": dishes["id"], "price": "12.5", "allergens": ["lait"]},
    )
    assert (status, dish["blockers"], dish["effective_station"]) == (201, [], "Cuisine")
    status, dish = call("patch", "menu-item", {"version": 1, "prepared": False}, [dish["id"]])
    assert (status, dish["version"], dish["effective_station"]) == (200, 2, None)
    status, body = call("patch", "menu-item", {"version": 1, "name": "X"}, [dish["id"]])
    assert (status, body["code"]) == (409, "VERSION_DEPASSEE")
    status, dish = call("post", "availability", {"sold_out": True}, [dish["id"]])
    assert (status, dish["sold_out"], dish["blockers"]) == (200, True, ["epuise"])

    status, place = call(
        "post", "outlet-list", {"code": "bar", "name": "Bar", "kind": "bar", "services": []}
    )
    status, created = call("post", "terminal-list", {"name": "T1", "outlet_id": place["id"]})
    assert (status, created["terminal"]["status"]) == (201, "a_associer")
    status, paired = call("post", "terminal-pair", {"code": created["code"]})
    assert (status, paired["terminal"]["status"]) == (200, "actif")
    assert call("get", "terminal-current") == (204, None)
    status, current = call("get", "terminal-current", **{"X-Terminal-Key": paired["key"]})
    assert (status, current["outlet_name"]) == (200, "Bar")
    assert "key" not in str(call("get", "terminal-list")[1])
