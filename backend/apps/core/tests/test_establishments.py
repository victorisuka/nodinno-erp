"""Établissements et modules (spécifications 5, 6, 10.2 et 10.3)."""

from datetime import timedelta
from unittest.mock import patch

import pytest
from django.utils import timezone

from apps.core import catalogue
from apps.core.context import tenant_context
from apps.core.errors_identity import Refused
from apps.core.models import (
    AuditLog,
    Establishment,
    LegalEntity,
    Membership,
    Organisation,
    Role,
    User,
)
from apps.core.services import (
    accounts,
    establishments,
    legal_entities,
    modules,
    parameters,
    roles,
)
from apps.pms.models import Reservation

pytestmark = pytest.mark.django_db
TODAY = timezone.localdate()  # Même jour que les services, en temps universel.


@pytest.fixture
def alpha(tenants):
    tenant = tenants[0]
    with tenant_context(organisation_id=tenant.organisation.id):
        for code in ("pms", "pos", "inventory", "purchasing"):
            modules.subscribe(code, starts_on=TODAY - timedelta(days=10))
        yield tenant


def new(alpha, code="R1", type="restaurant", **fields):
    return establishments.create(
        code=code,
        name=f"Établissement {code}",
        type=type,
        legal_entity_id=alpha.entity.pk,
        **fields,
    )


def refused(expected, call, *args, **kwargs):
    with pytest.raises(Refused) as error:
        call(*args, **kwargs)
    assert error.value.detail.code == expected
    return error.value


def state(establishment, code):
    return modules.situation(fresh=True).state(establishment.pk, code)


# Cycle de vie.


def test_creation_starts_as_a_draft_with_organisation_defaults(alpha):
    created = new(alpha, code=" r1 ")
    assert (created.code, created.status) == ("R1", "brouillon")
    assert (created.timezone, created.main_currency) == ("Africa/Kinshasa", "USD")
    assert created.accepted_currencies == ["USD"]
    assert sorted(establishments.suggested_modules(created)) == ["inventory", "pos", "purchasing"]
    refused("CODE_EXISTANT", new, alpha, code="R1")


def test_activation_needs_address_and_an_active_module(alpha):
    created = new(alpha)
    error = refused("ACTIVATION_INCOMPLETE", establishments.activate, created.pk)
    assert str(error.detail) == (
        "Mise en service impossible, il manque : l'adresse, un module actif."
    )
    establishments.update(created.pk, expected_version=1, address="Rue 1")
    modules.activate(created.pk, "pos")
    assert establishments.activate(created.pk).status == "actif"


def test_establishment_limit(alpha):
    Organisation.objects.filter(pk=alpha.organisation.id).update(max_establishments=1)
    refused("LIMITE_ETABLISSEMENTS", new, alpha)


def test_attachment_has_a_single_level(alpha):
    child = new(alpha, parent_id=alpha.establishment.pk)
    refused("RATTACHEMENT_INVALIDE", new, alpha, code="R2", parent_id=child.pk)
    refused(
        "RATTACHEMENT_INVALIDE",
        establishments.update,
        alpha.establishment.pk,
        expected_version=alpha.establishment.version,
        parent_id=child.pk,
    )


def test_structure_is_frozen_after_the_draft_and_versions_are_checked(alpha):
    current = alpha.establishment
    with pytest.raises(Refused):
        establishments.update(current.pk, expected_version=current.version, code="AUTRE")
    with pytest.raises(legal_entities.VersionConflict):
        establishments.update(current.pk, expected_version=current.version - 1, name="x")
    assert establishments.update(current.pk, expected_version=current.version, name="x").version


def test_closure_is_blocked_by_an_active_child_and_by_a_module(alpha):
    child = new(alpha, parent_id=alpha.establishment.pk, address="Rue")
    modules.activate(child.pk, "pos")
    establishments.activate(child.pk)
    refused("FERMETURE_BLOQUEE", establishments.close, alpha.establishment.pk)
    establishments.close(child.pk)
    reservation = book(alpha)
    blockers = establishments.closure_blockers(alpha.establishment)
    assert blockers == [f"Hébergement : réservation {reservation.number}"]
    Reservation.objects.filter(pk=reservation.pk).update(status="annulee")
    establishments.close(alpha.establishment.pk)
    with pytest.raises(Refused):
        establishments.update(alpha.establishment.pk, expected_version=3, name="x")
    with pytest.raises(Refused):
        modules.activate(alpha.establishment.pk, "pos")


