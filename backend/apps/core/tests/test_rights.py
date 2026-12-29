"""Matrice des rôles modèles (9.4), droit effectif (9.5) et règles RG-ROL."""

from datetime import timedelta
from unittest.mock import patch

import pytest
from django.core.management import call_command
from django.db import DatabaseError, connection, transaction
from django.utils import timezone

from apps.core import catalogue
from apps.core.context import tenant_context
from apps.core.errors_identity import Refused
from apps.core.models import (
    AuditLog,
    Establishment,
    Membership,
    Role,
    RoleAssignment,
    User,
    UserMfa,
)
from apps.core.services import accounts, identity, rights, roles, users
from apps.core.services.rights import EVERYWHERE

pytestmark = pytest.mark.django_db

# Spécifications 9.4, colonnes : Admin, Directeur, Réception, Comptable, Magasinier, Serveur,
# Technicien. « o » accordé, « A » avec plafond ou accord, « . » refusé.
COLUMNS = [
    catalogue.ADMIN,
    "directeur",
    "receptionniste",
    "comptable",
    "magasinier",
    "serveur",
    "technicien",
]
MATRIX = """
establishment.create    o......
establishment.edit      oo.....
module.activate         o......
user.create             oo.....
role.edit               o......
role.assign             oo.....
audit.view              oo.o...
reservation.create      ooo....
reservation.edit        ooo....
reservation.delete      oo.....
room.create             oo.....
room.edit               oo.....
invoice.create          oooo...
invoice.discount        ooA....
invoice.cancel          oo.o...
order.create            oo...o.
order.cancel            oo...A.
stock_movement.create   oo..o..
purchase_order.create   oo..o..
purchase_order.approve  oA.....
maintenance_request.create ooo.ooo
work_order.create       oo.....
work_order.execute      oo....o
work_order.close        oo.....
maintenance_plan.manage o......
maintenance_contract.edit oo.....
maintenance_report.view oo.....
event.edit              oo.....
event.confirm           oo.....
event.cancel            oo.....
event.override          oo.....
event.bill              oo.o...
event_space.manage      o......
event_quote.create      oo.....
event_quote.send        oo.....
event_quote.discount    oo.....
event_quote.view_margin oo.....
event_config.manage     o......
event_sheet.view        ooo..oo
event_sheet.edit        oo.....
event_sheet.execute     oo.....
"""
CELLS = [
    (code, role, mark)
    for code, marks in (line.split() for line in MATRIX.strip().splitlines())
    for role, mark in zip(COLUMNS, marks, strict=True)
]


@pytest.fixture
def alpha(tenants):
    tenant = tenants[0]
    with tenant_context(organisation_id=tenant.organisation.id):
        yield tenant


@pytest.fixture
def second(alpha):
    return Establishment.objects.create(code="H2", name="Second", legal_entity=alpha.entity)


def person(name="paul"):
    membership, _ = accounts.create_local_account(username=name, first_name=name, last_name="T")
    Membership.objects.filter(pk=membership.pk).update(status="active")
    membership.refresh_from_db()
    return membership


def role(code):
    return Role.objects.get(code=code)


def give(membership, code, *establishments, actor=None, **options):
    return roles.assign(
        actor=actor,
        membership_id=membership.pk,
        role_id=role(code).pk,
        scope="etablissements" if establishments else "organisation",
        establishment_ids=[e.pk for e in establishments],
        **options,
    )


def of(membership):
    return rights.for_membership(membership.pk)


def director(alpha, name="dir"):
    membership = person(name)
    give(membership, "directeur", alpha.establishment)
    return membership


def test_matrix_covers_every_cell():
    assert len(CELLS) == 41 * 7


@pytest.mark.parametrize(("code", "template", "mark"), CELLS)
def test_role_matrix(alpha, code, template, mark):
    granted = rights.role_permissions(role(template))
    if mark == ".":
        assert code not in granted
    else:
        assert granted[code] == (None if mark == "o" else catalogue.NEEDS_APPROVAL)


def test_view_is_implied(alpha):
    assert "reservation.view" in rights.role_permissions(role("receptionniste"))


def test_rights_differ_per_establishment(alpha, second):
    membership = person()
    give(membership, "receptionniste", alpha.establishment)
    give(membership, "technicien", second)
    held = of(membership)
    assert held.has("reservation.create", alpha.establishment.pk)
    assert not held.has("reservation.create", second.pk)
    assert held.has("work_order.execute", second.pk)
    assert not held.has("work_order.execute", alpha.establishment.pk)


