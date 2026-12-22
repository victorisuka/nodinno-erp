"""Exports vers un tableur (décision 0040)."""

import datetime
import io
import zipfile
from decimal import Decimal
from xml.etree import ElementTree

import pytest
from django.utils import timezone

from apps.core.models import AuditLog
from apps.core.services import spreadsheet
from apps.core.services.spreadsheet import DATE, MOMENT, MONEY, PERCENT, TEXT, Sheet
from apps.socle.models import Invoice, InvoiceLineTax, Payment
from apps.socle.services import exports, invoices, payments

from .test_cash import alpha, method, opened, pay, refused  # noqa: F401

pytestmark = pytest.mark.django_db
D = Decimal
DAY = datetime.timedelta(days=1)
NS = {"m": spreadsheet.MAIN}


def read(content, number=1):
    """Feuille relue comme un tableur le ferait : {référence: (genre, format, valeur)}."""
    with zipfile.ZipFile(io.BytesIO(content)) as archive:
        assert archive.testzip() is None
        for name in archive.namelist():
            ElementTree.fromstring(archive.read(name))  # noqa: S314 (fichier produit ici)
        root = ElementTree.fromstring(archive.read(f"xl/worksheets/sheet{number}.xml"))  # noqa: S314
    return {
        cell.get("r"): (cell.get("t"), cell.get("s"), "".join(cell.itertext()))
        for cell in root.iterfind(".//m:c", NS)
    }


def tables(made):
    return {
        sheet.name: [
            dict(zip([title for title, _ in sheet.columns], row, strict=True)) for row in sheet.rows
        ]
        for sheet in made["sheets"]
    }


def month(tenant, build):
    today = timezone.localdate()
    return tables(build(tenant.establishment.pk, today - DAY, today + DAY))


def test_a_workbook_keeps_real_numbers_and_dates():
    columns = [
        ("Texte", TEXT),
        ("Montant", MONEY),
        ("Jour", DATE),
        ("Heure", MOMENT),
        ("%", PERCENT),
    ]
    noon = datetime.datetime(2026, 1, 31, 12, 0)
    rows = [
        ["=1+1", D("-1234.5000"), datetime.date(2026, 1, 31), noon, D("0.5")],
        ["A < B & \x00é", None, None, None, 0],
    ]
    cells = read(spreadsheet.build([Sheet("Essai & <co>", columns, rows)]))
    assert cells["A1"] == ("inlineStr", "1", "Texte")
    assert cells["A2"] == ("inlineStr", "0", "=1+1")  # Un texte, jamais une formule.
    assert cells["B2"] == (None, "2", "-1234.5000")
    assert cells["C2"] == (None, "4", "46053")  # 31/01/2026 pour un tableur.
    assert cells["D2"] == (None, "5", "46053.50000000")
    assert cells["A3"][2] == "A < B & é" and "B3" not in cells and cells["E3"][2] == "0"
    assert spreadsheet._letter(25) == "Z" and spreadsheet._letter(26) == "AA"


def test_too_many_rows_are_refused_not_cut(alpha, monkeypatch):  # noqa: F811
    monkeypatch.setattr(spreadsheet, "LIMIT", 0)
    refused("EXPORT_TROP_GRAND", month, alpha, exports.invoices)


def test_invoices_and_credit_notes_add_up(alpha):  # noqa: F811
    payments.allocate(alpha.payment.pk, [{"invoice_id": alpha.invoice.pk}])
    sheets = month(alpha, exports.invoices)
    (row,) = sheets["Factures et avoirs"]
    assert (row["Hors taxe"], row["Taxes"], row["Total"], row["Reste dû"]) == (100, 16, 116, 66)
    assert row["Client"] == alpha.customer.display_name
    (tax,) = sheets["Taxes"]
    assert (tax["Taux (%)"], tax["Hors taxe des lignes"], tax["Taxe due"]) == (16, 100, 16)
    assert sheets["Lignes"][0]["Total"] == 116
    invoices.credit(alpha.invoice.pk, reason="Erreur")
    sheets = month(alpha, exports.invoices)
    for name, column in (("Factures et avoirs", "Total"), ("Taxes", "Taxe due")):
        assert len(sheets[name]) == 2 and sum(row[column] for row in sheets[name]) == 0
    assert all(row["Reste dû"] == 0 for row in sheets["Factures et avoirs"])


def test_a_tax_without_its_kind_is_still_a_percentage(alpha):  # noqa: F811
    piece = invoices.create_draft(
        establishment_id=alpha.establishment.pk,
        customer_id=alpha.customer.pk,
        lines=[{"label": "Nuitée", "quantity": 1, "unit_price": 50, "family": "hebergement"}],
    )
    InvoiceLineTax.objects.filter(line__invoice=piece).update(kind="", mode="")
    Invoice.objects.filter(pk=piece.pk).update(issue_date=timezone.localdate(), status="emise")
    row = next(r for r in month(alpha, exports.invoices)["Taxes"] if r["Taxe due"] == 8)
    assert (row["Taux (%)"], row["Montant fixe"]) == (16, None)


