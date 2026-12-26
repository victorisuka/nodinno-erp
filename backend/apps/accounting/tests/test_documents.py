"""Pièces reçues, règles d'imputation et anomalies (Comptabilité, lot C-L3)."""

import datetime
import uuid
from collections import defaultdict
from decimal import Decimal
from types import SimpleNamespace

import pytest
from django.db import DatabaseError, transaction
from django.urls import reverse

from apps.accounting.models import (
    DailyGroup,
    Entry,
    EntryLine,
    Journal,
    PostingRule,
    RuleLine,
    RuleVersion,
    SourceDocument,
    ThirdParty,
)
from apps.accounting.services import (
    chain,
    closing_checks,
    documents,
    entries,
    journals,
    ledgers,
    periods,
    rules,
)
from apps.core.context import tenant_context
from apps.core.models import DomainEvent, LegalEntity, Notification
from apps.core.services import domain_events, modules, rights, sequences
from apps.pms.services import folios, stays
from apps.pms.services import rooms as hotel
from apps.pms.tests.test_reservations import book, prepare
from apps.socle.models import ExchangeRate, Tax
from apps.socle.services import cash, customers, gift_cards, invoices, money, payments, taxes

from .conftest import load
from .test_entries import with_mfa
from .test_ledger import account, as_colleague, colleague, headers, refused, second_place

pytestmark = pytest.mark.django_db
D = Decimal
PLAN = """numéro;intitulé
18;Liaison
411;Clients
4181;Factures à établir
4191;Avances reçues
4198;Bons cadeaux
408;Factures non parvenues
42;Personnel
4431;TVA sur ventes
4432;TVA sur services
4435;TVA sur factures à établir
4441;TVA due
4449;Crédit de TVA
447;Autres impôts
513;Chèques
515;Cartes
521;Banques
552;Monnaie électronique
571;Caisse
585;Virements internes
605;Achats
6322;Commissions
631;Frais bancaires
658;Charges diverses
701;Marchandises
702;Produits finis
706;Services vendus
707;Produits accessoires
758;Produits divers
"""


PURCHASES = [
    *("goods_received", "goods_received_tax", "supplier_invoice", "supplier_invoice_tax"),
    *("purchase_tax", "purchase_variance", "supplier_discount", "purchase_rounding"),
    *("supplier_payment", "supplier_advance", "withholding", "expense_tax"),
    *("stock_entry", "stock_exit", "stock_loss", "stock_shortage", "stock_surplus"),
]


@pytest.fixture
def alpha(tenants):
    tenant = tenants[0]
    with tenant_context(organisation_id=tenant.organisation.id, user_id=tenant.user.id):
        modules.subscribe("accounting", starts_on=datetime.date(2020, 1, 1))
        modules.activate(tenant.establishment.pk, "accounting")
        yield tenant


def opened(alpha, currency="USD"):
    """Dossier actif depuis le 1er janvier de l'an dernier : un mois passé se ferme toujours."""
    LegalEntity.objects.filter(pk=alpha.establishment.legal_entity_id).update(
        accounting_currency=currency
    )
    ledger = ledgers.open_ledger(alpha.establishment.pk)
    load(ledger, PLAN)
    start = datetime.date(periods.today().year - 1, 1, 1)
    periods.set_first_year(ledger.pk, starts_on=start)
    ledger = ledgers.activate(ledger.pk, expected_version=1)
    periods.add_next_year(ledger.pk)
    domain_events.deliver()  # Ce que la fixture a déjà émis.
    return ledger


def publish_all(ledger):
    """Une autre personne a relu : tout ce qui est complet se publie."""
    RuleVersion.objects.filter(status__in=RuleVersion.DRAFTS).update(edited_by=None)
    rules.many(ledger.pk, "test")
    return rules.many(ledger.pk, "publish")


@pytest.fixture
def bare(alpha):
    """Sans aucune règle."""
    taxes.create_tax(
        code="SEJOUR",
        name="Taxe de séjour",
        kind=Tax.Kind.FIXED,
        mode=Tax.Mode.ADDED,
        value=2,
        currency="USD",
        families=["hebergement"],
    )
    return opened(alpha)