def test_children_are_covered_only_when_asked(alpha, second):
    child = Establishment.objects.create(
        code="R", name="Restaurant", legal_entity=alpha.entity, parent=alpha.establishment
    )
    membership = person()
    give(membership, "technicien", alpha.establishment)
    assert not of(membership).has("work_order.execute", child.pk)
    give(membership, "serveur", alpha.establishment, include_children=True)
    assert of(membership).has("order.create", child.pk)
    assert not of(membership).has("order.create", second.pk)


def test_organisation_permission_needs_organisation_scope(alpha):
    roles.create_role(actor=None, name="Lecteur", permissions={"role.view": None})
    membership = person()
    give(membership, "lecteur", alpha.establishment)
    assert not of(membership).has("role.view")


def test_expired_assignment_stops_granting_even_from_cache(alpha):
    membership = person()
    give(membership, "technicien", valid_to=timezone.now() + timedelta(hours=1))
    assert of(membership).has("work_order.execute")
    with patch("django.utils.timezone.now", return_value=timezone.now() + timedelta(hours=2)):
        assert not of(membership).has("work_order.execute")


def test_highest_limit_wins(alpha):
    membership = person()
    give(membership, "receptionniste")
    assert of(membership).limit("invoice.discount") == 0
    roles.create_role(actor=None, name="Remise", permissions={"invoice.discount": 10})
    give(membership, "remise")
    assert of(membership).limit("invoice.discount") == 10
    give(membership, "directeur")
    assert of(membership).limit("invoice.discount") is None


def test_cache_is_invalidated_on_change(alpha):
    membership = person()
    assert not of(membership).has("work_order.execute")
    assignment = give(membership, "technicien")
    assert of(membership).has("work_order.execute")
    roles.revoke_assignment(assignment.pk, actor=None)
    assert not of(membership).has("work_order.execute")


def test_unavailable_cache_falls_back_to_database(alpha):
    membership = person()
    give(membership, "technicien")
    with (
        patch.object(rights.cache, "get", side_effect=ConnectionError),
        patch.object(rights.cache, "set", side_effect=ConnectionError),
    ):
        assert of(membership).has("work_order.execute")
        assert not of(membership).has("room.create")


def test_director_cannot_exceed_own_rights(alpha, second):
    actor = of(director(alpha))
    target = person("cible")
    refusals = {
        "ELEVATION_INTERDITE": (catalogue.ADMIN, alpha.establishment),
        "PERIMETRE_DEPASSE": ("technicien", second),
    }
    for expected, (code, establishment) in refusals.items():
        with pytest.raises(Refused) as error:
            give(target, code, establishment, actor=actor)
        assert error.value.detail.code == expected
    with pytest.raises(Refused):
        give(target, "technicien", actor=actor)  # Toute l'organisation.
    give(target, "technicien", alpha.establishment, actor=actor)


def test_a_higher_limit_is_an_elevation(alpha):
    actor = of(director(alpha))
    roles.create_role(
        actor=None, name="Chef des achats", permissions={"purchase_order.approve": 500}
    )
    with pytest.raises(Refused):
        give(person(), "chef-des-achats", alpha.establishment, actor=actor)


def test_nobody_changes_their_own_roles(alpha):
    actor = of(alpha.membership)
    with pytest.raises(Refused):
        give(alpha.membership, "technicien", actor=actor)
    with pytest.raises(Refused):
        roles.revoke_assignment(alpha.assignment.pk, actor=actor)


def test_last_administrator_is_kept(alpha):
    with pytest.raises(Refused) as error:
        roles.revoke_assignment(alpha.assignment.pk, actor=None)
    assert error.value.detail.code == "DERNIER_ADMINISTRATEUR"
    for status in ("suspendue", "revoquee"):
        with pytest.raises(Refused):
            users.set_status(alpha.membership, status)
        alpha.membership.refresh_from_db()
    other = person()
    give(other, catalogue.ADMIN)
    roles.revoke_assignment(alpha.assignment.pk, actor=None)


def test_temporary_administrator_does_not_count(alpha):
    give(person(), catalogue.ADMIN, valid_to=timezone.now() + timedelta(days=1))
    with pytest.raises(Refused):
        roles.revoke_assignment(alpha.assignment.pk, actor=None)


