"""Travaux d'inventaire et clôture annuelle (Comptabilité, lot C-L9)."""

import datetime
from decimal import Decimal

import pytest
from django.db import DatabaseError, transaction
from django.urls import reverse

from apps.accounting.models import (
    BookSeal,
    Department,
    Entry,
    EntryLine,
    FiscalYear,
    InventoryWork,
    OpeningLine,
    Period,
    SealedBook,
)
from apps.accounting.services import (
    cash_flows,
    chain,
    closing,
    entries,
    hotel_results,
    inventory,
    matchings,
    openings,
    periods,
    reports,
    seals,
    statement_tables,
    statements,
    year_notes,
)
from apps.core.models import AuditLog, DomainEvent, Notification, StoredFile
from apps.core.services import files
from apps.socle.services import money

from .conftest import load
from .test_entries import book, books, fix, line, moves, party, service, with_mfa
from .test_ledger import account, as_colleague, colleague, headers, refused, second_place

__all__ = ["books"]
pytestmark = pytest.mark.django_db
D, DATE = Decimal, datetime.date
START, END = DATE(2026, 1, 1), DATE(2026, 12, 31)
JAN, NEXT = DATE(2027, 1, 1), DATE(2027, 5, 20)
PLAN = (
    "numéro;intitulé\n101;Capital\n118;Réserves\n121;Report à nouveau\n131;Bénéfice\n139;Perte\n"
    "245;Matériel\n2845;Amortissement du matériel\n311;Marchandises\n4081;Factures à recevoir\n"
    "476;Charges d'avance\n478;Écart de conversion actif\n479;Écart de conversion passif\n"
    "491;Dépréciation des clients\n162;Emprunts\n"
    "465;Associés, dividendes\n603;Variation de stock\n622;Loyers\n6594;Dépréciation de créances\n"
    "676;Pertes de change\n681;Dotations\n776;Gains de change\n891;Impôt\n441;État\n"
)


@pytest.fixture
def paul(alpha):
    return colleague(alpha, "chef_comptable")


@pytest.fixture
def year(books, alpha, paul, today):
    """L'exercice 2026 terminé, son plan, sa table publiée et l'exercice suivant ouvert."""
    load(books, PLAN)
    made = statement_tables.propose(books.pk)
    with as_colleague(alpha, paul):
        statement_tables.publish(books.pk, made.pk, expected_version=1)
    today.day = DATE(2027, 3, 10)
    periods.add_next_year(books.pk)
    return FiscalYear.objects.get(ledger=books, starts_on=START)


@pytest.fixture
def activity(year, books, alpha):
    """Capital 1000, vente 300, achat à crédit 100 : résultat 200."""
    book(books, alpha, moves(books, alpha, "521", "101", 1000), day=DATE(2026, 1, 20))
    book(books, alpha, moves(books, alpha, "521", "706", 300), day=DATE(2026, 1, 20))
    book(books, alpha, day=DATE(2026, 2, 10))  # 6054 à 401, 100.
    return year


def shut(year, last=12):
    for month in year.periods.filter(kind="mois", number__lte=last).order_by("number"):
        month.refresh_from_db()
        if month.status == "ouverte" or month.needs_review:
            periods.close(year.ledger_id, month.pk, expected_version=month.version)


def answer(year, *done):
    for code in inventory.WORKS:
        state = "fait" if code in done else "sans_objet"
        reason = "" if code in done else "Rien cette année"
        inventory.mark(year.ledger_id, year.pk, code, state=state, reason=reason)


def ready(year, *done):
    shut(year)
    answer(year, *done)
    closing.review(year.ledger_id, year.pk, note="Relu avec le cabinet")


def ask(year, number="131", **more):
    return closing.request(
        year.ledger_id, year.pk, result_account_id=account(year.ledger, number).pk, **more
    )


def finish(year, alpha, paul, number="131", **more):
    asked = ask(year, number, **more)
    with as_colleague(alpha, paul):
        closing.confirm(year.ledger_id, year.pk, expected_version=asked.version)
    year.refresh_from_db()
    return year


def codes(year, step=None):
    year.refresh_from_db()
    found = closing.checks(year.ledger, year)
    return {row["code"] for row in found if step in (None, row["step"])}


def sites(alpha):
    return {alpha.establishment.pk}