@pytest.fixture
def books(bare):
    """Règles des schémas validés, plus les comptes que le comptable a choisis."""
    rules.propose(bare.pk)
    chosen = {
        ("folio_tax", "SEJOUR"): "447",
        ("sale_tax", "SEJOUR"): "447",
        ("gift_sale", ""): "4198",
        ("treasury", ""): "4198",
        ("cash_expense", ""): "605",
    }
    for (kind, tax), number in chosen.items():
        for line in RuleLine.objects.filter(
            rule_version__rule__kind=kind,
            rule_version__rule__tax=tax,
            account=None,
            source="fixe",
        ):
            line.account = account(bare, number)
            if number[0] == "6":
                line.department = bare.departments.get(code="ADM")
            line.save()
    publish_all(bare)
    rows = SourceDocument.objects.filter(ledger=bare)  # La facture de la fixture commune.
    documents.discard(bare.pk, rows, reason="Avant les règles")
    return bare


def deliver():
    """Livre tout, et rend les pièces reçues."""
    before = set(SourceDocument.objects.values_list("pk", flat=True))
    domain_events.deliver()
    assert not DomainEvent.objects.filter(
        deliveries__acknowledged_at=None, deliveries__isnull=False
    )
    found = list(SourceDocument.objects.exclude(pk__in=before).order_by("event__occurred_at"))
    print([(d.kind, d.code, d.reason) for d in found if d.code])  # Lu si le test échoue.
    return found


def balances(start=()):
    found = defaultdict(D)
    for line in EntryLine.objects.exclude(entry__in=start).select_related("account"):
        found[line.account.number] += line.debit - line.credit
    return {number: amount for number, amount in found.items() if amount}


def lines_of(document):
    return [
        (line.account.number, line.debit, line.credit)
        for line in document.entry.lines.select_related("account").order_by("position")
    ]


def method(tenant, kind, code=None, currency="USD", **options):
    return payments.add_method(
        establishment_id=tenant.establishment.pk,
        code=code or kind[:10].upper(),
        name=kind,
        kind=kind,
        currency=currency,
        **options,
    )


def pay(tenant, amount, via, customer=None, **options):
    return payments.record(
        establishment_id=tenant.establishment.pk,
        customer_id=(customer or tenant.customer).pk,
        method_id=via.pk,
        amount=D(amount),
        idempotency_key=str(uuid.uuid4()),
        **options,
    )[0]


def held(tenant):
    return rights.for_membership(tenant.membership.pk)


def sale(tenant, price=100, family="restauration", customer=None, sales_point="", **options):
    """Vente facturée directement, avec 16 % de taxe."""
    tax = (D(price) * D("0.16")).quantize(D("0.01"))
    draft = invoices.create_from_lines(
        establishment_id=tenant.establishment.pk,
        customer_id=(customer or tenant.customer).pk,
        currency="USD",
        lines=[
            {
                "label": "Repas",
                "quantity": 1,
                "unit_price": price,
                "family": family,
                "total_ht": price,
                "total": D(price) + tax,
                "taxes": [{"code": "TVA16", "name": "TVA", "rate": 16, "amount": str(tax)}],
            }
        ],
        origin_type="essai",
        origin_id=str(uuid.uuid4()),
        sales_point=sales_point,
        **options,
    )
    return invoices.issue(draft.pk, held=held(tenant))


def passer(tenant):
    return customers.walk_in(tenant.establishment.pk)


def stay_of(tenant):
    h = prepare(tenant, room_count=1)
    customers.update_sensitive(
        tenant.customer.pk, documents=[{"doc_type": "passeport", "number": "OP-0009"}]
    )
    reservation = book(h, offset=0, nights=1)
    return stays.check_in(reservation.pk, room_id=h["rooms"][0].pk)


def charge(reservation, label, price, family):
    return folios.post_service(
        reservation.pk, label=label, quantity=1, unit_price=price, family=family
    )


# L'exemple validé par le comptable (7.3).


