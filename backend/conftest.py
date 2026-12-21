from datetime import date
from types import SimpleNamespace

import pytest
from django.db import connection
from django.utils import timezone

from apps.core.context import tenant_context
from apps.core.models import Establishment, Membership, Role, User, UserMfa
from apps.core.services import establishments, modules, rights
from apps.core.services.legal_entities import create_legal_entity
from apps.core.services.organisations import create_organisation
from apps.core.services.roles import assign
from apps.socle.models import Currency, Tax
from apps.socle.services import customers, invoices, payments, profiles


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
    with tenant_context(user_id=user.id):
        # Un administrateur a toujours un second facteur (RG-USR-09).
        UserMfa.objects.create(user=user, secret="inutilise", confirmed_at=timezone.now())
    with tenant_context(organisation_id=organisation.id):
        membership = Membership.objects.create(user=user, status="active")
        entity = create_legal_entity(
            legal_name=f"Société {code}",
            legal_form="SARL",
            legal_identifiers=[{"type": "RCCM", "value": code}],
            head_office_address="Adresse de test",
            accounting_currency="USD",
        )
        establishment = Establishment.objects.create(
            code=f"H-{code}",
            name=f"Hôtel {code}",
            legal_entity=entity,
            address="Adresse de test",
            timezone="Africa/Kinshasa",
            main_currency="USD",
        )
        # Un hôtel en service, avec le module fictif actif.
        modules.subscribe("demo", starts_on=date(2020, 1, 1))
        modules.activate(establishment.pk, "demo")
        # L'hébergement facture : il active aussi le Socle partagé.
        modules.subscribe("pms", starts_on=date(2020, 1, 1))
        modules.activate(establishment.pk, "pms")
        establishments.activate(establishment.pk)
        establishment.refresh_from_db()
        profiles.apply_profile("CD")
        tax, currency = Tax.objects.get(code="TVA16"), Currency.objects.get(code="USD")
        establishment.main_currency = "USD"
        establishment.accepted_currencies = ["USD", "CDF"]
        establishment.save()
        customer = customers.create(
            kind="personne",
            first_name="Client",
            last_name=code,
            contacts=[{"channel": "email", "value": f"client@{code.lower()}.test"}],
        )
        role = Role.objects.get(code="administrateur_organisation")
        assignment = assign(
            actor=None, membership_id=membership.pk, role_id=role.pk, scope="organisation"
        )
    with tenant_context(organisation_id=organisation.id, user_id=user.id):
        invoice = invoices.create_draft(
            establishment_id=establishment.pk,
            customer_id=customer.pk,
            lines=[{"label": "Nuitée", "quantity": 1, "unit_price": 100, "family": "hebergement"}],
        )
        invoices.issue(invoice.pk, held=rights.for_membership(membership.pk))
        invoice = invoices.render_pdf(invoice.pk)
        # Un acompte par carte, non affecté : un crédit sur le compte du client.
        method = payments.add_method(
            establishment_id=establishment.pk, code="CB", name="Carte", kind="carte", currency="USD"
        )
        payment, _ = payments.record(
            establishment_id=establishment.pk,
            customer_id=customer.pk,
            method_id=method.pk,
            amount=50,
            idempotency_key=f"fixture-{code}",
            details={"last4": "4242"},
        )
    return SimpleNamespace(
        organisation=organisation,
        user=user,
        membership=membership,
        entity=entity,
        establishment=establishment,
        role=role,
        assignment=assignment,
        customer=customer,
        tax=tax,
        currency=currency,
        invoice=invoice,
        payment_method=method,
        payment=payment,
    )


@pytest.fixture
def tenants(app_role):
    """Deux organisations indépendantes."""
    return make_tenant("ALPHA"), make_tenant("BETA")
