"""Un dossier comptable, en préparation puis actif, partagé par les tests."""

import datetime
from types import SimpleNamespace

import pytest
from django.utils import timezone

from apps.accounting.models import BookSeal, StatementTable
from apps.accounting.services import chart_import, ledgers, periods
from apps.core.context import tenant_context
from apps.core.services import modules
from apps.pms.services import rooms
from apps.socle.models import Currency
from apps.socle.services import money

D = datetime.date
PLAN = """numéro;intitulé;nature;devise
4;Comptes de tiers;;
40;Fournisseurs et comptes rattachés;;
401;Fournisseurs, dettes en compte;;
411;Clients;;
521;Banques locales;;
571;Caisse;;
706;Services vendus;;
605;Autres achats;;
81;Valeurs comptables des cessions;;
82;Produits des cessions;;
91;Engagements;;
"""


def load(ledger, text, confirm=True):
    report = chart_import.run(ledger.pk, text.encode(), confirm=confirm)
    return {row["number"]: row["status"] for row in report}


@pytest.fixture
def today(monkeypatch):
    clock = SimpleNamespace(day=D(2026, 3, 10))
    monkeypatch.setattr(periods, "today", lambda: clock.day)
    monkeypatch.setattr(rooms, "today", lambda establishment_id: clock.day)
    return clock


@pytest.fixture
def alpha(tenants, today):
    tenant = tenants[0]
    with tenant_context(organisation_id=tenant.organisation.id, user_id=tenant.user.id):
        modules.subscribe("accounting", starts_on=D(2020, 1, 1))
        modules.activate(tenant.establishment.pk, "accounting")
        yield tenant


@pytest.fixture
def ledger(alpha):
    """Un dossier en préparation, avec son plan et son exercice 2026."""
    row = ledgers.open_ledger(alpha.establishment.pk)
    load(row, PLAN)
    periods.set_first_year(row.pk, starts_on=D(2026, 1, 1))
    return row


@pytest.fixture
def active(ledger):
    return ledgers.activate(ledger.pk, expected_version=1)


@pytest.fixture
def euro(alpha):
    """L'euro n'est pas parmi les devises livrées : la plateforme l'ajoute au besoin."""
    with tenant_context(organisation_id=alpha.organisation.pk):
        if not Currency.objects.filter(code="EUR").exists():
            money.add_currency(code="EUR", name="Euro")


def sealed(ledger, author, colleague):
    """Une clôture déjà prononcée, posée telle quelle ; le vrai parcours est testé à part."""
    now = timezone.now()
    table = StatementTable.objects.create(
        ledger=ledger, number=1, source="fichier", items=[], prepared_by_id=author.pk,
        status="publiee", published_by_id=colleague.pk, published_at=now,
    )  # fmt: skip
    return BookSeal.objects.create(
        ledger=ledger,
        through=ledger.years.first().periods.first(),
        status="scellee",
        requested_at=now,
        requested_by_id=author.pk,
        sealed_at=now,
        sealed_by_id=colleague.pk,
        table=table,
        hash="0" * 64,
    )
