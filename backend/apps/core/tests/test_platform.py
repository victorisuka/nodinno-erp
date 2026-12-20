"""Console plateforme et accès support (spécifications 4.4, 10.1 et 12.7)."""

from datetime import date, timedelta

import pytest
from django.db import connection
from django.urls import get_resolver
from django.utils import timezone

from apps.core import catalogue
from apps.core.context import platform_context, tenant_context
from apps.core.models import (
    AuditLog,
    Establishment,
    LegalEntity,
    Membership,
    Notification,
    Organisation,
    OutboxEvent,
    PlatformSetting,
    PlatformStaffPermission,
    RoleAssignment,
    SupportAccess,
    User,
    UserMfa,
)
from apps.core.platform_views import PlatformAPIView
from apps.core.services import modules, parameters, platform
from apps.core.tests.test_cross_access import walk

pytestmark = pytest.mark.django_db
BASE = "/api/v1/platform/"


def make_staff(codes=None, *, mfa=True, email="staff@nodinno.test"):
    with platform_context(None):
        user, _ = platform.create_staff(
            email=email,
            first_name="Sam",
            last_name="Staff",
            permissions=list(catalogue.PLATFORM_PERMISSIONS) if codes is None else codes,
        )
    with tenant_context(user_id=user.pk):
        User.objects.filter(pk=user.pk).update(must_change_password=False)
        if mfa:
            UserMfa.objects.create(user=user, secret="x", confirmed_at=timezone.now())
    return user


@pytest.fixture
def staff(tenants):
    return make_staff()


@pytest.fixture
def console(client, staff):
    client.force_login(staff)
    return client


def call(client, method, path, data=None, organisation=None):
    headers = {"X-Organisation-Id": str(organisation)} if organisation else {}
    extra = {} if method == "get" else {"data": data or {}, "content_type": "application/json"}
    return getattr(client, method)(
        path if path.startswith("/") else BASE + path, headers=headers, **extra
    )


def platform_patterns():
    return [p for p in walk(get_resolver().url_patterns) if str(p.name).startswith("platform-")]


def test_every_console_route_is_declared():
    patterns = platform_patterns()
    assert len(patterns) == 15
    for pattern in patterns:
        view = pattern.callback.view_class
        assert issubclass(view, PlatformAPIView), pattern
        implemented = {m.upper() for m in view.http_method_names if hasattr(view, m)}
        assert implemented - {"OPTIONS", "HEAD"} == set(view.required), pattern
        for code in view.required.values():
            assert code is None or code in catalogue.PLATFORM_PERMISSIONS, code


def test_the_console_does_not_exist_for_clients(client, tenants):
    client.force_login(tenants[0].user)
    for pattern in platform_patterns():
        route = str(pattern.pattern).replace("<uuid:pk>", str(tenants[0].organisation.id))
        response = client.get(BASE + route)
        assert response.status_code in (404, 405), route
        if response.status_code == 404:
            assert response.json()["code"] == "INTROUVABLE"


def test_staff_needs_second_factor_and_permission(client, tenants):
    weak = make_staff([], mfa=False, email="weak@nodinno.test")
    client.force_login(weak)
    assert call(client, "get", "organisations").json()["code"] == "MFA_REQUISE"
    limited = make_staff(["platform_audit.view"], email="limited@nodinno.test")
    client.force_login(limited)
    response = call(client, "get", "organisations")
    assert response.json()["code"] == "PERMISSION_REFUSEE"
    with platform_context(None):
        denied = AuditLog.objects.filter(action="access.denied", organisation=None)
        assert denied.filter(actor=limited).exists()


def test_create_an_organisation_with_its_first_administrator(console):
    body = {
        "code": "gamma",
        "name": "Groupe Gamma",
        "country": "CD",
        "timezone": "Africa/Kinshasa",
        "base_currency": "USD",
        "contact_name": "C",
        "contact_email": "c@gamma.test",
        "contact_phone": "0",
        "max_establishments": 3,
        "admin": {"email": "admin@gamma.test", "first_name": "Ana", "last_name": "Gamma"},
        "modules": ["pms", "demo"],
    }
    created = call(console, "post", "organisations", body)
    assert created.status_code == 201, created.content
    data = created.json()
    assert (data["code"], data["status"], data["modules"]) == (
        "GAMMA",
        "en_preparation",
        ["demo", "pms"],
    )
    with tenant_context(organisation_id=data["id"]):
        membership = Membership.objects.get()
        assert membership.status == "invitee"
        assert RoleAssignment.objects.get(membership=membership).role.code == catalogue.ADMIN
        # Le client ne voit pas l'audit de la plateforme.
        assert not AuditLog.objects.filter(organisation=None).exists()
    listed = {o["code"]: o for o in call(console, "get", "organisations").json()}
    assert set(listed) == {"ALPHA", "BETA", "GAMMA"}
    assert listed["ALPHA"]["establishments"] == 1


