"""Bilan, résultat, table de correspondance, livres et clôture (Comptabilité, lot C-L6)."""

import datetime
from decimal import Decimal

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import DatabaseError, transaction
from django.db.models import ProtectedError
from django.urls import reverse

from apps.accounting import pdf
from apps.accounting.models import (
    BookSeal,
    Entry,
    EntryLine,
    Ledger,
    Period,
    SealedBook,
    StatementTable,
)
from apps.accounting.services import (
    editions,
    entries,
    periods,
    reports,
    seals,
    statement_tables,
    statements,
)
from apps.accounting.statement_views import StatementsSerializer
from apps.core.context import tenant_context
from apps.core.models import AuditLog, DomainEvent, Notification, StoredFile, User
from apps.core.services import files, rights

from .conftest import load
from .test_entries import book, books, line, moves, party, with_mfa, write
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

__all__ = ["books"]
pytestmark = pytest.mark.django_db
D, DATE = Decimal, datetime.date
JAN, FEB, MARCH = DATE(2026, 1, 20), DATE(2026, 2, 10), DATE(2026, 3, 10)
START = DATE(2026, 1, 1)
CENT = D("0.01")


@pytest.fixture
def paul(alpha):
    return colleague(alpha, "chef_comptable")


@pytest.fixture
def table(books, alpha, paul):
    """La table proposée, publiée par une autre personne."""
    made = statement_tables.propose(books.pk)
    with as_colleague(alpha, paul):
        return statement_tables.publish(books.pk, made.pk, expected_version=1)


@pytest.fixture
def activity(books, alpha):
    """Capital 1000, vente 300, achat à crédit 100 : résultat 200, bilan 1300."""
    load(books, "numéro;intitulé\n101;Capital\n")
    book(books, alpha, moves(books, alpha, "521", "101", 1000), day=JAN)
    book(books, alpha, moves(books, alpha, "521", "706", 300), day=JAN)
    book(books, alpha, day=FEB)  # 6054 à 401, 100.


def sites(alpha):
    return {alpha.establishment.pk}


def shown(ledger, alpha, start=START, end=MARCH, whole=True, **more):
    return statements.show(ledger, start=start, end=end, whole=whole, sites=sites(alpha), **more)


def value(rows, code, key="amount"):
    return next(row[key] for row in rows if row["code"] == code)


def seal(ledger, alpha, paul, number):
    asked = seals.request(ledger.pk, period_id=month(ledger, number).pk)
    with as_colleague(alpha, paul):
        return seals.confirm(ledger.pk, asked.pk, expected_version=1)


# Table de correspondance.


def test_the_proposed_table_is_complete():
    items, errors = statement_tables.read(statement_tables.PROPOSAL.encode())
    assert errors == [] and len(items) == 99
    again, errors = statement_tables.read(statement_tables.write(items))
    assert errors == [] and again == items


@pytest.mark.parametrize(
    ("number", "income", "debit", "code"),
    [
        ("411", False, True, "BI"),
        ("411", False, False, "DI"),  # Un client créditeur est une avance reçue.
        ("4191", False, False, "DI"),
        ("401", False, False, "DJ"),
        ("401", False, True, "BH"),
        ("4091", False, True, "BH"),
        ("521", False, True, "BS"),
        ("521", False, False, "DR"),  # Un découvert est une dette.
        ("2844", False, False, "AM"),
        ("2845", False, False, "AN"),
        ("245", False, True, "AN"),
        ("311", False, True, "BB"),
        ("391", False, False, "BB"),
        ("4454", False, True, "BJ"),
        ("4431", False, False, "DK"),
        ("6031", True, True, "RB"),
        ("6032", True, True, "RD"),
        ("605", True, True, "RE"),
        ("797", True, False, "TL"),
        ("791", True, False, "TJ"),
        ("891", True, True, "RS"),
        ("21", False, True, None),
    ],
)
def test_an_account_joins_the_closest_item(number, income, debit, code):
    items, _ = statement_tables.read(statement_tables.PROPOSAL.encode())
    place = statement_tables.Table(items).place(number, income=income, debit=debit)
    assert (place and place[1]) == code


