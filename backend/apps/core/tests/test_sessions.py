"""Sessions : suivi, révocation, délai et tentatives par organisation (E08, 3.9, 12.2)."""

import time

import pytest
from django.test import Client
from django.utils import timezone

from apps.core import realtime
from apps.core.context import tenant_context
from apps.core.models import AuditLog, Membership, OutboxEvent, Role, User, UserSession
from apps.core.services import accounts, identity, parameters, roles, sessions

pytestmark = pytest.mark.django_db


def logged_in(user):
    client = Client()
    client.force_login(user)
    assert client.get("/api/v1/me").status_code == 200  # Première requête : session suivie.
    return client


def org(tenant):
    return {"X-Organisation-Id": str(tenant.organisation.id)}


def member(tenant, name="paul", role="technicien"):
    with tenant_context(organisation_id=tenant.organisation.id):
        membership, _ = accounts.create_local_account(username=name, first_name=name, last_name="T")
        Membership.objects.filter(pk=membership.pk).update(status="active")
        roles.assign(
            actor=None,
            membership_id=membership.pk,
            role_id=Role.objects.get(code=role).pk,
            scope="organisation",
        )
    with tenant_context(user_id=membership.user_id):
        user = User.objects.get(pk=membership.user_id)
        User.objects.filter(pk=user.pk).update(must_change_password=False)
        user.refresh_from_db()
    return membership, user


def test_each_device_is_listed_and_can_be_closed(tenants):
    alpha = tenants[0]
    laptop, phone = logged_in(alpha.user), logged_in(alpha.user)
    rows = laptop.get("/api/v1/me/sessions").json()
    assert len(rows) == 2
    assert sum(row["current"] for row in rows) == 1
    other = next(row["id"] for row in rows if not row["current"])
    assert laptop.delete(f"/api/v1/me/sessions/{other}").status_code == 204
    assert phone.get("/api/v1/me").status_code == 403
    assert laptop.get("/api/v1/me").status_code == 200
    with tenant_context(organisation_id=alpha.organisation.id):
        assert OutboxEvent.objects.filter(kind="session.revoked").exists()


def test_someone_else_s_session_is_not_found(tenants):
    alpha, beta = tenants
    logged_in(beta.user)
    with tenant_context(user_id=beta.user.pk):
        foreign = UserSession.objects.get(user=beta.user).pk
    client = logged_in(alpha.user)
    assert client.delete(f"/api/v1/me/sessions/{foreign}").status_code == 404
    assert logged_in(beta.user).get("/api/v1/me").status_code == 200


def test_logout_closes_the_tracked_session(tenants):
    client = logged_in(tenants[0].user)
    client.post("/api/v1/auth/logout")
    with tenant_context(user_id=tenants[0].user.pk):
        assert not UserSession.objects.filter(revoked_at=None).exists()


def test_administrator_closes_a_member_s_sessions(tenants):
    alpha = tenants[0]
    membership, user = member(alpha)
    device = logged_in(user)
    admin = logged_in(alpha.user)
    listed = admin.get(f"/api/v1/users/{membership.pk}/sessions", headers=org(alpha)).json()
    assert len(listed) == 1
    revoked = admin.post(f"/api/v1/users/{membership.pk}/sessions/revoke", headers=org(alpha))
    assert revoked.json() == {"revoked": 1}
    assert device.get("/api/v1/me").status_code == 403
    with tenant_context(organisation_id=alpha.organisation.id):
        log = AuditLog.objects.filter(action="session.revoke").latest("created_at")
        assert (log.before, log.after) == ({"revoked": False}, {"revoked": True})


def test_closing_sessions_requires_the_permission(tenants):
    alpha = tenants[0]
    membership, user = member(alpha, "dora", "directeur")
    client = logged_in(user)
    response = client.post(
        f"/api/v1/users/{alpha.membership.pk}/sessions/revoke", headers=org(alpha)
    )
    assert response.json()["code"] == "PERMISSION_REFUSEE"


def test_organisation_inactivity_timeout(tenants):
    alpha = tenants[0]
    with tenant_context(organisation_id=alpha.organisation.id):
        parameters.update("organisation", values={"security.session_timeout_minutes": 10})
    client = logged_in(alpha.user)
    assert client.get("/api/v1/organisation", headers=org(alpha)).status_code == 200
    session = client.session
    session["last_activity"] = time.time() - 11 * 60
    session.save()
    response = client.get("/api/v1/organisation", headers=org(alpha))
    assert (response.status_code, response.json()["code"]) == (401, "SESSION_EXPIREE")
    assert client.get("/api/v1/me").status_code == 403


def test_organisation_lowers_the_login_attempts(tenants):
    alpha = tenants[0]
    with tenant_context(organisation_id=alpha.organisation.id):
        parameters.update("organisation", values={"security.max_login_attempts": 3})
    for _ in range(3):
        identity.register_failure(alpha.user)
    with tenant_context(user_id=alpha.user.pk):
        alpha.user.refresh_from_db()
    assert identity.is_locked(alpha.user)
    assert alpha.user.locked_until > timezone.now()


def test_live_connection_refuses_a_closed_session(tenants):
    alpha = tenants[0]
    client = logged_in(alpha.user)
    key = client.session.session_key
    assert realtime.authorise(alpha.user, alpha.organisation.id, key)
    with tenant_context(user_id=alpha.user.pk):
        sessions.revoke(alpha.user.pk)
    assert realtime.authorise(alpha.user, alpha.organisation.id, key) is None
