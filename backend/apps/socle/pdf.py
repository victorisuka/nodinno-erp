"""PDF des pièces émises (spécifications du Socle, 8 ; décision A5 : ReportLab).

Le document ne lit que la copie figée de la facture et la version de modèle qu'elle désigne :
le régénérer donnerait le même contenu (RG-DOC-01).
"""

import io
from decimal import Decimal
from xml.sax.saxutils import escape
from zoneinfo import ZoneInfo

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


def _plain(value):
    """Copie dont tous les textes sont échappés : ReportLab lirait sinon leur balisage, au
    risque d'échouer sur un « < » ou de suivre une image vers un fichier du serveur."""
    if isinstance(value, dict):
        return {key: _plain(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_plain(item) for item in value]
    return escape(value) if isinstance(value, str) else value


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
    legal, client = _plain(invoice.legal_snapshot), _plain(invoice.customer_snapshot)
    template = _plain(template)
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
    if invoice.billing_group_id:
        group = invoice.billing_group
        count = group.parts.count()
        story.append(
            Paragraph(
                f"Note partagée entre {count} payeurs : part {invoice.part_number} sur {count} "
                f"d'un total de {_amount(group.original_total, group.currency)}",
                styles["BodyText"],
            )
        )
    if invoice.kind == "avoir" and invoice.original_invoice_id:
        original = invoice.original_invoice
        story.append(
            Paragraph(
                f"Avoir sur la facture N° {original.number} du {original.issue_date:%d/%m/%Y}"
                f"<br/>Motif : {_plain(invoice.reason)}",
                styles["BodyText"],
            )
        )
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
                Paragraph(_plain(label), small),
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
    final = "Total crédité" if invoice.kind == "avoir" else "Total à payer"
    summary.append([final, _amount(invoice.total, currency)])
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


KIND_LABELS = {
    "especes": "Espèces",
    "carte": "Carte",
    "virement": "Virement",
    "cheque": "Chèque",
    "mobile_money": "Mobile money",
}


def render_receipt(payment) -> bytes:
    """Reçu d'encaissement (section 8) : émetteur, client, moyen, montant, affectations."""
    from apps.core.models import LegalEntity

    from .services import invoices

    styles = getSampleStyleSheet()
    small = styles["BodyText"].clone("small", fontSize=8, leading=10)
    entity = LegalEntity.objects.get(pk=payment.establishment.legal_entity_id)
    legal = _plain(invoices._snapshot_entity(entity))
    buffer = io.BytesIO()
    document = SimpleDocTemplate(
        buffer,
        pagesize=A4,
        leftMargin=18 * mm,
        rightMargin=18 * mm,
        topMargin=16 * mm,
        bottomMargin=16 * mm,
        title=payment.number,
    )
    issuer = [f"<b>{legal.get('legal_name', '')}</b> – {legal.get('legal_form', '')}"]
    issuer.append(legal.get("address", ""))
    issuer += [f"{i.get('type')} : {i.get('value')}" for i in legal.get("identifiers", [])]
    story = [Paragraph("<br/>".join(issuer), styles["BodyText"]), Spacer(1, 6 * mm)]
    story.append(
        Paragraph(f'<font size="16"><b>REÇU N° {payment.number}</b></font>', styles["BodyText"])
    )
    # Heure locale de l'établissement, comme à l'écran.
    zone = ZoneInfo(payment.establishment.timezone or "UTC")
    received = payment.received_at.astimezone(zone)
    story.append(Paragraph(f"Le {received:%d/%m/%Y à %H:%M}", styles["BodyText"]))
    story.append(Spacer(1, 4 * mm))
    customer = payment.customer
    story.append(
        Paragraph(
            f"<b>Reçu de {customer.number}</b><br/>{_plain(customer.display_name)}",
            styles["BodyText"],
        )
    )
    story.append(Spacer(1, 6 * mm))

    method = f"{KIND_LABELS.get(payment.method.kind, payment.method.kind)} – {payment.method.name}"
    rows = [
        ["Moyen de paiement", method],
        ["Montant reçu", _amount(payment.amount, payment.currency)],
    ]
    if payment.reference:
        rows.append(["Référence", payment.reference])
    if payment.details.get("last4"):
        rows.append(["Carte", f"•••• {payment.details['last4']}"])
    if payment.main_currency != payment.currency:
        rate = f"{payment.exchange_rate.normalize():f}"
        rows.append(
            [
                f"Contre-valeur ({payment.main_currency}, taux {rate})",
                _amount(payment.amount * payment.exchange_rate, payment.main_currency),
            ]
        )
    table = Table(rows, colWidths=[60 * mm, 100 * mm], hAlign="LEFT")
    table.setStyle(TableStyle([("FONTSIZE", (0, 0), (-1, -1), 9)]))
    story += [table, Spacer(1, 6 * mm)]

    allocations = list(payment.allocations.select_related("invoice").order_by("created_at"))
    if allocations:
        lines = [["Facture réglée", "Montant"]]
        for allocation in allocations:
            invoice = allocation.invoice
            lines.append([invoice.number, _amount(allocation.invoice_amount, invoice.currency)])
        settled = Table(lines, colWidths=[60 * mm, 40 * mm], hAlign="LEFT")
        settled.setStyle(
            TableStyle(
                [
                    ("FONTSIZE", (0, 0), (-1, -1), 9),
                    ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                    ("ALIGN", (1, 0), (1, -1), "RIGHT"),
                ]
            )
        )
        story += [settled, Spacer(1, 4 * mm)]
    free = payment.amount - sum((a.amount for a in allocations), Decimal(0))
    if free > 0:
        story.append(
            Paragraph(
                f"Montant non affecté, disponible en crédit : {_amount(free, payment.currency)}",
                styles["BodyText"],
            )
        )
    story.append(Spacer(1, 8 * mm))
    story.append(Paragraph("Ce reçu atteste la réception du paiement.", small))
    document.build(story)
    return buffer.getvalue()


def render_reminder(content: dict, letterhead: dict) -> bytes:
    """Lettre de relance : factures échues et restant dû, par devise."""
    content, legal, template = map(_plain, (content, letterhead["legal"], letterhead["template"]))
    styles = getSampleStyleSheet()
    body = styles["BodyText"]
    small = body.clone("small", fontSize=8, leading=10)
    colour = colors.HexColor(template.get("color") or "#1f2937")
    buffer = io.BytesIO()
    document = SimpleDocTemplate(
        buffer,
        pagesize=A4,
        leftMargin=18 * mm,
        rightMargin=18 * mm,
        topMargin=16 * mm,
        bottomMargin=16 * mm,
        title=content["title"],
    )

    def day(value):
        return "/".join(reversed(value.split("-")))

    hotel, customer = content["hotel"], content["customer"]
    contact = " · ".join(v for v in (hotel["phone"], hotel["email"]) if v)
    sender = [f'<font size="14"><b>{hotel["name"]}</b></font>', hotel["address"], contact]
    story = [Paragraph("<br/>".join(v for v in sender if v), body)]
    if template.get("header"):
        story.append(Paragraph(template["header"].replace("\n", "<br/>"), small))
    story += [
        Spacer(1, 6 * mm),
        Paragraph(f"<b>{customer['name']}</b><br/>Client {customer['number']}", body),
        Spacer(1, 6 * mm),
        Paragraph(
            f'<font color="{colour.hexval()}" size="16"><b>{content["title"]}</b></font>', body
        ),
        Spacer(1, 2 * mm),
        Paragraph(f"Le {day(content['day'])}", body),
        Spacer(1, 4 * mm),
        Paragraph(content["message"].replace("\n", "<br/>"), body),
        Spacer(1, 4 * mm),
    ]
    rows = [["Facture", "Émise le", "Échue le", "Retard", "Montant", "Reste dû"]]
    for line in content["lines"]:
        plural = "s" if line["late"] > 1 else ""
        rows.append(
            [
                line["number"],
                day(line["issued"]),
                day(line["due"]),
                f"{line['late']} jour{plural}",
                _amount(line["total"], line["currency"]),
                _amount(line["balance"], line["currency"]),
            ]
        )
    for total in content["totals"]:
        rows.append(
            ["Total restant dû", "", "", "", "", _amount(total["amount"], total["currency"])]
        )
    count = len(content["totals"])
    table = Table(rows, colWidths=[w * mm for w in (44, 22, 22, 20, 33, 33)], repeatRows=1)
    table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), colour),
                ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                ("FONTSIZE", (0, 0), (-1, -1), 8),
                ("ALIGN", (3, 0), (-1, -1), "RIGHT"),
                ("LINEBELOW", (0, 1), (-1, -1), 0.25, colors.lightgrey),
                ("FONTNAME", (0, -count), (-1, -1), "Helvetica-Bold"),
            ]
        )
    )
    story += [
        table,
        Spacer(1, 6 * mm),
        Paragraph(
            "Si votre règlement a croisé ce courrier, merci de ne pas en tenir compte.", body
        ),
        Spacer(1, 4 * mm),
    ]
    for key in ("bank_details", "conditions", "thanks", "footer"):
        if template.get(key):
            story += [Paragraph(template[key].replace("\n", "<br/>"), small), Spacer(1, 2 * mm)]
    issuer = [
        f"{legal.get('legal_name', '')} – {legal.get('legal_form', '')}",
        legal.get("address"),
    ]
    issuer += [f"{i.get('type')} : {i.get('value')}" for i in legal.get("identifiers", [])]
    story.append(Paragraph(" · ".join(v for v in issuer if v), small))
    document.build(story)
    return buffer.getvalue()
