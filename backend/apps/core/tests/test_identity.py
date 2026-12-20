"""Les deux parcours de création, la connexion et les mots de passe, par l'API."""

import re
from datetime import timedelta

import pyotp
import pytest
from django.core import mail
from django.core.cache import cache
from django.test import Client
from django.utils import timezone

from apps.core.context import tenant_context
from apps.core.errors_identity import Refused
from apps.core.models import (
    AuditLog,
    Invitation,
    Membership,
    Organisation,
    PasswordResetToken,
    User,
    UserMfa,
)
from apps.core.services import accounts

pytestmark = pytest.mark.django_db

PASSWORD = "Une-phrase-de-passe-42"
OTHER = "Autre-phrase-de-passe-43"


@pytest.fixture(autouse=True)
def clean_cache():
    cache.clear()  # Sessions et compteurs de débit.


@pytest.fixture
def alpha(tenants):
    return tenants[0]


@pytest.fixture
def run(django_capture_on_commit_callbacks):
    """Exécute aussi ce qui attend la validation de la transaction (les e-mails)."""

    def call(function, *args, **kwargs):
        with django_capture_on_commit_callbacks(execute=True):
            return function(*args, **kwargs)

    return call


def api(client, method, path, data=None):
    send = getattr(client, method)
    if method == "get":
        return send(f"/api/v1/{path}")
    return send(f"/api/v1/{path}", data=data or {}, content_type="application/json")


def link_token():
    return re.search(r"/(?:invitation|reinitialisation)/(\S+)", mail.outbox[-1].body)[1]


def in_org(tenant):
    return tenant_context(organisation_id=tenant.organisation.id)


def invite(run, tenant, email="marie@example.test"):
    with in_org(tenant):
        membership = run(accounts.invite, email=email, first_name="Marie", last_name="K")
    return membership, link_token()


def accept(client, token, password=PASSWORD):
    return api(client, "post", f"auth/invitations/{token}", {"password": password})


def invited_user(client, run, tenant, email="marie@example.test"):
    membership, token = invite(run, tenant, email)
    assert accept(client, token).status_code == 204
    return membership


def login(client, email="marie@example.test", password=PASSWORD):
    return api(client, "post", "auth/login", {"email": email, "password": password})


def user_of(membership):
    with tenant_context(organisation_id=membership.organisation_id):
        return User.objects.get(pk=membership.user_id)


def update_user(membership, **changes):
    with tenant_context(organisation_id=membership.organisation_id):
        User.objects.filter(pk=membership.user_id).update(**changes)


def test_invitation_path_end_to_end(client, run, alpha):
    membership, token = invite(run, alpha)
    seen = api(client, "get", f"auth/invitations/{token}").json()
    assert seen["organisation"] == "Groupe ALPHA"
    assert seen["needs_password"] is True
    assert accept(client, token).status_code == 204
    # Usage unique.
    assert api(client, "get", f"auth/invitations/{token}").status_code == 404

    assert login(client).json() == {"status": "ok"}
    me = api(client, "get", "me").json()
    assert [o["organisation_name"] for o in me["organisations"]] == ["Groupe ALPHA"]
    with in_org(alpha):
        assert Membership.objects.get(pk=membership.pk).status == "active"


def test_local_account_path_end_to_end(client, alpha):
    with in_org(alpha):
        membership, provisional = accounts.create_local_account(
            username="J.Martin", first_name="Jean", last_name="Martin"
        )
    credentials = {"organisation_code": "alpha", "username": "j.martin", "password": provisional}
    response = api(client, "post", "auth/login", credentials)
    assert response.json() == {"status": "password_change_required"}
    # Rien d'autre n'est accessible avant le changement.
    header = {"X-Organisation-Id": str(alpha.organisation.id)}
    blocked = client.get("/api/v1/organisation", headers=header)
    assert blocked.json()["code"] == "MOT_DE_PASSE_A_CHANGER"
    assert api(client, "patch", "me", {"first_name": "X"}).status_code == 403

    change = {"current_password": provisional, "password": PASSWORD}
    assert api(client, "post", "auth/password/change", change).status_code == 204
    assert client.get("/api/v1/organisation", headers=header).status_code == 200
    with in_org(alpha):
        assert Membership.objects.get(pk=membership.pk).status == "active"


def test_expired_provisional_password_is_refused(client, alpha):
    with in_org(alpha):
        membership, provisional = accounts.create_local_account(
            username="paul", first_name="Paul", last_name="N"
        )
    update_user(membership, provisional_expires_at=timezone.now() - timedelta(seconds=1))
    data = {"organisation_code": "ALPHA", "username": "paul", "password": provisional}
    assert api(client, "post", "auth/login", data).status_code == 400


def test_local_username_is_unique_per_organisation_only(tenants):
    for tenant in tenants:
        with in_org(tenant):
            accounts.create_local_account(username="paul", first_name="P", last_name="N")
    with in_org(tenants[0]), pytest.raises(Refused):
        accounts.create_local_account(username="PAUL", first_name="P", last_name="N")


def test_existing_identity_keeps_password_when_invited_elsewhere(client, run, tenants):
    alpha, beta = tenants
    invited_user(client, run, alpha)
    _, token = invite(run, beta)
    assert api(client, "get", f"auth/invitations/{token}").json()["needs_password"] is False
    assert accept(client, token, OTHER).status_code == 204
    assert login(client, password=OTHER).status_code == 400
    assert login(client).status_code == 200
    assert len(api(client, "get", "me").json()["organisations"]) == 2


