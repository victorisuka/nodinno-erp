"""Écritures, tiers, empreintes et états (Comptabilité, lot C-L2)."""

import csv
import datetime
import hashlib
import io
from decimal import Decimal

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import DatabaseError, connection, transaction
from django.urls import reverse
from django.utils import timezone

from apps.accounting.models import (
    Account,
    Department,
    Entry,
    EntryFile,
    EntryLine,
    Journal,
    Period,
    ThirdParty,
)
from apps.accounting.services import (
    accounts,
    chain,
    departments,
    entries,
    exports,
    journals,
    ledgers,
    periods,
    reports,
    third_parties,
)
from apps.core.context import tenant_context
from apps.core.models import AuditLog, DomainEvent, Establishment, Notification, User, UserMfa
from apps.core.services import modules, parameters
from apps.core.services.legal_entities import VersionConflict
from apps.socle.models import Currency
from apps.socle.services import money

from .conftest import load
from .test_ledger import (
    account,
    as_colleague,
    close,
    colleague,
    headers,
    month,
    refused,
    second_place,
)

pytestmark = pytest.mark.django_db
D = datetime.date
TODAY = D(2026, 3, 5)
PDF = b"%PDF-1.4 facture"


@pytest.fixture
def books(active):
    """Dossier actif, un seul comptable : ni seuil de validation, ni justificatif."""
    load(active, "numéro;intitulé\n6052;Eau\n6054;Fournitures\n4711;Attente\n18;Liaison\n")
    fix("accounting.self_validation_limit", 1000)
    fix("accounting.attachment_threshold", 1000)
    return active


def fix(key, value):
    parameters.update("organisation", values={key: value})


def service(ledger, code="ADM"):
    return Department.objects.get(ledger=ledger, code=code)


def party(ledger, number="401", code="F1"):
    found = ThirdParty.objects.filter(ledger=ledger, code=code).first()
    return found or third_parties.create(
        ledger.pk, kind="fournisseur", account_id=account(ledger, number).pk, code=code, name=code
    )


def line(ledger, tenant, number, debit=0, credit=0, **more):
    row = {
        "account_id": account(ledger, number).pk,
        "establishment_id": tenant.establishment.pk,
        "debit": Decimal(debit),
        "credit": Decimal(credit),
    }
    if number[0] in "67":
        row["department_id"] = service(ledger).pk
    if number == "401":
        row["third_party_id"] = party(ledger).pk
    return {**row, **more}


def content(ledger, tenant, lines=None, day=TODAY, journal="OD", **more):
    return {
        "journal_id": Journal.objects.get(ledger=ledger, code=journal).pk,
        "entry_date": day,
        "document_date": day,
        "document_number": "F-77",
        "label": "Fournitures",
        "lines": lines or [line(ledger, tenant, "6054", 100), line(ledger, tenant, "401", 0, 100)],
        **more,
    }


def write(ledger, tenant, lines=None, **more):
    return entries.create(ledger.pk, content(ledger, tenant, lines, **more))


def book(ledger, tenant, lines=None, **more):
    row = write(ledger, tenant, lines, **more)
    return entries.validate(ledger.pk, row.pk, expected_version=row.version)


def moves(ledger, tenant, debit, credit, amount):
    return [line(ledger, tenant, debit, amount), line(ledger, tenant, credit, 0, amount)]


def with_mfa(tenant, member):
    with tenant_context(user_id=member.user_id):
        UserMfa.objects.create(
            user_id=member.user_id, secret="inutilise", confirmed_at=timezone.now()
        )
        return User.objects.get(pk=member.user_id)


# Saisie.


def test_a_draft_has_a_provisional_number(books, alpha):
    row = write(books, alpha)
    assert (row.status, row.number, row.total) == ("brouillard", None, 100)
    assert chain.name(row) == "OD-B1" and chain.name(write(books, alpha)) == "OD-B2"
    assert [x.position for x in row.lines.all()] == [1, 2]


