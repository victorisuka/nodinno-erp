"""Documents étroits de la salle : la note, provisoire, et le ticket (6.1 et 6.5).

80 mm de large, d'une seule page à la longueur du contenu, pour une imprimante à tickets. Le
ticket ne lit que la facture émise et sa copie figée ; il n'ajoute aucune mention fiscale.
"""

import io
from decimal import Decimal
from zoneinfo import ZoneInfo

from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.platypus import HRFlowable, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from apps.socle.pdf import _amount, _bilingual, _plain, _rows

WIDTH, MARGIN = 80 * mm, 4 * mm
INNER = WIDTH - 2 * MARGIN
TEXT = ParagraphStyle("text", fontName="Helvetica", fontSize=8, leading=10)
CENTRE = TEXT.clone("centre", alignment=TA_CENTER)
TITLE = CENTRE.clone("title", fontName="Helvetica-Bold", fontSize=11, leading=14)


def _rule():
    return HRFlowable(width="100%", thickness=0.5, color=colors.black, spaceBefore=3, spaceAfter=3)


def _table(rows, *, bold_last=False):
    """Libellé à gauche, montant à droite."""
    table = Table(
        [[Paragraph(label, TEXT), value] for label, value in rows],
        colWidths=[INNER - 26 * mm, 26 * mm],
    )
    style = [
        ("FONTSIZE", (0, 0), (-1, -1), 8),
        ("ALIGN", (1, 0), (1, -1), "RIGHT"),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LEFTPADDING", (0, 0), (-1, -1), 0),
        ("RIGHTPADDING", (0, 0), (-1, -1), 0),
        ("TOPPADDING", (0, 0), (-1, -1), 1),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 1),
    ]
    if bold_last:
        style += [("FONTNAME", (1, -1), (1, -1), "Helvetica-Bold")]
        style += [("FONTSIZE", (1, -1), (1, -1), 10)]
    table.setStyle(TableStyle(style))
    return table


def _strip(story, title) -> bytes:
    """Une page de la hauteur exacte du contenu : le papier d'un ticket ne se découpe pas en A4."""
    height = 2 * MARGIN + 6 * mm
    for flowable in story:
        height += flowable.wrap(INNER, 10**6)[1]
        height += flowable.getSpaceBefore() + flowable.getSpaceAfter()
    buffer = io.BytesIO()
    SimpleDocTemplate(
        buffer,
        pagesize=(WIDTH, max(height, 60 * mm)),
        leftMargin=MARGIN - 6,  # Le cadre de ReportLab ajoute six points.
        rightMargin=MARGIN - 6,
        topMargin=MARGIN,
        bottomMargin=MARGIN,
        title=title,
    ).build(story)
    return buffer.getvalue()


def _when(moment, establishment) -> str:
    return f"{moment.astimezone(ZoneInfo(establishment.timezone or 'UTC')):%d/%m/%Y %H:%M}"


def _count(quantity) -> str:
    """0,33 et non 0,3333 : la largeur du ticket est comptée, le montant fait foi."""
    return f"{quantity.quantize(Decimal('0.01')).normalize():f}".replace(".", ",")


def _place(order) -> str:
    where = _plain(order.outlet.name)
    if order.table_id:
        where += f" · Table {_plain(order.table.number)}"
    return f"{where} · Commande n° {order.number}"


def render_note(bill, rank, count) -> bytes:
    order, establishment = bill.order, bill.establishment
    story = [
        Paragraph(_plain(establishment.name), TITLE),
        Paragraph(_place(order), CENTRE),
        Paragraph(_when(bill.created_at, establishment), CENTRE),
        Spacer(1, 2 * mm),
        Paragraph("NOTE", TITLE),
        Paragraph("Note, ne vaut pas facture", CENTRE),
    ]
    if count > 1:
        story.append(Paragraph(f"Part {rank} sur {count}", CENTRE))
    rows = [
        (f"{_count(line.quantity)} × {_plain(line.label)}", _amount(line.total, bill.currency))
        for line in bill.lines.all()
    ]
    story += [
        _rule(),
        _table(rows),
        _rule(),
        _table([("<b>Total</b>", _amount(bill.total, bill.currency))], bold_last=True),
    ]
    return _strip(story, "Note")


def render_ticket(bill, paid: list[dict], *, duplicate: bool) -> bytes:
    invoice, order, currency = bill.invoice, bill.order, bill.currency
    _, both = _bilingual(invoice.language)
    legal, client = _plain(invoice.legal_snapshot), _plain(invoice.customer_snapshot)
    story = [
        Paragraph(_plain(bill.establishment.name), TITLE),
        Paragraph(f"{legal.get('legal_name', '')} – {legal.get('legal_form', '')}", CENTRE),
        Paragraph(legal.get("address", ""), CENTRE),
    ]
    story += [
        Paragraph(f"{i.get('type')} : {i.get('value')}", CENTRE)
        for i in legal.get("identifiers", [])
    ]
    story.append(Spacer(1, 2 * mm))
    if duplicate:
        story.append(Paragraph("DUPLICATA", TITLE))
    story += [
        Paragraph(f"{both('FACTURE', 'INVOICE')} N° {invoice.number}", TITLE),
        Paragraph(_when(bill.settled_at, bill.establishment), CENTRE),
        Paragraph(_place(order), CENTRE),
    ]
    if bill.customer_id and not bill.customer.walk_in_establishment_id:
        name = [f"{both('Client', 'Customer')} : {client.get('name', '')}"]
        name += [f"{i.get('type')} : {i.get('value')}" for i in client.get("tax_identifiers", [])]
        story += [Spacer(1, 1 * mm), *[Paragraph(row, CENTRE) for row in name]]
    rows = [
        (f"{_count(line.quantity)} × {_plain(line.label)}", _amount(line.total, currency))
        for line in invoice.lines.order_by("position")
    ]
    _, taxes = _rows(invoice)
    totals = [(both("Total hors taxe", "Excl. tax"), _amount(invoice.total_ht, currency))]
    totals += [(_plain(name), _amount(amount, currency)) for (name, _, _), amount in taxes.items()]
    totals.append(("<b>Total</b>", _amount(invoice.total, currency)))
    story += [_rule(), _table(rows), _rule(), _table(totals, bold_last=True)]
    settled = []
    for row in paid:
        shown = row["tendered"] or row["amount"]
        label = _plain(row["method_name"])
        if row["reference"]:
            label += f" ({_plain(row['reference'])})"
        settled.append((label, _amount(shown, row["currency"])))
        if row["change"]:
            back = _amount(Decimal(row["change"]), row["change_currency"])
            settled.append((both("Monnaie rendue", "Change"), back))
    if bill.left_due:
        from apps.socle.services import payments

        due = payments.balance_due(invoice)
        if due > 0:
            settled.append((both("Reste à payer", "Balance due"), _amount(due, currency)))
    if settled:
        story += [_rule(), _table(settled)]
    if invoice.certification_id:
        label = both("Identifiant de certification", "Certification ID")
        story += [_rule(), Paragraph(f"{label} : {_plain(invoice.certification_id)}", CENTRE)]
    return _strip(story, invoice.number)
