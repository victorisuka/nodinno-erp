"""Exports, modèles de colonnes et dossier de révision (Comptabilité, 13.5, lot C-L8)."""

import datetime
import hashlib
import io
import zipfile
from decimal import Decimal

import pytest
from django.db import DatabaseError, transaction
from django.urls import reverse

from apps.accounting.models import AccountingExport
from apps.accounting.services import entries, exports

from .test_entries import PDF, book, books, line, read, write  # noqa: F401
from .test_ledger import colleague, headers, refused, second_place

pytestmark = pytest.mark.django_db
# ruff: noqa: F811 — les fixtures viennent de `test_entries`.
CENT = Decimal("0.01")
START, END = datetime.date(2026, 1, 1), datetime.date(2026, 3, 10)


def made(ledger, tenant, kind, form="csv", **options):
    options.setdefault("sites", {tenant.establishment.pk})
    return exports.run(ledger, kind, form, start=START, end=END, unit=CENT, **options)


def template(ledger, **changes):
    return exports.create_template(ledger.pk, **{**exports.starter(), **changes})


def test_a_template_writes_what_the_other_software_reads(books, alpha):
    book(books, alpha, label="Achat\tdu\njour")
    content, name, mime = made(books, alpha, "ecritures", template_id=template(books).pk)
    head, first, second = content.decode("utf-8").splitlines()
    assert head.split("\t")[:4] == ["JournalCode", "JournalLib", "EcritureNum", "EcritureDate"]
    cells = first.split("\t")
    assert len(cells) == 18 and cells[2:5] == ["OD-2026-000001", "20260305", "6054"]
    assert cells[10:13] == ["Achat du jour", "100,00", "0,00"]
    assert second.split("\t")[6] == "F1"
    assert name.endswith(".csv") and mime.startswith("text/csv")
    row = AccountingExport.objects.get()
    assert (row.template, row.sha256) == ("18 colonnes", hashlib.sha256(content).hexdigest())


def test_every_field_and_format_is_written(books, alpha):
    book(books, alpha)
    columns = [{"title": name, "field": name} for name in exports.FIELDS]
    model = template(
        books,
        name="Tout",
        columns=columns,
        delimiter="point_virgule",
        decimal_comma=False,
        date_format="JJMMAA",
        with_titles=False,
    )
    content, *_ = made(books, alpha, "ecritures", template_id=model.pk)
    row = dict(zip(exports.FIELDS, content.decode().splitlines()[1].split(";"), strict=True))
    assert row["entry_date"] == "050326" and row["party_or_account"] == "F1"
    assert (row["amount"], row["absolute"], row["side"]) == ("-100.00", "100.00", "C")


def test_templates_are_named_versioned_and_removed(books, alpha):
    row = template(books)
    refused("CODE_EXISTANT", template, books)
    refused("MODELE_INCOMPLET", template, books, name="B", columns=[])
    row = exports.update_template(books.pk, row.pk, expected_version=1, name="Autre")
    assert (row.name, row.version) == ("Autre", 2)
    refused("MODELE_ABSENT", made, books, alpha, "ecritures")
    exports.remove_template(books.pk, row.pk)
    assert not books.export_templates.exists()


@pytest.mark.parametrize("kind", ["journal", "grand-livre", "balance", "resultat-hotel"])
def test_a_book_opens_in_a_spreadsheet(books, alpha, kind):
    book(books, alpha)
    content, name, _ = made(books, alpha, kind, "xlsx")
    with zipfile.ZipFile(io.BytesIO(content)) as archive:
        sheet = archive.read("xl/worksheets/sheet1.xml").decode()
    assert "6054" in sheet and "<v>100.00</v>" in sheet.replace("-", "")
    assert name == f"{kind}-2026-01-01-2026-03-10.xlsx"
    if kind == "journal":
        assert "<v>46086</v>" in sheet  # Une vraie date : le 5 mars 2026.