HEAD = "État;Code;Intitulé;Type;Comptes;Amortissements;Somme de\n"
SMALL = HEAD + (
    "actif;A1;Tout;poste;2 3 4D 5D;28 29;\nactif;AZ;Total;total général;;;A1\n"
    "passif;P1;Tout;poste;1 4C 5C;;\npassif;PZ;Total;total général;;;P1\n"
    "résultat;R1;Tout;poste;6 7 8;;\nrésultat;RZ;Résultat;total général;;;R1\n"
)


@pytest.mark.parametrize(
    ("before", "after", "line", "message"),
    [
        ("2 3 4D 5D", "2 3 4D 5X", 2, "« 5X » n'est pas un numéro"),
        ("1 4C 5C", "1 4C 5C 4C", 4, "déjà donné"),
        ("actif;AZ;Total;total général", "actif;AZ;Total;total", 0, "un seul total général"),
        ("résultat;RZ;Résultat;total général;;;R1", "résultat;RZ;R;total général;;;R9", 0, "R9"),
        ("actif;AZ;Total;total général;;;A1", "actif;AZ;T;total général;;;A1 A1", 0, "deux fois"),
        ("actif;AZ", "actif;A1", 3, "figure déjà"),
        ("bilan;", "", 0, ""),
        ("passif;P1;Tout;poste;1 4C 5C;;", "passif;P1;Tout;poste;1 4C;28;", 4, "Seul l'actif"),
        (
            "actif;AZ;Total;total général;;;A1",
            "actif;A2;Oublié;poste;21;;\nactif;AZ;Total;total général;;;A1",
            0,
            "Absents du total général AZ : A2",
        ),
        (
            "actif;AZ;Total;total général;;;A1",
            "actif;T1;Boucle;total;;;T1\nactif;AZ;Total;total général;;;A1",
            0,
            "se contient",
        ),
    ],
)
def test_a_wrong_table_is_explained(books, before, after, line, message):
    text = SMALL.replace(before, after)
    made, errors = statement_tables.load(books.pk, text.encode())
    if not message:
        assert made.source == "fichier" and errors == []
        return
    assert made is None and not StatementTable.objects.exists()
    assert errors[0]["line"] == line and message in errors[0]["message"], errors


def test_a_file_must_name_its_columns(books):
    refused("IMPORT_INVALIDE", statement_tables.load, books.pk, b"a;b\n1;2\n")
    refused("IMPORT_INVALIDE", statement_tables.load, books.pk, b"PK\x03\x04")


def test_two_people_publish_a_table(books, alpha, paul, table):
    assert (table.number, table.status, table.source) == (1, "publiee", "proposition")
    second, _ = statement_tables.load(books.pk, SMALL.encode())
    refused("AUTO_APPROBATION", statement_tables.publish, books.pk, second.pk, expected_version=1)
    third, _ = statement_tables.load(books.pk, SMALL.encode())  # Remplace le brouillon.
    assert not StatementTable.objects.filter(pk=second.pk).exists()
    with as_colleague(alpha, paul):
        statement_tables.publish(books.pk, third.pk, expected_version=1)
    table.refresh_from_db()
    assert table.status == "remplacee"
    refused("TABLE_PUBLIEE", statement_tables.discard, books.pk, third.pk, expected_version=2)
    with pytest.raises(DatabaseError), transaction.atomic():
        StatementTable.objects.filter(pk=third.pk).update(items=[])
    with pytest.raises(DatabaseError), transaction.atomic():
        StatementTable.objects.filter(pk=table.pk).delete()


def test_a_used_account_needs_an_item(books, alpha, paul):
    book(books, alpha)
    text = SMALL.replace("résultat;R1;Tout;poste;6 7 8;;", "résultat;R1;Tout;poste;7 8;;")
    made, _ = statement_tables.load(books.pk, text.encode())
    assert "6054" in statement_tables.uncovered(books, made.items)
    with as_colleague(alpha, paul):
        message = refused(
            "COMPTE_SANS_POSTE", statement_tables.publish, books.pk, made.pk, expected_version=1
        )
    assert "6054" in message


# États.