def test_only_an_unused_draft_can_be_deleted(alpha):
    with pytest.raises(Refused):
        establishments.delete(alpha.establishment.pk)
    draft = new(alpha)
    membership, _ = accounts.create_local_account(username="t", first_name="T", last_name="T")
    roles.assign(
        actor=None,
        membership_id=membership.pk,
        role_id=Role.objects.get(code="technicien").pk,
        scope="etablissements",
        establishment_ids=[draft.pk],
    )
    with pytest.raises(Refused):
        establishments.delete(draft.pk)
    other = new(alpha, code="R2")
    modules.activate(other.pk, "pos")
    hotel = new(alpha, code="H2", type="hotel")
    modules.activate(hotel.pk, "pms")
    establishments.delete(hotel.pk)
    establishments.delete(other.pk)
    assert not Establishment.objects.filter(pk=other.pk).exists()
    assert AuditLog.objects.filter(action="establishment.delete").exists()


def test_entity_of_an_active_establishment_cannot_be_archived(alpha):
    with pytest.raises(Refused):
        legal_entities.archive_legal_entity(alpha.entity.pk, expected_version=1)


def test_organisation_becomes_active_when_ready(alpha):
    Organisation.objects.filter(pk=alpha.organisation.id).update(status="en_preparation")
    created = new(alpha, address="Rue")
    modules.activate(created.pk, "pos")
    establishments.activate(created.pk)
    assert Organisation.objects.get(pk=alpha.organisation.id).status == "active"
    assert all(step["done"] for step in establishments.setup_status()["steps"])


# Modules.


def test_module_must_be_subscribed_and_compatible(alpha):
    restaurant = new(alpha)
    refused("MODULE_NON_SOUSCRIT", modules.activate, restaurant.pk, "maintenance")
    refused("MODULE_INCOMPATIBLE", modules.activate, restaurant.pk, "pms")


def test_purchasing_needs_inventory(alpha):
    restaurant = new(alpha)
    refused("DEPENDANCE_MANQUANTE", modules.activate, restaurant.pk, "purchasing")
    activated = modules.activate(restaurant.pk, "purchasing", with_dependencies=True)
    assert activated == ["inventory", "purchasing"]
    error = refused("MODULE_REQUIS", modules.read_only, restaurant.pk, "inventory")
    assert "Achats" in str(error.detail)


def book(tenant):
    """Une réservation confirmée à venir, sur un type et un tarif créés pour l'occasion."""
    from apps.pms.models import BookingSource, RatePlan
    from apps.pms.services import reservations, rooms, tariffs

    eid = tenant.establishment.pk
    room_type = rooms.create_type(establishment_id=eid, code="DBL", name="Double", max_adults=2)
    rooms.create_room(establishment_id=eid, number="101", room_type_id=room_type.pk)
    plan = RatePlan.objects.get(establishment_id=eid, code="RO")
    day = rooms.today(eid)
    tariffs.set_rate(
        establishment_id=eid, plan_id=plan.pk, room_type_id=room_type.pk, price=80, valid_from=day
    )
    reservation, _ = reservations.create(
        establishment_id=eid,
        customer_id=tenant.customer.pk,
        room_type_id=room_type.pk,
        plan_id=plan.pk,
        source_id=BookingSource.objects.get(code="COMPTOIR").pk,
        arrival=day + timedelta(days=3),
        departure=day + timedelta(days=5),
        adults=2,
        idempotency_key="blocage",
    )
    return reservation


def test_deactivation_goes_through_read_only_and_respects_blockers(alpha):
    hotel = alpha.establishment
    with pytest.raises(Refused):
        modules.deactivate(hotel.pk, "pms")
    reservation = book(alpha)
    modules.read_only(hotel.pk, "pms")
    error = refused("OPERATIONS_EN_COURS", modules.deactivate, hotel.pk, "pms")
    assert reservation.number in str(error.detail)
    Reservation.objects.filter(pk=reservation.pk).update(status="annulee")
    modules.deactivate(hotel.pk, "pms")
    assert state(hotel, "pms") == "inactif"