def test_the_whole_stay_clears_its_passing_accounts(books, alpha):
    reservation = stay_of(alpha)
    deliver()
    known = list(Entry.objects.values_list("pk", flat=True))
    pay(
        alpha,
        50,
        method(alpha, "mobile_money"),
        origin_type="reservation",
        origin_id=reservation.pk,
    )
    charge(reservation, "Nuitée", 100, "hebergement")
    charge(reservation, "Dîner", 20, "restauration")
    received = deliver()
    assert [d.status for d in received] == ["comptabilisee"] * 3
    assert lines_of(received[0]) == [("552", 50, 0), ("4191", 0, 50)]
    assert balances(known) == {
        "552": 50,
        "4191": -50,
        "4181": D("141.20"),
        "706": -100,
        "702": -20,
        "4435": D("-19.20"),
        "447": -2,
    }
    folio = reservation.stay.folios.get()
    folio = folios.invoice(folio.pk, held=held(alpha))
    bill, affected = deliver()
    assert sorted(lines_of(bill)) == sorted(
        [
            ("411", D("141.20"), 0),
            ("4181", 0, D("141.20")),
            ("4435", D("19.20"), 0),
            ("4432", 0, 16),
            ("4431", 0, D("3.20")),
        ]
    )
    assert lines_of(affected) == [("4191", 50, 0), ("411", 0, 50)]
    pay(
        alpha,
        "91.20",
        method(alpha, "carte"),
        allocations=[{"invoice_id": folio.invoice_id, "amount": None}],
    )
    (paid,) = deliver()
    assert lines_of(paid) == [("515", D("91.20"), 0), ("411", 0, D("91.20"))]
    # 4181, 4191, 411 et 4435 sont à zéro ; 515 le sera au versement de la banque (C-L7).
    assert balances(known) == {
        "552": 50,
        "515": D("91.20"),
        "706": -100,
        "702": -20,
        "4432": -16,
        "4431": D("-3.20"),
        "447": -2,
    }
    party = ThirdParty.objects.get(source_id=alpha.customer.pk, account__number="411")
    assert (party.name, party.code) == (alpha.customer.display_name, alpha.customer.number)


def test_an_event_received_twice_counts_once(books, alpha):
    sale(alpha)
    (document,) = deliver()
    before = balances()
    for event in DomainEvent.objects.filter(kind__in=documents.integration.TRANSLATORS):
        documents.on_event(event)
    assert documents.catch_up(books.pk) == 0
    assert balances() == before
    with pytest.raises(DatabaseError), transaction.atomic():
        SourceDocument.objects.filter(pk=document.pk).update(status="en_anomalie", entry=None)
    with pytest.raises(DatabaseError), transaction.atomic():
        SourceDocument.objects.filter(pk=document.pk).delete()


def test_the_entry_keeps_its_piece_and_its_rules(books, alpha):
    bill = sale(alpha, family="hebergement")
    (document,) = deliver()
    entry = document.entry
    assert (entry.origin, entry.journal.code, entry.status) == ("automatique", "VE", "brouillard")
    assert (entry.document_number, document.object_id) == (bill.number, bill.pk)
    used = RuleVersion.objects.filter(pk__in=document.rule_versions)
    assert {version.rule.kind for version in used} == {"sale", "sale_tax"}
    refused("ECRITURE_IMMUABLE", entries.remove, books.pk, entry.pk, expected_version=1)
    entries.validate(books.pk, entry.pk, expected_version=1)
    assert not chain.broken(Entry.objects.filter(pk=entry.pk))


def test_a_journal_may_validate_by_itself(books, alpha):
    row = Journal.objects.get(code="VE")
    journals.update(books.pk, row.pk, expected_version=row.version, auto_validate=True)
    sale(alpha)
    (document,) = deliver()
    assert document.entry.status == "validee" and document.entry.number == 1


# Avoirs, encaissements défaits.


def test_a_credit_note_undoes_the_sale_and_frees_the_payment(books, alpha):
    till = method(alpha, "carte")
    bill = sale(alpha)
    pay(alpha, 116, till, allocations=[{"invoice_id": bill.pk, "amount": None}])
    deliver()
    known = list(Entry.objects.values_list("pk", flat=True))
    invoices.credit(bill.pk, reason="Plat renvoyé")
    (document,) = deliver()
    assert ("702", 0, -100) in lines_of(document) and document.amount == D(-116)
    # Vente annulée ; le paiement redevient une avance du client.
    assert balances(known) == {"702": 100, "4431": 16, "4191": -116}
    entries.validate(books.pk, document.entry_id, expected_version=1)


def test_a_credit_note_waits_for_its_invoice(books, alpha):
    bill = sale(alpha)
    invoices.credit(bill.pk, reason="Erreur")
    first, second = (
        DomainEvent.objects.filter(
            kind__in=["invoice.issued", "credit_note.issued"],
            payload__customer_id=str(alpha.customer.pk),
        )
        .order_by("occurred_at")
        .reverse()[:2][::-1]
    )
    waiting = documents.receive(books.pk, second)
    assert (waiting.status, waiting.code) == ("en_anomalie", "ORIGINE_ABSENTE")
    documents.receive(books.pk, first)
    waiting.refresh_from_db()
    assert waiting.status == "comptabilisee"