def test_the_statements_come_from_validated_entries(books, alpha, table, activity):
    write(books, alpha, moves(books, alpha, "521", "706", 999), day=JAN)
    found = shown(books, alpha)
    assert found["problems"] == [] and found["drafts"] == 1 and not found["final"]
    assert value(found["income"], "TC") == 300 and value(found["income"], "RE") == -100
    assert value(found["income"], "XB") == 300 and value(found["income"], "XI") == 200
    assert value(found["assets"], "BZ") == value(found["liabilities"], "DZ") == 1300
    assert value(found["liabilities"], "CJ") == 200 and value(found["liabilities"], "DJ") == 100
    bank = value(found["assets"], "BS", "accounts")
    assert [(row["number"], row["amount"]) for row in bank] == [("521", 1300)]
    assert bank[0]["account_id"] == account(books, "521").pk
    assert value(found["income"], "XI", "previous") is None  # Pas d'exercice précédent ici.


def test_a_month_alone(books, alpha, table, activity):
    found = shown(books, alpha, start=DATE(2026, 2, 1), end=DATE(2026, 2, 28))
    assert value(found["income"], "XI") == -100
    assert value(found["assets"], "BZ") == 1300  # Le bilan reste cumulé.


def test_what_a_customer_owes_does_not_hide_what_is_owed(books, alpha, table):
    for code, amount in (("F1", 100), ("F2", -40)):
        supplier = party(books, code=code).pk
        rows = [
            line(books, alpha, "521", max(-amount, 0), max(amount, 0)),
            line(books, alpha, "401", max(amount, 0), max(-amount, 0), third_party_id=supplier),
        ]
        book(books, alpha, rows)
    found = shown(books, alpha)
    assert value(found["assets"], "BH") == 100 and value(found["liabilities"], "DJ") == 40
    assert value(found["liabilities"], "DR") == 60  # Banque à découvert.
    assert found["problems"] == []


def test_depreciation_is_shown_apart(books, alpha, table):
    load(books, "numéro;intitulé\n244;Mobilier\n2844;Amortissements\n6813;Dotations\n")
    book(books, alpha, moves(books, alpha, "244", "521", 500))
    book(books, alpha, moves(books, alpha, "6813", "2844", 100))
    rows = shown(books, alpha)["assets"]
    row = next(row for row in rows if row["code"] == "AM")
    assert (row["gross"], row["depreciation"], row["amount"]) == (500, 100, 400)
    assert value(rows, "AZ", "depreciation") == 100
    assert {r["number"]: r["amount"] for r in row["accounts"]} == {"244": 500, "2844": -100}


def test_an_account_without_item_is_named(books, alpha, table):
    load(books, "numéro;intitulé\n21;Incorporel\n")
    book(books, alpha, moves(books, alpha, "21", "521", 50))
    found = shown(books, alpha)
    assert found["problems"] == [
        {"code": "COMPTE_SANS_POSTE", "detail": "21"},
        {"code": "BILAN_DESEQUILIBRE", "detail": "-50.0000"},
    ]


def test_the_next_year_shows_the_previous_one(books, alpha, table, activity, today):
    today.day = DATE(2027, 1, 15)
    periods.add_next_year(books.pk)
    book(books, alpha, moves(books, alpha, "521", "706", 70), day=DATE(2027, 1, 10))
    found = shown(books, alpha, start=DATE(2027, 1, 1), end=DATE(2027, 1, 31))
    assert value(found["income"], "XI") == 70 and value(found["income"], "XI", "previous") == 300
    # Le résultat 2026 attend la clôture annuelle : il s'affiche au report à nouveau.
    assert value(found["liabilities"], "CH") == 200 and value(found["liabilities"], "CJ") == 70
    assert value(found["assets"], "BZ") == value(found["liabilities"], "DZ") == 1370
    assert value(found["assets"], "BZ", "previous") == 1300
    assert value(found["liabilities"], "CJ", "previous") == 200


@pytest.mark.parametrize(
    ("day", "before"),
    [
        (DATE(2028, 2, 29), DATE(2027, 2, 28)),
        (DATE(2029, 2, 28), DATE(2028, 2, 29)),
        (DATE(2027, 3, 10), DATE(2026, 3, 10)),
    ],
)
def test_a_year_before_keeps_month_ends(day, before):
    assert statements._year_before(day) == before


