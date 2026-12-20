"""Établissements et modules (spécifications 5, 6, 10.2 et 10.3)."""

from datetime import date, timedelta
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
from apps.core.services import accounts, establishments, legal_entities, modules, roles
from apps.demo.models import Note

pytestmark = pytest.mark.django_db
TODAY = date.today()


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
    assert establishments.suggested_modules(created) == ["pos", "inventory", "purchasing"]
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
    Note.objects.create(establishment=alpha.establishment, text="! caisse ouverte")
    blockers = establishments.closure_blockers(alpha.establishment)
    assert blockers == ["Démonstration : note épinglée « ! caisse ouverte »"]
    Note.objects.filter(text__startswith="!").update(text="caisse fermée")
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


def test_deactivation_goes_through_read_only_and_respects_blockers(alpha):
    hotel = alpha.establishment
    with pytest.raises(Refused):
        modules.deactivate(hotel.pk, "demo")
    modules.read_only(hotel.pk, "demo")
    Note.objects.create(establishment=hotel, text="! en cours")
    refused("OPERATIONS_EN_COURS", modules.deactivate, hotel.pk, "demo")
    Note.objects.filter(text="! en cours").delete()
    modules.deactivate(hotel.pk, "demo")
    assert state(hotel, "demo") == "inactif"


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
        "demo",
        starts_on=TODAY - timedelta(days=100),
        ends_on=TODAY - timedelta(days=ended_days_ago),
    )
    assert state(alpha.establishment, "demo") == expected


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
    assert held.has("work_order.close", hotel.pk)
    assert not modules.allows(held, "work_order.close", hotel.pk, modules.situation())
    modules.subscribe("maintenance", starts_on=TODAY)
    modules.activate(hotel.pk, "maintenance")
    assert modules.allows(held, "work_order.close", hotel.pk, modules.situation())
    establishments.suspend(hotel.pk)
    now = modules.situation()
    assert modules.allows(held, "work_order.view", hotel.pk, now)
    assert not modules.allows(held, "work_order.close", hotel.pk, now)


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


def test_fictitious_module_deactivates_and_finds_its_data_again(client, alpha):
    hotel = alpha.establishment
    client.force_login(alpha.user)
    notes = lambda method="get", data=None: api(  # noqa: E731
        client, alpha, method, "demo/notes", data, hotel
    )
    menus = lambda: api(client, alpha, "get", "me/context", establishment=hotel).json()["menus"]  # noqa: E731

    assert notes("post", {"text": "Clé du coffre au bureau"}).status_code == 201
    assert {"module": "demo", "items": [{"label": "menu.demo.notes", "route": "/demo"}]} in (
        menus()
    )
    base = f"establishments/{hotel.pk}/modules/demo"
    assert api(client, alpha, "post", f"{base}/read-only").status_code == 204
    assert notes().status_code == 200
    assert notes("post", {"text": "x"}).json()["code"] == "MODULE_LECTURE_SEULE"

    assert api(client, alpha, "post", f"{base}/deactivate").status_code == 204
    response = notes()
    assert (response.status_code, response.json()["code"]) == (403, "MODULE_INACTIF")
    assert all(group["module"] != "demo" for group in menus())

    assert api(client, alpha, "post", f"{base}/activate").json() == {"activated": ["demo"]}
    texts = [n["text"] for n in notes().json()]
    assert texts == ["Bienvenue dans le module de démonstration.", "Clé du coffre au bureau"]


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