def closing_balances(ledger, alpha, start, end, **more):
    found = reports.balance(ledger, start=start, end=end, sites=sites(alpha), **more)
    return {row["number"]: row["closing_debit"] - row["closing_credit"] for row in found["rows"]}


def value(rows, code, key="amount"):
    return next(row[key] for row in rows if row["code"] == code)


def row(ledger, alpha, debit, credit, **more):
    fields = {
        "debit_account_id": account(ledger, debit).pk,
        "credit_account_id": account(ledger, credit).pk,
        "establishment_id": alpha.establishment.pk,
        **more,
    }
    if "6" in (debit[0], credit[0]) or "7" in (debit[0], credit[0]):
        fields.setdefault("department_id", service(ledger).pk)
    if credit == "401":
        fields["credit_party_id"] = party(ledger).pk
    return fields


def validated(ledger, entry):
    entry.refresh_from_db()
    return entries.validate(ledger.pk, entry.pk, expected_version=entry.version)


# Étapes et contrôles.


def test_each_step_waits_for_the_previous_one(activity, today):
    year = activity
    today.day = DATE(2026, 11, 1)
    assert "EXERCICE_EN_COURS" in codes(year, "mois")
    today.day = DATE(2027, 3, 10)
    found = closing.checks(year.ledger, year)
    assert {"PERIODE_NON_FERMEE", "TRAVAUX_RESTANTS", "REVISION_ABSENTE"} <= {
        r["code"] for r in found
    }
    steps = closing.steps(found, year)
    assert [step["open"] for step in steps] == [True, False, False, False, False]
    refused("CONTROLES_NON_LEVES", ask, year)
    shut(year)
    assert codes(year) == {"TRAVAUX_RESTANTS", "REVISION_ABSENTE"}
    refused("CONTROLES_NON_LEVES", closing.review, year.ledger_id, year.pk)
    answer(year)
    assert codes(year) == {"REVISION_ABSENTE"}
    closing.review(year.ledger_id, year.pk, note="Relu")
    assert codes(year) == set()
    steps = closing.steps([], year)
    assert all(step["open"] for step in steps) and not steps[-1]["done"]
    assert AuditLog.objects.filter(action="fiscal_year.review").exists()


def test_a_later_entry_makes_the_review_stale(activity, books, alpha):
    ready(activity)
    entry = inventory.write(
        books.pk,
        activity.pk,
        "amortissements",
        rows=[row(books, alpha, "681", "2845", amount=D(10))],
    )
    assert "BROUILLARD_RESTANT" in codes(activity)
    validated(books, entry)
    # L'amortissement écrit à la main n'a pas de fiche : l'écart se voit aussi (RG-IMM-03).
    assert codes(activity) == {"REVISION_PERIMEE", "IMMOBILISATIONS_ECART"}


def test_a_broken_chain_stops_the_closing(activity, monkeypatch):
    ready(activity)
    monkeypatch.setattr(chain, "broken", lambda rows: list(rows[:1]))
    refused("CHAINE_ROMPUE", ask, activity)


def test_waiting_and_linking_accounts(activity, books, alpha):
    load(books, "numéro;intitulé\n185;Liaison des établissements\n")
    book(books, alpha, moves(books, alpha, "4711", "185", 25), day=DATE(2026, 5, 2))
    found = {row["code"]: row for row in closing.checks(books, activity)}
    assert found["LIAISON_NON_SOLDEE"]["blocking"]
    assert not found["ATTENTE_NON_SOLDEE"]["blocking"]
    assert found["ATTENTE_NON_SOLDEE"]["detail"] == "4711 : 25.00"


def test_a_warning_needs_a_reason(activity, books, alpha, paul):
    book(books, alpha, moves(books, alpha, "4711", "521", 25), day=DATE(2026, 5, 2))
    ready(activity)
    refused("MOTIF_OBLIGATOIRE", ask, activity)
    kept = {"ATTENTE_NON_SOLDEE": "Virement à identifier"}
    year = finish(activity, alpha, paul, justifications=kept)
    assert year.seal.content["justifications"] == kept


# Travaux d'inventaire.