def test_reversals_and_refunds(books, alpha):
    till = method(alpha, "carte")
    deliver()
    known = list(Entry.objects.values_list("pk", flat=True))
    bill = sale(alpha)
    paid = pay(alpha, 116, till, allocations=[{"invoice_id": bill.pk, "amount": None}])
    payments.reverse(paid.pk, reason="Refusé", idempotency_key="r1")
    free = pay(alpha, 40, till)
    payments.refund(
        free.pk, amount=D(15), reason="Trop versé", idempotency_key="r2", user_id=alpha.user.pk
    )
    assert {d.status for d in deliver()} == {"comptabilisee"}
    assert balances(known) == {"411": 116, "702": -100, "4431": -16, "515": 25, "4191": -25}


def test_tips_and_gift_cards(books, alpha):
    till = method(alpha, "carte")
    deliver()
    known = list(Entry.objects.values_list("pk", flat=True))
    pay(alpha, 30, till, tip=D(4))
    gift_cards.sell(
        establishment_id=alpha.establishment.pk,
        customer_id=alpha.customer.pk,
        method_id=till.pk,
        amount=D(60),
        idempotency_key="bon",
    )
    deliver()
    assert balances(known) == {"515": 94, "4191": -30, "42": -4, "4198": -60}


# Regroupement (RG-IMA-06 et 07).


def test_walk_in_sales_are_grouped_by_day_and_outlet(books, alpha, monkeypatch):
    till = method(alpha, "carte")
    walk_in = passer(alpha)
    deliver()
    known = list(Entry.objects.values_list("pk", flat=True))
    for price in (10, 20, 30):
        bill = sale(alpha, price, customer=walk_in, sales_point="Bar")
        pay(alpha, bill.total, till, walk_in, allocations=[{"invoice_id": bill.pk, "amount": None}])
    sale(alpha, 5, customer=walk_in, sales_point="Terrasse")
    sale(alpha, 7)  # Client identifié : jamais regroupé.
    received = deliver()
    assert [d.status for d in received].count("en_attente") == 7
    assert documents.group_due(books.pk) == 0  # La journée n'est pas finie.
    day = sequences.operating_date(alpha.establishment)
    monkeypatch.setattr(
        documents.sequences, "operating_date", lambda place: day + datetime.timedelta(days=1)
    )
    assert documents.group_due(books.pk) == 3
    group = DailyGroup.objects.get(outlet="Bar")
    assert (group.count, group.total, group.kind) == (3, D("69.60"), "ventes")
    assert sum(d.amount for d in group.documents.all()) == group.total
    assert group.entry.total == group.total
    assert set(group.documents.values_list("entry_id", flat=True)) == {group.entry_id}
    cards = DailyGroup.objects.get(kind="encaissements")
    assert (cards.count, cards.total) == (3, D("69.60"))
    assert balances(known)["411"] == D("5.80") + D("8.12")


def test_a_piece_without_rule_does_not_stop_its_group(books, alpha, monkeypatch):
    walk_in = passer(alpha)
    taxes.add_family(code="spa", name="Spa")
    sale(alpha, 10, customer=walk_in)
    sale(alpha, 20, "spa", customer=walk_in)
    deliver()
    monkeypatch.setattr(
        documents.sequences, "operating_date", lambda place: datetime.date(2999, 1, 1)
    )
    documents.group_due(books.pk)
    assert DailyGroup.objects.get(kind="ventes").count == 1
    assert SourceDocument.objects.get(status="en_anomalie").code == "REGLE_ABSENTE"


# Anomalies.


def test_a_missing_rule_waits_then_replays(bare, alpha):
    till = colleague(alpha, "chef_comptable")
    documents_now = SourceDocument.objects.filter(ledger=bare)
    documents.discard(bare.pk, documents_now, reason="Pièces de la fixture")
    sale(alpha)
    deliver()
    waiting = documents_now.latest("created_at")
    assert (waiting.status, waiting.code) == ("en_anomalie", "REGLE_ABSENTE")
    assert not Entry.objects.exists()
    # Une seule alerte, tant que la file n'est pas vidée.
    assert Notification.objects.filter(membership=till, kind="source_document.anomaly").count() == 1
    rules.propose(bare.pk)
    publish_all(bare)
    report = documents.replay(bare.pk, documents_now)
    waiting.refresh_from_db()
    assert waiting.status == "comptabilisee" and report["booked"] >= 1


