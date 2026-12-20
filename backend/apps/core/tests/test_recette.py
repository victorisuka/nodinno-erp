"""Recette du CORE : critères 15.2 et contrôles de sécurité (lot 6).

Chaque critère 15.2 renvoie au test qui le prouve. Le test d'inventaire ci-dessous échoue si
l'un d'eux disparaît ou change de nom. La restauration d'une sauvegarde se vérifie par
`infra/backup/verifier_sauvegarde.py`, hors de la suite (il faut pg_dump et une base vierge).
"""

import importlib
from datetime import date

import pytest
from django.conf import settings
from django.test import Client, override_settings
from django.utils import timezone

from apps.core import catalogue, realtime
from apps.core.context import platform_context, tenant_context
from apps.core.models import AuditLog, Membership, Organisation, Role, User
from apps.core.services import (
    accounts,
    establishments,
    legal_entities,
    modules,
    parameters,
    roles,
    sequences,
    sessions,
    support,
    users,
)

CRITERIA = {
    "Un utilisateur de l'organisation A reçoit 404 sur chaque objet de l'organisation B": [
        "test_cross_access.test_foreign_object_is_not_found",
        "test_cross_access.test_foreign_organisation_header_is_not_found",
    ],
    "Une requête SQL sans contexte ne renvoie aucune ligne cliente": [
        "test_isolation.test_raw_query_without_context_returns_nothing",
        "test_isolation.test_orm_without_context_returns_nothing",
    ],
    "Une personne avec deux rôles sur deux établissements n'a que les droits prévus": [
        "test_rights.test_rights_differ_per_establishment",
    ],
    "Un Directeur ne peut pas attribuer Administrateur Organisation": [
        "test_rights.test_director_cannot_exceed_own_rights",
        "test_rights.test_refused_assignment_creates_no_user",
    ],
    "Le dernier administrateur d'une organisation ne peut pas être suspendu": [
        "test_rights.test_last_administrator_is_kept",
    ],
    "Un module inactif disparaît des menus et son API renvoie MODULE_INACTIF": [
        "test_establishments.test_fictitious_module_deactivates_and_finds_its_data_again",
    ],
    "Purchasing ne s'active pas sans Inventory": [
        "test_establishments.test_purchasing_needs_inventory",
    ],
    "Une suspension déconnecte les écrans ouverts en moins de 5 secondes": [
        "test_live.test_rights_change_reaches_an_open_screen_within_five_seconds",
        "test_recette.test_suspended_organisation_or_disabled_identity_loses_live_access",
    ],
    "Un compte local change son mot de passe provisoire à la première connexion": [
        "test_identity.test_local_account_path_end_to_end",
    ],
    "Toute action sensible apparaît dans l'audit avec l'avant et l'après": [
        "test_recette.test_every_sensitive_action_is_audited_with_before_and_after",
    ],
}


def test_every_criterion_has_its_proof():
    assert len(CRITERIA) == 10  # Le onzième, la sauvegarde, est vérifié par script.
    for proofs in CRITERIA.values():
        for proof in proofs:
            module_name, test_name = proof.split(".")
            module = importlib.import_module(f"apps.core.tests.{module_name}")
            assert callable(getattr(module, test_name, None)), proof


# Actions sensibles (RG-PER-06).

# Pour chaque permission sensible, l'action d'audit qui la trace. None : pas encore d'écran ni
# d'API (sessions, lot ultérieur) ; la liste se vérifie pour qu'aucune ne soit oubliée.
SENSITIVE_ACTIONS = {
    "organisation.edit": "organisation.edit",
    "legal_entity.edit": "legal_entity.edit",
    "legal_entity.archive": "legal_entity.archive",
    "establishment.close": "establishment.close",
    "establishment.suspend": "establishment.suspend",
    "module.activate": "module.activate",
    "module.deactivate": "module.deactivate",
    "user.suspend": "membership.status",
    "user.reset_password": "user.password_provisional",
    "role.create": "role.create",
    "role.edit": "role.edit",
    "role.archive": "role.archive",
    "role.assign": "role.assign",
    "organisation_setting.edit": "setting.edit",
    "setting.edit": "setting.edit",
    "sequence.edit": "sequence.edit",
    "audit.export": "audit.export",
    "session.revoke": "session.revoke",
    "support_access.grant": "support_access.grant",
    "support_access.revoke": "support_access.revoke",
}
# Une création n'a pas d'« avant », un export ou une affectation n'ont rien à comparer.
AFTER_ONLY = {"role.create", "role.assign", "audit.export"}


def test_sensitive_list_matches_the_catalogue():
    sensitive = {c for c, p in catalogue.PERMISSIONS.items() if p.sensitive and p.module == "core"}
    assert sensitive == set(SENSITIVE_ACTIONS)


