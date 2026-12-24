"""Relevés, pointage et état de rapprochement (Comptabilité, section 9, lot C-L7)."""
# ruff: noqa: F811 — les fixtures viennent de `test_documents`.

import datetime
import json
import uuid
from decimal import Decimal

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import DatabaseError, connection, transaction
from django.urls import reverse
from django.utils import timezone

from apps.accounting.models import (
    Account,
    BankAccount,
    Entry,
    EntryLine,
    EntryTax,
    Matching,
    PointedStatementLine,
    Pointing,
    TreasuryLine,
    TreasuryStatement,
)
from apps.accounting.services import (
    bank_entries,
    bank_files,
    closing_checks,
    entries,
    journals,
    matchings,
    periods,
    treasury,
)
from apps.core.models import AuditLog, Notification
from apps.core.services import parameters
from apps.core.services.legal_entities import VersionConflict

from .conftest import load
from .test_documents import alpha, bare, books, deliver, method, pay  # noqa: F401
from .test_entries import service
from .test_ledger import account, colleague, headers, refused

pytestmark = pytest.mark.django_db
D = Decimal
DAY = datetime.timedelta(days=1)
TEMPLATE = {
    "columns": {"date": "Date", "amount": "Montant", "reference": "Réf", "label": "Libellé"},
    "header_row": 1,
}


def today():
    return periods.today()


@pytest.fixture
def bank(books, alpha):
    row = journals.create(
        books.pk, code="BQ", label="Banque", type="banque", account_id=account(books, "521").pk
    )
    alpha.bank = row
    return row


def csv(*rows, start="Date;Réf;Libellé;Montant"):
    lines = [f"{day:%d/%m/%Y};{ref};{label};{amount}" for day, ref, label, amount in rows]
    return "\n".join([start, *lines]).encode()


def imported(bank, *rows, opening=0, closing=None, **options):
    total = sum((D(str(row[3])) for row in rows), D(0))
    return treasury.import_statement(
        bank.ledger_id,
        bank.pk,
        name="",
        content=csv(*rows),
        template=TEMPLATE,
        opening=None if opening is None else D(opening),
        closing=D(opening or 0) + total if closing is None else D(closing),
        **options,
    )


def booked(ledger, alpha, amount, other="585", day=None, number="", label="Mouvement"):
    """Mouvement de banque validé : positif au débit."""
    amount = D(str(amount))
    sides = ("debit", "credit") if amount > 0 else ("credit", "debit")
    more = {"department_id": service(ledger).pk} if other[0] in "67" else {}
    rows = [
        {"account_id": account(ledger, n).pk, "establishment_id": alpha.establishment.pk, **extra}
        for n, extra in (
            ("521", {sides[0]: abs(amount)}),
            (other, {sides[1]: abs(amount), **more}),
        )
    ]
    return entries.post(
        ledger,
        journal=ledger.journals.get(code="BQ"),
        day=day or today(),
        label=label,
        number=number,
        rows=rows,
        book=True,
    )


def side(entry, number="521"):
    return entry.lines.get(account__number=number)


def matched(ledger, statement, bank_lines, book_lines):
    return treasury.point(
        ledger.pk,
        statement.pk,
        line_ids=[row.pk for row in bank_lines],
        entry_line_ids=[row.pk for row in book_lines],
    )


def closed(ledger, statement, **options):
    statement.refresh_from_db()
    return treasury.close(ledger.pk, statement.pk, expected_version=statement.version, **options)


def part(ledger, number, amount, **more):
    row = {"account_id": account(ledger, number).pk, "amount": D(str(amount)), **more}
    if number[0] in "67":
        row["department_id"] = service(ledger).pk
    return row


def created(ledger, alpha, statement, line, *parts, **options):
    return bank_entries.create(
        ledger.pk,
        statement.pk,
        line.pk,
        establishment_id=alpha.establishment.pk,
        parts=list(parts),
        **options,
    )


# Lecture d'un fichier.


