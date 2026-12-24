"""Lettrage, écarts, délettrage et balance âgée (Comptabilité, lot C-L4)."""

import datetime
import uuid
from decimal import Decimal
from types import SimpleNamespace

import pytest
from django.db import DatabaseError, connection, transaction
from django.urls import reverse
from django.utils import timezone

from apps.accounting.models import (
    Entry,
    EntryLine,
    Journal,
    Matching,
    MatchingLine,
    Period,
    ThirdParty,
)
from apps.accounting.services import (
    chain,
    documents,
    entries,
    exports,
    matchings,
    periods,
    reports,
    rules,
    third_parties,
)
from apps.accounting.services.integration import Party
from apps.core.services import parameters, sequences
from apps.socle.services import customers, invoices, payments

from .conftest import load, sealed
from .test_documents import alpha, balances, bare, books, deliver, method, passer, pay, sale
from .test_documents import publish_all as publish
from .test_entries import colleague, with_mfa
from .test_ledger import account, headers, refused
from .test_opening import run

__all__ = ["alpha", "bare", "books"]  # Dossier tenu, avec ses règles publiées.
pytestmark = pytest.mark.django_db
D = Decimal
DAY = datetime.timedelta(days=1)


@pytest.fixture
def exchange(books):
    """Comptes et règles d'écart, choisis par le comptable."""
    load(books, "numéro;intitulé\n656;Pertes de change\n756;Gains de change\n")
    rules.propose(books.pk)
    publish(books)
    return books


def book(*documents):
    """Valide les écritures de ces pièces."""
    for document in documents:
        document.refresh_from_db()
        entry = document.entry
        if entry.status in Entry.DRAFTS:
            entries.validate(entry.ledger_id, entry.pk, expected_version=entry.version)


def settle(tenant, bill, amount, via, **options):
    return pay(
        tenant,
        amount,
        via,
        allocations=[{"invoice_id": bill.pk, "amount": None}],
        **options,
    )


def written(ledger, tenant, *lines, day=None, number="", label="Saisie"):
    """Écriture validée : (compte, débit, crédit[, tiers[, options]])."""
    day = day or periods.today()
    rows = []
    for number_, debit, credit, *more in lines:
        party = more[0] if more else None
        rows.append(
            {
                "account_id": account(ledger, number_).pk,
                "establishment_id": tenant.establishment.pk,
                "third_party_id": party and party.pk,
                "debit": D(debit),
                "credit": D(credit),
                **(more[1] if len(more) > 1 else {}),
            }
        )
    return entries.post(
        ledger,
        journal=Journal.objects.get(ledger=ledger, code="OD"),
        day=day,
        label=label,
        number=number,
        rows=rows,
        book=True,
    )


@pytest.fixture
def client_x(books):
    return third_parties.create(
        books.pk, kind="client", account_id=account(books, "411").pk, code="X", name="Société X"
    )


def lines_of(party):
    return list(matchings.of_party(matchings.open_lines(party.ledger), party.pk))


def left(ledger, number="411"):
    return [line.left for line in matchings.open_lines(ledger).filter(account__number=number)]


# Selon les affectations du Socle.


def test_a_paid_invoice_matches_itself(books, alpha):
    bill = sale(alpha)
    (sold,) = deliver()
    settle(alpha, bill, 116, method(alpha, "carte"))
    (paid,) = deliver()
    book(sold)
    assert not Matching.objects.exists()  # L'encaissement est encore en brouillard.
    book(paid)
    group = Matching.objects.get()
    assert (group.origin, group.gap_entry, group.account.number) == ("automatique", None, "411")
    assert sorted(group.parts.values_list("amount", flat=True)) == [-116, 116]
    assert left(books) == []


def test_partial_payments_leave_the_rest_open(books, alpha):
    bill, card = sale(alpha), method(alpha, "carte")
    documents = deliver()
    settle(alpha, bill, 40, card)
    settle(alpha, bill, 50, card)
    book(*documents, *deliver())
    assert left(books) == [26]
    # Chaque règlement a son groupe : la facture est dans les deux.
    assert Matching.objects.count() == 2
    settle(alpha, bill, 26, card)
    book(*deliver())
    assert left(books) == [] and Matching.objects.count() == 3