def test_a_work_is_answered(year, books, alpha):
    refused("MOTIF_OBLIGATOIRE", inventory.mark, books.pk, year.pk, "impot", state="sans_objet")
    refused("TRAVAIL_INCONNU", inventory.mark, books.pk, year.pk, "autre", state="fait")
    inventory.mark(books.pk, year.pk, "impot", state="sans_objet", reason="Déficit")
    assert "Impôt sur le résultat" not in inventory.remaining(year)
    inventory.mark(books.pk, year.pk, "impot", state="")
    assert not InventoryWork.objects.exists()
    rows = [row(books, alpha, "891", "441", amount=D(30))]
    entry = inventory.write(books.pk, year.pk, "impot", rows=rows)
    assert (entry.status, entry.period.kind, entry.entry_date) == ("brouillard", "inventaire", END)
    refused(
        "TRAVAIL_COMMENCE",
        inventory.mark,
        books.pk,
        year.pk,
        "impot",
        state="sans_objet",
        reason="x",
    )
    work = next(w for w in inventory.situation(year) if w["code"] == "impot")
    assert [e["reference"] for e in work["entries"]] == [chain.name(entry)]


def test_the_assistant_proposes_accounts_of_the_chart(year, books, alpha):
    found = inventory.propose(books, year, "charges_avance", sites(alpha))
    assert found["debit"].number == "476" and found["credit"] is None and found["reverses"]
    assert inventory.propose(books, year, "factures_non_parvenues", sites(alpha))[
        "credit"
    ].number.startswith("4081")
    assert inventory.propose(books, year, "conges_provisions", sites(alpha))["debit"] is None


def test_a_prepaid_charge_is_counted_in_days_and_reversed(year, books, alpha):
    """Loyer de 1 200 du 1er octobre 2026 au 30 septembre 2027 : 273 jours sur 365."""
    data = row(
        books,
        alpha,
        "476",
        "622",
        label="Loyer",
        base=D(1200),
        starts_on=DATE(2026, 10, 1),
        ends_on=DATE(2027, 9, 30),
    )
    entry = inventory.write(books.pk, year.pk, "charges_avance", rows=[data])
    assert entry.total == D("897.53")
    assert entry.lines.first().label == "Loyer · 273 jours sur 365 de 1200.00"
    # Janvier est déjà fermé : l'extourne passe au premier mois ouvert.
    shut(year)
    january = Period.objects.get(year__ledger=books, starts_on=JAN)
    periods.close(books.pk, january.pk, expected_version=january.version)
    validated(books, entry)
    back = Entry.objects.get(origin="extourne")
    assert back.entry_date == DATE(2027, 2, 1) and back.work == "charges_avance"
    assert back.lines.get(account__number="622").debit == D("897.53")
    data |= {"ends_on": DATE(2026, 12, 1)}
    refused("DATE_INVALIDE", inventory.write, books.pk, year.pk, "charges_avance", rows=[data])


def test_doubtful_customers(year, books, alpha):
    client = party(books, "411", "C1")
    sale = [
        line(books, alpha, "411", 500, third_party_id=client.pk),
        line(books, alpha, "706", 0, 500),
    ]
    book(books, alpha, sale, day=DATE(2026, 6, 1))
    found = inventory.propose(books, year, "creances_douteuses", sites(alpha))
    assert [(b["code"], b["amount"], b["older"]) for b in found["bases"]] == [("C1", 500, 500)]
    data = row(books, alpha, "6594", "491", label="C1", base=D(500), percent=D(40))
    entry = inventory.write(books.pk, year.pk, "creances_douteuses", rows=[data])
    assert entry.total == 200 and entry.lines.first().label == "C1 · 40 % de 500.00"
    assert entry.reverses_on is None
    data["percent"] = D(0)
    refused("MONTANT_INVALIDE", inventory.write, books.pk, year.pk, "impot", rows=[data])


def test_a_correction_stays_in_the_inventory_period(year, books, alpha):
    rows = [row(books, alpha, "681", "2845", amount=D(50))]
    entry = validated(books, inventory.write(books.pk, year.pk, "amortissements", rows=rows))
    negative, _ = entries.correct(
        books.pk, entry.pk, expected_version=entry.version, reason="Durée fausse"
    )
    assert (negative.period.kind, negative.entry_date) == ("inventaire", END)
    assert inventory.booked(year) == {}


def rate(value, day):
    money.add_rate(
        source="EUR",
        target="USD",
        rate=D(value),
        valid_at=datetime.datetime.combine(day, datetime.time(8), datetime.UTC),
    )