def test_the_header_is_found_below_the_bank_heading():
    content = (
        "Banque X;;;\nCompte 001;;;\n\nDate opération;Libellé;Débit;Crédit;Solde\n"
        "02/03/2026;Versement;;1 200,50;1 200,50\n03/03/2026;Frais;10,50;;1 190,00\n"
    ).encode()
    found = bank_files.preview(content)
    assert found["header_row"] == 4
    assert found["columns"] == {
        "date": "Date opération",
        "label": "Libellé",
        "debit": "Débit",
        "credit": "Crédit",
        "balance": "Solde",
    }
    template = bank_files.checked({"columns": found["columns"], "header_row": 4})
    lines, opening, closing = bank_files.parse(content, template)
    assert [line["amount"] for line in lines] == [D("1200.50"), D("-10.50")]
    assert (opening, closing) == (0, 1190)


def test_an_operator_file_newest_first_with_its_fee_column():
    content = (
        b"Transaction ID,Completion Time,Description,Amount,Fee,Balance\n"
        b"MM2,03/14/2026 10:05,Achat,-20.00,0.50,79.50\n"
        b"MM1,03/13/2026 09:00,Paiement client,100.00,,100.00\n"
    )
    found = bank_files.preview(content)
    template = bank_files.checked({**found, "month_first": True})
    lines, opening, closing = bank_files.parse(content, template)
    assert [(line["date"].day, line["amount"]) for line in lines] == [
        (13, 100),
        (14, -20),
        (14, D("-0.50")),
    ]
    assert lines[2]["label"] == "Frais · Achat"
    assert (opening, closing) == (0, D("79.50"))


@pytest.mark.parametrize(
    ("columns", "content"),
    [
        ({"date": "Date"}, b"Date;Montant\n01/01/2026;5"),
        ({"date": "Date", "amount": "Montant", "debit": "D"}, b"Date;Montant;D\n01/01/2026;5;"),
        ({"date": "Date", "amount": "Absent"}, b"Date;Montant\n01/01/2026;5"),
        ({"date": "Date", "amount": "Montant"}, b"Date;Montant\n31/02/2026;5"),
        ({"date": "Date", "amount": "Montant"}, b"Date;Montant\n01/01/2026;abc"),
        ({"date": "Date", "amount": "Montant"}, b"Date;Montant\n"),
        ({"date": "Date", "amount": "Montant"}, b"PK\x03\x04\0\0"),
        ({"date": "Date", "amount": "Montant"}, b""),
    ],
)
def test_an_unreadable_file_says_so(columns, content):
    refused(
        "RELEVE_INVALIDE",
        lambda: bank_files.parse(content, bank_files.checked({"columns": columns})),
    )


# Import.


def test_the_first_statement_carries_its_opening_balance(bank, books):
    statement = imported(bank, (today(), "A1", "Dépôt", 40), opening=100)
    rows = list(statement.lines.order_by("position"))
    assert [(row.position, row.amount) for row in rows] == [(0, 100), (1, 40)]
    assert statement.closing_balance == 140
    assert BankAccount.objects.get(journal=bank).template["columns"]["date"] == "Date"
    assert AuditLog.objects.filter(action="bank_statement.import").exists()


def test_a_statement_follows_the_one_before(bank, books):
    old = today() - 5 * DAY
    imported(bank, (old, "A1", "Dépôt", 40))
    # RG-TRE-01.
    refused("RELEVE_EN_DOUBLE", imported, bank, (old, "A1", "Dépôt", 40))
    refused("RELEVE_DISCONTINU", imported, bank, (old, "A2", "Autre", 1), opening=40)
    refused("RELEVE_DISCONTINU", imported, bank, (today(), "A2", "Autre", 1), opening=39)
    refused("RELEVE_INCOHERENT", imported, bank, (today(), "A2", "Autre", 1), opening=40, closing=9)
    refused("RELEVE_INCOHERENT", imported, bank, (today() + DAY, "A2", "Autre", 1), opening=40)
    refused(
        "RELEVE_INCOHERENT",
        imported,
        bank,
        (today() - DAY, "A2", "Autre", 1),
        opening=40,
        starts_on=today(),
    )
    # Sans solde écrit, il part de celui d'avant.
    second = imported(bank, (today(), "A2", "Autre", 1), opening=None, closing=41)
    assert (second.opening_balance, second.lines.count()) == (40, 1)