def test_director_cannot_act_on_someone_outside_their_scope(alpha, second):
    actor = of(director(alpha))
    both = person("double")
    give(both, "technicien", alpha.establishment)
    give(both, "technicien", second)
    with pytest.raises(Refused):
        users.manageable(actor, both.pk, "user.suspend")
    with pytest.raises(Membership.DoesNotExist):
        users.manageable(actor, alpha.membership.pk, "user.suspend")


def test_locked_and_assigned_roles_are_protected(alpha):
    actor = of(alpha.membership)
    with pytest.raises(Refused):
        roles.update_role(alpha.role.pk, actor=actor, name="x", permissions={})
    give(person(), "technicien")
    with pytest.raises(Refused):
        roles.archive_role(role("technicien").pk, actor=actor)


def test_impact_is_announced_and_change_audited(alpha):
    membership = person()
    give(membership, "technicien")
    target = role("technicien")
    change = {"permissions": {"room.edit": None}}
    assert roles.impact(target.pk, **change) == {
        "people": 1,
        "gained": ["room.edit", "room.view"],
        "lost": [
            "complaint.create",
            "complaint.view",
            "equipment.view",
            "event_sheet.view",
            "maintenance_request.create",
            "maintenance_request.view",
            "purchase_request.cancel",
            "purchase_request.create",
            "purchase_request.view",
            "room_issue.resolve",
            "work_order.execute",
            "work_order.view",
        ],
    }
    roles.update_role(target.pk, actor=of(alpha.membership), name="Tech", **change)
    assert of(membership).has("room.edit")
    assert not of(membership).has("work_order.execute")
    log = AuditLog.objects.get(action="role.edit")
    assert "work_order.execute" in log.before
    assert "room.edit" in log.after


def test_groups_grant_their_permissions(alpha):
    roles.create_role(actor=None, name="Accueil", permissions={}, groups=["reception"])
    membership = person()
    give(membership, "accueil")
    assert of(membership).has("stay.check_in")
    assert of(membership).has("reservation.view")


def test_risky_combination_is_reported(alpha):
    membership = person()
    give(membership, "directeur")
    assert roles.risks(membership.pk) == [
        "purchase_order.create + purchase_order.approve",
        "purchase_order.create + goods_receipt.create",
    ]


def test_database_refuses_a_reference_to_another_organisation(alpha, tenants):
    beta = tenants[1]
    with pytest.raises(DatabaseError), transaction.atomic():
        with connection.cursor() as cursor:
            cursor.execute(
                "UPDATE core_roleassignment SET role_id = %s WHERE id = %s",
                [beta.role.pk, alpha.assignment.pk],
            )
            cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")


# Par l'API.


def call(client, tenant, method, path, data=None):
    extra = {} if method == "get" else {"data": data or {}, "content_type": "application/json"}
    return getattr(client, method)(
        f"/api/v1/{path}", headers={"X-Organisation-Id": str(tenant.organisation.id)}, **extra
    )


def log_in(client, tenant, membership):
    with tenant_context(organisation_id=tenant.organisation.id):
        client.force_login(User.objects.get(pk=membership.user_id))
        User.objects.filter(pk=membership.user_id).update(must_change_password=False)
        client.force_login(User.objects.get(pk=membership.user_id))


def new_user(role_id, establishment, username="nouveau"):
    return {
        "first_name": "N",
        "last_name": "U",
        "username": username,
        "assignment": {
            "role_id": str(role_id),
            "scope": "etablissements",
            "establishment_ids": [str(establishment.pk)],
        },
    }


def test_director_creates_a_user_in_their_establishment_only(client, alpha, second):
    membership = director(alpha)
    other = person("ailleurs")
    give(other, "technicien", second)
    log_in(client, alpha, membership)

    offered = [r["name"] for r in call(client, alpha, "get", "roles/assignable").json()]
    assert "Technicien" in offered
    assert "Administrateur Organisation" not in offered

    body = new_user(role("technicien").pk, alpha.establishment)
    created = call(client, alpha, "post", "users", body)
    assert created.status_code == 201
    assert created.json()["provisional_password"]

    listed = {u["local_username"] for u in call(client, alpha, "get", "users").json()["results"]}
    assert listed == {"dir", "nouveau"}
    assert call(client, alpha, "get", f"users/{other.pk}").status_code == 404
    names = [e["name"] for e in call(client, alpha, "get", "establishments").json()]
    assert names == [alpha.establishment.name]