@pytest.fixture
def abroad(year, books, alpha, euro):
    """100 € dus par un client et 200 € en banque, comptés à 1,10 ; clôture à 1,05."""
    client = party(books, "411", "C1")
    euros = {"currency": "EUR", "rate": D("1.10"), "rate_date": DATE(2026, 6, 1)}
    book(
        books,
        alpha,
        [
            line(
                books, alpha, "411", 110, third_party_id=client.pk, original_amount=D(100), **euros
            ),
            line(books, alpha, "521", 220, original_amount=D(200), **euros),
            line(books, alpha, "706", 0, 330),
        ],
        day=DATE(2026, 6, 1),
    )
    return year


def convert(year):
    ids = {
        name: account(year.ledger, number).pk
        for name, number in (
            ("debit_id", "478"),
            ("credit_id", "479"),
            ("loss_id", "676"),
            ("gain_id", "776"),
        )
    }
    return inventory.write_conversion(
        year.ledger_id, year.pk, department_id=service(year.ledger).pk, **ids
    )


def test_conversion_gaps_at_the_closing_rate(abroad, books, alpha):
    found = inventory.propose(books, abroad, "conversion", sites(alpha))
    assert found["missing"] == ["EUR"]
    refused("TAUX_CHANGE_ABSENT", convert, abroad)
    rate("1.05", DATE(2026, 12, 31))
    rate("2", DATE(2027, 1, 2))  # Un taux d'après la clôture ne compte pas.
    found = inventory.propose(books, abroad, "conversion", sites(alpha))
    gaps = {row["account"].number: row for row in found["gaps"]}
    assert (gaps["411"]["gap"], gaps["521"]["gap"]) == (D(-5), D(-10))
    latent, bank = convert(abroad)
    refused("TRAVAIL_COMMENCE", convert, abroad)
    assert latent.reverses_on == JAN and bank.reverses_on is None
    for entry in (latent, bank):
        validated(books, entry)
    closed = closing_balances(books, alpha, START, END)
    assert (closed["478"], closed["411"], closed["521"], closed["676"]) == (5, 105, 210, 10)
    assert inventory.propose(books, abroad, "conversion", sites(alpha))["gaps"] == []
    back = Entry.objects.get(origin="extourne")
    validated(books, back)
    assert closing_balances(books, alpha, JAN, DATE(2027, 1, 31))["411"] == 110


def test_an_advance_is_not_revalued(year, books, alpha, euro):
    load(books, "numéro;intitulé\n419;Avances reçues\n")
    rate("2", DATE(2026, 12, 31))
    money_in = {"currency": "EUR", "original_amount": D(100), "rate": D(1), "rate_date": END}
    client = party(books, "419", "C1") if account(books, "419").is_control else None
    book(
        books,
        alpha,
        [
            line(books, alpha, "521", 100),
            line(books, alpha, "419", 0, 100, third_party_id=client and client.pk, **money_in),
        ],
        day=DATE(2026, 6, 1),
    )
    assert inventory.conversion(books, year)["rows"] == []


# Clôture.


def test_two_people_close_the_year(activity, books, alpha, paul):
    ready(activity)
    asked = ask(activity)
    assert Notification.objects.filter(kind="fiscal_year.closing", membership=paul).exists()
    refused(
        "AUTO_APPROBATION", closing.confirm, books.pk, activity.pk, expected_version=asked.version
    )
    refused("DEMANDE_EN_COURS", ask, activity)
    # La demande annuelle ne se prononce pas comme une clôture mensuelle.
    with as_colleague(alpha, paul):
        refused("DEMANDE_ABSENTE", seals.confirm, books.pk, asked.pk, expected_version=1)
        closing.cancel(books.pk, activity.pk, expected_version=asked.version)
    year = finish(activity, alpha, paul)
    assert year.status == "cloture" and year.seal.status == "scellee"
    assert not year.periods.exclude(status="cloturee").exists()
    entry = Entry.objects.get(origin="cloture")
    assert (entry.period.kind, entry.entry_date, entry.status) == ("inventaire", END, "validee")
    assert entry.lines.get(account__number="131").credit == 200
    event = DomainEvent.objects.get(kind="accounting.fiscal_year_closed")
    assert event.payload["year_id"] == str(year.pk)
    assert seals.broken(books) == [] and chain.broken(Entry.objects.all()) == []