def test_the_due_amount_matches_the_invoice(alpha):  # noqa: F811
    invoices.create_draft(
        establishment_id=alpha.establishment.pk,
        customer_id=alpha.customer.pk,
        lines=[{"label": "Brouillon", "quantity": 1, "unit_price": 5, "family": "hebergement"}],
    )
    rows = month(alpha, exports.invoices)["Factures et avoirs"]
    issued = Invoice.objects.exclude(status="brouillon")
    assert {r["Numéro"]: r["Reste dû"] for r in rows} == {
        i.number: payments.balance_due(i) for i in issued
    }
    late = exports.invoices(
        alpha.establishment.pk, timezone.localdate() + DAY, timezone.localdate() + 2 * DAY
    )
    assert all(sheet.rows == [] for sheet in late["sheets"]) and read(late["content"])


def test_payments_refunds_and_allocations(alpha):  # noqa: F811
    payments.allocate(alpha.payment.pk, [{"invoice_id": alpha.invoice.pk, "amount": 30}])
    payments.refund(
        alpha.payment.pk, amount=5, reason="Trop", idempotency_key="x", user_id=alpha.user.pk
    )
    sheets = month(alpha, exports.receipts)
    assert {r["Numéro"]: r["Non affecté"] for r in sheets["Encaissements"]} == {
        p.number: payments.available(p) for p in Payment.objects.all()
    }
    assert [(r["Opération"], r["Montant"]) for r in sheets["Remboursements"]] == [
        ("Remboursement", D(-5))
    ]
    assert [r["Montant sur la facture"] for r in sheets["Affectations"]] == [30]


def test_hours_follow_the_hotel(alpha):  # noqa: F811
    """23 h 30 à Kinshasa le 31 est encore le 31, même s'il est 22 h 30 à Londres."""
    zone = type(alpha.establishment).objects.get(pk=alpha.establishment.pk)
    zone.timezone = "Africa/Lubumbashi"
    zone.save(update_fields=["timezone"])
    hotel = exports._Hotel(zone.pk)
    day = datetime.date(2026, 1, 31)
    bounds = hotel.between("x", day, day)
    late = datetime.datetime(2026, 1, 31, 22, 30, tzinfo=datetime.UTC)  # 0 h 30 le 1er février.
    assert not bounds["x__gte"] <= late < bounds["x__lt"]
    assert hotel.moment(late) == datetime.datetime(2026, 2, 1, 0, 30)


def test_cash_sessions_once_closed(alpha):  # noqa: F811
    from apps.socle.services import cash

    session = opened(alpha)
    pay(alpha, 116, method(alpha, "ESP", "especes"), alpha.invoice, tendered=120)
    assert month(alpha, exports.cash_sessions)["Sessions de caisse"] == []  # Attendu caché.
    cash.close(session.pk, user_id=alpha.user.pk, counted={"USD": 150, "CDF": 0}, reason="Manquant")
    sheets = month(alpha, exports.cash_sessions)
    usd = next(r for r in sheets["Sessions de caisse"] if r["Devise"] == "USD")
    assert (usd["Espèces reçues"], usd["Monnaie rendue"]) == (120, -4)
    assert (usd["Attendu"], usd["Compté"], usd["Écart"]) == (166, 150, -16)
    assert [m["Montant"] for m in sheets["Mouvements"]] == [120, -4]


def test_no_main_currency_amount_without_a_rate():
    assert exports._main(D(10), Invoice(main_currency="USD", exchange_rate=None)) is None


def test_api_names_the_file_and_leaves_a_trace(client, alpha):  # noqa: F811
    client.force_login(alpha.user)
    options = {
        "headers": {
            "X-Organisation-Id": str(alpha.organisation.id),
            "X-Establishment-Id": str(alpha.establishment.pk),
        }
    }
    url = "/api/v1/socle/exports/invoices"
    response = client.get(f"{url}?from=2026-01-01&to=2026-01-31", **options)
    assert response["Content-Type"] == spreadsheet.MIME
    assert "factures-2026-01-01-2026-01-31.xlsx" in response["Content-Disposition"]
    trace = AuditLog.objects.get(action="invoice.export")
    assert trace.after == {"from": "2026-01-01", "to": "2026-01-31", "rows": 0}
    assert client.get(url, **options).status_code == 200  # Le mois en cours.
    for wrong in ("from=hier", "from=2026-02-01&to=2026-01-01"):
        assert client.get(f"{url}?{wrong}", **options).status_code == 400