@pytest.mark.parametrize(
    ("code", "change"),
    [
        ("ECRITURE_DESEQUILIBREE", lambda rows: rows[0].update(debit=Decimal(99))),
        ("ECRITURE_INCOMPLETE", lambda rows: rows.pop()),
        ("ECRITURE_INCOMPLETE", lambda rows: rows[0].update(credit=Decimal(1))),
        ("ECRITURE_INCOMPLETE", lambda rows: rows[0].update(debit=Decimal(0))),
        ("ECRITURE_INCOMPLETE", lambda rows: rows[0].update(debit=Decimal("99.999"))),
        ("MONTANT_NEGATIF", lambda rows: rows[0].update(debit=Decimal(-100))),
        ("AXE_OBLIGATOIRE", lambda rows: rows[0].update(department_id=None)),
        ("AUXILIAIRE_OBLIGATOIRE", lambda rows: rows[1].update(third_party_id=None)),
        ("ECRITURE_INCOMPLETE", lambda rows: rows[0].update(account_id=None)),
        ("AXE_OBLIGATOIRE", lambda rows: rows[0].update(establishment_id=None)),
    ],
)
def test_an_incomplete_entry_is_refused(books, alpha, code, change):
    data = content(books, alpha)
    change(data["lines"])
    refused(code, entries.create, books.pk, data)
    assert not Entry.objects.exists()


def test_accounts_that_take_no_entry(books, alpha):
    rows = moves(books, alpha, "40", "571", 10)
    refused("COMPTE_SUBDIVISE", write, books, alpha, rows)
    cash = account(books, "571")
    accounts.update(books.pk, cash.pk, expected_version=cash.version, is_reserved=True)
    rows = moves(books, alpha, "4711", "571", 10)
    refused("COMPTE_RESERVE", write, books, alpha, rows)
    assert entries.create(books.pk, content(books, alpha, rows), reserved=True)
    bank = account(books, "521")
    accounts.set_status(books.pk, bank.pk, expected_version=bank.version, status="ferme")
    refused("COMPTE_FERME", write, books, alpha, moves(books, alpha, "4711", "521", 10))


def test_the_date_chooses_the_period(books, alpha, today):
    refused("PERIODE_A_VENIR", write, books, alpha, day=D(2026, 4, 1))
    refused("PERIODE_ABSENTE", write, books, alpha, day=D(2025, 12, 31))
    close(books, 1)
    refused("PERIODE_FERMEE", write, books, alpha, day=D(2026, 1, 15))
    refused("PERIODE_ABSENTE", write, books, alpha, inventory=True)
    refused("JOURNAL_RESERVE", write, books, alpha, journal="AN")
    today.day = D(2027, 1, 5)
    periods.open_due(books)
    last = write(books, alpha, day=D(2026, 12, 31), inventory=True)
    assert last.period.kind == "inventaire"


def test_each_place_balances(books, alpha):
    other = second_place(alpha)
    rows = moves(books, alpha, "571", "4711", 50)
    rows[1]["establishment_id"] = other.pk
    refused("ETABLISSEMENTS_DESEQUILIBRES", write, books, alpha, rows)
    rows += moves(books, alpha, "18", "18", 50)
    rows[2]["establishment_id"], rows[3]["establishment_id"] = other.pk, alpha.establishment.pk
    assert write(books, alpha, rows).total == 100


def test_a_foreign_amount_follows_its_rate(books, alpha):
    if not Currency.objects.filter(code="CDF").exists():
        money.add_currency(code="CDF", name="Franc congolais")
    foreign = {"currency": "CDF", "rate": Decimal("0.0004"), "rate_date": D(2026, 3, 5)}
    rows = moves(books, alpha, "571", "4711", 10)
    rows[0] |= {**foreign, "original_amount": Decimal(25000)}
    kept = write(books, alpha, rows).lines.first()
    assert (kept.currency, kept.original_amount, kept.debit) == ("CDF", 25000, 10)
    rows[0]["original_amount"] = Decimal(26000)
    refused("CONVERSION", write, books, alpha, rows)
    rows[0]["original_amount"] = None
    refused("ECRITURE_INCOMPLETE", write, books, alpha, rows)
    cash = account(books, "521")
    accounts.update(books.pk, cash.pk, expected_version=cash.version, currency="CDF")
    refused("ECRITURE_INCOMPLETE", write, books, alpha, moves(books, alpha, "521", "4711", 10))


