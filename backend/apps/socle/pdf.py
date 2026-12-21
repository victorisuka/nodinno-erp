"""PDF des pièces émises (spécifications du Socle, 8 ; décision A5 : ReportLab).

Le document ne lit que la copie figée de la facture et la version de modèle qu'elle désigne :
le régénérer donnerait le même contenu (RG-DOC-01).
"""

import io
from decimal import Decimal

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from .services import money

TITLES = {"facture": "FACTURE", "avoir": "AVOIR"}


def _amount(value, currency) -> str:
    quantized = money.quantize(Decimal(value), currency)
    whole, _, cents = f"{quantized:.{max(0, -quantized.as_tuple().exponent)}f}".partition(".")
    grouped = f"{int(whole):,}".replace(",", " ")
    return f"{grouped},{cents} {currency}" if cents else f"{grouped} {currency}"


def _quantity(value) -> str:
    return f"{Decimal(value).normalize():f}"


def _sample(invoice):
    """Lignes d'exemple pour l'aperçu d'un modèle (section 8.1)."""
    lines = [
        ("Nuitée chambre double", Decimal(2), Decimal(80), Decimal(0), Decimal(160)),
        ("Petit-déjeuner", Decimal(2), Decimal(10), Decimal(2), Decimal(18)),
    ]
    invoice.total_ht, invoice.total = Decimal(178), Decimal("206.48")
    return lines, {("TVA 16 %", Decimal(16), "ajoutee"): Decimal("28.48")}


def _rows(invoice):
    lines, totals = [], {}
    for line in invoice.lines.order_by("position"):
        gross = line.quantity * line.unit_price
        discount = line.discount_amount + gross * line.discount_percent / 100
        lines.append((line.label, line.quantity, line.unit_price, discount, line.total_ht))
        for tax in line.taxes.all():
            key = (tax.tax_name, tax.rate, tax.mode)
            totals[key] = totals.get(key, Decimal(0)) + tax.amount
    return lines, totals


def render_invoice(invoice, template: dict, *, sample: bool = False) -> bytes:
    styles = getSampleStyleSheet()
    small = styles["BodyText"].clone("small", fontSize=8, leading=10)
    colour = colors.HexColor(template.get("color") or "#1f2937")
    buffer = io.BytesIO()
    document = SimpleDocTemplate(
        buffer,
        pagesize=A4,
        leftMargin=18 * mm,
        rightMargin=18 * mm,
        topMargin=16 * mm,
        bottomMargin=16 * mm,
        title=invoice.number,
    )
    legal, client = invoice.legal_snapshot, invoice.customer_snapshot
    story = []

    issuer = [
        f"<b>{legal.get('legal_name', '')}</b> – {legal.get('legal_form', '')}",
        legal.get("address", ""),
    ]
    issuer += [f"{i.get('type')} : {i.get('value')}" for i in legal.get("identifiers", [])]
    if template.get("header"):
        issuer.append(template["header"])
    story.append(Paragraph("<br/>".join(issuer), styles["BodyText"]))
    story.append(Spacer(1, 6 * mm))

    title = f"{TITLES.get(invoice.kind, 'PIÈCE')} N° {invoice.number}"
    story.append(
        Paragraph(
            f'<font color="{colour.hexval()}" size="16"><b>{title}</b></font>', styles["BodyText"]
        )
    )
    dates = f"Émise le {invoice.issue_date:%d/%m/%Y}"
    if invoice.due_date:
        dates += f" · échéance le {invoice.due_date:%d/%m/%Y}"
    story.append(Paragraph(dates, styles["BodyText"]))
    story.append(Spacer(1, 4 * mm))

    customer = [f"<b>Client {client.get('number', '')}</b>", client.get("name", "")]
    address = client.get("address")
    if address:
        customer.append(address.get("lines", ""))
        customer.append(
            " ".join(
                p
                for p in (address.get("postal_code"), address.get("city"), address.get("country"))
                if p
            )
        )
    customer += [f"{i.get('type')} : {i.get('value')}" for i in client.get("tax_identifiers", [])]
    story.append(Paragraph("<br/>".join(c for c in customer if c), styles["BodyText"]))
    story.append(Spacer(1, 6 * mm))

    currency = invoice.currency
    lines, totals = _sample(invoice) if sample else _rows(invoice)
    rows = [["Désignation", "Qté", "Prix unitaire", "Remise", "Total HT"]]
    for label, quantity, unit_price, discount, total_ht in lines:
        rows.append(
            [
                Paragraph(label, small),
                _quantity(quantity),
                _amount(unit_price, currency),
                _amount(discount, currency) if discount else "",
                _amount(total_ht, currency),
            ]
        )
    table = Table(rows, colWidths=[78 * mm, 14 * mm, 28 * mm, 24 * mm, 30 * mm], repeatRows=1)
    table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), colour),
                ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                ("FONTSIZE", (0, 0), (-1, -1), 8),
                ("ALIGN", (1, 1), (-1, -1), "RIGHT"),
                ("LINEBELOW", (0, 1), (-1, -1), 0.25, colors.lightgrey),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
            ]
        )
    )
    story.append(table)
    story.append(Spacer(1, 4 * mm))

    summary = [["Total hors taxe", _amount(invoice.total_ht, currency)]]
    for (name, _rate, mode), amount in totals.items():
        suffix = " (incluse)" if mode == "incluse" else ""
        summary.append([f"{name}{suffix}", _amount(amount, currency)])
    summary.append(["Total à payer", _amount(invoice.total, currency)])
    if invoice.main_currency and invoice.main_currency != currency and invoice.exchange_rate:
        converted = invoice.total * invoice.exchange_rate
        rate = f"{invoice.exchange_rate.normalize():f}"
        label = f"Contre-valeur ({invoice.main_currency}, taux {rate})"
        summary.append([label, _amount(converted, invoice.main_currency)])
    box = Table(summary, colWidths=[60 * mm, 40 * mm], hAlign="RIGHT")
    box.setStyle(
        TableStyle(
            [
                ("FONTSIZE", (0, 0), (-1, -1), 9),
                ("ALIGN", (1, 0), (1, -1), "RIGHT"),
                ("FONTNAME", (0, -1), (-1, -1), "Helvetica-Bold"),
                ("LINEABOVE", (0, -1), (-1, -1), 0.5, colour),
            ]
        )
    )
    story.append(box)
    story.append(Spacer(1, 8 * mm))

    for key in ("bank_details", "conditions", "thanks", "footer"):
        if template.get(key):
            story.append(Paragraph(template[key].replace("\n", "<br/>"), small))
            story.append(Spacer(1, 2 * mm))
    if invoice.certification_id:
        story.append(Paragraph(f"Identifiant de certification : {invoice.certification_id}", small))

    document.build(story)
    return buffer.getvalue()