def test_failed_initialisation_leaves_the_module_inactive(alpha):
    restaurant = new(alpha)
    manifest = catalogue.MODULES["pos"]
    broken = type(manifest)(**{**manifest.__dict__, "initialise": lambda _: 1 / 0})
    with patch.dict(catalogue.MODULES, {"pos": broken}), pytest.raises(Refused) as error:
        with tenant_context(organisation_id=alpha.organisation.id):
            modules.activate(restaurant.pk, "pos")
    assert error.value.detail.code == "ECHEC_ACTIVATION"
    assert state(restaurant, "pos") == "inactif"


@pytest.mark.parametrize(
    ("ended_days_ago", "expected"), [(-5, "actif"), (1, "lecture_seule"), (40, "inactif")]
)
def test_end_of_subscription_gives_read_only_then_inactive(alpha, ended_days_ago, expected):
    modules.subscribe(
        "pms",
        starts_on=TODAY - timedelta(days=100),
        ends_on=TODAY - timedelta(days=ended_days_ago),
    )
    assert state(alpha.establishment, "pms") == expected


def test_dependency_graph_has_no_cycle():
    looping = {
        "a": catalogue.Manifest("a", "A", "1", requires=("b",)),
        "b": catalogue.Manifest("b", "B", "1", requires=("a",)),
    }
    with pytest.raises(RuntimeError, match="Cycle"):
        catalogue._check_graph(looping)


# Droit effectif (9.5).


def technician(alpha, *places):
    membership, _ = accounts.create_local_account(username="tech", first_name="T", last_name="T")
    Membership.objects.filter(pk=membership.pk).update(status="active")
    for place in places:
        roles.assign(
            actor=None,
            membership_id=membership.pk,
            role_id=Role.objects.get(code="technicien").pk,
            scope="etablissements",
            establishment_ids=[place.pk],
        )
    return membership


def test_inactive_module_permission_is_ignored(alpha):
    hotel = alpha.establishment
    held = modules_rights(technician(alpha, hotel))
    assert held.has("work_order.execute", hotel.pk)
    assert not modules.allows(held, "work_order.execute", hotel.pk, modules.situation())
    modules.subscribe("maintenance", starts_on=TODAY)
    modules.activate(hotel.pk, "maintenance")
    assert modules.allows(held, "work_order.execute", hotel.pk, modules.situation())
    establishments.suspend(hotel.pk)
    now = modules.situation()
    assert modules.allows(held, "work_order.view", hotel.pk, now)
    assert not modules.allows(held, "work_order.execute", hotel.pk, now)


def test_shared_billing_follows_the_first_billing_module(alpha):
    restaurant = new(alpha)
    now = modules.situation(fresh=True)
    assert now.state(restaurant.pk, catalogue.SHARED) == "inactif"
    modules.activate(restaurant.pk, "pos")
    assert modules.situation(fresh=True).state(restaurant.pk, catalogue.SHARED) == "actif"


def modules_rights(membership):
    from apps.core.services import rights

    return rights.for_membership(membership.pk)


# Par l'API : le critère de fin du lot 4.


def api(client, tenant, method, path, data=None, establishment=None):
    headers = {"X-Organisation-Id": str(tenant.organisation.id)}
    if establishment is not None:
        headers["X-Establishment-Id"] = str(establishment.pk)
    extra = {} if method == "get" else {"data": data or {}, "content_type": "application/json"}
    return getattr(client, method)(f"/api/v1/{path}", headers=headers, **extra)


def test_module_deactivates_and_finds_its_data_again(client, alpha):
    hotel = alpha.establishment
    client.force_login(alpha.user)
    types = lambda method="get", data=None: api(  # noqa: E731
        client, alpha, method, "pms/room-types", data, hotel
    )
    menus = lambda: api(client, alpha, "get", "me/context", establishment=hotel).json()["menus"]  # noqa: E731
    double = {"code": "DBL", "name": "Double", "max_adults": 2}

    assert types("post", double).status_code == 201
    assert any(group["module"] == "pms" for group in menus())
    base = f"establishments/{hotel.pk}/modules/pms"
    assert api(client, alpha, "post", f"{base}/read-only").status_code == 204
    assert types().status_code == 200
    response = types("post", {**double, "code": "STE"})
    assert response.json()["code"] == "MODULE_LECTURE_SEULE"

    assert api(client, alpha, "post", f"{base}/deactivate").status_code == 204
    response = types()
    assert (response.status_code, response.json()["code"]) == (403, "MODULE_INACTIF")
    assert all(group["module"] != "pms" for group in menus())

    assert api(client, alpha, "post", f"{base}/activate").json() == {"activated": ["pms"]}
    assert [t["code"] for t in types().json()] == ["DBL"]