def test_a_draft_is_rewritten_or_deleted(books, alpha):
    row = write(books, alpha)
    entries.attach(books.pk, row.pk, name="Facture", content=PDF)
    data = content(books, alpha, moves(books, alpha, "6052", "571", 40), label="Eau")
    with pytest.raises(VersionConflict):
        entries.update(books.pk, row.pk, data, expected_version=9)
    row = entries.update(books.pk, row.pk, data, expected_version=1)
    assert (row.total, row.label, row.lines.count()) == (40, "Eau", 2)
    entries.remove(books.pk, row.pk, expected_version=2)
    assert not Entry.objects.exists() and not EntryFile.objects.exists()
    assert AuditLog.objects.filter(action="journal_entry.delete").exists()


# Validation.


def test_validation_numbers_and_chains(books, alpha):
    first, other = write(books, alpha), write(books, alpha, journal="AC")
    second = book(books, alpha)
    first = entries.validate(books.pk, first.pk, expected_version=1)
    other = entries.validate(books.pk, other.pk, expected_version=1)
    # Le numéro suit l'ordre de validation, journal par journal.
    assert [second.number, first.number, other.number] == [1, 2, 1]
    assert (second.previous_hash, first.previous_hash) == ("", second.hash)
    assert chain.name(first) == "OD-2026-000002"
    assert not chain.broken(Entry.objects.all())
    told = DomainEvent.objects.filter(kind="accounting.entry_validated")
    assert {event.payload["reference"] for event in told} >= {"OD-2026-000001", "OD-2026-000002"}
    refused("ECRITURE_IMMUABLE", entries.validate, books.pk, first.pk, expected_version=2)
    refused("ECRITURE_IMMUABLE", entries.remove, books.pk, first.pk, expected_version=2)
    refused("ECRITURE_IMMUABLE", entries.attach, books.pk, first.pk, name="x", content=PDF)


def test_the_author_does_not_validate_above_the_limit(books, alpha):
    fix("accounting.self_validation_limit", 99)
    row = write(books, alpha)
    refused("AUTO_APPROBATION", entries.validate, books.pk, row.pk, expected_version=1)
    refused("AUCUN_VALIDEUR", entries.submit, books.pk, row.pk, expected_version=1)
    chief = colleague(alpha, "chef_comptable")
    row = entries.submit(books.pk, row.pk, expected_version=1)
    assert row.status == "a_approuver"
    told = Notification.objects.get(membership=chief, kind="journal_entry.to_validate")
    assert told.params["reference"] == "OD-B1"
    with as_colleague(alpha, chief):
        refused(
            "MOTIF_OBLIGATOIRE", entries.send_back, books.pk, row.pk, expected_version=2, reason=" "
        )
        row = entries.send_back(books.pk, row.pk, expected_version=2, reason="Mauvais compte")
    assert (row.status, row.reason_back) == ("brouillard", "Mauvais compte")
    assert Notification.objects.filter(kind="journal_entry.sent_back").exists()
    row = entries.submit(books.pk, row.pk, expected_version=3)
    with as_colleague(alpha, chief):
        # Qui modifie l'écriture n'est plus un second regard.
        row = entries.update(books.pk, row.pk, content(books, alpha), expected_version=4)
        assert row.status == "brouillard"
        refused("AUTO_APPROBATION", entries.validate, books.pk, row.pk, expected_version=5)


