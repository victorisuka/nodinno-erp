"""Accès croisé par l'API (RG-TEN-01 à RG-TEN-05)."""

from datetime import timedelta
from uuid import uuid4

import pytest
from django.urls import URLPattern, get_resolver, reverse
from django.utils import timezone

from apps.core.context import current, tenant_context
from apps.core.models import Membership, Organisation, User
from apps.core.tenant import TenantAPIView

# Toute nouvelle route cliente s'inscrit ici : sinon le test d'inventaire échoue (RG-TEN-05).
# Valeur : l'attribut du client qui fournit l'identifiant de l'URL, ou None.
CLIENT_ROUTES = {"organisation": None, "legal-entity-list": None, "legal-entity-detail": "entity"}
# Routes sans organisation : publiques, ou limitées à la personne connectée (test_identity.py).
IDENTITY_ROUTES = {
    "auth-csrf",
    "auth-login",
    "auth-mfa-verify",
    "auth-logout",
    "auth-password-forgot",
    "auth-password-reset",
    "auth-password-change",
    "auth-invitation",
    "me",
    "me-mfa",
}
# None : schéma OpenAPI, exposé en debug seulement.
PUBLIC_ROUTES = IDENTITY_ROUTES | {"health", None}


def url_for(name, tenant):
    attribute = CLIENT_ROUTES[name]
    return reverse(name, args=[getattr(tenant, attribute).id] if attribute else [])


def get(client, url, organisation_id):
    return client.get(url, headers={"X-Organisation-Id": str(organisation_id)})


def walk(patterns):
    for pattern in patterns:
        if isinstance(pattern, URLPattern):
            yield pattern
        else:
            yield from walk(pattern.url_patterns)


def test_every_route_is_declared():
    for pattern in walk(get_resolver().url_patterns):
        if pattern.name in PUBLIC_ROUTES:
            continue
        assert pattern.name in CLIENT_ROUTES, f"Route sans test d'accès croisé : {pattern}"
        assert issubclass(pattern.callback.view_class, TenantAPIView), pattern


@pytest.mark.django_db
@pytest.mark.parametrize("name", CLIENT_ROUTES)
def test_own_data_only(client, tenants, name):
    alpha, beta = tenants
    client.force_login(alpha.user)
    response = get(client, url_for(name, alpha), alpha.organisation.id)
    assert response.status_code == 200
    body = response.content.decode()
    assert "ALPHA" in body
    assert "BETA" not in body
    assert current().organisation_id is None


@pytest.mark.django_db
@pytest.mark.parametrize("name", CLIENT_ROUTES)
def test_foreign_organisation_header_is_not_found(client, tenants, name):
    alpha, beta = tenants
    client.force_login(alpha.user)
    response = get(client, url_for(name, beta), beta.organisation.id)
    assert response.status_code == 404
    assert response.json()["code"] == "INTROUVABLE"


@pytest.mark.django_db
@pytest.mark.parametrize("name", [n for n, attribute in CLIENT_ROUTES.items() if attribute])
def test_foreign_object_is_not_found(client, tenants, name):
    alpha, beta = tenants
    client.force_login(alpha.user)
    response = get(client, url_for(name, beta), alpha.organisation.id)
    assert response.status_code == 404
    assert response.json()["code"] == "INTROUVABLE"


@pytest.mark.django_db
@pytest.mark.parametrize("header", [None, "n-importe-quoi", str(uuid4())])
def test_missing_or_invalid_header(client, tenants, header):
    client.force_login(tenants[0].user)
    headers = {"X-Organisation-Id": header} if header else {}
    assert client.get(reverse("organisation"), headers=headers).status_code == 404


@pytest.mark.django_db
def test_anonymous_is_refused(client, tenants):
    response = get(client, reverse("organisation"), tenants[0].organisation.id)
    assert response.status_code == 403
    assert response.json()["code"] == "NON_AUTHENTIFIE"


@pytest.mark.django_db
@pytest.mark.parametrize(
    "changes",
    [
        {"status": "suspendue"},
        {"status": "revoquee"},
        {"status": "invitee"},
        {"valid_to": timezone.now() - timedelta(days=1)},
        {"valid_from": timezone.now() + timedelta(days=1)},
    ],
)
def test_inactive_membership_is_not_found(client, tenants, changes):
    alpha, _ = tenants
    with tenant_context(organisation_id=alpha.organisation.id):
        Membership.objects.filter(pk=alpha.membership.pk).update(**changes)
    client.force_login(alpha.user)
    assert get(client, reverse("organisation"), alpha.organisation.id).status_code == 404


@pytest.mark.django_db
def test_suspended_organisation_is_blocked(client, tenants):
    alpha, _ = tenants
    with tenant_context(organisation_id=alpha.organisation.id):
        Organisation.objects.filter(pk=alpha.organisation.id).update(status="suspendue")
    client.force_login(alpha.user)
    response = get(client, reverse("organisation"), alpha.organisation.id)
    assert response.status_code == 403
    assert response.json()["code"] == "ORGANISATION_SUSPENDUE"


@pytest.mark.django_db
def test_disabled_identity_loses_access(client, tenants):
    alpha, _ = tenants
    client.force_login(alpha.user)
    with tenant_context(user_id=alpha.user.id):
        User.objects.filter(pk=alpha.user.id).update(status="desactive")
    assert get(client, reverse("organisation"), alpha.organisation.id).status_code == 403