def test_a_cash_journal_has_no_statement(books, bank):
    till = journals.create(
        books.pk, code="CA", label="Caisse", type="caisse", account_id=account(books, "571").pk
    )
    refused("RAPPROCHEMENT_IMPOSSIBLE", imported, till, (today(), "A", "B", 1))


def test_only_the_last_untouched_statement_is_removed(bank, books, alpha):
    first = imported(bank, (today() - DAY, "A1", "Dépôt", 40))
    second = imported(bank, (today(), "A2", "Dépôt", 5), opening=40)
    refused("RELEVE_SUIVI", treasury.remove, books.pk, first.pk)
    entry = booked(books, alpha, 5)
    group = matched(books, second, second.lines.all(), [side(entry)])
    refused("LIGNE_POINTEE", treasury.remove, books.pk, second.pk)
    treasury.undo(books.pk, group.pk, reason="Erreur")
    treasury.remove(books.pk, second.pk)
    treasury.remove(books.pk, first.pk)
    assert not TreasuryLine.objects.exists()


# Pointage.


def test_pointing_needs_equal_sides(bank, books, alpha):
    one, two = booked(books, alpha, 60), booked(books, alpha, 40)
    statement = imported(bank, (today(), "", "Versement", 100), (today(), "", "Autre", 7))
    line, other = statement.lines.order_by("position")
    refused("POINTAGE_DESEQUILIBRE", matched, books, statement, [line], [side(one)])
    refused("POINTAGE_INCOHERENT", matched, books, statement, [], [])
    group = matched(books, statement, [line], [side(one), side(two)])
    assert (group.origin, group.bank_lines.count(), group.book_lines.count()) == ("manuel", 1, 2)
    refused("LIGNE_POINTEE", matched, books, statement, [line], [side(one)])
    # Le contrôle est aussi dans la base.
    with pytest.raises(DatabaseError), transaction.atomic():
        treasury._point(books, statement, [other], [], origin="manuel")
        with connection.cursor() as cursor:
            cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")


def test_a_draft_is_not_pointed(bank, books, alpha):
    entry = entries.post(
        books,
        journal=bank,
        day=today(),
        label="Brouillard",
        number="",
        rows=[
            {
                "account_id": account(books, number).pk,
                "establishment_id": alpha.establishment.pk,
                name: 5,
            }
            for number, name in (("521", "debit"), ("585", "credit"))
        ],
    )
    assert entry.status == "brouillard"
    statement = imported(bank, (today(), "", "Versement", 5))
    refused("LIGNE_POINTEE", matched, books, statement, statement.lines.all(), [side(entry)])


def test_a_pointed_entry_is_not_corrected(bank, books, alpha):
    entry = booked(books, alpha, 5)
    statement = imported(bank, (today(), "", "Versement", 5))
    group = matched(books, statement, statement.lines.all(), [side(entry)])

    def correct():
        entry.refresh_from_db()
        return entries.correct(
            books.pk, entry.pk, expected_version=entry.version, reason="Erreur de compte"
        )

    refused("LIGNE_POINTEE", correct)  # RG-TRE-02
    refused("MOTIF_OBLIGATOIRE", treasury.undo, books.pk, group.pk, reason=" ")
    treasury.undo(books.pk, group.pk, reason="Mauvais versement")
    trace = AuditLog.objects.get(action="bank_pointing.undo")
    assert trace.after["reason"] == "Mauvais versement"
    correct()
    # L'écriture et son annulation : la banque n'en verra rien.
    rows = treasury.open_book(books, statement)
    (found,) = treasury.proposals([], list(rows))
    assert (found["reason"], len(found["entry_ids"])) == ("annulation", 2)
    matched(books, statement, [], rows)
    assert not treasury.open_book(books, statement).exists()