def test_a_proof_is_needed_above_the_threshold(books, alpha):
    fix("accounting.attachment_threshold", 0)
    row = write(books, alpha)
    refused("JUSTIFICATIF_OBLIGATOIRE", entries.validate, books.pk, row.pk, expected_version=1)
    refused("JUSTIFICATIF_OBLIGATOIRE", entries.submit, books.pk, row.pk, expected_version=1)
    refused("DOCUMENT_INVALIDE", entries.attach, books.pk, row.pk, name="x", content=b"MZ")
    entries.attach(books.pk, row.pk, name="Facture", content=PDF)
    assert entries.validate(books.pk, row.pk, expected_version=1).number == 1


def test_a_role_ceiling_limits_validation(books, alpha):
    row = write(books, alpha)
    refused(
        "PLAFOND_DEPASSE",
        entries.validate,
        books.pk,
        row.pk,
        expected_version=1,
        limit=lambda sites: Decimal(50),
    )


def test_an_account_closed_since_the_draft_is_refused(books, alpha):
    row = write(books, alpha)
    Department.objects.filter(ledger=books).update(status="archive")
    refused("ECRITURE_INCOMPLETE", entries.validate, books.pk, row.pk, expected_version=1)


def test_many_entries_at_once(books, alpha):
    good, bad = write(books, alpha), write(books, alpha, moves(books, alpha, "571", "4711", 5000))
    report = entries.validate_many(books.pk, Entry.objects.all())
    assert [(row["id"], bool(row["message"])) for row in report] == [
        (good.pk, False),
        (bad.pk, True),
    ]
    good.refresh_from_db()
    assert report[0]["reference"] == "OD-2026-000001" and good.status == "validee"


# Garanties de la base.


@pytest.mark.parametrize(
    "change",
    [
        lambda row: Entry.objects.filter(pk=row.pk).update(label="Autre"),
        lambda row: Entry.objects.filter(pk=row.pk).update(status="brouillard"),
        lambda row: EntryLine.objects.filter(entry=row).update(debit=5),
        lambda row: EntryLine.objects.filter(entry=row).delete(),
        lambda row: EntryFile.objects.filter(entry=row).delete(),
        lambda row: Entry.objects.filter(pk=row.pk).update(status="corrigee", label="Autre"),
    ],
)
def test_the_database_freezes_a_validated_entry(books, alpha, change):
    row = write(books, alpha)
    entries.attach(books.pk, row.pk, name="Facture", content=PDF)
    row = entries.validate(books.pk, row.pk, expected_version=1)
    with pytest.raises(DatabaseError), transaction.atomic():
        change(row)


def test_the_database_refuses_an_unbalanced_entry(books, alpha):
    row = write(books, alpha)
    with pytest.raises(DatabaseError, match="déséquilibrée"), transaction.atomic():
        EntryLine.objects.filter(entry=row, position=1).update(debit=90)
        connection.cursor().execute("SET CONSTRAINTS ALL IMMEDIATE")


def test_the_database_refuses_a_closed_period(books, alpha):
    row = write(books, alpha)
    close(books, 1)
    with pytest.raises(DatabaseError, match="période"), transaction.atomic():
        Entry.objects.filter(pk=row.pk).update(period=month(books, 1))


def test_any_change_breaks_the_chain(books, alpha):
    row = book(books, alpha)
    lines, proofs = list(row.lines.all()), []
    assert chain.digest(row, lines, proofs) == row.hash
    row.label = "Autre"
    assert chain.digest(row, lines, proofs) != row.hash
    row.refresh_from_db()
    lines[0].department_id = None
    assert chain.digest(row, lines, proofs) != row.hash
    assert chain.digest(row, list(row.lines.all())[:1], proofs) != row.hash


def test_the_nightly_check_warns(books, alpha, monkeypatch):
    book(books, alpha)
    chief = colleague(alpha, "chef_comptable")
    assert entries.verify_chains() == 0
    monkeypatch.setattr(chain, "digest", lambda *args: "x")
    assert entries.verify_chains() == 1
    told = Notification.objects.get(membership=chief, kind="accounting.chain_broken")
    assert told.params == {"references": "OD-2026-000001", "count": 1}
    found = {row["code"] for row in periods.checks(books, month(books, 3)) if row["blocking"]}
    assert "CHAINE_ROMPUE" in found