def test_the_opening_is_the_closing(activity, books, alpha, paul):
    """RG-CLA-01 : compte par compte et tiers par tiers."""
    before = openings.show(books, activity, sites(alpha))
    assert not before["definitive"]
    assert before["debit"] == before["credit"] == 1300
    assert [r["number"] for r in before["rows"]] == ["101", "13", "401", "521"]
    ready(activity)
    year = finish(activity, alpha, paul)
    after = openings.show(books, year, sites(alpha))
    assert after["definitive"] and after["debit"] == after["credit"] == 1300
    assert [r["number"] for r in after["rows"]] == ["101", "131", "401", "521"]
    opened = reports.balance(books, start=JAN, end=DATE(2027, 1, 31), sites=sites(alpha))
    kept = {
        r["number"]: r["opening_debit"] - r["opening_credit"]
        for r in opened["rows"]
        if r["opening_debit"] or r["opening_credit"]
    }
    assert kept == {r["number"]: r["debit"] - r["credit"] for r in after["rows"]}
    assert opened["prior_result"] == 0
    # La facture encore due est reprise avec sa pièce.
    owed = OpeningLine.objects.get(account__number="401")
    assert owed.source.entry.document_number == "F-77" and owed.third_party.code == "F1"
    exported = list(openings.rows(books, FiscalYear.objects.get(starts_on=JAN), sites(alpha), D(1)))
    assert len(exported) == 4
    assert list(openings.rows(books, year, sites(alpha), D(1))) == []


def test_a_later_payment_does_not_change_the_opening(activity, books, alpha, paul):
    ready(activity)
    pay = [line(books, alpha, "401", 100), line(books, alpha, "521", 0, 100)]
    entry = book(books, alpha, pay, day=DATE(2027, 1, 15))
    ids = list(EntryLine.objects.filter(account__number="401").values_list("pk", flat=True))
    matchings.match(books.pk, ids)
    assert entry.status == "validee"
    finish(activity, alpha, paul)
    assert OpeningLine.objects.get(account__number="401").credit == 100


def test_the_income_statement_survives_the_closing(activity, books, alpha, paul):
    ready(activity)
    table = statement_tables.published(books)
    asked = {"start": START, "end": END, "sites": sites(alpha)}
    before = statements.compute(books, table.items, whole=True, **asked)
    balance = closing_balances(books, alpha, START, END)
    finish(activity, alpha, paul)
    after = statements.compute(books, table.items, whole=True, **asked)
    for name in ("assets", "liabilities", "income"):
        assert [r["amount"] for r in after[name]] == [r["amount"] for r in before[name]]
    assert value(after["income"], "XI") == value(after["liabilities"], "CJ") == 200
    assert closing_balances(books, alpha, START, END) == balance and balance["706"] == -300
    settled = closing_balances(books, alpha, START, END, settled=True)
    assert settled["706"] == 0 and settled["131"] == -200
    kept = statements.show(books, whole=True, **asked)
    assert kept["final"] and value(kept["income"], "XI") == 200
    hotel = hotel_results.show(books, start=START, end=END, sites=sites(alpha))
    assert hotel["totals"]["net"]["amount"] == 200


def test_a_closed_year_never_moves(activity, books, alpha, paul):
    ready(activity)
    year = finish(activity, alpha, paul)
    refused("EXERCICE_CLOTURE", closing.review, books.pk, year.pk)
    refused("EXERCICE_CLOTURE", inventory.mark, books.pk, year.pk, "impot", state="")
    refused("EXERCICE_CLOTURE", year_notes.write, books.pk, year.pk, "faits", "x")
    entry = Entry.objects.get(origin="cloture")
    refused(
        "ECRITURE_IMMUABLE",
        entries.correct,
        books.pk,
        entry.pk,
        expected_version=entry.version,
        reason="x",
    )
    for change in (
        lambda: FiscalYear.objects.filter(pk=year.pk).update(status="ouvert", seal=None),
        lambda: OpeningLine.objects.all().update(debit=1),
        lambda: OpeningLine.objects.all().delete(),
        lambda: InventoryWork.objects.all().delete(),
        lambda: BookSeal.objects.filter(pk=year.seal_id).update(hash="0" * 64),
    ):
        with pytest.raises(DatabaseError), transaction.atomic():
            change()