def test_proposals_are_ranked(bank, books, alpha):
    named = booked(books, alpha, 30, number="VIR-0042")
    booked(books, alpha, 30, number="VIR-0043", day=today() - 9 * DAY)
    near = booked(books, alpha, 12, day=today() - 2 * DAY)
    a, b = booked(books, alpha, 3), booked(books, alpha, 4)
    statement = imported(
        bank,
        (today(), "vir 0042", "Client", 30),
        (today(), "", "Client", 12),
        (today(), "", "Remise", 7),
        (today(), "", "Inconnu", 99),
    )
    lines = {row.amount: row.pk for row in statement.lines.all()}
    found = treasury.proposals(
        list(treasury.open_bank(statement)), list(treasury.open_book(books, statement))
    )
    assert [(row["reason"], row["confidence"], row["line_ids"], row["entry_ids"]) for row in found]
    assert [
        (row["reason"], row["confidence"], row["line_ids"], set(row["entry_ids"])) for row in found
    ] == [
        ("reference", "forte", [lines[30]], {side(named).pk}),
        ("montant", "moyenne", [lines[12]], {side(near).pk}),
        ("journee", "faible", [lines[7]], {side(a).pk, side(b).pk}),
    ]
    assert treasury.point_exact(books.pk, statement.pk) == 1
    assert Pointing.objects.get().origin == "automatique"
    assert treasury.point_exact(books.pk, statement.pk) == 0


def test_the_first_balance_is_matched_with_everything_before(bank, books, alpha):
    booked(books, alpha, 70, day=today() - 60 * DAY)
    booked(books, alpha, -20, day=today() - 50 * DAY)
    statement = imported(bank, (today(), "", "Dépôt", 1), opening=50)
    (found,) = treasury.proposals(
        list(treasury.open_bank(statement)), list(treasury.open_book(books, statement))
    )
    assert (found["reason"], len(found["entry_ids"])) == ("depart", 2)


def test_the_same_reference_twice_is_left_to_the_accountant(bank, books, alpha):
    booked(books, alpha, 30, number="VIR-0042")
    booked(books, alpha, 30, number="VIR-0042")
    statement = imported(bank, (today(), "VIR-0042", "Client", 30))
    assert treasury.point_exact(books.pk, statement.pk) == 0


def test_exact_lines_are_pointed_at_import_when_asked(bank, books, alpha):
    booked(books, alpha, 30, number="VIR-0042")
    parameters.set_platform("accounting.bank_auto_match", True)
    statement = imported(bank, (today(), "VIR-0042", "Client", 30))
    assert not treasury.open_bank(statement).exists()


def test_the_reference_of_a_collection_is_recognised(books, alpha):
    operator = journals.create(
        books.pk,
        code="MM",
        label="Opérateur",
        type="monnaie_electronique",
        account_id=account(books, "552").pk,
    )
    pay(alpha, 25, method(alpha, "mobile_money"), reference="PP2603.1234")
    deliver()
    entries.validate_many(books.pk, Entry.objects.filter(status__in=Entry.DRAFTS))
    statement = imported(operator, (today(), "PP2603.1234", "Client", 25))
    (found,) = treasury.proposals(
        list(treasury.open_bank(statement)), list(treasury.open_book(books, statement))
    )
    assert found["confidence"] == "forte"


# Écriture depuis une ligne.


def fee_line(bank, amount=-3):
    statement = imported(bank, (today(), "F1", "Frais de tenue", amount))
    return statement, statement.lines.get()


def test_a_fee_is_booked_from_its_line(bank, books, alpha):
    statement, line = fee_line(bank)
    group = created(books, alpha, statement, line, part(books, "631", -3))
    entry = group.entry
    assert (entry.status, entry.entry_date, entry.document_number) == ("brouillard", today(), "F1")
    rows = {row.account.number: (row.debit, row.credit) for row in entry.lines.all()}
    assert rows == {"631": (3, 0), "521": (0, 3)}
    assert treasury.state(books, statement).drafts == 1
    refused("ECRITURES_A_VALIDER", closed, books, statement)
    # Validée par une personne qui en a le droit, l'état se ferme.
    entries.validate(books.pk, entry.pk, expected_version=entry.version)
    assert closed(books, statement).status == "arrete"


def test_undoing_a_created_entry_removes_its_draft(bank, books, alpha):
    statement, line = fee_line(bank)
    group = created(books, alpha, statement, line, part(books, "631", -3))
    treasury.undo(books.pk, group.pk, reason="Mauvais compte")
    assert not Entry.objects.filter(pk=group.entry_id).exists()
    group = created(books, alpha, statement, line, part(books, "658", -3))
    entries.validate(books.pk, group.entry_id, expected_version=1)
    treasury.undo(books.pk, group.pk, reason="Mauvais compte")
    assert Entry.objects.get(pk=group.entry_id).status == "validee"  # Se corrige.