def test_a_second_export_tells_what_changed(books, alpha):
    entry = book(books, alpha)
    write(books, alpha)
    made(books, alpha, "journal")
    row = AccountingExport.objects.get()
    assert exports.later(row) == 0
    entries.correct(books.pk, entry.pk, expected_version=entry.version, reason="Doublon")
    assert exports.later(row) == 1
    book(books, alpha)
    assert exports.later(row) == 2
    # Un export vide signale tout ce qui est arrivé ensuite.
    AccountingExport.objects.create(
        ledger=books, kind="journal", format="csv", starts_on=START, ends_on=END, sha256="x", size=0
    )
    assert exports.later(AccountingExport.objects.get(sha256="x")) == 3


def test_an_export_leaves_a_fixed_trace(books, alpha):
    made(books, alpha, "balance")
    for change in (
        lambda: AccountingExport.objects.update(note="x"),
        lambda: AccountingExport.objects.all().delete(),
    ):
        with pytest.raises(DatabaseError), transaction.atomic():
            change()


def test_the_review_file_holds_books_and_proofs(books, alpha):
    draft = write(books, alpha)
    entries.attach(books.pk, draft.pk, name="Facture n° 7/A", content=PDF)
    draft.refresh_from_db()
    entries.validate(books.pk, draft.pk, expected_version=draft.version)
    refused("PERIMETRE_INVALIDE", made, books, alpha, "dossier-revision", site="x")
    content, name, _ = made(books, alpha, "dossier-revision", note="À revoir : loyers")
    assert name.endswith(".zip") and AccountingExport.objects.get().format == "zip"
    with zipfile.ZipFile(io.BytesIO(content)) as archive:
        names = archive.namelist()
        assert "livres/journal.csv" in names and "livres/resultat-hotel.csv" in names
        (proof,) = [n for n in names if n.startswith("justificatifs/")]
        assert proof.count("/") == 1 and proof.endswith("7_A.pdf") and archive.read(proof) == PDF
        assert "loyers" in archive.read("notes.txt").decode("utf-8-sig")
        summary = archive.read("SOMMAIRE.txt").decode("utf-8-sig")
        assert hashlib.sha256(PDF).hexdigest() in summary
        assert "livres/bilan-et-resultat.pdf" not in names  # Aucune table publiée.


def test_api_history_and_rights(client, books, alpha):
    client.force_login(alpha.user)
    book(books, alpha)
    url = reverse("accounting-export-file-list")
    where = {"headers": headers(alpha), "content_type": "application/json"}
    listed = client.get(reverse("accounting-export-template-list"), headers=headers(alpha)).json()
    body = listed["starter"]
    response = client.post(reverse("accounting-export-template-list"), body, **where)
    model = response.json()["rows"][0]
    period = {"start": "2026-01-01", "end": "2026-03-10"}
    response = client.post(url, {"kind": "ecritures", "template": model["id"], **period}, **where)
    assert response.status_code == 200 and "EcritureNum" in response.content.decode()
    response = client.post(url, {"kind": "balance", "format": "xlsx", **period}, **where)
    assert response["Content-Disposition"].endswith('.xlsx"')
    assert client.get(reverse("accounting-export-pdf"), headers=headers(alpha)).status_code == 200
    rows = client.get(url, headers=headers(alpha)).json()["results"]
    assert [(r["kind"], r["format"], r["later"]) for r in rows] == [
        ("journal", "pdf", 0),
        ("balance", "xlsx", 0),
        ("ecritures", "csv", 0),
    ]
    assert rows[0]["created_by"]
    target = reverse("accounting-export-template", args=[model["id"]])
    bad = client.patch(
        target, {**body, "columns": [{"title": "X", "field": "zz"}], "version": 1}, **where
    )
    assert bad.status_code == 400
    assert client.delete(target, headers=headers(alpha)).json()["rows"] == []
    # Toute la société : le droit partout.
    member = colleague(alpha, "chef_comptable")
    second_place(alpha)
    from .test_entries import with_mfa

    client.force_login(with_mfa(alpha, member))
    assert client.get(url, headers=headers(alpha)).status_code == 409
    client.force_login(with_mfa(alpha, colleague(alpha, "comptable", "lea")))
    assert client.get(url, headers=headers(alpha)).status_code == 403