@pytest.mark.parametrize("origin", ["reservation_penalty", "event_penalty"])
def test_a_penalty_is_left_to_the_accountant(books, alpha, origin):
    draft = invoices.create_draft(
        establishment_id=alpha.establishment.pk,
        customer_id=alpha.customer.pk,
        origin_type=origin,
        origin_id="x",
        lines=[{"label": "Pénalité", "quantity": 1, "unit_price": 40, "family": "hebergement"}],
    )
    invoices.issue(draft.pk, held=held(alpha))
    (document,) = deliver()
    assert document.code == "REGLE_ABSENTE" and "Pénalité" in document.reason


def test_discarding_needs_a_reason_and_can_be_undone(bare, alpha):
    sale(alpha)
    deliver()
    rows = SourceDocument.objects.filter(status="en_anomalie")
    count = rows.count()
    refused("MOTIF_OBLIGATOIRE", documents.discard, bare.pk, rows, reason=" ")
    assert documents.discard(bare.pk, rows, reason="Déjà dans l'ancien logiciel") == count
    refused("PIECE_TRAITEE", documents.discard, bare.pk, rows, reason="x")
    documents.replay(bare.pk, SourceDocument.objects.filter(ledger=bare))
    assert rows.count() == count


def test_old_anomalies_are_reported_once(bare, alpha):
    sale(alpha)
    deliver()
    count = SourceDocument.objects.filter(status="en_anomalie").count()
    assert documents.alert(bare.pk) == 0
    old = documents.timezone.now() - datetime.timedelta(days=3)
    SourceDocument.objects.update(created_at=old)
    assert documents.alert(bare.pk) == count and documents.alert(bare.pk) == 0
    assert DomainEvent.objects.filter(kind="accounting.document_rejected").count() == count


def test_an_event_without_enough_content_is_shown(books, alpha):
    event = domain_events.publish(
        "charge.posted",
        {
            "establishment_id": str(alpha.establishment.pk),
            "charge_id": str(uuid.uuid4()),
            "total": "12.00",
            "operating_date": periods.today().isoformat(),
        },
        producer="pms",
    )
    document = documents.receive(books.pk, event)
    assert (document.status, document.code) == ("en_anomalie", "CONTENU_INCOMPLET")
    assert document.amount == 12


# Dates.


def moved(document, day, **changes):
    """Le même fait, daté autrement."""
    payload = {**document.event.payload, "issue_date": day.isoformat(), **changes}
    return domain_events.publish(document.kind, payload, producer="socle", version=2)


def close_first_month(ledger):
    row = ledger.years.order_by("starts_on").first().periods.order_by("number").first()
    codes = [check["code"] for check in periods.checks(ledger, row)]
    return periods.close(
        ledger.pk,
        row.pk,
        expected_version=row.version,
        justifications=dict.fromkeys(codes, "Vu"),
    )


def test_a_late_piece_goes_to_the_first_open_day(books, alpha):
    sale(alpha)
    (document,) = deliver()
    month = close_first_month(books)
    late = documents.receive(books.pk, moved(document, month.starts_on))
    entry = late.entry
    assert entry.is_late and entry.document_date == month.starts_on
    assert entry.entry_date == month.ends_on + datetime.timedelta(days=1)
    before = documents.receive(
        books.pk, moved(document, month.starts_on - datetime.timedelta(days=1))
    )
    assert (before.status, before.code) == ("ecartee", "AVANT_REPRISE")


def test_an_anomaly_keeps_the_month_open(books, alpha):
    taxes.add_family(code="spa", name="Spa")
    sale(alpha)
    (document,) = deliver()
    row = books.years.order_by("starts_on").first().periods.order_by("number").first()
    piece = documents.receive(
        books.pk,
        moved(
            document, row.starts_on, sales=[{"family": "spa", "total_ht": "116.00", "taxes": []}]
        ),
    )
    assert piece.status == "en_anomalie"
    refused("CONTROLES_NON_LEVES", close_first_month, books)
    documents.discard(books.pk, SourceDocument.objects.filter(pk=piece.pk), reason="Essai")
    assert close_first_month(books).status == "fermee"


def test_open_folios_must_match_their_account(books, alpha, monkeypatch):
    reservation = stay_of(alpha)
    charge(reservation, "Nuitée", 100, "hebergement")
    deliver()
    today = periods.today()
    hour = SimpleNamespace(day=today + datetime.timedelta(days=1))
    monkeypatch.setattr(hotel, "today", lambda pk: hour.day)

    codes = {row["code"] for row in closing_checks.found(books, today)}
    assert "ECART_FOLIOS" not in codes and "JOURNEE_NON_CLOTUREE" not in codes
    # Une charge que la comptabilité n'a pas reçue.
    hour.day = today
    charge(reservation, "Parking", 5, "services")
    rows = {row["code"]: row["detail"] for row in closing_checks.found(books, today)}
    assert rows["ECART_FOLIOS"] == "-5.80 USD"
    assert "JOURNEE_NON_CLOTUREE" in rows