def test_refused_assignment_creates_no_user(client, alpha):
    log_in(client, alpha, director(alpha))
    response = call(client, alpha, "post", "users", new_user(alpha.role.pk, alpha.establishment))
    assert response.status_code == 409
    assert response.json()["code"] == "ELEVATION_INTERDITE"
    assert not Membership.objects.filter(local_username="nouveau").exists()


def test_refusal_is_recorded(client, alpha):
    membership = person()
    give(membership, "technicien")
    log_in(client, alpha, membership)
    response = call(client, alpha, "get", "users")
    assert response.status_code == 403
    assert response.json()["code"] == "PERMISSION_REFUSEE"
    log = AuditLog.objects.get(action="access.denied")
    assert log.after == {"permission": "user.view"}


def test_administrator_without_second_factor_is_blocked(client, alpha):
    with tenant_context(user_id=alpha.user.pk):
        UserMfa.objects.all().delete()
    client.force_login(alpha.user)
    response = call(client, alpha, "get", "users")
    assert response.status_code == 403
    assert response.json()["code"] == "MFA_REQUISE"


def test_administrator_cannot_disable_second_factor(alpha):
    from apps.core.services import mfa

    with pytest.raises(Refused):
        mfa.disable(alpha.user)


def test_suspension_cuts_access_at_once(client, alpha):
    membership = director(alpha)
    log_in(client, alpha, membership)
    assert call(client, alpha, "get", "me/context").status_code == 200
    users.set_status(membership, "suspendue")
    assert call(client, alpha, "get", "me/context").status_code == 404


def test_effective_permissions_name_their_role(client, alpha):
    membership = director(alpha)
    client.force_login(alpha.user)
    rows = call(client, alpha, "get", f"users/{membership.pk}/effective-permissions").json()
    row = next(r for r in rows if r["permission"] == "room.edit")
    assert row["role"] == "Directeur"
    assert row["everywhere"] is False
    assert row["establishment_ids"] == [str(alpha.establishment.pk)]
    assert EVERYWHERE not in row["establishment_ids"]


@pytest.mark.parametrize("permission", ["user.reset_password", "user.suspend"])
def test_org_wide_director_cannot_touch_an_administrator(alpha, permission):
    membership = person()
    give(membership, "directeur")
    with pytest.raises(Refused) as error:
        users.manageable(of(membership), alpha.membership.pk, permission)
    assert error.value.detail.code == "ELEVATION_INTERDITE"


def test_org_wide_director_cannot_remove_an_administrator_role(alpha):
    membership = person()
    give(membership, "directeur")
    with pytest.raises(Refused) as error:
        roles.revoke_assignment(alpha.assignment.pk, actor=of(membership))
    assert error.value.detail.code == "ELEVATION_INTERDITE"


def test_user_creation_is_limited_to_its_own_scope(client, alpha, second):
    roles.create_role(actor=None, name="Recruteur", permissions={"user.create": None})
    roles.create_role(actor=None, name="Affecteur", permissions={"role.assign": None})
    membership = person("rh")
    give(membership, "recruteur", alpha.establishment)
    give(membership, "affecteur", second)
    give(membership, "technicien", second)
    log_in(client, alpha, membership)
    body = new_user(role("technicien").pk, second)
    response = call(client, alpha, "post", "users", body)
    assert response.status_code == 409
    assert response.json()["code"] == "PERIMETRE_DEPASSE"


def test_platform_commands_create_establishment_and_user():
    call_command(
        "creer_organisation",
        code="GAMMA",
        nom="Gamma",
        pays="CD",
        fuseau="Africa/Kinshasa",
        devise="USD",
        contact="G",
        email="g@example.test",
        telephone="0",
    )
    call_command("creer_etablissement", organisation="GAMMA", code="H1", nom="Un")
    call_command(
        "creer_utilisateur",
        organisation="GAMMA",
        prenom="A",
        nom="B",
        identifiant="ab",
        role="directeur",
        etablissement=["H1"],
    )
    organisation = identity.find_organisation("GAMMA")
    with tenant_context(organisation_id=organisation.id):
        assignment = RoleAssignment.objects.get()
        assert assignment.scope == "etablissements"