def test_books_are_kept(activity, books, alpha, paul):
    year_notes.write(books.pk, activity.pk, "faits", "Ouverture de l'hôtel.\nDeuxième ligne.")
    ready(activity)
    draft, kept = closing.book(books, activity, SealedBook.Kind.INVENTORY)
    assert draft.startswith(b"%PDF") and not kept
    year = finish(activity, alpha, paul)
    kinds = set(year.seal.books.values_list("kind", flat=True))
    assert kinds == set(SealedBook.Kind.values)
    for kind in ("flux-et-notes", "livre-inventaire", "a-nouveaux"):
        content, kept = closing.book(books, year, SealedBook.Kind(kind))
        assert content.startswith(b"%PDF") and kept
    stored = StoredFile.objects.get(pk=year.seal.books.get(kind="balance").file_id)
    assert files.read(stored).startswith(b"%PDF")
    flows, notes = closing.shown_annexes(books, year, sites(alpha))
    assert value(flows["rows"], "ZH") == "1300.00"
    assert value(notes, "faits", "text").startswith("Ouverture")


def test_a_loss_goes_to_its_account(year, books, alpha, paul):
    book(books, alpha, moves(books, alpha, "521", "101", 1000), day=DATE(2026, 1, 20))
    book(books, alpha, day=DATE(2026, 2, 10))
    assert closing.result_accounts(books, D(-100))[0].number == "139"
    refused("COMPTE_INVALIDE", ask, year, "101")
    ready(year)
    finish(year, alpha, paul, "139")
    assert Entry.objects.get(origin="cloture").lines.get(account__number="139").debit == 100


def test_each_place_settles_its_own_result(activity, books, alpha, paul):
    other = second_place(alpha)
    far = {"establishment_id": other.pk}
    rows = [line(books, alpha, "6054", 50, **far), line(books, alpha, "571", 0, 50, **far)]
    book(books, alpha, rows, day=DATE(2026, 3, 1))
    shut_with_reasons(activity)
    answer(activity)
    closing.review(books.pk, activity.pk)
    reasons = {row["code"]: "Vu" for row in closing.checks(books, activity)}
    year = finish(activity, alpha, paul, justifications=reasons)
    parts = {row["establishment_id"]: row["amount"] for row in openings.settled_result(year)}
    assert parts == {alpha.establishment.pk: 200, other.pk: -50}
    # Affectation au prorata : chaque établissement s'équilibre, le total est exact.
    lines = [
        {"account_id": account(books, "118").pk, "amount": D(20)},
        {"account_id": account(books, "121").pk, "amount": D(130)},
    ]
    entry = closing.appropriate(books.pk, year.pk, day=NEXT_OPEN, lines=lines)
    moved = {}
    for part in entry.lines.select_related("account"):
        number = part.account.number
        moved[number] = moved.get(number, 0) + part.credit - part.debit
    assert moved == {"131": -150, "118": 20, "121": 130}


NEXT_OPEN = DATE(2027, 3, 5)


def shut_with_reasons(year):
    for month in year.periods.filter(kind="mois").order_by("number"):
        month.refresh_from_db()
        found = periods.checks(year.ledger, month)
        reasons = {row["code"]: "Vu" for row in found}
        periods.close(
            year.ledger_id, month.pk, expected_version=month.version, justifications=reasons
        )


def test_the_result_is_appropriated_once(activity, books, alpha, paul):
    reserve = {"account_id": account(books, "118").pk, "amount": D(200)}
    refused(
        "EXERCICE_OUVERT",
        closing.appropriate,
        books.pk,
        activity.pk,
        day=NEXT_OPEN,
        lines=[reserve],
    )
    ready(activity)
    year = finish(activity, alpha, paul)
    short = [{**reserve, "amount": D(150)}]
    for code, day, lines in (
        ("AFFECTATION_INCOMPLETE", NEXT_OPEN, short),
        ("DATE_INVALIDE", END, [reserve]),
        ("MONTANT_INVALIDE", NEXT_OPEN, [{**reserve, "amount": D(-1)}]),
    ):
        refused(code, closing.appropriate, books.pk, year.pk, day=day, lines=lines)
    entry = closing.appropriate(books.pk, year.pk, day=NEXT_OPEN, lines=[reserve])
    assert entry.status == "brouillard" and entry.year.starts_on == JAN
    refused(
        "RESULTAT_AFFECTE",
        closing.appropriate,
        books.pk,
        year.pk,
        day=NEXT_OPEN,
        lines=[reserve],
    )
    validated(books, entry)
    assert closing_balances(books, alpha, JAN, NEXT_OPEN)["131"] == 0
    assert closing.appropriation(books, year)["status"] == "validee"