def test_an_advance_is_cleared_by_its_allocation(books, alpha):
    advance = pay(alpha, 150, method(alpha, "carte"))
    bill = sale(alpha)
    payments.allocate(advance.pk, [{"invoice_id": bill.pk, "amount": None}])
    book(*deliver())
    assert left(books) == []
    assert left(books, "4191") == [-34]  # Le reste de l'avance.


def test_a_credit_note_follows_its_invoice(books, alpha):
    bill = sale(alpha)
    note = invoices.credit(bill.pk, reason="Erreur")
    assert note.original_invoice_id == bill.pk
    book(*deliver())
    assert left(books) == []


def test_walk_in_sales_match_by_day(books, alpha, monkeypatch):
    """Les ventes de passage se regroupent : une ligne par jour, pas une par ticket."""
    card = method(alpha, "carte")
    for _ in range(3):
        bill = sale(alpha, customer=passer(alpha), sales_point="Bar")
        settle(alpha, bill, 116, card, customer=passer(alpha))
    deliver()
    day = sequences.operating_date(alpha.establishment)
    monkeypatch.setattr(documents.sequences, "operating_date", lambda place: day + DAY)
    assert documents.group_due(books.pk) == 2
    lines = EntryLine.objects.filter(account__number="411")
    assert sorted(lines.values_list("debit", "credit")) == [(0, 348), (348, 0)]
    for entry in Entry.objects.filter(status="brouillard"):
        entries.validate(books.pk, entry.pk, expected_version=entry.version)
    assert left(books) == [] and Matching.objects.count() == 1


# Devises (10.3).


@pytest.mark.parametrize(
    ("paid", "gap", "result"), [("210", "10", "756"), ("180", "-20", "656"), ("200", "0", None)]
)
def test_exchange_gap_is_exact_and_clears_the_customer(euro, exchange, alpha, paid, gap, result):
    """Facture et règlement à deux taux : l'écart est exact et le tiers soldé (19.1)."""
    party = third_parties.create(
        exchange.pk,
        kind="client",
        account_id=account(exchange, "411").pk,
        code="EU",
        name="Europe",
    )
    day = periods.today()

    def euros(legal):
        rate = D(legal) / 100
        return {"currency": "EUR", "original_amount": D(100), "rate": rate, "rate_date": day}

    start = dict(balances())
    written(exchange, alpha, ("411", 200, 0, party, euros(200)), ("521", 0, 200))
    written(exchange, alpha, ("521", paid, 0), ("411", 0, paid, party, euros(paid)))
    group = matchings.match(exchange.pk, [line.pk for line in lines_of(party)])
    assert lines_of(party) == []
    assert sum(line.debit - line.credit for line in party.lines.all()) == 0
    after = balances()
    if result is None:
        assert group.gap_entry is None
    else:
        assert group.gap_entry.status == "validee"
        assert after[result] - start.get(result, 0) == -D(gap)


def test_a_partial_payment_realises_its_share_of_the_gap(euro, exchange, alpha):
    party = third_parties.create(
        exchange.pk, kind="client", account_id=account(exchange, "411").pk, code="EU", name="E"
    )
    day = periods.today()
    first = {"currency": "EUR", "original_amount": D(100), "rate": D(2), "rate_date": day}
    second = {"currency": "EUR", "original_amount": D(40), "rate": D("2.1"), "rate_date": day}
    written(exchange, alpha, ("411", 200, 0, party, first), ("521", 0, 200))
    written(exchange, alpha, ("521", 84, 0), ("411", 0, 84, party, second))
    ids = [line.pk for line in lines_of(party)]
    refused("LETTRAGE_DESEQUILIBRE", matchings.match, exchange.pk, ids)
    group = matchings.match(exchange.pk, ids, mode="partiel")
    assert group.gap_entry.total == 4
    (rest,) = lines_of(party)
    assert (rest.left, rest.left_original) == (120, 60)


def test_a_rounded_share_makes_no_entry(euro, books, alpha, client_x):
    day = periods.today()
    first = {"currency": "EUR", "original_amount": D(3), "rate": D("3.3333333333")}
    second = {"currency": "EUR", "original_amount": D(1), "rate": D("3.34")}
    written(
        books,
        alpha,
        ("411", 10, 0, client_x, {**first, "rate_date": day}),
        ("521", 0, 10),
    )
    written(
        books,
        alpha,
        ("521", "3.34", 0),
        ("411", 0, "3.34", client_x, {**second, "rate_date": day}),
    )
    group = matchings.match(books.pk, [r.pk for r in lines_of(client_x)], mode="partiel")
    assert group.gap_entry is None
    assert lines_of(client_x)[0].left == D("6.66")