def test_suspension_blocks_the_client_and_is_announced(console, tenants, staff):
    from django.test import Client

    alpha = tenants[0]
    client = Client()  # Une session distincte de celle du personnel.
    response = call(console, "post", f"organisations/{alpha.organisation.id}/suspend")
    assert response.json()["status"] == "suspendue"
    with tenant_context(organisation_id=alpha.organisation.id):
        assert OutboxEvent.objects.filter(kind="organisation.suspended").exists()
        assert AuditLog.objects.filter(action="platform.organisation.suspend").exists()
    client.force_login(alpha.user)
    blocked = call(client, "get", "/api/v1/organisation", organisation=alpha.organisation.id)
    assert blocked.json()["code"] == "ORGANISATION_SUSPENDUE"
    call(console, "post", f"organisations/{alpha.organisation.id}/reactivate")
    assert (
        call(client, "get", "/api/v1/organisation", organisation=alpha.organisation.id).status_code
        == 200
    )


def test_closing_a_subscription_leaves_a_read_only_grace(console, tenants):
    alpha = tenants[0]
    path = f"organisations/{alpha.organisation.id}/subscriptions"
    call(console, "put", path, [{"module": "pms", "starts_on": "2020-01-01"}])
    with tenant_context(organisation_id=alpha.organisation.id):
        assert (
            modules.situation(fresh=True).state(alpha.establishment.pk, "demo") == "lecture_seule"
        )
    rows = {r["module"]: r for r in call(console, "get", path).json()}
    assert rows["pms"]["subscribed"] and not rows["demo"]["subscribed"]


def test_platform_flag_opens_no_business_table(staff, tenants):
    with platform_context(staff.pk):
        assert Organisation.objects.count() == 2
        assert Establishment.unscoped.count() == 0
        assert LegalEntity.unscoped.count() == 0
    assert Organisation.objects.count() == 0  # Drapeau retiré, aucune organisation visible.


def test_a_console_request_leaves_no_flag_behind(console):
    call(console, "get", "organisations")
    with connection.cursor() as cursor:
        cursor.execute("SELECT current_setting('app.platform', true)")
        assert cursor.fetchone()[0] in ("", None)


# Accès support.


def request_support(console, tenant, level="lecture"):
    body = {"reason": "Aide demandée par téléphone", "level": level, "duration_hours": 2}
    response = call(console, "post", f"organisations/{tenant.organisation.id}/support-access", body)
    assert response.status_code == 201
    return response.json()["id"]


def test_support_needs_the_client_s_consent(console, client, tenants, staff):
    alpha = tenants[0]
    access_id = request_support(console, alpha)
    with tenant_context(organisation_id=alpha.organisation.id):
        assert Notification.objects.filter(kind="support.requested").exists()
    organisation = "/api/v1/organisation"
    assert call(console, "get", organisation, organisation=alpha.organisation.id).status_code == 404

    client.force_login(alpha.user)
    granted = call(
        client,
        "post",
        f"/api/v1/support-access/{access_id}/grant",
        organisation=alpha.organisation.id,
    )
    assert granted.json()["active"] is True

    console.force_login(staff)
    assert call(console, "get", organisation, organisation=alpha.organisation.id).status_code == 200
    context = call(console, "get", "/api/v1/me/context", organisation=alpha.organisation.id).json()
    assert context["support"]["level"] == "lecture"
    me = call(console, "get", "/api/v1/me").json()
    assert me["organisations"] == [
        {
            "organisation_id": str(alpha.organisation.id),
            "organisation_name": "Groupe ALPHA",
            "via_support": True,
        }
    ]
    refused = call(
        console, "patch", organisation, {"name": "x"}, organisation=alpha.organisation.id
    )
    assert refused.json()["code"] == "SUPPORT_LECTURE_SEULE"
    # Le technicien ne peut pas s'accorder un accès.
    other = call(
        console,
        "post",
        f"/api/v1/support-access/{access_id}/grant",
        organisation=alpha.organisation.id,
    )
    assert other.status_code == 403
    assert (
        call(console, "get", organisation, organisation=tenants[1].organisation.id).status_code
        == 404
    )

    client.force_login(alpha.user)
    call(
        client,
        "post",
        f"/api/v1/support-access/{access_id}/revoke",
        organisation=alpha.organisation.id,
    )
    console.force_login(staff)
    assert call(console, "get", organisation, organisation=alpha.organisation.id).status_code == 404