def test_the_next_year_seals_after_this_one(activity, books, alpha, paul):
    """Une clôture informatique de janvier attend celle de l'exercice d'avant."""
    shut(activity)
    january = Period.objects.select_related("year").get(year__ledger=books, starts_on=JAN)
    periods.close(books.pk, january.pk, expected_version=january.version)
    january.refresh_from_db()
    assert "EXERCICE_PRECEDENT" in {r["code"] for r in seals.checks(books, january)}
    # Décembre se clôture d'abord seul : les livres de l'année suivent, sans rompre la chaîne.
    december = activity.periods.get(number=12)
    asked = seals.request(books.pk, period_id=december.pk)
    with as_colleague(alpha, paul):
        seals.confirm(books.pk, asked.pk, expected_version=1)
    assert not statements.show(books, start=START, end=END, sites=sites(alpha), whole=True)["final"]
    answer(activity)
    closing.review(books.pk, activity.pk)
    finish(activity, alpha, paul)
    assert statements.show(books, start=START, end=END, sites=sites(alpha), whole=True)["final"]
    assert "EXERCICE_PRECEDENT" not in {r["code"] for r in seals.checks(books, january)}
    asked = seals.request(books.pk, period_id=january.pk)
    with as_colleague(alpha, paul):
        seals.confirm(books.pk, asked.pk, expected_version=1)
    assert seals.broken(books) == []


# Flux et notes.


def flows(ledger, alpha, start=START, end=END):
    found = cash_flows.compute(ledger, start=start, end=end, sites=sites(alpha))
    assert found["problems"] == []
    return {row["code"]: row["amount"] for row in found["rows"]}


def test_cash_flows_find_the_treasury(activity, books, alpha):
    book(books, alpha, moves(books, alpha, "245", "521", 400), day=DATE(2026, 4, 1))
    book(books, alpha, moves(books, alpha, "521", "162", 150), day=DATE(2026, 4, 2))
    rows = [
        line(books, alpha, "681", 80, department_id=service(books).pk),
        line(books, alpha, "2845", 0, 80),
    ]
    book(books, alpha, rows, day=DATE(2026, 6, 30))
    # Cession à 90 d'un matériel de 100, amorti de 20.
    sale = [
        line(books, alpha, "2845", 20),
        line(books, alpha, "81", 80),
        line(books, alpha, "245", 0, 100),
        line(books, alpha, "521", 90),
        line(books, alpha, "82", 0, 90),
    ]
    book(books, alpha, sale, day=DATE(2026, 7, 1))
    found = flows(books, alpha)
    assert found["ZA"] == 0
    assert (found["FA"], found["FE"]) == (200, 100)  # La dotation ne coûte pas d'argent.
    assert (found["FG"], found["FI"], found["FK"], found["FO"]) == (-400, 90, 1000, 150)
    assert found["ZG"] == found["ZH"] == 1140


def test_the_next_year_starts_from_the_closing_treasury(activity, books, alpha, paul):
    ready(activity)
    finish(activity, alpha, paul)
    book(books, alpha, moves(books, alpha, "521", "706", 40), day=DATE(2027, 3, 1))
    found = flows(books, alpha, JAN, DATE(2027, 12, 31))
    assert (found["ZA"], found["FA"], found["FN"], found["ZH"]) == (1300, 40, 0, 1340)


def test_every_account_has_a_flow():
    for number in range(10, 90):
        if str(number)[0] in "5" or str(number)[1] == "0" and str(number)[0] not in "12346":
            continue
        for credit in (False, True):
            assert cash_flows._line(str(number), credit), number


def test_notes_are_computed_and_written(activity, books, alpha):
    refused("NOTE_INCONNUE", year_notes.write, books.pk, activity.pk, "autre", "x")
    year_notes.write(books.pk, activity.pk, "engagements", "  Caution bancaire  ")
    assert "Engagements hors bilan" not in year_notes.missing(activity)
    found = {note["code"]: note for note in year_notes.compute(books, activity, sites(alpha))}
    assert found["engagements"]["text"] == "Caution bancaire"
    assert found["ventes"]["total"] == [300, None]
    assert found["capitaux"]["rows"][0]["amounts"] == [0, 1000, 0, 1000]
    assert found["dettes"]["total"] == [100]
    year_notes.write(books.pk, activity.pk, "engagements", "")
    assert "Engagements hors bilan" in year_notes.missing(activity)