def test_without_a_rule_the_gap_waits(euro, books, alpha):
    """L'écart n'a pas de compte : la validation passe, les lignes restent proposées."""
    party = third_parties.create(
        books.pk, kind="client", account_id=account(books, "411").pk, code="EU", name="E"
    )
    day = periods.today()
    piece = uuid.uuid4()

    def euros(rate):
        return {
            "currency": "EUR",
            "original_amount": D(100),
            "rate": D(rate),
            "rate_date": day,
            "piece_id": piece,
        }

    written(books, alpha, ("411", 200, 0, party, euros(2)), ("521", 0, 200))
    written(books, alpha, ("521", 210, 0), ("411", 0, 210, party, euros("2.1")))
    assert len(lines_of(party)) == 2
    report = matchings.run(books.pk)
    assert report["matched"] == 0 and "Aucune règle" in report["blocked"][0]["message"]
    (proposal,) = matchings.proposals(lines_of(party))
    assert (proposal["reason"], proposal["gap"]) == ("reference", 0)
    load(books, "numéro;intitulé\n656;Pertes de change\n756;Gains de change\n")
    rules.propose(books.pk)
    publish(books)
    assert matchings.run(books.pk) == {"matched": 1, "blocked": []}


# À la main.


def test_a_small_gap_is_written_off_under_the_limit(books, alpha, client_x):
    written(books, alpha, ("411", 100, 0, client_x), ("521", 0, 100))
    written(books, alpha, ("521", 98, 0), ("411", 0, 98, client_x))
    ids = [line.pk for line in lines_of(client_x)]
    refused("ECART_TROP_GRAND", matchings.match, books.pk, ids, mode="solde")
    parameters.set_platform("accounting.settlement_tolerance", 2)
    start = balances().get("658", 0)
    group = matchings.match(books.pk, ids, mode="solde")
    assert balances().get("658", 0) - start == 2
    assert group.gap_entry.label == "Écart de règlement · 411 · X"
    assert lines_of(client_x) == []


def test_only_open_lines_of_one_party_match(books, alpha, client_x):
    other = third_parties.create(
        books.pk, kind="client", account_id=account(books, "411").pk, code="Y", name="Y"
    )
    written(books, alpha, ("411", 100, 0, client_x), ("411", 0, 100, other))
    mine, theirs = lines_of(client_x), lines_of(other)
    code = "LETTRAGE_INCOHERENT"
    refused(code, matchings.match, books.pk, [mine[0].pk, theirs[0].pk])
    refused("LETTRAGE_DESEQUILIBRE", matchings.match, books.pk, [mine[0].pk])
    written(books, alpha, ("521", 100, 0), ("411", 0, 100, client_x))
    ids = [line.pk for line in lines_of(client_x)]
    matchings.match(books.pk, ids)
    refused(code, matchings.match, books.pk, ids)  # Déjà lettrées.


def test_proposals_by_reference_amount_then_sum(books, alpha, client_x):
    def row(debit, credit, number=""):
        written(
            books, alpha, ("411", debit, credit, client_x), ("521", credit, debit), number=number
        )

    row(100, 0, "F1")
    row(0, 60, "f1")
    row(75, 0)
    row(0, 75)
    row(10, 0)
    row(20, 0)
    row(30, 0)
    row(0, 50)
    found = matchings.proposals(lines_of(client_x))
    assert [(p["reason"], len(p["line_ids"]), p["gap"]) for p in found] == [
        ("reference", 2, 40),
        ("montant", 2, 0),
        ("somme", 3, 0),
    ]


# Délettrage et corrections.