# Devises.


def test_a_foreign_piece_shows_its_rounding(alpha):
    ledger = opened(alpha, "CDF")
    rules.propose(ledger.pk)
    publish_all(ledger)
    ExchangeRate.objects.all().delete()
    sale(alpha, "33.33")
    (document,) = deliver()
    assert document.code == "TAUX_CHANGE_ABSENT"  # RG-FIS-05 : aucun taux n'est estimé.
    money.add_rate(
        source="USD",
        target="CDF",
        rate=D("2845.123"),
        valid_at=document.event.occurred_at - datetime.timedelta(days=1),
    )
    documents.replay(ledger.pk, SourceDocument.objects.filter(pk=document.pk))
    document.refresh_from_db()
    assert document.status == "comptabilisee", document.reason
    first = document.entry.lines.first()
    assert (first.currency, first.original_amount) == ("USD", D("38.66"))
    assert first.debit == (D("38.66") * D("2845.123")).quantize(D("0.01"))
    total = sum(line.debit - line.credit for line in document.entry.lines.all())
    assert total == 0


# Caisse.


def test_cash_movements_and_gaps(books, alpha):
    drawer = method(alpha, "especes", accounting_account="571")
    register = cash.add_register(
        establishment_id=alpha.establishment.pk, code="C1", name="Caisse 1", currency="USD"
    )
    session = cash.open(register.pk, user_id=alpha.user.pk, floats={"USD": 100})
    pay(alpha, 40, drawer)
    for kind, amount in (("retrait", 60), ("depense", 10)):
        cash.add_movement(
            session.pk,
            user_id=alpha.user.pk,
            kind=kind,
            amount=amount,
            currency="USD",
            reason="Essai",
            reference="R",
            key=kind,
        )
    cash.start_closing(session.pk, user_id=alpha.user.pk)
    cash.close(session.pk, user_id=alpha.user.pk, counted={"USD": 67}, reason="Erreur de rendu")
    other = colleague(alpha, "chef_comptable")
    deliver()
    known = balances()
    assert (known["571"], known["585"], known["605"]) == (-30, 60, 10)
    cash.validate(session.pk, user_id=other.user_id)
    (gap,) = deliver()
    assert lines_of(gap) == [("658", 3, 0), ("571", 0, 3)]


# Règles.


def rule_of(ledger, kind, **conditions):
    return PostingRule.objects.get(ledger=ledger, kind=kind, establishment=None, **conditions)


def two_lines(ledger, debit, credit):
    return [
        {"side": "debit", "account_id": account(ledger, debit).pk},
        {
            "side": "credit",
            "account_id": account(ledger, credit).pk,
            "department_id": ledger.departments.get(code="RES").pk,
        },
    ]


def test_proposals_leave_open_what_the_schemas_do_not_settle(bare):
    found = rules.propose(bare.pk)
    assert found["created"] == PostingRule.objects.count() > 30
    assert rules.propose(bare.pk) == {"created": 0, "completed": 0}
    # Les achats, le stock et les règlements ont leur propre test (lot C-L5).
    later = PostingRule.objects.filter(kind__in=PURCHASES).values_list("pk", flat=True)
    report = {
        row["name"]: row["message"]
        for row in rules.many(bare.pk, "test")
        if row["id"] not in set(later)
    }
    open_ones = {name for name, message in report.items() if message}
    assert open_ones == {
        "Bon cadeau vendu",
        "Compte d'un moyen de paiement (bon_cadeau)",
        "Dépense de petite caisse",
        # 656 et 756 : à confirmer, donc absents de ce plan.
        "Écart de change au règlement, gain",
        "Écart de change au règlement, perte",
        "Pénalité d'annulation, hors taxe",
        "Taxe d'une charge de folio (SEJOUR)",
        "Taxe d'une pénalité d'annulation (SEJOUR)",
        "Taxe d'une pénalité d'annulation (TVA16)",
        "Taxe d'une vente facturée (SEJOUR)",
    }


def test_first_rules_are_tried_together(bare, alpha):
    sale(alpha)
    deliver()
    rules.propose(bare.pk)
    rules.many(bare.pk, "test")
    example = rules.test(bare.pk, rule_of(bare, "sale", family="restauration").pk)[0]
    assert example["before"]["message"].startswith("Aucune règle publiée")
    assert len(example["after"]["lines"]) >= 3 and not example["after"]["message"]