def test_a_month_closes_without_drafts(books, alpha):
    row = write(books, alpha, day=D(2026, 1, 9))
    refused("CONTROLES_NON_LEVES", close, books, 1)
    found = {check["code"]: check for check in periods.checks(books, month(books, 1))}
    assert found["BROUILLARD_RESTANT"]["blocking"] and found["BROUILLARD_RESTANT"]["detail"] == "1"
    entries.validate(books.pk, row.pk, expected_version=1)
    assert close(books, 1).status == "fermee"


# Correction et extourne.


def test_a_correction_books_a_negative_then_the_exact_entry(books, alpha):
    row = book(books, alpha)
    exact = content(
        books, alpha, [line(books, alpha, "6052", 100), line(books, alpha, "401", 0, 100)]
    )
    refused("MOTIF_OBLIGATOIRE", entries.correct, books.pk, row.pk, expected_version=2, reason="")
    negative, made = entries.correct(
        books.pk, row.pk, expected_version=2, reason="Mauvais compte", exact=exact
    )
    row.refresh_from_db()
    assert (row.status, negative.status, made.status) == ("corrigee", "validee", "validee")
    assert [x.debit - x.credit for x in negative.lines.all()] == [-100, 100]
    assert negative.lines.first().debit == -100
    assert (negative.entry_date, made.entry_date) == (D(2026, 3, 10), D(2026, 3, 10))
    assert (negative.source_id, made.source_id, made.number) == (row.pk, row.pk, 3)
    assert not chain.broken(Entry.objects.all())
    # RG-ECR-08 : une seule fois ; l'erreur suivante porte sur l'écriture exacte.
    redo = {"expected_version": 3, "reason": "Encore"}
    refused("ECRITURE_DEJA_CORRIGEE", entries.correct, books.pk, row.pk, **redo)
    refused(
        "ECRITURE_IMMUABLE",
        entries.correct,
        books.pk,
        negative.pk,
        **redo | {"expected_version": 2},
    )
    entries.correct(books.pk, made.pk, expected_version=2, reason="Annulée")
    scope = {"start": D(2026, 1, 1), "end": D(2026, 12, 31), "sites": {alpha.establishment.pk}}
    found = reports.balance(books, **scope)
    assert not any(found["totals"][side] for side in ("closing_debit", "closing_credit"))
    assert {row["number"] for row in found["rows"]} == {"401", "6052", "6054"}


def test_the_exact_entry_waits_for_another_person(books, alpha):
    row = book(books, alpha)
    fix("accounting.self_validation_limit", 0)
    call = {"expected_version": 2, "reason": "Compte", "exact": content(books, alpha)}
    refused("AUCUN_VALIDEUR", entries.correct, books.pk, row.pk, **call)
    row.refresh_from_db()
    assert row.status == "validee"
    colleague(alpha, "chef_comptable")
    negative, made = entries.correct(books.pk, row.pk, **call)
    assert (negative.status, made.status) == ("validee", "a_approuver")


def test_a_reversal_waits_for_the_next_month(books, alpha, today):
    row = book(books, alpha, reverses=True)
    assert row.reverses_on == D(2026, 4, 1) and not row.linked.exists()
    today.day = D(2026, 4, 2)
    assert periods.open_due(books) == 1
    made = row.linked.get()
    assert (made.origin, made.status, made.entry_date) == ("extourne", "brouillard", D(2026, 4, 1))
    assert [(x.debit, x.credit) for x in made.lines.all()] == [(0, 100), (100, 0)]
    refused("ECRITURE_IMMUABLE", entries.remove, books.pk, made.pk, expected_version=1)
    fix("accounting.self_validation_limit", 0)
    made = entries.validate(books.pk, made.pk, expected_version=1)
    call = {"expected_version": 2, "reason": "Erreur"}
    refused("EXTOURNE_VALIDEE", entries.correct, books.pk, row.pk, **call)
    entries.correct(books.pk, made.pk, **call)
    entries.correct(books.pk, row.pk, **call)