def test_undoing_needs_a_reason_and_cancels_the_gap(exchange, alpha):
    parameters.set_platform("accounting.settlement_tolerance", 5)
    party = third_parties.create(
        exchange.pk, kind="client", account_id=account(exchange, "411").pk, code="Z", name="Z"
    )
    written(exchange, alpha, ("411", 100, 0, party), ("521", 0, 100))
    written(exchange, alpha, ("521", 97, 0), ("411", 0, 97, party))
    start = balances().get("658", 0)
    group = matchings.match(exchange.pk, [r.pk for r in lines_of(party)], mode="solde")
    gap = group.gap_entry
    refused(
        "LETTRAGE_ACTIF",
        entries.correct,
        exchange.pk,
        gap.pk,
        expected_version=gap.version,
        reason="x",
    )
    refused("MOTIF_OBLIGATOIRE", matchings.undo, exchange.pk, group.pk, reason=" ")
    matchings.undo(exchange.pk, group.pk, reason="Mauvaise facture")
    gap.refresh_from_db()
    assert gap.status == "corrigee" and balances().get("658", 0) == start
    # L'écart et son négatif se compensent ; la facture et le règlement sont de nouveau ouverts.
    assert [line.left for line in lines_of(party)] == [100, -97]
    refused("LETTRAGE_DEFAIT", matchings.undo, exchange.pk, group.pk, reason="Encore")


def test_an_unmatched_line_waits_for_a_person(books, alpha):
    bill = sale(alpha)
    settle(alpha, bill, 116, method(alpha, "carte"))
    book(*deliver())
    matchings.undo(books.pk, Matching.objects.get().pk, reason="Erreur de client")
    assert matchings.run(books.pk)["matched"] == 0
    assert len(left(books)) == 2


def test_correcting_an_entry_reopens_what_it_settled(books, alpha):
    bill = sale(alpha)
    sold = deliver()
    settle(alpha, bill, 116, method(alpha, "carte"))
    paid = deliver()
    book(*sold, *paid)
    entry = paid[0].entry
    entry.refresh_from_db()
    entries.correct(books.pk, entry.pk, expected_version=entry.version, reason="Doublon")
    # Le compte 515 se lettre aussi : sa ligne et celle qui l'annule.
    assert Matching.objects.get(account__number="515").origin == "correction"
    first, second = Matching.objects.filter(account__number="411").order_by("number")
    assert first.undone_reason == "Écriture corrigée : Doublon"
    assert (second.origin, second.undone_at) == ("correction", None)
    assert left(books) == [116]
    refused("LETTRAGE_CORRECTION", matchings.undo, books.pk, second.pk, reason="x")


def test_a_sealed_month_keeps_its_matchings(books, alpha, client_x):
    written(books, alpha, ("411", 100, 0, client_x), ("411", 0, 100, client_x))
    group = matchings.match(books.pk, [r.pk for r in lines_of(client_x)])
    day = periods.today()
    paul = colleague(alpha, "chef_comptable")
    seal = sealed(books, alpha.user, SimpleNamespace(pk=paul.user_id))
    Period.objects.filter(kind="mois", starts_on__lte=day, ends_on__gte=day).update(
        status="cloturee", closed_at=timezone.now(), seal=seal
    )
    refused("PERIODE_SCELLEE", matchings.undo, books.pk, group.pk, reason="x")


# Ce que la base garantit.


def _direct(group, line, amount):
    """Du SQL direct, contrôlé tout de suite."""
    with pytest.raises(DatabaseError), transaction.atomic():
        MatchingLine(matching=group, line=line, amount=amount).save()
        with connection.cursor() as cursor:
            cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")


def test_the_database_keeps_groups_true(books, alpha, client_x):
    written(books, alpha, ("411", 100, 0, client_x), ("521", 0, 100))
    written(books, alpha, ("521", 60, 0), ("411", 0, 60, client_x))
    lines = lines_of(client_x)
    group = matchings.match(books.pk, [r.pk for r in lines], mode="partiel")

    def fresh(party=client_x):
        row = Matching(
            ledger=books,
            account=client_x.account,
            third_party=party,
            number=99,
            origin="manuel",
            settled_on=periods.today(),
        )
        row.save()
        return row

    extra = fresh()
    _direct(extra, lines[0], 10)  # Déséquilibré.
    _direct(extra, lines[0], 60)  # Au-delà du montant de la ligne.
    _direct(extra, lines[1], 10)  # Du mauvais côté.
    _direct(extra, EntryLine.objects.filter(account__number="521").first(), 1)  # Autre compte.
    for change in (
        lambda: group.parts.update(amount=1),
        lambda: group.parts.all().delete(),
        lambda: Matching.objects.filter(pk=group.pk).update(number=50),
        lambda: Matching.objects.filter(pk=group.pk).delete(),
    ):
        with pytest.raises(DatabaseError), transaction.atomic():
            change()