def test_support_actions_name_the_technician_in_the_audit(console, client, tenants, staff):
    alpha = tenants[0]
    access_id = request_support(console, alpha, level="ecriture")
    client.force_login(alpha.user)
    call(
        client,
        "post",
        f"/api/v1/support-access/{access_id}/grant",
        organisation=alpha.organisation.id,
    )
    console.force_login(staff)
    response = call(
        console,
        "patch",
        "/api/v1/organisation",
        {"name": "Groupe Alpha corrigé"},
        organisation=alpha.organisation.id,
    )
    assert response.status_code == 200, response.content
    with tenant_context(organisation_id=alpha.organisation.id):
        log = AuditLog.objects.get(action="organisation.edit")
        assert (log.actor_id, str(log.support_access_id)) == (staff.pk, access_id)
        assert log.before == {"name": "Groupe ALPHA"}
    client.force_login(alpha.user)
    rows = call(
        client,
        "get",
        "/api/v1/audit-logs?action=organisation.edit",
        organisation=alpha.organisation.id,
    )
    assert rows.json()["results"][0]["actor"] == "Équipe Nodinno (accès support)"


def test_expired_support_gives_nothing(console, client, tenants, staff):
    alpha = tenants[0]
    access_id = request_support(console, alpha)
    with tenant_context(organisation_id=alpha.organisation.id):
        SupportAccess.objects.filter(pk=access_id).update(
            status="accordee",
            granted_at=timezone.now() - timedelta(hours=3),
            ends_at=timezone.now() - timedelta(hours=1),
        )
    assert (
        call(console, "get", "/api/v1/organisation", organisation=alpha.organisation.id).status_code
        == 404
    )


# Personnel, identités, paramètres.


def test_staff_management_keeps_a_manager(console, staff):
    created = call(
        console,
        "post",
        "staff",
        {
            "email": "new@nodinno.test",
            "first_name": "N",
            "last_name": "S",
            "permissions": ["platform_organisation.view"],
        },
    )
    assert created.status_code == 201 and created.json()["provisional_password"]
    response = call(console, "patch", f"staff/{staff.pk}", {"permissions": []})
    assert response.status_code == 409
    with platform_context(staff.pk):
        assert PlatformStaffPermission.objects.filter(
            user=staff, code="platform_staff.manage"
        ).exists()


def test_disabling_an_identity_closes_its_access_everywhere(console, client, tenants, staff):
    alpha = tenants[0]
    assert call(console, "post", f"users/{staff.pk}/disable").status_code == 409
    assert call(console, "post", f"users/{alpha.user.pk}/disable").status_code == 204
    with tenant_context(organisation_id=alpha.organisation.id):
        assert OutboxEvent.objects.filter(kind="session.revoked").exists()
    client.force_login(alpha.user)
    assert client.get("/api/v1/me").status_code == 403


def test_platform_settings_apply_to_clients(console, tenants):
    response = call(
        console, "patch", "settings", {"values": {"security.session_timeout_minutes": 20}}
    )
    assert response.status_code == 200
    assert PlatformSetting.objects.get(key="security.session_timeout_minutes").value == 20
    with tenant_context(organisation_id=tenants[0].organisation.id):
        assert parameters.get("security.session_timeout_minutes") == 20


def test_health_and_catalogue_are_open_to_all_staff(client, tenants):
    client.force_login(make_staff([], email="any@nodinno.test"))
    assert call(client, "get", "health").json()["database"] == "ok"
    codes = [m["code"] for m in call(client, "get", "modules").json()]
    assert "purchasing" in codes and date.today()