def test_a_late_reversal_comes_at_once_and_leaves_with_its_origin(books, alpha):
    row = book(books, alpha, day=D(2026, 1, 20), reverses=True)
    assert row.linked.get().entry_date == D(2026, 2, 1)
    entries.correct(books.pk, row.pk, expected_version=2, reason="Annulée")
    assert list(row.linked.values_list("origin", flat=True)) == ["negatif"]


# Comptes, journaux, services et tiers.


def test_an_account_in_use_keeps_its_place(books, alpha):
    book(books, alpha)
    used = account(books, "6054")
    options = {"expected_version": used.version, "status": "archive"}
    refused("COMPTE_NON_SOLDE", accounts.set_status, books.pk, used.pk, **options)
    refused("COMPTE_NON_SOLDE", accounts.create, books.pk, number="60541", label="Papier")
    refused("COMPTE_NON_SOLDE", load, books, "numéro;intitulé\n60542;Encre\n")
    assert not Account.objects.filter(number="60542").exists()
    write(books, alpha, moves(books, alpha, "571", "4711", 5))
    cash = account(books, "571")
    options = {"expected_version": cash.version, "status": "ferme"}
    refused("COMPTE_UTILISE", accounts.set_status, books.pk, cash.pk, **options)
    options = {"expected_version": cash.version, "is_control": True}
    refused("COMPTE_UTILISE", accounts.update, books.pk, cash.pk, **options)
    journal = Journal.objects.get(ledger=books, code="OD")
    options = {"expected_version": journal.version, "status": "archive"}
    refused("JOURNAL_UTILISE", journals.update, books.pk, journal.pk, **options)


def test_third_parties_and_departments(books, alpha):
    row = party(books)
    call = {"kind": "autre", "name": "X"}
    options = {"account_id": account(books, "571").pk, "code": "C"}
    refused("COMPTE_NON_COLLECTIF", third_parties.create, books.pk, **call, **options)
    options = {"account_id": row.account_id, "code": "f1"}
    refused("CODE_EXISTANT", third_parties.create, books.pk, **call, **options)
    book(books, alpha)
    archive = {"expected_version": 1, "status": "archive"}
    refused("TIERS_UTILISE", third_parties.update, books.pk, row.pk, **archive)
    count = Department.objects.count()
    departments.propose(books.pk)
    assert Department.objects.count() == count
    refused("CODE_EXISTANT", departments.create, books.pk, code="adm", label="X")


# États.


def test_balance_and_ledger(books, alpha, today):
    book(books, alpha, day=D(2026, 1, 9))
    book(books, alpha, moves(books, alpha, "571", "706", 300), day=D(2026, 2, 9))
    write(books, alpha, moves(books, alpha, "571", "706", 7), day=D(2026, 2, 10))
    scope = {"start": D(2026, 2, 1), "end": D(2026, 2, 28), "sites": {alpha.establishment.pk}}
    found = reports.balance(books, **scope)
    rows = {row["number"]: row for row in found["rows"]}
    assert (rows["6054"]["opening_debit"], rows["6054"]["debit"]) == (100, 0)
    assert (rows["571"]["debit"], rows["571"]["draft_debit"]) == (300, 7)
    assert rows["706"]["closing_credit"] == 300
    totals = found["totals"]
    for side in ("opening", "closing"):
        assert totals[f"{side}_debit"] == totals[f"{side}_credit"] != 0
    assert totals["debit"] == totals["credit"] == 300
    detail = reports.balance(books, auxiliary=True, **scope)["rows"]
    assert [(row["code"], row["closing_credit"]) for row in detail] == [("F1", 100)]
    whole = scope | {"start": D(2026, 1, 1)}
    sums, lines = reports.ledger_lines(books, account(books, "571"), **whole)
    assert (sums["closing"], sums["draft_debit"]) == (300, 7)
    assert [row.running for row in lines] == [300]
    # Le compte « 40 » rassemble ses sous-comptes.
    assert reports.ledger_lines(books, account(books, "40"), **whole)[0]["closing"] == -100
    refused("EXERCICE_ABSENT", reports.balance, books, **scope | {"end": D(2027, 1, 1)})