def test_the_piece_is_part_of_the_fingerprint(books, alpha):
    sale(alpha)
    (sold,) = deliver()
    book(sold)
    entry = Entry.objects.get(pk=sold.entry_id)
    assert entry.lines.filter(piece_id__isnull=False).exists()
    assert chain.broken(Entry.objects.filter(pk=entry.pk)) == []
    lines = list(entry.lines.all())
    for line in lines:
        line.piece_id = None
    assert chain.digest(entry, lines, []) != entry.hash


# Balance âgée.


def test_aging_sorts_what_is_due_by_delay(books, alpha, client_x):
    today = periods.today()

    def due(days):
        return {"due_on": today - days * DAY}

    for amount, days in (
        (1, -5),
        (2, 0),
        (4, 30),
        (8, 31),
        (16, 60),
        (32, 61),
        (64, 90),
        (128, 91),
    ):
        written(books, alpha, ("411", amount, 0, client_x, due(days)), ("521", 0, amount))
    written(books, alpha, ("521", 5, 0), ("411", 0, 5, client_x))
    sites = {alpha.establishment.pk}
    found = matchings.aging(books, "clients", on=today, sites=sites)
    row = next(r for r in found["rows"] if r["code"] == "X")
    columns = (*matchings.BUCKETS, "unallocated", "total")
    assert [row[key] for key in columns] == [3, 4, 24, 96, 128, -5, 250]
    assert row["total"] == sum(line.debit - line.credit for line in client_x.lines.all())
    assert matchings.aging(books, "fournisseurs", on=today, sites=sites)["rows"] == []
    content, *_ = exports.run(
        books,
        "balance-agee-clients",
        "csv",
        start=today.replace(month=1, day=1),
        end=today,
        sites=sites,
        unit=D("0.01"),
    )
    assert "411;X;Société X;3,00;4,00;24,00;96,00;128,00;-5,00;250,00" in content.decode("utf-8")


def test_aging_at_a_past_date_ignores_later_payments(books, alpha, client_x):
    today = periods.today()
    before = today.replace(day=1) - DAY
    written(books, alpha, ("411", 100, 0, client_x), ("521", 0, 100), day=before)
    written(books, alpha, ("521", 100, 0), ("411", 0, 100, client_x), day=today)
    matchings.match(books.pk, [line.pk for line in lines_of(client_x)])
    sites = {alpha.establishment.pk}

    def total(day):
        rows = matchings.aging(books, "clients", on=day, sites=sites)["rows"]
        return sum(row["total"] for row in rows if row["code"] == "X")

    assert (total(before), total(today)) == (100, 0)


# Fiches fusionnées ou anonymisées (RG-TIE-06 et 07).


def test_merging_two_customers_joins_their_accounts(books, alpha):
    other = customers.create(kind="personne", first_name="Jean", last_name="Doublon", contacts=[])
    sale(alpha)
    sale(alpha, customer=other)
    book(*deliver())
    kept = ThirdParty.objects.get(source_id=alpha.customer.pk)
    gone = ThirdParty.objects.get(source_id=other.pk)
    third_parties.merged(alpha.customer, other)
    gone.refresh_from_db()
    assert (gone.merged_into_id, gone.status) == (kept.pk, "archive")
    today = periods.today()
    options = {"sites": {alpha.establishment.pk}}
    rows = matchings.aging(books, "clients", on=today, **options)["rows"]
    assert [(row["code"], row["total"]) for row in rows] == [(kept.code, 232)]
    report = reports.balance(
        books, start=today.replace(month=1, day=1), end=today, auxiliary=True, **options
    )
    assert [row["closing_debit"] for row in report["rows"]] == [232]
    # Les lignes des deux fiches se lettrent ensemble ; une pièce tardive suit la fiche gardée.
    written(books, alpha, ("521", 232, 0), ("411", 0, 232, kept))
    matchings.match(books.pk, [line.pk for line in lines_of(kept)])
    assert lines_of(kept) == []
    party = documents_party(other)
    assert third_parties.ensure(books, kept.account, party) == kept


def documents_party(customer):
    return Party("socle", str(customer.pk), customer.number, customer.display_name)