def test_one_place_sees_its_result_only(books, alpha, table, activity):
    found = shown(books, alpha, whole=False)
    assert found["assets"] is None and found["liabilities"] is None
    assert value(found["income"], "XI") == 200 and found["problems"] == []


def test_without_a_table_nothing_is_shown(books, alpha):
    refused("TABLE_ABSENTE", shown, books, alpha)


# Livres en PDF.


@pytest.mark.parametrize("kind", editions.KINDS)
def test_every_book_is_printed(books, alpha, table, activity, kind):
    content = editions.export(
        books, kind, start=START, end=MARCH, sites=sites(alpha), unit=CENT, whole=True
    )
    assert content.startswith(b"%PDF")
    assert AuditLog.objects.get(action="accounting_report.export").after["kind"] == f"{kind}-pdf"


def test_figures_and_long_texts():
    assert pdf.figure(D("0.00"), zero=True) == "0,00"
    assert pdf.figure(D("1234567.50")) == "1\u00a0234\u00a0567,50"
    assert pdf.figure(D("-0.05")) == "-0,05" and pdf.figure(D("0.00")) == pdf.figure(None) == ""
    assert pdf._cut("court", 100, pdf.PLAIN) == "court"
    assert pdf._cut("x" * 500, 50, pdf.PLAIN).endswith("…")
    assert pdf._cut("Ω", 50, pdf.PLAIN) == "?"


def test_a_long_book_has_many_pages():
    book = pdf.Book("Balance", company="X", lines=["Du…"], foot="", wide=True, word="PROVISOIRE")
    rows = ((str(i), "Compte", *[D(1)] * 6) for i in range(100))
    assert pdf.balance(book, rows).startswith(b"%PDF") and book.page > 2


# Clôture informatique.


def test_two_people_seal_the_closed_months(books, alpha, paul, table, activity):
    close(books, 1)
    close(books, 2)
    february = month(books, 2)
    asked = seals.request(books.pk, period_id=february.pk)
    told = Notification.objects.get(kind="accounting_period.sealing")
    assert (told.membership_id, told.params) == (paul.pk, {"period": "02/2026"})
    refused("DEMANDE_EN_COURS", seals.request, books.pk, period_id=february.pk)
    refused("AUTO_APPROBATION", seals.confirm, books.pk, asked.pk, expected_version=1)
    with as_colleague(alpha, paul):
        done = seals.confirm(books.pk, asked.pk, expected_version=1)
    assert done.status == "scellee" and len(done.hash) == 64
    assert done.content["entries"]["count"] == 3
    assert [month(books, n).status for n in (1, 2, 3)] == ["cloturee", "cloturee", "ouverte"]
    kinds = set(SealedBook.objects.filter(seal=done).values_list("kind", flat=True))
    assert kinds == {"journal", "grand-livre", "balance", "etats", "attestation"}
    for row in SealedBook.objects.select_related("file"):
        assert files.read(row.file).startswith(b"%PDF")
        if row.kind != "attestation":
            assert done.content["books"][row.kind] == row.file.sha256
    assert DomainEvent.objects.filter(kind="accounting.period_sealed").count() == 2
    assert AuditLog.objects.get(action="period.seal").after["hash"] == done.hash
    refused("PERIODE_SCELLEE", seals.request, books.pk, period_id=february.pk)
    refused(
        "PERIODE_SCELLEE",
        periods.request_reopening,
        books.pk,
        february.pk,
        expected_version=month(books, 2).version,
        reason="x",
    )


def test_a_seal_needs_closed_months_and_a_table(books, alpha, activity):
    january = month(books, 1)
    codes = {row["code"] for row in seals.checks(books, january)}
    assert codes == {"PERIODE_NON_FERMEE", "TABLE_ABSENTE"}
    refused("CONTROLES_NON_LEVES", seals.request, books.pk, period_id=january.pk)