def test_a_missing_account_completes_the_draft_later(alpha):
    ledger = ledgers.open_ledger(alpha.establishment.pk)
    load(ledger, "numéro;intitulé\n411;Clients\n")
    periods.set_first_year(ledger.pk, starts_on=datetime.date(periods.today().year, 1, 1))
    rules.propose(ledger.pk)
    lines = rule_of(ledger, "allocation").versions.get().lines
    assert lines.get(position=1).wanted == "4191"
    refused("REGLE_INCOMPLETE", rules.test, ledger.pk, rule_of(ledger, "allocation").pk)
    load(ledger, "numéro;intitulé\n4191;Avances reçues\n")
    assert rules.propose(ledger.pk)["completed"] >= 1
    assert lines.get(position=1).account.number == "4191"


def test_publishing_takes_a_trial_and_two_people(books, alpha):
    rule = rule_of(books, "sale", family="restauration")
    start = periods.today()
    refused("REGLE_PUBLIEE", rules.test, books.pk, rule.pk)
    change = {"valid_from": start, "lines": two_lines(books, "411", "707")}
    refused(
        "DATE_INVALIDE",
        rules.save,
        books.pk,
        rule.pk,
        expected_version=0,
        **{**change, "valid_from": rule.versions.get().valid_from},
    )
    rules.save(books.pk, rule.pk, expected_version=0, **change)
    refused("REGLE_NON_TESTEE", rules.publish, books.pk, rule.pk)
    sale(alpha)
    (document,) = deliver()
    example = rules.test(books.pk, rule.pk)[0]
    assert example["changed"] and example["document_id"] == document.pk
    accounts_of = [
        {line["account_number"] for line in example[side]["lines"]} for side in ("before", "after")
    ]
    assert accounts_of == [{"411", "702", "4431"}, {"411", "707", "4431"}]
    refused("AUTO_APPROBATION", rules.publish, books.pk, rule.pk)
    chief = colleague(alpha, "chef_comptable")
    with as_colleague(alpha, chief):
        rules.publish(books.pk, rule.pk)
    old, new = rule.versions.order_by("number")
    assert (old.status, new.status) == ("remplacee", "publiee")
    assert old.valid_to == start - datetime.timedelta(days=1)
    # RG-IMA-04 : le passé ne bouge pas ; chaque pièce suit la version de sa date (18.3).
    document.refresh_from_db()
    assert "702" in {row[0] for row in lines_of(document)}
    today, before = (
        documents.receive(books.pk, moved(document, day)) for day in (start, old.valid_to)
    )
    assert "707" in {row[0] for row in lines_of(today)}
    assert "702" in {row[0] for row in lines_of(before)}
    with pytest.raises(DatabaseError), transaction.atomic():
        RuleVersion.objects.filter(pk=new.pk).update(valid_from=datetime.date(2020, 1, 1))
    with pytest.raises(DatabaseError), transaction.atomic():
        RuleLine.objects.filter(rule_version=new).delete()


def test_the_most_precise_rule_wins(books, alpha):
    here = alpha.establishment.pk
    rules.create(
        books.pk,
        kind="sale",
        family="restauration",
        establishment_id=here,
        lines=two_lines(books, "411", "707"),
    )
    refused(
        "CODE_EXISTANT",
        rules.create,
        books.pk,
        kind="sale",
        family="restauration",
        establishment_id=here,
        lines=[],
    )
    publish_all(books)
    sale(alpha)
    (document,) = deliver()
    assert "707" in {row[0] for row in lines_of(document)}


def test_rules_refuse_what_they_cannot_book(books):
    def attempt(code, kind="sale", lines=(), **conditions):
        refused(code, rules.create, books.pk, kind=kind, lines=lines, **conditions)

    pair = two_lines(books, "411", "706")
    attempt("CONDITION_INVALIDE", kind="autre")
    attempt("CONDITION_INVALIDE", method="carte")
    attempt("CONDITION_INVALIDE", family="inconnue")
    attempt("CONDITION_INVALIDE", kind="treasury")
    attempt("ECRITURE_DESEQUILIBREE", lines=pair[:1])
    attempt("AXE_OBLIGATOIRE", lines=[pair[0], {**pair[1], "department_id": None}])
    attempt("REGLE_INCOMPLETE", lines=[{"side": "debit", "source": "moyen"}, pair[1]])
    attempt("REGLE_INCOMPLETE", lines=[{"side": "debit"}, pair[1]])