def test_a_customer_without_an_account_gives_it_to_the_kept_one(books, alpha):
    other = customers.create(kind="personne", first_name="Jean", last_name="Doublon", contacts=[])
    sale(alpha, customer=other)
    deliver()
    third_parties.merged(alpha.customer, other)
    row = ThirdParty.objects.get()
    assert (row.source_id, row.name) == (alpha.customer.pk, alpha.customer.display_name)
    row.refresh_from_db()
    alpha.customer.last_name, alpha.customer.first_name = "Client anonymisé", ""
    third_parties.anonymised(alpha.customer)
    row.refresh_from_db()
    assert row.name == "Client anonymisé"


# API.


def test_api_matches_undoes_and_shows_letters(client, books, alpha, client_x):
    client.force_login(with_mfa(alpha, colleague(alpha, "chef_comptable")))
    options = headers(alpha)
    written(books, alpha, ("411", 100, 0, client_x), ("521", 0, 100), number="F1")
    written(books, alpha, ("521", 60, 0), ("411", 0, 60, client_x), number="F1")
    waiting = client.get(reverse("accounting-matching-waiting"), headers=options).json()
    assert [(r["code"], r["debit"], r["credit"]) for r in waiting["rows"]] == [
        ("X", "100.00", "60.00")
    ]
    target = {"account": client_x.account_id, "third_party": client_x.pk}
    found = client.get(reverse("accounting-matching-open-lines"), target, headers=options).json()
    assert [(line["side"], line["left"]) for line in found["lines"]] == [
        ("debit", "100.00"),
        ("credit", "60.00"),
    ]
    (proposal,) = found["proposals"]
    assert (proposal["reason"], proposal["gap"]) == ("reference", "40.00")
    made = client.post(
        reverse("accounting-matching-list"),
        {"line_ids": proposal["line_ids"], "mode": "partiel"},
        content_type="application/json",
        headers=options,
    )
    assert made.status_code == 201, made.content
    assert made.json()["letters"] == matchings.letters(Matching.objects.get().number)
    assert [part["whole"] for part in made.json()["parts"]] == [False, True]
    book_ = client.get(
        reverse("accounting-account-ledger", args=[client_x.account_id]),
        {"third_party": client_x.pk},
        headers=options,
    ).json()
    assert {row["letters"] for row in book_["results"]} == {made.json()["letters"]}
    undone = client.post(
        reverse("accounting-matching-undo", args=[made.json()["id"]]),
        {"reason": "Erreur"},
        content_type="application/json",
        headers=options,
    )
    assert undone.json()["undone_reason"] == "Erreur"
    listed = client.get(reverse("accounting-matching-list"), target, headers=options).json()
    assert listed["count"] == 1
    aged = client.get(reverse("accounting-aging"), headers=options).json()
    assert aged["totals"]["total"] == "40.00"
    auto = client.post(reverse("accounting-matching-auto"), headers=options)
    assert auto.json() == {"matched": 0, "blocked": []}


def test_letters():
    assert [matchings.letters(n) for n in (1, 26, 27, 702, 703)] == ["A", "Z", "AA", "ZZ", "AAA"]


# Reprise des soldes.


def test_an_old_invoice_is_settled_by_a_new_payment(books, alpha):
    """Une facture reprise se lettre avec son règlement, reçu ensuite du Socle."""
    bill = sale(alpha)
    deliver()  # Sa propre écriture reste en brouillard : on ne reprend que la fiche.
    load(books, "numéro;intitulé\n101;Capital\n")
    customer = alpha.customer.number
    general = "compte;débit;crédit\n411;116;\n101;;116\n"
    detail = f"compte;code tiers;n° de pièce;débit;crédit\n411;{customer};{bill.number};116;\n"
    parameters.set_platform("accounting.self_validation_limit", 100_000)
    made = run(books, alpha, general, detail, confirm=True)
    entry = Entry.objects.get(pk=made["entry_id"])
    entries.validate(books.pk, entry.pk, expected_version=entry.version)
    party = ThirdParty.objects.get(source_id=alpha.customer.pk, account__number="411")
    line = entry.lines.get(account__number="411")
    assert (line.third_party_id, line.piece_id) == (party.pk, bill.pk)
    card = method(alpha, "carte")
    pay(alpha, 116, card, allocations=[{"invoice_id": bill.pk, "amount": None}])
    (paid,) = deliver()
    entries.validate(books.pk, paid.entry_id, expected_version=paid.entry.version)
    assert not matchings.open_lines(books).filter(account__number="411").exists()