def test_an_entry_covers_its_line_exactly(bank, books, alpha):
    statement, line = fee_line(bank)
    make = lambda *parts, **more: created(books, alpha, statement, line, *parts, **more)  # noqa: E731
    refused("TOTAL_DIFFERENT", make, part(books, "631", -2))
    refused("ECRITURE_INCOMPLETE", make)
    refused("ECRITURE_INCOMPLETE", make, part(books, "521", -3))
    Account.objects.filter(ledger=books, number="585").update(is_reserved=True)
    refused("COMPTE_RESERVE", make, part(books, "585", -3))
    refused("MONTANT_INVALIDE", make, part(books, "631", "-3.001"))
    refused("TAXE_INCONNUE", make, part(books, "631", -3, tax="X", tax_amount=D(1)))
    refused("MONTANT_INVALIDE", make, part(books, "631", -3, tax="TVA16", tax_amount=D(3)))
    assert not Entry.objects.filter(document_number="F1").exists()


def test_the_opening_balance_is_not_booked_from_the_statement(bank, books, alpha):
    statement = imported(bank, (today(), "", "Dépôt", 1), opening=50)
    line = statement.lines.get(position=0)
    refused("SOLDE_DE_DEPART", created, books, alpha, statement, line, part(books, "585", 50))


def test_a_card_deposit_settles_its_sales_and_books_the_commission(bank, books, alpha):
    card = method(alpha, "carte")
    pay(alpha, 60, card)
    pay(alpha, 40, card)
    deliver()
    entries.validate_many(books.pk, Entry.objects.filter(status__in=Entry.DRAFTS))
    waiting = list(treasury.clearing_lines(books))
    assert sorted(row.left for row in waiting) == [40, 60]
    statement = imported(bank, (today(), "REM1", "Remise cartes", 97))
    line = statement.lines.get()
    ids = [row.pk for row in waiting]
    refused(
        "MONTANT_TROP_GRAND",
        created,
        books,
        alpha,
        statement,
        line,
        part(books, "515", 101, line_ids=ids),
        part(books, "631", -4),
    )
    group = created(
        books,
        alpha,
        statement,
        line,
        part(books, "515", 100, line_ids=ids),
        part(books, "631", -3),
    )
    # Promises à ce versement : plus proposées à un autre.
    assert not treasury.clearing_lines(books).exists()
    entries.validate(books.pk, group.entry_id, expected_version=1)
    assert Matching.objects.filter(account__number="515", undone_at=None).count() == 1
    assert not matchings.open_lines(books).filter(account__number="515").exists()
    overview = treasury.overview(books)
    assert "515" not in {row["number"] for row in overview["clearing"]}


# Arrêter.


def test_the_state_explains_both_sides(bank, books, alpha):
    late = booked(books, alpha, 20, day=today() - DAY)  # Dépôt que la banque verra après.
    seen = booked(books, alpha, 50, day=today() - DAY)
    first = imported(bank, (today() - DAY, "", "Dépôt", 50), (today() - DAY, "", "Mystère", 8))
    deposit, mystery = first.lines.order_by("position")
    matched(books, first, [deposit], [side(seen)])
    found = treasury.state(books, first)
    assert (found.bank, found.book, found.gap) == (58, 70, 0)
    assert [row.pk for row in found.bank_lines] == [mystery.pk]
    assert [row.pk for row in found.book_lines] == [side(late).pk]
    refused("JUSTIFICATION_OBLIGATOIRE", closed, books, first)
    with pytest.raises(VersionConflict):
        treasury.close(books.pk, first.pk, expected_version=9)
    first = closed(books, first, notes={mystery.pk: "Client à identifier"})
    assert first.state["bank_lines"][0]["note"] == "Client à identifier"
    refused("ETAT_ARRETE", closed, books, first)
    refused("ETAT_ARRETE", treasury.undo, books.pk, Pointing.objects.get().pk, reason="x")
    refused(
        "ETAT_ARRETE",
        entries.correct,
        books.pk,
        seen.pk,
        expected_version=seen.version,
        reason="Trop tard",
    )
    # Le relevé suivant reprend ce qui restait en suspens.
    second = imported(bank, (today(), "", "Dépôt tardif", 20), opening=58)
    assert {row.amount for row in treasury.open_bank(second)} == {8, 20}
    matched(books, second, second.lines.all(), [side(late)])
    second = closed(books, second)  # La note de la ligne ancienne vaut toujours.
    assert [row["amount"] for row in second.state["bank_lines"]] == ["8.0000"]
    assert not second.state["book_lines"]
    first.refresh_from_db()
    assert len(first.state["book_lines"]) == 1  # Gardé tel quel.