def test_establishment_routes_follow_the_perimeter(client, alpha):
    restaurant = new(alpha)
    membership = technician(alpha, alpha.establishment)
    director = Role.objects.get(code="directeur")
    roles.assign(
        actor=None,
        membership_id=membership.pk,
        role_id=director.pk,
        scope="etablissements",
        establishment_ids=[alpha.establishment.pk],
    )
    User.objects.filter(pk=membership.user_id).update(must_change_password=False)
    client.force_login(User.objects.get(pk=membership.user_id))

    listed = [e["code"] for e in api(client, alpha, "get", "establishments").json()]
    assert listed == [alpha.establishment.code]
    assert api(client, alpha, "get", f"establishments/{restaurant.pk}").status_code == 404
    hotel = f"establishments/{alpha.establishment.pk}"
    version = alpha.establishment.version
    renamed = api(client, alpha, "patch", hotel, {"name": "Nouveau nom", "version": version})
    assert renamed.status_code == 200
    moved = api(client, alpha, "patch", hotel, {"parent_id": str(restaurant.pk), "version": 9})
    assert moved.json()["code"] == "PERMISSION_REFUSEE"
    stale = api(client, alpha, "patch", hotel, {"name": "x", "version": version})
    assert stale.json()["code"] == "VERSION_DEPASSEE"
    activate = api(client, alpha, "post", f"{hotel}/modules/pos/activate")
    assert activate.json()["code"] == "PERMISSION_REFUSEE"
    places = api(client, alpha, "get", "me/context").json()["establishments"]
    assert [p["code"] for p in places] == [alpha.establishment.code]


def test_drafts_are_hidden_from_people_who_cannot_configure_them(client, alpha):
    draft = new(alpha)
    technician(alpha, draft)
    membership = Membership.objects.get(local_username="tech")
    User.objects.filter(pk=membership.user_id).update(must_change_password=False)
    client.force_login(User.objects.get(pk=membership.user_id))
    context = api(client, alpha, "get", "me/context").json()
    assert context["establishments"] == []
    assert api(client, alpha, "get", "me/context", establishment=draft).status_code == 404


def test_legal_entity_can_be_created_by_the_api(client, alpha):
    client.force_login(alpha.user)
    body = {
        "legal_name": "Société Deux",
        "legal_form": "SA",
        "legal_identifiers": [{"type": "RCCM", "value": "42"}],
        "head_office_address": "Rue 2",
        "accounting_currency": "CDF",
    }
    response = api(client, alpha, "post", "legal-entities", body)
    assert response.status_code == 201
    assert LegalEntity.objects.filter(legal_name="Société Deux").exists()


def test_platform_command_subscribes_a_module(alpha):
    from django.core.management import call_command

    call_command(
        "souscrire_module", organisation="ALPHA", module="hr", fin=str(TODAY + timedelta(days=9))
    )
    assert modules.is_subscribed(modules.situation(fresh=True).subscriptions["hr"], TODAY)
    assert timezone.localdate()


def test_context_gives_the_date_format_in_force(client, alpha):
    hotel = alpha.establishment
    client.force_login(alpha.user)
    shown = lambda place=None: api(  # noqa: E731
        client, alpha, "get", "me/context", establishment=place
    ).json()["date_format"]
    assert shown() == "DD/MM/YYYY"
    with tenant_context(organisation_id=alpha.organisation.id):
        parameters.update(
            "etablissement", values={"locale.date_format": "YYYY-MM-DD"}, establishment=hotel
        )
    assert (shown(), shown(hotel)) == ("DD/MM/YYYY", "YYYY-MM-DD")