def test_a_broken_chain_stops_the_seal(books, alpha, table, activity, monkeypatch):
    close(books, 1)
    from apps.accounting.services import chain

    monkeypatch.setattr(chain, "digest", lambda *args: "x")
    refused("CHAINE_ROMPUE", seals.request, books.pk, period_id=month(books, 1).pk)


def test_a_reopened_month_leaves_the_request(books, alpha, paul, table, activity):
    row = close(books, 1)
    asked = seals.request(books.pk, period_id=row.pk)
    periods.request_reopening(books.pk, row.pk, expected_version=row.version, reason="Oubli")
    with as_colleague(alpha, paul):
        refused("CONTROLES_NON_LEVES", seals.confirm, books.pk, asked.pk, expected_version=1)
        assert seals.cancel(books.pk, asked.pk, expected_version=1).status == "abandonnee"
        refused("DEMANDE_ABSENTE", seals.confirm, books.pk, asked.pk, expected_version=2)
    assert month(books, 1).status == "fermee"


def test_sealed_statements_never_move(books, alpha, paul, table, activity):
    close(books, 1)
    close(books, 2)
    seal(books, alpha, paul, 2)
    end = DATE(2026, 2, 28)
    before = shown(books, alpha, end=end)
    assert before["final"] and value(before["liabilities"], "DJ") == 100
    other, _ = statement_tables.load(books.pk, SMALL.encode())
    with as_colleague(alpha, paul):
        statement_tables.publish(books.pk, other.pk, expected_version=1)
    again = shown(books, alpha, end=end)
    assert (
        found_by_api(before) and again["assets"] == before["assets"] and again["table"].number == 1
    )
    assert shown(books, alpha)["table"].number == 2 and not shown(books, alpha)["final"]


def found_by_api(found):
    """La vue sait écrire un état relu comme un état calculé."""
    body = {**found, "currency": "USD", "start": START, "end": MARCH}
    return StatementsSerializer(body, context={"unit": CENT}).data["assets"]


def test_corrections_leave_the_seal_intact(books, alpha, paul, table):
    row = book(books, alpha, day=JAN)
    close(books, 1)
    seal(books, alpha, paul, 1)
    entries.correct(books.pk, row.pk, expected_version=row.version, reason="Doublon")
    assert seals.broken(books) == [] and entries.verify_chains() == 0


def test_seals_are_chained_and_watched(books, alpha, paul, table, activity):
    close(books, 1)
    first = seal(books, alpha, paul, 1)
    close(books, 2)
    second = seal(books, alpha, paul, 2)
    assert second.content["previous"] == first.hash and seals.last(books) == second
    assert second.content["months"] == ["2026-02-01"] and seals.broken(books) == []


def test_a_rewritten_chain_is_seen(books, alpha, paul, table, activity, monkeypatch):
    """Recalculer toutes les empreintes d'écritures ne trompe pas la clôture."""
    close(books, 1)
    seal(books, alpha, paul, 1)
    monkeypatch.setattr(seals, "_entries", lambda months: {"count": 2, "sha256": "x"})
    assert seals.broken(books) == ["clôture 01/2026"]
    assert entries.verify_chains() == 1
    told = Notification.objects.filter(kind="accounting.chain_broken").first()
    assert told.params["references"] == "clôture 01/2026"


def test_the_database_keeps_a_seal(books, alpha, paul, table, activity):
    close(books, 1)
    done = seal(books, alpha, paul, 1)
    kept = SealedBook.objects.filter(seal=done).first()
    january = month(books, 1)
    for change in (
        lambda: BookSeal.objects.filter(pk=done.pk).update(hash="1" * 64),
        lambda: BookSeal.objects.filter(pk=done.pk).delete(),
        lambda: SealedBook.objects.filter(pk=kept.pk).update(kind="autre"),
        lambda: SealedBook.objects.filter(pk=kept.pk).delete(),
        lambda: SealedBook.objects.create(seal=done, kind="x", file=kept.file),
        lambda: StoredFile.objects.filter(pk=kept.file_id).delete(),
        lambda: Period.objects.filter(pk=january.pk).update(status="ouverte", seal=None),
        lambda: Entry.objects.filter(status="validee").update(period=january),
    ):
        with pytest.raises((DatabaseError, ProtectedError)), transaction.atomic():
            change()