def test_a_rule_without_lines_has_no_effect(books, alpha):
    taxes.add_family(code="spa", name="Spa")
    for kind in ("sale", "sale_tax"):
        rules.create(books.pk, kind=kind, family="spa", lines=[])
    publish_all(books)
    # La règle de la taxe TVA16 reste plus précise que la famille seule.
    sale(alpha, 100, "spa")
    (document,) = deliver()
    assert {row[0] for row in lines_of(document)} == {"411", "4431"}


# Activation tardive et contrôle quotidien.


def test_activation_catches_up_and_the_control_agrees(alpha):
    sale(alpha)
    ledger = opened(alpha)
    assert not SourceDocument.objects.filter(kind="invoice.issued", number="").exists()
    documents.catch_up(ledger.pk)
    count = SourceDocument.objects.count()
    assert count >= 2 and documents.catch_up(ledger.pk) == 0
    rows = documents.control(ledger, {alpha.establishment.pk})
    assert rows and all(
        (row["published"], row["published_total"]) == (row["received"], row["received_total"])
        for row in rows
    )
    sale(alpha)  # Publiée, pas encore livrée.
    row = documents.control(ledger, {alpha.establishment.pk})[0]
    assert row["published"] == row["received"] + 1


def test_a_place_without_the_module_sends_nothing(books, alpha):
    modules.read_only(alpha.establishment.pk, "accounting")
    modules.deactivate(alpha.establishment.pk, "accounting")
    sale(alpha)
    assert deliver() == []


# Routes.


def test_the_screens(client, books, alpha):
    chief = colleague(alpha, "chef_comptable")
    user = with_mfa(alpha, chief)
    client.force_login(user)
    taxes.add_family(code="spa", name="Spa")
    sale(alpha)
    sale(alpha, 9, "spa")
    deliver()

    def call(verb, name, body=None, pk=None, query=""):
        url = reverse(f"accounting-{name}", args=[pk] if pk else []) + query
        return getattr(client, verb)(
            url, body, content_type="application/json", headers=headers(alpha)
        )

    summary = call("get", "source-document-summary").json()
    assert (summary["active"], summary["anomalies"]) == (True, 1)
    assert summary["reasons"][0]["code"] == "REGLE_ABSENTE"
    page = call("get", "source-document-list", query="?status=en_anomalie").json()
    row = page["results"][0]
    assert row["customer"] == alpha.customer.display_name and row["amount"] == "10.44"
    assert call("post", "source-document-replay", pk=row["id"]).json()["failed"] == 1
    assert call("post", "source-document-replay-all", {}).json()["replayed"] == 1
    done = call("post", "source-document-discard", {"reason": "Essai"}, row["id"])
    assert done.json() == {"discarded": 1}
    booked = call("get", "source-document-list", query="?status=comptabilisee").json()
    entry = booked["results"][0]["entry_id"]
    assert call("get", "source-document-list", query=f"?entry={entry}").json()["count"] == 1

    setup = call("get", "rule-setup").json()
    assert {"spa", "restauration"} <= {row["code"] for row in setup["families"]}
    made = call(
        "post",
        "rule-list",
        {"kind": "sale", "family": "spa", "lines": []},
    )
    assert made.status_code == 201, made.content
    rule = made.json()
    assert rule["versions"][0]["mine"] is True
    assert call("post", "rule-test", {}, rule["id"]).status_code == 200
    assert call("post", "rule-publish", {}, rule["id"]).json()["code"] == "AUTO_APPROBATION"
    edited = call(
        "patch",
        "rule",
        {"version": 2, "valid_from": periods.today().isoformat(), "lines": []},
        rule["id"],
    )
    assert edited.json()["versions"][0]["status"] == "brouillon", edited.content
    assert call("delete", "rule", {"version": 3}, rule["id"]).status_code == 204
    assert call("post", "rule-defaults", {}).status_code == 200
    assert call("post", "rule-test-all", {}).status_code == 200
    assert call("post", "rule-publish-all", {}).status_code == 200
    assert len(call("get", "rule-list").json()) == PostingRule.objects.count()


def test_a_company_rule_needs_the_right_everywhere(client, books, alpha):
    member = colleague(alpha, "chef_comptable")
    second_place(alpha)
    client.force_login(member.user)
    answer = client.post(
        reverse("accounting-rule-defaults"),
        {},
        content_type="application/json",
        headers=headers(alpha),
    )
    assert answer.json()["code"] == "DROIT_INSUFFISANT"