@pytest.mark.django_db
def test_every_sensitive_action_is_audited_with_before_and_after(tenants, client):
    alpha = tenants[0]
    client.force_login(alpha.user)
    headers = {"X-Organisation-Id": str(alpha.organisation.id)}
    client.patch(
        "/api/v1/organisation",
        {"name": "Nouveau nom"},
        content_type="application/json",
        headers=headers,
    )
    client.post("/api/v1/audit-logs/exports", headers=headers)
    with tenant_context(organisation_id=alpha.organisation.id, user_id=alpha.user.pk):
        hotel = alpha.establishment
        legal_entities.update_legal_entity(alpha.entity.pk, expected_version=1, legal_form="SA")
        free = legal_entities.create_legal_entity(
            legal_name="Libre",
            legal_form="SA",
            legal_identifiers=[{"type": "R", "value": "1"}],
            head_office_address="Rue",
            accounting_currency="USD",
        )
        legal_entities.archive_legal_entity(free.pk, expected_version=1)
        modules.read_only(hotel.pk, "demo")
        modules.deactivate(hotel.pk, "demo")
        modules.activate(hotel.pk, "demo")
        membership, _ = accounts.create_local_account(username="r", first_name="R", last_name="R")
        Membership.objects.filter(pk=membership.pk).update(status="active")
        roles.assign(
            actor=None,
            membership_id=membership.pk,
            role_id=Role.objects.get(code="technicien").pk,
            scope="organisation",
        )
        users.set_status(Membership.objects.get(pk=membership.pk), "suspendue")
        accounts.reset_local_password(membership.pk)
        role = roles.create_role(actor=None, name="Essai", permissions={"room.view": None})
        roles.update_role(role.pk, actor=None, name="Essai", permissions={"room.edit": None})
        roles.archive_role(role.pk, actor=None)
        parameters.update("organisation", values={"locale.date_format": "YYYY-MM-DD"})
        parameters.update(
            "etablissement", values={"locale.date_format": "DD/MM/YYYY"}, establishment=hotel
        )
        sequences.update(hotel, "demo_note", pattern="N-{N}", padding=3)
        access = _support_request(alpha)
        support.grant(access.pk)
        support.revoke(access.pk)
        from apps.core.models import UserSession

        UserSession.objects.create(user=alpha.user, key_hash="x" * 64, last_seen_at=timezone.now())
        sessions.revoke(alpha.user.pk)
        establishments.suspend(hotel.pk)
        establishments.close(hotel.pk)

        for code, action in SENSITIVE_ACTIONS.items():
            if action is None:
                continue
            rows = AuditLog.objects.filter(action=action)
            assert rows.exists(), code
            row = rows.latest("created_at")
            assert row.after is not None, code
            if code not in AFTER_ONLY:
                assert row.before is not None, code


def _support_request(tenant):
    from apps.core.models import SupportAccess

    return SupportAccess.objects.create(requested_by=tenant.user, reason="r", level="lecture")


@pytest.mark.django_db
def test_suspended_organisation_or_disabled_identity_loses_live_access(tenants):
    alpha = tenants[0]
    assert realtime.authorise(alpha.user, alpha.organisation.id) == str(alpha.membership.pk)
    with platform_context(None):
        Organisation.objects.filter(pk=alpha.organisation.id).update(status="suspendue")
    assert realtime.authorise(alpha.user, alpha.organisation.id) is None
    with platform_context(None):
        Organisation.objects.filter(pk=alpha.organisation.id).update(status="active")
        User.objects.filter(pk=alpha.user.pk).update(status="desactive")
    assert realtime._fresh(alpha.user) is None


# Sécurité.


@pytest.mark.django_db
def test_writes_require_the_csrf_token(tenants):
    alpha = tenants[0]
    client = Client(enforce_csrf_checks=True)
    client.force_login(alpha.user)
    response = client.patch(
        "/api/v1/organisation",
        {"name": "x"},
        content_type="application/json",
        headers={"X-Organisation-Id": str(alpha.organisation.id)},
    )
    assert response.status_code == 403


@override_settings(DEBUG=False)
def test_production_settings_are_hardened():
    # Lus au chargement : on vérifie les valeurs dérivées de DEBUG dans le module.
    module = importlib.import_module("config.settings")
    assert settings.SESSION_COOKIE_HTTPONLY
    assert settings.SESSION_COOKIE_SAMESITE == "Lax"
    assert settings.X_FRAME_OPTIONS == "DENY"
    assert settings.SECURE_CONTENT_TYPE_NOSNIFF
    source = open(module.__file__, encoding="utf-8").read()
    for flag in (
        "SESSION_COOKIE_SECURE = not DEBUG",
        "CSRF_COOKIE_SECURE = not DEBUG",
        "SECURE_SSL_REDIRECT = not DEBUG",
        "SECURE_HSTS_SECONDS = 0 if DEBUG",
    ):
        assert flag in source, flag


@pytest.mark.django_db
def test_responses_forbid_framing_and_sniffing(client, tenants):
    response = client.get("/api/v1/health/")
    assert response["X-Frame-Options"] == "DENY"
    assert response["X-Content-Type-Options"] == "nosniff"


@pytest.mark.django_db
def test_error_responses_reveal_no_internal_detail(client, tenants):
    client.force_login(tenants[0].user)
    response = client.get(
        "/api/v1/establishments/00000000-0000-0000-0000-000000000000",
        headers={"X-Organisation-Id": str(tenants[0].organisation.id)},
    )
    assert response.status_code == 404
    assert set(response.json()) == {"code", "message", "correlation_id"}
    assert date.today()