def test_a_seal_stays_in_one_year(books, alpha, paul, table, today):
    today.day = DATE(2027, 2, 5)
    periods.add_next_year(books.pk)
    for number in range(1, 13):
        close(books, number)
    january = Period.objects.get(year__ledger=books, starts_on=DATE(2027, 1, 1))
    periods.close(books.pk, january.pk, expected_version=january.version)
    codes = [row["code"] for row in seals.checks(books, january)]
    assert codes == ["EXERCICE_PRECEDENT"]


def test_december_waits_for_the_inventory(books, alpha, paul, table, today):
    """La clôture de décembre exclut les travaux d'inventaire ; l'état annuel reste provisoire."""
    today.day = DATE(2027, 1, 5)
    periods.open_due(books)
    book(books, alpha, moves(books, alpha, "521", "706", 300), day=JAN)
    last = DATE(2026, 12, 31)
    book(books, alpha, moves(books, alpha, "521", "706", 50), day=last, inventory=True)
    for number in range(1, 13):
        close(books, number)
    done = seal(books, alpha, paul, 12)
    assert value(done.statements["income"], "XI") == "300.00"
    assert done.content["entries"]["count"] == 1
    found = shown(books, alpha, end=last)
    assert not found["final"] and value(found["income"], "XI") == 350


# Échéance légale.


@pytest.mark.parametrize(
    ("ends_on", "limit"),
    [
        (DATE(2026, 1, 31), DATE(2026, 6, 30)),
        (DATE(2026, 3, 31), DATE(2026, 6, 30)),
        (DATE(2026, 9, 30), DATE(2026, 12, 31)),
        (DATE(2026, 10, 31), DATE(2027, 3, 31)),
    ],
)
def test_a_quarter_is_sealed_before_the_end_of_the_next(ends_on, limit):
    assert seals.due_on(Period(ends_on=ends_on)) == limit


def test_one_reminder_thirty_days_before(books, alpha, paul, today):
    assert seals.deadline(books)["due_on"] == DATE(2026, 6, 30)
    assert seals.remind() == 0
    today.day = DATE(2026, 5, 31)
    assert seals.remind() == 1 and seals.remind() == 0
    told = Notification.objects.get(membership=paul, kind="accounting_period.seal_due")
    assert told.params == {"period": "01/2026", "due_on": "2026-06-30"}
    today.day = DATE(2026, 7, 1)
    books.refresh_from_db()
    assert seals.deadline(books)["late"] and books.seal_reminded == DATE(2026, 6, 30)


# Routes.


@pytest.fixture
def chief(client, alpha, paul):
    client.force_login(with_mfa(alpha, paul))

    def call(method, name, *args, data=None, status=200, **query):
        url = reverse(name, args=args)
        if query:
            url += "?" + "&".join(f"{key}={item}" for key, item in query.items())
        options = {} if data and "file" in data else {"content_type": "application/json"}
        if method == "get":
            options = {}
        response = getattr(client, method)(url, headers=headers(alpha), data=data, **options)
        assert response.status_code == status, response.content
        return response

    return call