def test_a_new_year_restarts_income_and_keeps_balances(books, alpha, today):
    book(books, alpha, moves(books, alpha, "571", "706", 300))
    today.day = D(2027, 1, 5)
    periods.add_next_year(books.pk)
    scope = {"start": D(2027, 1, 1), "end": D(2027, 1, 31), "sites": {alpha.establishment.pk}}
    found = reports.balance(books, **scope)
    assert [row["number"] for row in found["rows"]] == ["571"]
    assert found["prior_result"] == 300


def read(content):
    return list(csv.reader(io.StringIO(content.decode("utf-8-sig")), delimiter=";"))


def test_exports_are_legal_traced_and_safe(books, alpha):
    book(books, alpha, label="=SOMME(A1)")
    write(books, alpha)
    scope = {"start": D(2026, 1, 1), "end": D(2026, 12, 31), "sites": {alpha.establishment.pk}}
    unit = Decimal("0.01")
    made = {k: exports.run(books, k, "csv", unit=unit, **scope)[0] for k in reports.KINDS}
    journal = read(made["journal"])
    assert len(journal) == 3 and journal[1][1] == "OD-2026-000001"
    assert journal[1][11:13] == ["'=SOMME(A1)", "100,00"]
    whole = read(made["grand-livre"])
    assert whole[1][-1] == "0,00" and whole[2][-1] == "-100,00"
    assert read(made["balance"])[1][:4] == [
        "401",
        "Fournisseurs, dettes en compte",
        "0,00",
        "0,00",
    ]
    assert read(made["balance-auxiliaire"])[1][1] == "F1"
    trace = AuditLog.objects.filter(action="accounting_report.export")
    assert trace.count() == len(reports.KINDS)
    assert hashlib.sha256(made["journal"]).hexdigest() in {r.after["sha256"] for r in trace}


# API et droits.


def post_data(data):
    return {
        **data,
        "lines": [{k: str(v) for k, v in row.items() if v is not None} for row in data["lines"]],
    }