# Routes.


def url(name, year, *more):
    return reverse(f"accounting-{name}", args=[year.pk, *more])


def test_the_whole_closing_by_the_api(client, activity, books, alpha, paul):
    fix("accounting.attachment_threshold", 1000)
    client.force_login(alpha.user)
    options = {"headers": headers(alpha), "content_type": "application/json"}
    shut(activity)
    body = client.get(url("year-closing", activity), headers=headers(alpha)).json()
    assert body["due_on"] == "2027-04-30" and body["result"] == "200.00"
    assert body["result_accounts"][0]["number"] == "131" and not body["closed"]
    proposal = client.get(url("year-work", activity, "impot"), headers=headers(alpha)).json()
    assert proposal["debit"]["number"] == "891"
    rows = [
        {
            "debit_account_id": proposal["debit"]["id"],
            "credit_account_id": proposal["credit"]["id"],
            "establishment_id": str(alpha.establishment.pk),
            "amount": "60",
        }
    ]
    made = client.post(url("year-work", activity, "impot"), {"rows": rows}, **options)
    assert made.status_code == 201, made.json()
    validated(books, Entry.objects.get(work="impot"))
    for code in inventory.WORKS:
        state = {"state": "fait"} if code == "impot" else {"state": "sans_objet", "reason": "Non"}
        response = client.put(url("year-work", activity, code), state, **options)
        assert response.status_code == 200, response.json()
    response = client.put(url("year-note", activity, "faits"), {"text": "Bonne année"}, **options)
    assert (
        next(n for n in response.json()["notes"] if n["code"] == "faits")["text"] == "Bonne année"
    )
    assert client.post(url("year-review", activity), {}, **options).status_code == 200
    chosen = {"result_account_id": str(account(books, "131").pk)}
    body = client.post(url("year-closing", activity), chosen, **options).json()
    assert body["pending"]["requested_by_me"]
    client.force_login(with_mfa(alpha, paul))
    body = client.post(url("year-closing-confirm", activity), {"version": 1}, **options).json()
    assert body["closed"] and body["result"] == "140.00", body
    assert body["appropriation"]["amount"] == "140.00"
    assert "livre-inventaire" in body["done"]["books"]
    body = client.get(url("year-opening", activity), headers=headers(alpha)).json()
    assert body["definitive"] and body["debit"] == body["credit"]
    body = client.get(url("year-annexes", activity), headers=headers(alpha)).json()
    assert body["definitive"] and body["flows"][-1]["amount"] == "1300.00"
    pdf = client.get(url("year-book", activity, "a-nouveaux"), headers=headers(alpha))
    assert pdf.content.startswith(b"%PDF")
    lines = [{"account_id": str(account(books, "118").pk), "amount": "140"}]
    sent = {"day": "2027-03-05", "lines": lines}
    body = client.post(url("year-appropriation", activity), sent, **options)
    assert body.status_code == 201 and body.json()["appropriation"]["status"] == "brouillard"


def test_only_a_chief_accountant_closes(client, activity, alpha):
    anne = colleague(alpha, "comptable", "anne")
    client.force_login(with_mfa(alpha, anne))
    options = {"headers": headers(alpha), "content_type": "application/json"}
    assert client.get(url("year-closing", activity), headers=headers(alpha)).status_code == 200
    assert client.post(url("year-closing", activity), {}, **options).status_code == 403
    assert client.post(url("year-review", activity), {}, **options).status_code == 403
    answer_ = client.put(url("year-work", activity, "impot"), {"state": "fait"}, **options)
    assert answer_.status_code == 200
    assert Department.objects.exists()


def test_exports_list_the_opening(activity, books, alpha, paul):
    assert "a-nouveaux" in reports.KINDS
    rows = reports.rows_of(
        books, "a-nouveaux", start=JAN, end=DATE(2027, 12, 31), sites=sites(alpha), unit=D("0.01")
    )
    assert [cells[0] for cells in rows] == ["101", "401", "521", "13"]