def test_expired_or_replaced_invitation_is_refused(client, run, alpha):
    membership, first = invite(run, alpha)
    with in_org(alpha):
        run(accounts.resend_invitation, membership.pk)
        second = link_token()
        Invitation.objects.filter(used_at=None).update(expires_at=timezone.now())
    for token in (first, second, "inconnu"):
        assert api(client, "get", f"auth/invitations/{token}").status_code == 404


def test_weak_password_is_refused(client, run, alpha):
    _, token = invite(run, alpha)
    response = accept(client, token, "court")
    assert response.status_code == 400
    assert "password" in response.json()["fields"]


def test_user_limit(alpha):
    with in_org(alpha):
        Organisation.objects.filter(pk=alpha.organisation.pk).update(max_users=1)
        with pytest.raises(Refused):
            accounts.create_local_account(username="x", first_name="X", last_name="Y")


def test_unknown_and_wrong_password_look_the_same(client, run, alpha):
    invited_user(client, run, alpha)
    wrong = login(client, password="faux").json()
    unknown = login(client, email="personne@example.test").json()
    for body in (wrong, unknown):
        body.pop("correlation_id")
    assert wrong == unknown


def test_five_failures_lock_the_account(client, run, alpha):
    membership = invited_user(client, run, alpha)
    for _ in range(5):
        assert login(client, password="faux").status_code == 400
    assert login(client).status_code == 400
    assert user_of(membership).locked_until > timezone.now()
    update_user(membership, locked_until=timezone.now())
    assert login(client).status_code == 200


def test_public_routes_are_rate_limited(client):
    statuses = [login(client).status_code for _ in range(21)]
    assert statuses[-1] == 429


def test_login_requires_csrf(tenants):
    strict = Client(enforce_csrf_checks=True)
    assert login(strict).status_code == 403
    api(strict, "get", "auth/csrf")
    response = strict.post(
        "/api/v1/auth/login",
        data={"email": "a@b.test", "password": "x"},
        content_type="application/json",
        headers={"X-CSRFToken": strict.cookies["csrftoken"].value},
    )
    assert response.json()["code"] == "IDENTIFIANTS_INVALIDES"


def test_password_reset_closes_other_sessions(client, run, alpha):
    invited_user(client, run, alpha)
    other = Client()
    assert login(other).status_code == 200

    run(api, client, "post", "auth/password/forgot", {"email": "MARIE@example.test"})
    data = {"token": link_token(), "password": OTHER}
    assert api(client, "post", "auth/password/reset", data).status_code == 204
    assert api(client, "post", "auth/password/reset", data).status_code == 404
    assert api(other, "get", "me").status_code == 403
    assert login(client, password=OTHER).status_code == 200


def test_forgot_password_does_not_reveal_accounts(client, run, alpha):
    response = run(api, client, "post", "auth/password/forgot", {"email": "x@example.test"})
    assert response.status_code == 204
    assert mail.outbox == []


def test_expired_reset_link(client, run, alpha):
    membership = invited_user(client, run, alpha)
    run(api, client, "post", "auth/password/forgot", {"email": "marie@example.test"})
    with tenant_context(user_id=membership.user_id):
        PasswordResetToken.objects.update(expires_at=timezone.now())
    data = {"token": link_token(), "password": OTHER}
    assert api(client, "post", "auth/password/reset", data).status_code == 404


def next_code(secret, steps=1):
    totp = pyotp.TOTP(secret)
    return totp.at(timezone.now() + timedelta(seconds=steps * totp.interval))


def test_two_factor_setup_login_and_recovery(client, run, alpha):
    membership = invited_user(client, run, alpha)
    login(client)
    assert api(client, "post", "me/mfa", {"password": "faux"}).status_code == 400
    secret = api(client, "post", "me/mfa", {"password": PASSWORD}).json()["secret"]
    first = next_code(secret, 0)
    codes = api(client, "post", "me/mfa", {"code": first}).json()["recovery_codes"]
    with tenant_context(user_id=membership.user_id):
        stored = UserMfa.objects.get()
        assert secret not in stored.secret
        assert codes[0] not in stored.recovery_hashes

    api(client, "post", "auth/logout")
    assert login(client).json() == {"status": "mfa_required"}
    assert api(client, "get", "me").status_code == 403
    # Le code qui a servi à l'activation n'est pas rejouable.
    assert api(client, "post", "auth/mfa/verify", {"code": first}).status_code == 400
    assert api(client, "post", "auth/mfa/verify", {"code": next_code(secret)}).status_code == 200

    for expected in (200, 400):  # Un code de secours ne sert qu'une fois.
        api(client, "post", "auth/logout")
        login(client)
        assert api(client, "post", "auth/mfa/verify", {"code": codes[0]}).status_code == expected


def test_second_factor_without_password_step_is_refused(client):
    assert api(client, "post", "auth/mfa/verify", {"code": "123456"}).status_code == 400


def test_local_password_reset_stays_inside_the_organisation(tenants):
    alpha, beta = tenants
    with in_org(alpha):
        membership, first = accounts.create_local_account(
            username="paul", first_name="P", last_name="N"
        )
        assert accounts.reset_local_password(membership.pk) != first
    with in_org(beta), pytest.raises(Membership.DoesNotExist):
        accounts.reset_local_password(membership.pk)


def test_identity_events_are_audited(client, run, alpha):
    invited_user(client, run, alpha)
    with in_org(alpha):
        actions = set(AuditLog.objects.values_list("action", flat=True))
    assert {"membership.invite", "membership.accept"} <= actions
