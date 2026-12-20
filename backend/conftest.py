from types import SimpleNamespace

import pytest
from django.db import connection

from apps.core.context import tenant_context
from apps.core.models import Membership, User
from apps.core.services.legal_entities import create_legal_entity
from apps.core.services.organisations import create_organisation


@pytest.fixture(autouse=True)
def app_role(request):
    """Chaque test avec base s'exécute sous le compte applicatif, donc soumis à la RLS."""
    if request.node.get_closest_marker("django_db") is None:
        return
    request.getfixturevalue("db")
    with connection.cursor() as cursor:
        cursor.execute("SET LOCAL ROLE nodinno_app")


def make_tenant(code: str):
    organisation = create_organisation(
        code=code,
        name=f"Groupe {code}",
        status="active",
        country="CD",
        timezone="Africa/Kinshasa",
        base_currency="USD",
        contact_name="Contact",
        contact_email="contact@example.test",
        contact_phone="+243000000000",
    )
    user = User.objects.create_user(
        password="mot-de-passe-de-test", first_name="Test", last_name=code, status="actif"
    )
    with tenant_context(organisation_id=organisation.id):
        membership = Membership.objects.create(user=user, status="active")
        entity = create_legal_entity(
            legal_name=f"Société {code}",
            legal_form="SARL",
            legal_identifiers=[{"type": "RCCM", "value": code}],
            head_office_address="Adresse de test",
            accounting_currency="USD",
        )
    return SimpleNamespace(
        organisation=organisation, user=user, membership=membership, entity=entity
    )


@pytest.fixture
def tenants(app_role):
    """Deux organisations indépendantes."""
    return make_tenant("ALPHA"), make_tenant("BETA")