def test_the_whole_path_by_the_api(chief, client, books, alpha, paul, activity):
    empty = chief("get", "accounting-table-list").json()
    assert empty == {"published": None, "draft": None}
    refusal = chief("get", "accounting-statements", status=409).json()
    assert refusal["code"] == "TABLE_ABSENTE"
    made = chief("post", "accounting-table-list", status=201).json()["draft"]
    assert made["prepared_by_me"] and made["source"] == "proposition"
    exported = chief("get", "accounting-table-file", made["id"])
    content = exported.content
    file = SimpleUploadedFile("table.csv", b"a;b\n")
    chief("post", "accounting-table-import", data={"file": file}, status=409)
    file = SimpleUploadedFile("table.csv", content.replace(b"poste", b"post", 1))
    wrong = chief("post", "accounting-table-import", data={"file": file}).json()
    assert wrong["errors"][0]["line"] == 3
    file = SimpleUploadedFile("table.csv", content)
    assert chief("post", "accounting-table-import", data={"file": file}).json() == {"errors": []}
    draft = chief("get", "accounting-table-list").json()["draft"]
    mine = chief("post", "accounting-table-publish", draft["id"], data={"version": 1}, status=409)
    assert mine.json()["code"] == "AUTO_APPROBATION"
    chief("delete", "accounting-table", draft["id"], version=1)
    assert chief("get", "accounting-table-list").json()["draft"] is None

    draft = statement_tables.propose(books.pk)  # L'autre personne.
    done = chief("post", "accounting-table-publish", draft.pk, data={"version": 1}).json()
    assert done["published"]["published_by"] == "paul T" and done["draft"] is None
    found = chief("get", "accounting-statements", start="2026-01-01", end="2026-03-10").json()
    assert value(found["assets"], "BZ") == "1300.00" and found["table_number"] == draft.number
    printed = chief("get", "accounting-export-pdf", kind="etats", end="2026-03-10")
    assert printed["Content-Type"] == "application/pdf"

    close(books, 1)
    january = str(month(books, 1).pk)
    assert chief("get", "accounting-seal-checks", january).json() == []
    asked = chief("post", "accounting-seal-list", data={"period_id": january}, status=201).json()
    pending = asked["pending"]
    assert pending["requested_by_me"] and pending["through"] == "01/2026"
    assert asked["deadline"]["due_on"] == "2026-06-30"
    chief("post", "accounting-seal-cancel", pending["id"], data={"version": 1})
    again = seals.request(books.pk, period_id=january)
    done = chief("post", "accounting-seal-confirm", again.pk, data={"version": 1}).json()
    row = done["seals"][0]
    assert row["entries"] == 2 and row["books"][-1] == "attestation" and done["pending"] is None
    kept = chief("get", "accounting-seal-book", row["id"], "journal")
    assert (
        kept.content.startswith(b"%PDF")
        and "journal-2026-01.pdf" in kept.headers["Content-Disposition"]
    )
    chief("get", "accounting-seal-book", row["id"], "autre", status=404)


def test_a_place_reader_gets_no_balance_sheet(client, alpha, books, table, activity):
    second_place(alpha)
    rights.invalidate()
    reader = colleague(alpha, "expert_comptable", name="lea", valid_to=DATE(2099, 1, 1))
    client.force_login(User.objects.get(pk=reader.user_id))
    url, options = reverse("accounting-statements"), {"headers": headers(alpha)}
    refusal = client.get(url, **options)
    assert refusal.json()["code"] == "DROIT_INSUFFISANT"
    place = client.get(url, {"establishment": str(alpha.establishment.pk)}, **options).json()
    assert place["assets"] is None and value(place["income"], "XI") == "200.00"


def test_the_accountant_prepares_but_does_not_seal(client, alpha, books):
    clerk = colleague(alpha, "comptable", name="lea")
    client.force_login(with_mfa(alpha, clerk))
    options = {"headers": headers(alpha), "content_type": "application/json"}
    assert client.post(reverse("accounting-table-list"), {}, **options).status_code == 201
    body = {"period_id": str(month(books, 1).pk)}
    assert client.post(reverse("accounting-seal-list"), body, **options).status_code == 403


def test_the_task_covers_every_organisation(books, alpha, paul, today):
    from apps.accounting import tasks

    today.day = DATE(2026, 6, 15)
    assert tasks.remind_seals() == 1
    with tenant_context(organisation_id=alpha.organisation.id, user_id=alpha.user.id):
        assert Ledger.objects.get().seal_reminded == DATE(2026, 6, 30)


def test_balance_can_leave_the_inventory_out(books, alpha, today):
    today.day = DATE(2027, 1, 5)
    periods.open_due(books)
    last = DATE(2026, 12, 31)
    book(books, alpha, moves(books, alpha, "521", "706", 50), day=last, inventory=True)
    options = {"start": START, "end": last, "sites": sites(alpha)}
    assert reports.balance(books, **options)["totals"]["debit"] == 50
    assert reports.balance(books, before_inventory=last, **options)["rows"] == []
    assert EntryLine.objects.count() == 2