def test_statements_close_in_order(bank, books):
    first = imported(bank, (today() - DAY, "", "A", 1), (today() - DAY, "", "B", -1))
    second = imported(bank, (today(), "", "A", 2), (today(), "", "B", -2))
    refused("RELEVE_PRECEDENT", closed, books, second)
    matched(books, first, first.lines.all(), [])
    closed(books, first)
    matched(books, second, second.lines.all(), [])
    closed(books, second)


def test_a_closed_statement_is_frozen_in_the_database(bank, books):
    statement = imported(bank, (today(), "", "A", 1), (today(), "", "B", -1))
    line = statement.lines.first()
    matched(books, statement, statement.lines.all(), [])
    closed(books, statement)
    for change in (
        lambda: TreasuryStatement.objects.filter(pk=statement.pk).update(closing_balance=5),
        lambda: TreasuryLine.objects.filter(pk=line.pk).update(amount=9),
        lambda: PointedStatementLine.objects.filter(line=line).delete(),
    ):
        with pytest.raises(DatabaseError), transaction.atomic():
            change()


def test_an_unreconciled_account_is_justified_at_closing(bank, books, alpha):
    until = periods.today().replace(day=1) - DAY
    assert "BANQUE_NON_RAPPROCHEE" not in {
        row["code"] for row in closing_checks.found(books, until)
    }
    booked(books, alpha, 5, day=until)
    (row,) = [
        row for row in closing_checks.found(books, until) if row["code"] == "BANQUE_NON_RAPPROCHEE"
    ]
    assert (row["blocking"], row["detail"]) == (False, "Banque")
    statement = imported(bank, (until, "", "Dépôt", 5))
    matched(books, statement, statement.lines.all(), treasury.open_book(books, statement))
    closed(books, statement)
    assert not treasury.unreconciled(books, until)


# Caisse et comptes.


def test_a_negative_cash_account_warns_once(books, alpha, bank):
    colleague(alpha, "comptable")

    def spend(amount):
        rows = [
            {
                "account_id": account(books, number).pk,
                "establishment_id": alpha.establishment.pk,
                name: amount,
            }
            for number, name in (("585", "debit"), ("571", "credit"))
        ]
        entries.post(
            books,
            journal=books.journals.get(code="OD"),
            day=today(),
            label="Retrait",
            number="",
            rows=rows,
            book=True,
        )

    spend(5)
    found = Notification.objects.filter(kind="cash_account.negative")
    count = found.count()
    assert count
    assert found.first().params["amount"] == "-5.00 USD"
    spend(5)
    assert found.count() == count


def test_the_account_number_is_encrypted(bank, books):
    row = treasury.set_account(books.pk, bank.pk, bank="Banque X", number="CD12 0001 9876")
    assert row.hint == "9876"
    assert "9876" not in row.number_encrypted
    assert "0001" not in json.dumps(AuditLog.objects.get(action="bank_account.edit").after)
    row = treasury.set_account(books.pk, bank.pk, bank="Banque Y")
    assert (row.bank, row.hint) == ("Banque Y", "9876")


def test_a_foreign_account_is_reconciled_in_its_own_currency(books, alpha, euro_rate):
    load(books, "numéro;intitulé;nature;devise\n522;Banque EUR;;EUR\n")
    row = journals.create(
        books.pk, code="BE", label="Banque EUR", type="banque", account_id=account(books, "522").pk
    )
    statement = imported(row, (today(), "", "Frais", -10))
    assert statement.currency == "EUR"
    group = created(books, alpha, statement, statement.lines.get(), part(books, "631", -10))
    line = EntryLine.objects.get(entry=group.entry, account__number="522")
    assert (line.currency, line.original_amount, line.credit) == ("EUR", 10, D("11.00"))
    entries.validate(books.pk, group.entry_id, expected_version=1)
    assert closed(books, statement).state["book"] == "-10.0000"


