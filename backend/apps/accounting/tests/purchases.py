"""Un hôtel qui achète et tient sa comptabilité, partagé par les tests du lot C-L5."""

import datetime
import uuid
from decimal import Decimal

import pytest
from django.core.cache import cache

from apps.accounting.models import Entry, RuleLine, SourceDocument
from apps.accounting.services import documents, entries, families, journals, ledgers, periods, rules
from apps.core.context import tenant_context
from apps.core.models import LegalEntity, RolePermission
from apps.core.services import approvals, domain_events, modules, rights
from apps.inventory.models import StockItem
from apps.purchasing.tests.test_orders import alpha as buyer  # noqa: F401

from .conftest import load
from .test_documents import publish_all
from .test_ledger import account

D = Decimal
PLAN = """numéro;intitulé
18;Liaison
31;Marchandises
32;Matières
33;Autres approvisionnements
401;Fournisseurs
408;Factures non parvenues
4091;Avances versées
411;Clients
4452;TVA récupérable sur achats
4454;TVA récupérable sur services
4455;TVA sur factures non parvenues
4441;TVA due
4449;Crédit de TVA
447;Retenues à la source
521;Banques
552;Monnaie électronique
571;Caisse
585;Virements internes
601;Achats de marchandises
602;Achats de matières
603;Variations des stocks
604;Achats stockés
605;Autres achats
608;Écarts de prix
61;Transports
622;Loyers
656;Pertes de change
631;Frais bancaires
658;Charges diverses
706;Services
756;Gains de change
758;Produits divers
"""


def open_books(tenant, currency="USD", gap="608"):
    """`gap` : compte des écarts de prix, que le comptable doit encore choisir."""
    LegalEntity.objects.filter(pk=tenant.establishment.legal_entity_id).update(
        accounting_currency=currency
    )
    modules.subscribe("accounting", starts_on=datetime.date(2020, 1, 1))
    modules.activate(tenant.establishment.pk, "accounting")
    ledger = ledgers.open_ledger(tenant.establishment.pk)
    load(ledger, PLAN)
    periods.set_first_year(ledger.pk, starts_on=datetime.date(periods.today().year - 1, 1, 1))
    ledger = ledgers.activate(ledger.pk, expected_version=1)
    periods.add_next_year(ledger.pk)
    for code, kind, number in (
        ("BQ", "banque", "521"),
        ("CA", "caisse", "571"),
        ("MM", "monnaie_electronique", "552"),
    ):
        journals.create(
            ledger.pk, code=code, label=code, type=kind, account_id=account(ledger, number).pk
        )
    StockItem.objects.update(family="Épicerie")
    families.save(ledger.pk, [{"name": "épicerie", "nature": "marchandises"}])
    rules.propose(ledger.pk)
    if gap:
        choose(ledger, "purchase_variance", gap)
    choose(ledger, "supplier_discount", "758")
    publish_all(ledger)
    domain_events.deliver()
    rows = SourceDocument.objects.filter(ledger=ledger)  # Ce que la fixture avait déjà émis.
    documents.discard(ledger.pk, rows, reason="Avant les règles")
    return ledger


def choose(ledger, kind, number):
    """Le compte que le comptable aura choisi."""
    lines = RuleLine.objects.filter(
        rule_version__rule__ledger=ledger, rule_version__rule__kind=kind, account=None
    )
    for line in lines:
        line.account = account(ledger, number)
        line.department = line.department or ledger.departments.get(code="ADM")
        line.save()


@pytest.fixture
def shop(buyer):  # noqa: F811
    buyer.ledger = open_books(buyer)
    return buyer


@pytest.fixture
def paying(shop):
    """Un circuit pour les règlements, avec la même direction que les commandes."""
    RolePermission.objects.create(role=shop.direction, code="payment_order.approve")
    RolePermission.objects.create(role=shop.direction, code="payment_order.view")
    cache.clear()  # Les droits déjà lus.
    approvals.set_policy(
        "payment_order",
        None,
        [{"up_to": None, "steps": [shop.direction.pk]}],
        version=0,
        actor=rights.for_membership(shop.membership.pk),
    )
    return shop


def move(tenant, kind, quantity, item=None, price=None, reason="Service"):
    from apps.inventory.models import Warehouse
    from apps.inventory.services import movements

    place = tenant.establishment.pk
    row = {"item_id": (item or tenant.rice).pk, "quantity": D(str(quantity))}
    if price is not None:
        row["unit_price"] = D(str(price))
    return movements.record(
        establishment_id=place,
        operation_id=uuid.uuid4(),
        kind=kind,
        warehouse_id=Warehouse.objects.filter(establishment_id=place).first().pk,
        lines=[row],
        reason="" if kind == "entree" else reason,
    )


def validate_all(tenant):
    """Une autre personne valide : le lettrage suit."""
    with tenant_context(organisation_id=tenant.organisation.id, user_id=tenant.boss.user_id):
        report = entries.validate_many(tenant.ledger.pk, Entry.objects.filter(status="brouillard"))
    assert not [row for row in report if row["message"]], report


def open_amounts(tenant, *numbers):
    """Ce qui reste ouvert, après lettrage, sur ces comptes."""
    from apps.accounting.services import matchings

    return {
        (line.account.number, line.left)
        for line in matchings.open_lines(tenant.ledger).select_related("account")
        if line.account.number in numbers
    }


__all__ = [
    "buyer",
    "choose",
    "move",
    "open_amounts",
    "open_books",
    "paying",
    "shop",
    "validate_all",
]
