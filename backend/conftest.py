import copy
from datetime import date, time
from pathlib import Path
from types import SimpleNamespace

import pytest
from django.conf import settings
from django.core.cache import cache
from django.db import connection, transaction
from django.utils import timezone

from apps.core.context import tenant_context
from apps.core.models import Establishment, Membership, Role, User, UserMfa
from apps.core.services import establishments, modules, rights
from apps.core.services.legal_entities import create_legal_entity
from apps.core.services.organisations import create_organisation
from apps.core.services.roles import assign
from apps.socle.models import Currency, Tax, TaxRate
from apps.socle.services import customers, invoices, payments, profiles


@pytest.fixture(autouse=True)
def app_role(request):
    """Chaque test avec base s'exécute sous le compte applicatif, donc soumis à la RLS."""
    if request.node.get_closest_marker("django_db") is None:
        return
    request.getfixturevalue("db")
    with connection.cursor() as cursor:
        cursor.execute("SET LOCAL ROLE nodinno_app")
    # Les droits sont mis en cache : un test annulé ne doit pas en laisser de périmés.
    cache.clear()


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
            # Sa journée est celle du calendrier du serveur : lancée à 3 h du matin, la suite
            # donne le même résultat. Les tests de bascule fixent leur heure eux-mêmes.
            timezone="UTC",
            cutover_time=time(0),
            main_currency="USD",
        )
        # L'hébergement facture : il active aussi le Socle partagé.
        modules.subscribe("pms", starts_on=date(2020, 1, 1))
        modules.activate(establishment.pk, "pms")
        establishments.activate(establishment.pk)
        establishment.refresh_from_db()
        profiles.apply_profile("CD")
        # Taux en vigueur de longue date : avant l'heure de bascule, la date d'exploitation
        # est encore la veille du jour du calendrier où le profil est appliqué.
        TaxRate.objects.filter(valid_from__gt=date(2020, 1, 1)).update(valid_from=date(2020, 1, 1))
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


class SharedTenants:
    """Les deux organisations du fixture `tenants`, construites une fois et partagées.

    Leur préparation (organisation, rôles, modules, profil pays, facture émise avec son PDF,
    acompte) coûte plus d'une seconde. On la fait dans une transaction ouverte autour des
    tests qui l'utilisent : chaque test tourne dans un point de sauvegarde annulé à la fin
    (comportement normal de pytest-django), donc il retrouve exactement ces données.

    La transaction est annulée avant tout test avec base qui ne demande pas `tenants` (il
    ne doit pas les voir) et avant les tests transactionnels, qui construisent leurs propres
    organisations ; elle est rouverte au besoin.
    """

    def __init__(self, blocker):
        self.blocker = blocker
        self.atomic = None
        self.data = None
        self.files = {}

    def open(self):
        if self.atomic is not None:
            return
        with self.blocker.unblock():
            self.atomic = transaction.atomic()
            self.atomic.__enter__()
            with connection.cursor() as cursor:
                cursor.execute("SET LOCAL ROLE nodinno_app")
            self.data = (make_tenant("ALPHA"), make_tenant("BETA"))
            with connection.cursor() as cursor:
                cursor.execute("SET LOCAL ROLE NONE")
        # Les PDF sont des fichiers : un test peut les altérer, on garde leur contenu.
        root = Path(settings.FILE_STORAGE_ROOT)
        self.files = {
            root / tenant.invoice.pdf.path: (root / tenant.invoice.pdf.path).read_bytes()
            for tenant in self.data
        }

    def close(self):
        if self.atomic is None:
            return
        with self.blocker.unblock():
            transaction.set_rollback(True)
            self.atomic.__exit__(None, None, None)
        self.atomic, self.data, self.files = None, None, {}

    def copy(self):
        for path, content in self.files.items():
            path.write_bytes(content)
        # Copie profonde : un test qui modifie un objet en mémoire ne gêne pas le suivant.
        return copy.deepcopy(self.data)


_shared = SimpleNamespace(manager=None, wanted=False)


def _uses_shared_tenants(item) -> bool:
    marker = item.get_closest_marker("django_db")
    if marker is None or "tenants" not in item.fixturenames:
        return False
    # Mêmes critères que pytest-django pour passer en mode transactionnel.
    transactional = (
        marker.kwargs.get("transaction")
        or marker.kwargs.get("reset_sequences")
        or (marker.args and marker.args[0])
    )
    fixtures = {"transactional_db", "live_server", "django_db_reset_sequences"}
    return not (transactional or fixtures & set(item.fixturenames))


@pytest.hookimpl(wrapper=True)
def pytest_runtest_setup(item):
    """Ouvre ou annule la transaction partagée avant que les fixtures du test démarrent."""
    _shared.wanted = _uses_shared_tenants(item)
    manager = _shared.manager
    if manager is not None:
        if _shared.wanted:
            manager.open()
        elif item.get_closest_marker("django_db") is not None:
            manager.close()
    return (yield)


@pytest.fixture(scope="session")
def shared_tenants(django_db_setup, django_db_blocker):
    """Session : démarré avant les fixtures de fonction (donc avant `db`)."""
    _shared.manager = SharedTenants(django_db_blocker)
    if _shared.wanted:
        _shared.manager.open()
    yield _shared.manager
    _shared.manager.close()
    _shared.manager = None


@pytest.fixture
def tenants(shared_tenants, app_role):
    """Deux organisations indépendantes."""
    if shared_tenants.atomic is not None:
        return shared_tenants.copy()
    return make_tenant("ALPHA"), make_tenant("BETA")