@pytest.fixture
def euro_rate(books):
    from apps.socle.models import Currency
    from apps.socle.services import money

    Currency.objects.get_or_create(code="EUR", defaults={"name": "Euro", "decimals": 2})
    money.add_rate(source="EUR", target="USD", rate=D("1.1"), valid_at=timezone.now() - 30 * DAY)


# Routes.


def test_the_whole_reconciliation_by_the_api(client, bank, books, alpha):
    client.force_login(alpha.user)
    here = headers(alpha)

    def call(verb, name, *args, status=200, **options):
        options.setdefault("content_type", "application/json")
        if options["content_type"] is None:
            del options["content_type"]
        url = reverse(f"accounting-{name}", args=args)
        response = getattr(client, verb)(url, headers=here, **options)
        assert response.status_code == status, response.content
        return response.json() if response.content else None

    booked(books, alpha, 30, number="VIR-0042")
    call("put", "treasury-account", bank.pk, data={"bank": "Banque X", "number": "123456"})
    content = csv((today(), "VIR-0042", "Client", 30), (today(), "F1", "Frais", -2))
    read = call(
        "post",
        "treasury-read",
        bank.pk,
        data={"file": SimpleUploadedFile("r.csv", content)},
        content_type=None,
    )
    assert (read["columns"]["amount"], read["template"]) == ("Montant", None)
    body = call(
        "post",
        "bank-statement-list",
        data={
            "file": SimpleUploadedFile("r.csv", content),
            "journal_id": str(bank.pk),
            "template": json.dumps({"columns": read["columns"], "header_row": 1}),
            "opening": "0",
            "closing": "28",
        },
        content_type=None,
        status=201,
    )
    pk = body["id"]
    assert (body["reconciliation"]["gap"], body["proposals"][0]["confidence"]) == ("0.00", "forte")
    assert body["fee"]["account_id"] == str(account(books, "631").pk)
    assert call("post", "bank-statement-match-exact", pk) == {"count": 1}
    fee = next(row for row in body["bank_lines"] if row["reference"] == "F1")
    part_ = {**body["fee"], "amount": "-2"}
    body = call("post", "bank-statement-entry", pk, data={"line_id": fee["id"], "parts": [part_]})
    assert (body["bank_lines"], body["reconciliation"]["drafts"]) == ([], 1)
    created_ = next(row for row in body["pointings"] if row["entry_id"])
    assert created_["draft"]
    assert call("get", "bank-statement-clearing", pk) is not None
    entries.validate(books.pk, created_["entry_id"], expected_version=1)
    body = call("post", "bank-statement-close", pk, data={"version": 1, "notes": []})
    assert (body["status"], body["reconciliation"]["bank"]) == ("arrete", "28.00")
    found = call("get", "treasury")
    row = next(row for row in found["accounts"] if row["code"] == "BQ")
    assert (row["balance"], row["hint"], row["waiting"]) == ("28.00", "3456", 0)
    (row,) = call("get", "bank-statement-list", data={"journal": str(bank.pk)})
    assert row["status"] == "arrete"
    call("post", "bank-pointing-undo", created_["id"], data={"reason": "x"}, status=409)


def test_a_tax_on_a_fee_keeps_its_rate(bank, books, alpha):
    from .test_tax_returns import complete

    complete(books)
    statement = imported(bank, (today(), "F1", "Frais", D("-11.60")))
    group = created(
        books,
        alpha,
        statement,
        statement.lines.get(),
        part(books, "631", D("-11.60"), tax="TVA16", tax_amount=D("1.60")),
    )
    tax = EntryTax.objects.get(line__entry=group.entry)
    assert (tax.code, tax.rate, tax.base, tax.amount) == ("TVA16", 16, 10, D("1.60"))
    assert side(group.entry, "631").debit == 10


def test_unknown_ids_are_not_found(client, bank, books, alpha):
    client.force_login(alpha.user)
    url = reverse("accounting-bank-statement", args=[uuid.uuid4()])
    assert client.get(url, headers=headers(alpha)).status_code == 404