def test_api_from_draft_to_correction(client, books, alpha):
    client.force_login(alpha.user)

    def call(method, name, data=None, args=(), code=200, **extra):
        response = getattr(client, method)(
            reverse(f"accounting-{name}", args=args),
            data=data,
            headers=headers(alpha),
            **({} if method == "get" or extra else {"content_type": "application/json"}),
        )
        assert response.status_code == code, response.content
        return response

    setup = call("get", "entry-setup").json()
    assert setup["active"] and setup["decimals"] == 2 and setup["oldest_days"] is None
    # L'établissement où l'on travaille est proposé en premier, quel que soit son nom.
    sister = second_place(alpha)
    Establishment.objects.filter(pk=sister.pk).update(name="A")
    places = call("get", "entry-setup").json()["establishments"]
    assert [place["id"] for place in places][0] == str(alpha.establishment.pk)
    assert len(places) == 2
    row = call("post", "entry-list", post_data(content(books, alpha)), code=201).json()
    assert row["total"] == "100.00" and row["lines"][1]["third_party"] == "F1"
    args = [row["id"]]
    proof = {"name": "Facture", "file": SimpleUploadedFile("f.pdf", PDF)}
    row = call("post", "entry-file-list", proof, args, 201, multipart=True).json()
    response = call("get", "entry-file", args=[row["files"][0]["id"]])
    assert response["Content-Disposition"].startswith("attachment")
    edited = {**post_data(content(books, alpha)), "version": 1, "label": "Modifiée"}
    row = call("put", "entry", edited, args).json()
    assert (row["label"], row["version"], row["needs_other"]) == ("Modifiée", 2, False)
    for search in ("Modif", "OD-B1", "100", "6054", "F1", "F-77"):
        assert call("get", "entry-list", {"search": search}).json()["count"] == 1, search
    assert call("get", "entry-list", {"search": "zzz"}).json()["count"] == 0
    batch = {"start": "2026-03-01", "end": "2026-03-31"}
    assert call("post", "entry-batch", batch).json()[0]["message"] == ""
    row = call("get", "entry", args=args).json()
    exact = {k: v for k, v in post_data(content(books, alpha)).items() if k != "entry_date"}
    body = {"version": row["version"], "reason": "Compte", "exact": exact}
    made = call("post", "entry-correct", body, args).json()
    assert (made["origin"], made["status"]) == ("exacte", "validee")
    assert [x["origin"] for x in made["linked"]] == ["manuelle"]
    period = {"start": "2026-01-01", "end": "2026-12-31"}
    balance = call("get", "balance", period).json()
    assert balance["totals"]["closing_debit"] == "100.00"
    page = call("get", "account-ledger", period, [str(account(books, "401").pk)]).json()
    assert [x["balance"] for x in page["results"]] == ["-100.00", "0.00", "-100.00"]
    assert call("get", "chain").json() == {"checked": 3, "broken": []}
    export = call("get", "export", {**period, "kind": "journal"})
    assert export["Content-Type"].startswith("text/csv") and export["X-Content-SHA256"]
    call("get", "export", {**period, "kind": "autre"}, code=400)


def test_validating_needs_a_second_factor(client, books, alpha):
    row = write(books, alpha)
    chief = colleague(alpha, "chef_comptable")
    client.force_login(User.objects.get(pk=chief.user_id))
    url = reverse("accounting-entry-validate", args=[row.pk])
    options = {"headers": headers(alpha), "content_type": "application/json"}
    response = client.post(url, {"version": 1}, **options)
    assert (response.status_code, response.json()["code"]) == (403, "MFA_REQUISE")
    with_mfa(alpha, chief)
    assert client.post(url, {"version": 1}, **options).status_code == 200


def test_an_entry_shows_only_where_its_lines_are_readable(client, books, alpha):
    other = second_place(alpha)
    modules.activate(other.pk, "accounting")
    mine = write(books, alpha)
    rows = moves(books, alpha, "571", "4711", 5)
    for row in rows:
        row["establishment_id"] = other.pk
    hidden = write(books, alpha, rows)
    clerk = colleague(alpha, "comptable")
    client.force_login(User.objects.get(pk=clerk.user_id))
    options = {"headers": headers(alpha)}
    listed = client.get(reverse("accounting-entry-list"), **options).json()["results"]
    assert [row["id"] for row in listed] == [str(mine.pk)]
    assert client.get(reverse("accounting-entry", args=[hidden.pk]), **options).status_code == 404
    response = client.post(
        reverse("accounting-entry-list"),
        post_data(content(books, alpha, rows)),
        content_type="application/json",
        **options,
    )
    assert response.json()["code"] == "DROIT_INSUFFISANT"
    period = {"start": "2026-01-01", "end": "2026-12-31"}
    url = reverse("accounting-balance")
    assert client.get(url, period, **options).json()["code"] == "DROIT_INSUFFISANT"
    period["establishment"] = str(alpha.establishment.pk)
    assert client.get(url, period, **options).status_code == 200
    period["establishment"] = str(other.pk)
    assert client.get(url, period, **options).status_code == 404
    url = reverse("accounting-entry-validate", args=[mine.pk])
    response = client.post(url, {"version": 1}, content_type="application/json", **options)
    assert response.status_code == 403


def test_the_ledger_finds_its_establishments(books, alpha):
    assert {row.pk for row in ledgers.places(books.legal_entity_id)} == {alpha.establishment.pk}
    assert Period.objects.filter(status="ouverte").count() == 3
