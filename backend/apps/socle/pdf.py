"""PDF des pièces émises (spécifications du Socle, 8 ; décision A5 : ReportLab).

Le document ne lit que la copie figée de la facture et la version de modèle qu'elle désigne :
le régénérer donnerait le même contenu (RG-DOC-01).
"""

import datetime
import io
from decimal import Decimal
from xml.sax.saxutils import escape
from zoneinfo import ZoneInfo

from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER
from reportlab.lib.pagesizes import A4, A5, landscape
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.pdfgen.canvas import Canvas
from reportlab.platypus import (
    CondPageBreak,
    Image,
    KeepInFrame,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

from .services import languages, money
from .services.languages import day, say

TITLES = {"facture": ("FACTURE", "INVOICE"), "avoir": ("AVOIR", "CREDIT NOTE")}


def _bilingual(language):
    """Une pièce comptable remise en anglais garde son texte français : le client la comprend et
    elle reste lisible par l'administration (décision 0036). `join` sépare les deux textes."""
    english = languages.code(language) == languages.ENGLISH

    def both(french, translated, join=" / "):
        return f"{french}{join}{translated}" if english else french

    return english, both


def _amount(value, currency, language=languages.FRENCH) -> str:
    quantized = money.quantize(Decimal(value), currency)
    whole, _, cents = f"{quantized:.{max(0, -quantized.as_tuple().exponent)}f}".partition(".")
    # À part : entre -1 et 0, la partie entière vaut -0 et perdrait le signe.
    sign, whole = "-" if quantized < 0 else "", whole.lstrip("-")
    if language == languages.ENGLISH:
        return f"{sign}{int(whole):,}{'.' + cents if cents else ''} {currency}"
    grouped = sign + f"{int(whole):,}".replace(",", " ")
    return f"{grouped},{cents} {currency}" if cents else f"{grouped} {currency}"


def _plain(value):
    """Copie dont tous les textes sont échappés : ReportLab lirait sinon leur balisage, au
    risque d'échouer sur un « < » ou de suivre une image vers un fichier du serveur."""
    if isinstance(value, dict):
        return {key: _plain(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_plain(item) for item in value]
    return escape(value) if isinstance(value, str) else value


def picture(logo: bytes, width, height) -> Image:
    """Logo réduit ou agrandi pour tenir dans ce cadre, sans être déformé."""
    image = Image(io.BytesIO(logo), mask="auto")
    scale = min(width / image.imageWidth, height / image.imageHeight)
    image.drawWidth, image.drawHeight = image.imageWidth * scale, image.imageHeight * scale
    return image


def masthead(blocks: list, logo: bytes | None) -> list:
    """Haut d'une page A4 : l'expéditeur à gauche, son logo à droite s'il en a un."""
    if not logo:
        return blocks
    image = picture(logo, 48 * mm, 20 * mm)
    image.hAlign = "RIGHT"
    # Largeur du cadre : la page, moins les marges de 18 mm et les 6 points de chaque côté.
    top = Table([[blocks, image]], colWidths=[A4[0] - 88 * mm - 12, 52 * mm])
    top.setStyle(
        TableStyle(
            [
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("ALIGN", (1, 0), (1, 0), "RIGHT"),
                *[(f"{side}PADDING", (0, 0), (-1, -1), 0) for side in ("LEFT", "RIGHT", "TOP")],
                ("BOTTOMPADDING", (0, 0), (-1, -1), 0),
            ]
        )
    )
    return [top]


def _quantity(value) -> str:
    return f"{Decimal(value).normalize():f}".replace(".", ",")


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


def render_invoice(invoice, template: dict, *, logo=None, sample: bool = False) -> bytes:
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
    english, both = _bilingual(invoice.language)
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
    story += masthead([Paragraph("<br/>".join(issuer), styles["BodyText"])], logo)
    story.append(Spacer(1, 6 * mm))

    title = f"{both(*TITLES.get(invoice.kind, ('PIÈCE', 'DOCUMENT')))} N° {invoice.number}"
    story.append(
        Paragraph(
            f'<font color="{colour.hexval()}" size="16"><b>{title}</b></font>', styles["BodyText"]
        )
    )
    dates = f"Émise le {invoice.issue_date:%d/%m/%Y}"
    if invoice.due_date:
        dates += f" · échéance le {invoice.due_date:%d/%m/%Y}"
    if english:
        dates += f"<br/>Issued on {day(invoice.issue_date, 'en')}"
        if invoice.due_date:
            dates += f" · due on {day(invoice.due_date, 'en')}"
    if invoice.receipt_reference:
        label = both("Reçu provisoire", "Provisional receipt")
        dates += f"<br/>{label} : {_plain(invoice.receipt_reference)}"
    story.append(Paragraph(dates, styles["BodyText"]))
    if invoice.billing_group_id:
        group = invoice.billing_group
        count = group.parts.count()
        story.append(
            Paragraph(
                both(
                    f"Note partagée entre {count} payeurs : part {invoice.part_number} sur "
                    f"{count} d'un total de {_amount(group.original_total, group.currency)}",
                    f"Bill shared between {count} payers: part {invoice.part_number} of {count}",
                    "<br/>",
                ),
                styles["BodyText"],
            )
        )
    if invoice.kind == "avoir" and invoice.original_invoice_id:
        original = invoice.original_invoice
        story.append(
            Paragraph(
                both(
                    f"Avoir sur la facture N° {original.number} du {original.issue_date:%d/%m/%Y}",
                    f"Credit note for invoice No. {original.number} "
                    f"of {day(original.issue_date, 'en')}",
                    "<br/>",
                )
                + f"<br/>{both('Motif', 'Reason')} : {_plain(invoice.reason)}",
                styles["BodyText"],
            )
        )
    story.append(Spacer(1, 4 * mm))

    customer = [
        f"<b>{both('Client', 'Customer')} {client.get('number', '')}</b>",
        client.get("name", ""),
    ]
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
    rows = [
        [
            both("Désignation", "Description", "\n"),
            both("Qté", "Qty", "\n"),
            both("Prix unitaire", "Unit price", "\n"),
            both("Remise", "Discount", "\n"),
            both("Total HT", "Excl. tax", "\n"),
        ]
    ]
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
    if invoice.loyalty_points:
        less = sum((line.loyalty_amount for line in invoice.lines.all()), Decimal(0))
        shown, points = _amount(less, currency), invoice.loyalty_points
        said = both(
            f"Dont remise de fidélité, taxes comprises : {shown} ({points} points)",
            f"Including loyalty discount, tax included: {shown} ({points} points)",
        )
        story += [Spacer(1, 2 * mm), Paragraph(said, small)]
    story.append(Spacer(1, 4 * mm))

    summary = [[both("Total hors taxe", "Excl. tax"), _amount(invoice.total_ht, currency)]]
    for (name, _rate, mode), amount in totals.items():
        suffix = f" ({both('incluse', 'included')})" if mode == "incluse" else ""
        summary.append([f"{name}{suffix}", _amount(amount, currency)])
    final = both("Total à payer", "Total due")
    if invoice.kind == "avoir":
        final = both("Total crédité", "Total credited")
    summary.append([final, _amount(invoice.total, currency)])
    if invoice.main_currency and invoice.main_currency != currency and invoice.exchange_rate:
        converted = invoice.total * invoice.exchange_rate
        rate = f"{invoice.exchange_rate.normalize():f}"
        label = f"Contre-valeur ({invoice.main_currency}, taux {rate})"
        if english:
            label = f"Contre-valeur / Equivalent\n({invoice.main_currency}, taux / rate {rate})"
        summary.append([label, _amount(converted, invoice.main_currency)])
    box = Table(summary, colWidths=[(70 if english else 60) * mm, 40 * mm], hAlign="RIGHT")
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
        label = both("Identifiant de certification", "Certification ID")
        story.append(Paragraph(f"{label} : {invoice.certification_id}", small))

    document.build(story)
    return buffer.getvalue()


KIND_LABELS = {
    "especes": ("Espèces", "Cash"),
    "carte": ("Carte", "Card"),
    "virement": ("Virement", "Bank transfer"),
    "cheque": ("Chèque", "Cheque"),
    "mobile_money": ("Mobile money", "Mobile money"),
}


def render_receipt(payment) -> bytes:
    """Reçu d'encaissement (section 8) : émetteur, client, moyen, montant, affectations."""
    from apps.core.models import LegalEntity
    from apps.core.services import logos

    from .services import invoices

    styles = getSampleStyleSheet()
    small = styles["BodyText"].clone("small", fontSize=8, leading=10)
    english, both = _bilingual(languages.of(payment.customer, payment.establishment))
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
    story = masthead(
        [Paragraph("<br/>".join(issuer), styles["BodyText"])],
        logos.read(payment.establishment.logo_id),
    )
    story.append(Spacer(1, 6 * mm))
    story.append(
        Paragraph(
            f'<font size="16"><b>{both("REÇU", "RECEIPT")} N° {payment.number}</b></font>',
            styles["BodyText"],
        )
    )
    # Heure locale de l'établissement, comme à l'écran.
    zone = ZoneInfo(payment.establishment.timezone or "UTC")
    received = payment.received_at.astimezone(zone)
    when = both(
        f"Le {received:%d/%m/%Y à %H:%M}", f"{day(received, 'en')} at {received:%H:%M}", "<br/>"
    )
    story.append(Paragraph(when, styles["BodyText"]))
    story.append(Spacer(1, 4 * mm))
    customer = payment.customer
    story.append(
        Paragraph(
            f"<b>{both('Reçu de', 'Received from')} {customer.number}</b>"
            f"<br/>{_plain(customer.display_name)}",
            styles["BodyText"],
        )
    )
    story.append(Spacer(1, 6 * mm))

    french, translated = KIND_LABELS.get(payment.method.kind, (payment.method.kind,) * 2)
    kind = french if french == translated else both(french, translated)
    method = f"{kind} – {payment.method.name}"
    rows = [
        [both("Moyen de paiement", "Payment method"), method],
        [both("Montant reçu", "Amount received"), _amount(payment.amount, payment.currency)],
    ]
    if payment.tip:
        rows.append(
            [both("Pourboire en plus", "Tip, in addition"), _amount(payment.tip, payment.currency)]
        )
    if payment.reference:
        rows.append([both("Référence", "Reference"), payment.reference])
    if payment.details.get("last4"):
        rows.append([both("Carte", "Card"), f"•••• {payment.details['last4']}"])
    if payment.main_currency != payment.currency:
        rate = f"{payment.exchange_rate.normalize():f}"
        rows.append(
            [
                both("Contre-valeur", "Equivalent")
                + f" ({payment.main_currency}, {both('taux', 'rate')} {rate})",
                _amount(payment.amount * payment.exchange_rate, payment.main_currency),
            ]
        )
    widths = [(80 if english else 60) * mm, (94 if english else 100) * mm]
    table = Table(rows, colWidths=widths, hAlign="LEFT")
    table.setStyle(TableStyle([("FONTSIZE", (0, 0), (-1, -1), 9)]))
    story += [table, Spacer(1, 6 * mm)]

    allocations = list(payment.allocations.select_related("invoice").order_by("created_at"))
    if allocations:
        lines = [[both("Facture réglée", "Invoice paid"), both("Montant", "Amount")]]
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
                both("Montant non affecté, disponible en crédit", "Unallocated, kept as credit")
                + f" : {_amount(free, payment.currency)}",
                styles["BodyText"],
            )
        )
    story.append(Spacer(1, 8 * mm))
    story.append(
        Paragraph(
            both(
                "Ce reçu atteste la réception du paiement.",
                "This receipt confirms that the payment was received.",
                "<br/>",
            ),
            small,
        )
    )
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

    lang = content.get("language", languages.FRENCH)

    def date(value):
        return day(datetime.date.fromisoformat(value), lang)

    hotel, customer = content["hotel"], content["customer"]
    contact = " · ".join(v for v in (hotel["phone"], hotel["email"]) if v)
    sender = [f'<font size="14"><b>{hotel["name"]}</b></font>', hotel["address"], contact]
    story = [Paragraph("<br/>".join(v for v in sender if v), body)]
    if template.get("header"):
        story.append(Paragraph(template["header"].replace("\n", "<br/>"), small))
    story = [
        *masthead(story, letterhead.get("logo")),
        Spacer(1, 6 * mm),
        Paragraph(
            f"<b>{customer['name']}</b><br/>{say(lang, 'Client', 'Customer')} {customer['number']}",
            body,
        ),
        Spacer(1, 6 * mm),
        Paragraph(
            f'<font color="{colour.hexval()}" size="16"><b>{content["title"]}</b></font>', body
        ),
        Spacer(1, 2 * mm),
        Paragraph(say(lang, "Le ", "") + date(content["day"]), body),
        Spacer(1, 4 * mm),
        Paragraph(content["message"].replace("\n", "<br/>"), body),
        Spacer(1, 4 * mm),
    ]
    rows = [
        say(
            lang,
            ["Facture", "Émise le", "Échue le", "Retard", "Montant", "Reste dû"],
            ["Invoice", "Issued on", "Due on", "Overdue", "Amount", "Outstanding"],
        )
    ]
    for line in content["lines"]:
        plural = "s" if line["late"] > 1 else ""
        rows.append(
            [
                line["number"],
                date(line["issued"]),
                date(line["due"]),
                f"{line['late']} {say(lang, 'jour', 'day')}{plural}",
                _amount(line["total"], line["currency"], lang),
                _amount(line["balance"], line["currency"], lang),
            ]
        )
    for total in content["totals"]:
        rows.append(
            [
                say(lang, "Total restant dû", "Total outstanding"),
                "",
                "",
                "",
                "",
                _amount(total["amount"], total["currency"], lang),
            ]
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
            say(
                lang,
                "Si votre règlement a croisé ce courrier, merci de ne pas en tenir compte.",
                "If your payment has crossed this letter, please disregard it.",
            ),
            body,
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


def render_statement(content: dict, letterhead: dict) -> bytes:
    """Relevé de compte : un tableau par devise, puis les factures qui restent à régler."""
    content, legal, template = map(_plain, (content, letterhead["legal"], letterhead["template"]))
    lang = content["language"]
    styles = getSampleStyleSheet()
    body = styles["BodyText"]
    small = body.clone("small", fontSize=8, leading=10)
    head = body.clone("head", fontSize=11, leading=14, spaceBefore=6, spaceAfter=4)
    colour = colors.HexColor(template.get("color") or "#1f2937")
    title = say(lang, "Relevé de compte", "Statement of account")

    def date(value):
        return day(datetime.date.fromisoformat(value), lang)

    def money_text(value, currency):
        return _amount(value, currency, lang)

    def figure(value, currency):
        """Sans la devise, qui est dans le titre : les grands montants en francs tiennent."""
        return money_text(value, currency).removesuffix(f" {currency}")

    def table(rows, widths, extra):
        made = Table(rows, colWidths=[w * mm for w in widths], repeatRows=1)
        made.setStyle(
            TableStyle(
                [
                    ("BACKGROUND", (0, 0), (-1, 0), colour),
                    ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                    ("FONTSIZE", (0, 0), (-1, -1), 8),
                    ("VALIGN", (0, 0), (-1, -1), "TOP"),
                    ("LINEBELOW", (0, 1), (-1, -1), 0.25, colors.lightgrey),
                    *extra,
                ]
            )
        )
        return made

    end = date(content["end"])
    if content["start"]:
        start = date(content["start"])
        period = say(lang, f"Du {start} au {end}", f"From {start} to {end}")
    else:
        period = say(lang, f"Jusqu'au {end}", f"Up to {end}")
    hotel, customer = content["hotel"], content["customer"]
    contact = " · ".join(v for v in (hotel["phone"], hotel["email"]) if v)
    sender = [f'<font size="14"><b>{hotel["name"]}</b></font>', hotel["address"], contact]
    story = [Paragraph("<br/>".join(v for v in sender if v), body)]
    if template.get("header"):
        story.append(Paragraph(template["header"].replace("\n", "<br/>"), small))
    story = [
        *masthead(story, letterhead.get("logo")),
        Spacer(1, 6 * mm),
        Paragraph(
            f"<b>{customer['name']}</b><br/>{say(lang, 'Client', 'Customer')} {customer['number']}",
            body,
        ),
        Spacer(1, 6 * mm),
        Paragraph(f'<font color="{colour.hexval()}" size="16"><b>{title}</b></font>', body),
        Spacer(1, 2 * mm),
        Paragraph(
            f"{period}<br/>{say(lang, 'Établi le', 'Issued on')} {date(content['day'])}", body
        ),
        Spacer(1, 4 * mm),
    ]
    if not content["accounts"]:
        story.append(
            Paragraph(say(lang, "Aucun mouvement ni solde.", "No activity and no balance."), body)
        )
    for account in content["accounts"]:
        code, closing = account["currency"], Decimal(account["closing"])
        rows = [
            say(
                lang,
                ["Date", "Opération", "Pièce", "Débit", "Crédit", "Solde"],
                ["Date", "Transaction", "Reference", "Debit", "Credit", "Balance"],
            )
        ]
        if content["start"]:
            label = say(lang, "Solde précédent", "Opening balance")
            rows.append(["", label, "", "", "", figure(account["opening"], code)])
        for line in account["lines"]:
            rows.append(
                [
                    date(line["date"]),
                    line["label"],
                    Paragraph(line["reference"].replace(" &gt; ", "<br/>"), small),
                    *(
                        figure(line[key], code) if Decimal(line[key]) else ""
                        for key in ("debit", "credit")
                    ),
                    figure(line["balance"], code),
                ]
            )
        rows.append(
            [
                "",
                say(lang, "Total de la période", "Total for the period"),
                "",
                figure(account["debit"], code),
                figure(account["credit"], code),
                figure(account["closing"], code),
            ]
        )
        if closing > 0:
            result = say(lang, "Solde à régler", "Balance due")
        elif closing < 0:
            result = say(lang, "Solde en votre faveur", "Balance in your favour")
        else:
            result = say(lang, "Compte soldé", "Account settled")
        if closing:
            result += f"{say(lang, ' ', '')}: {money_text(str(abs(closing)), code)}"
        extra = [("ALIGN", (3, 0), (-1, -1), "RIGHT")]
        extra.append(("FONTNAME", (0, -1), (-1, -1), "Helvetica-Bold"))
        story += [
            Paragraph(f"<b>{say(lang, 'Compte en', 'Account in')} {code}</b>", head),
            table(rows, (21, 33, 42, 26, 26, 26), extra),
            Spacer(1, 2 * mm),
            Paragraph(f"<b>{result}</b>", body),
            Spacer(1, 4 * mm),
        ]
    if content["dues"]:
        rows = [
            say(
                lang,
                ["Facture", "Échéance", "Retard", "Reste dû"],
                ["Invoice", "Due on", "Overdue", "Outstanding"],
            )
        ]
        for due in content["dues"]:
            late, plural = due["late"], "s" if due["late"] > 1 else ""
            rows.append(
                [
                    due["number"],
                    date(due["due"]) if due["due"] else "",
                    f"{late} {say(lang, 'jour', 'day')}{plural}" if late else "",
                    money_text(due["balance"], due["currency"]),
                ]
            )
        heading = say(lang, "Factures à régler", "Unpaid invoices")
        story += [
            Paragraph(f"<b>{heading}</b>", head),
            table(rows, (60, 38, 36, 40), [("ALIGN", (2, 0), (-1, -1), "RIGHT")]),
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

    def page_number(canvas, document):
        canvas.setFont("Helvetica", 8)
        canvas.drawRightString(A4[0] - 18 * mm, 10 * mm, f"{customer['number']} · {document.page}")

    buffer = io.BytesIO()
    document = SimpleDocTemplate(
        buffer,
        pagesize=A4,
        leftMargin=18 * mm,
        rightMargin=18 * mm,
        topMargin=16 * mm,
        bottomMargin=16 * mm,
        title=title,
    )
    document.build(story, onFirstPage=page_number, onLaterPages=page_number)
    return buffer.getvalue()


def render_cash_report(content: dict, letterhead: dict) -> bytes:
    """Rapport de caisse, document interne en français : synthèse, coupures, hors tiroir,
    signatures, puis tous les mouvements."""
    content, legal, template = map(_plain, (content, letterhead["legal"], letterhead["template"]))
    body = getSampleStyleSheet()["BodyText"]
    small = body.clone("small", fontSize=8, leading=10)
    head = body.clone("head", fontSize=11, leading=14, spaceBefore=6, spaceAfter=4, keepWithNext=1)
    colour = colors.HexColor(template.get("color") or "#1f2937")
    title = "Rapport de caisse"
    ruled = [
        ("BACKGROUND", (0, 0), (-1, 0), colour),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("FONTSIZE", (0, 0), (-1, -1), 8),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LINEBELOW", (0, 1), (-1, -1), 0.25, colors.lightgrey),
    ]

    def table(rows, widths, *extra, **options):
        made = Table(rows, colWidths=[w * mm for w in widths], repeatRows=1, **options)
        made.setStyle(TableStyle([*ruled, *extra]))
        return made

    def figure(value, currency):
        return _amount(value, currency).removesuffix(f" {currency}")

    def signed(value, currency):
        return f"{'+' if Decimal(value) > 0 else ''}{figure(value, currency)}"

    hotel, register = content["hotel"], content["register"]
    contact = " · ".join(v for v in (hotel["phone"], hotel["email"]) if v)
    sender = [f'<font size="14"><b>{hotel["name"]}</b></font>', hotel["address"], contact]
    facts = [
        f"<b>Caisse {register['code']}</b> – {register['name']}",
        f"Caissier : {content['cashier']}",
        f"Session ouverte le {content['opened_at']}, fermée le {content['closed_at']}",
    ]
    if content["handover"]:
        facts.append("Fonds de départ repris du comptage de la session précédente")
    if content["forced_by"]:
        facts.append(f"Clôture d'office par {content['forced_by']}")
    if content["validated_by"]:
        facts.append(f"Validée par {content['validated_by']} le {content['validated_at']}")
    else:
        facts.append("<b>Pas encore validée par un responsable</b>")
    story = [
        *masthead([Paragraph("<br/>".join(v for v in sender if v), body)], letterhead.get("logo")),
        Spacer(1, 6 * mm),
        Paragraph(f'<font color="{colour.hexval()}" size="16"><b>{title}</b></font>', body),
        Spacer(1, 2 * mm),
        Paragraph("<br/>".join(facts), body),
        Spacer(1, 3 * mm),
        Paragraph("<b>Espèces du tiroir</b>", head),
    ]
    counts, right = content["counts"], ("ALIGN", (1, 0), (-1, -1), "RIGHT")
    # Quatre devises par tableau : au-delà, un autre tableau suit.
    for group in (counts[i : i + 4] for i in range(0, len(counts), 4)):
        rows = [["", *(c["currency"] for c in group)]]
        rows.append(["Fonds de départ", *(figure(c["opening"], c["currency"]) for c in group)])
        for kind, label in content["labels"].items():
            if any(Decimal(c["moves"][kind]) for c in counts):
                rows.append([label, *(signed(c["moves"][kind], c["currency"]) for c in group)])
        for key, label in (("expected", "Attendu"), ("counted", "Compté")):
            rows.append([label, *(figure(c[key], c["currency"]) for c in group)])
        rows.append(["Écart", *(signed(c["difference"], c["currency"]) for c in group)])
        bold = [("FONTNAME", (0, -3), (-1, -1), "Helvetica-Bold")]
        bold += [
            ("TEXTCOLOR", (i, -1), (i, -1), colors.HexColor("#b91c1c"))
            for i, c in enumerate(group, 1)
            if Decimal(c["difference"])
        ]
        story += [table(rows, (58, *[116 / len(group)] * len(group)), right, *bold)]
        story.append(Spacer(1, 3 * mm))
    if content["reason"]:
        story.append(Paragraph(f"<b>Motif de l'écart :</b> {content['reason']}", body))
    if content["note"]:
        story.append(Paragraph(f"<b>Note de validation :</b> {content['note']}", body))
    for count in (c for c in counts if c["faces"]):
        code = count["currency"]
        rows = [["Coupure", "Nombre", "Montant"]]
        rows += [
            [figure(f["face"], code).removesuffix(",00"), f["quantity"], figure(f["amount"], code)]
            for f in count["faces"]
        ]
        if Decimal(count["other"]):
            rows.append(["Pièces et autres", "", figure(count["other"], code)])
        rows.append(["Total compté", "", figure(count["counted"], code)])
        story += [
            Paragraph(f"<b>Coupures comptées en {code}</b>", head),
            table(
                rows,
                (40, 25, 35),
                right,
                ("FONTNAME", (0, -1), (-1, -1), "Helvetica-Bold"),
                hAlign="LEFT",
            ),
            Spacer(1, 3 * mm),
        ]
    if content["other_methods"]:
        rows = [["Moyen de paiement", "Encaissé"]]
        rows += [
            [Paragraph(o["method"], small), _amount(o["total"], o["currency"])]
            for o in content["other_methods"]
        ]
        story += [
            Paragraph("<b>Hors tiroir</b>", head),
            table(rows, (60, 40), right, hAlign="LEFT"),
            Spacer(1, 3 * mm),
        ]
    blank = "<br/><br/>Date et signature :"
    boxes = [
        Paragraph(f"<b>Caissier</b><br/>{content['cashier']}{blank}", body),
        Paragraph(f"<b>Responsable</b><br/>{content['validated_by']}{blank}", body),
    ]
    signatures = Table([boxes], colWidths=[87 * mm] * 2, rowHeights=[34 * mm])
    signatures.setStyle(
        TableStyle(
            [("GRID", (0, 0), (-1, -1), 0.5, colors.grey), ("VALIGN", (0, 0), (-1, -1), "TOP")]
        )
    )
    story += [Spacer(1, 3 * mm), signatures, Spacer(1, 4 * mm)]
    if content["movements"]:
        rows = [["Heure", "Mouvement", "Pièce", "Motif et justificatif", "Montant"]]
        rows += [
            [
                m["at"],
                m["label"],
                Paragraph(m["number"], small),
                Paragraph(m["detail"], small),
                f"{'+' if Decimal(m['amount']) > 0 else ''}{_amount(m['amount'], m['currency'])}",
            ]
            for m in content["movements"]
        ]
        story += [
            CondPageBreak(30 * mm),  # Le titre ne reste pas seul en bas de page.
            Paragraph("<b>Mouvements du tiroir</b>", head.clone("list", keepWithNext=0)),
            table(rows, (22, 28, 42, 48, 34), ("ALIGN", (-1, 0), (-1, -1), "RIGHT")),
            Spacer(1, 4 * mm),
        ]
    issuer = f"{legal.get('legal_name', '')} – {legal.get('legal_form', '')}"
    story.append(Paragraph(f"{issuer} · Imprimé le {content['printed_at']}", small))

    def page_number(canvas, document):
        canvas.setFont("Helvetica", 8)
        canvas.drawRightString(
            A4[0] - 18 * mm,
            10 * mm,
            f"Caisse {register['code']} · {content['closed_at']} · {document.page}",
        )

    buffer = io.BytesIO()
    SimpleDocTemplate(
        buffer,
        pagesize=A4,
        leftMargin=18 * mm,
        rightMargin=18 * mm,
        topMargin=16 * mm,
        bottomMargin=16 * mm,
        title=title,
    ).build(story, onFirstPage=page_number, onLaterPages=page_number)
    return buffer.getvalue()


def render_gift_card(content: dict, letterhead: dict) -> bytes:
    """Bon cadeau à offrir : une page A5 en largeur, deux par feuille A4 à l'impression."""
    content, template = map(_plain, (content, letterhead["template"]))
    lang, hotel = content["language"], content["hotel"]
    colour = colors.HexColor(template.get("color") or "#1f2937")
    grey = colors.HexColor("#4b5563")
    # Une couleur claire ne se lit pas sur du blanc, ni du blanc sur elle.
    light = 0.299 * colour.red + 0.587 * colour.green + 0.114 * colour.blue > 0.6
    ink, on_colour = (colors.HexColor("#1f2937"),) * 2 if light else (colour, colors.white)
    base = getSampleStyleSheet()["BodyText"].clone("gift", alignment=TA_CENTER, spaceBefore=0)

    def line(value, size, color=grey, font="Helvetica", after=0):
        style = base.clone(
            "x", fontName=font, fontSize=size, leading=size * 1.25, textColor=color,
            spaceAfter=after * mm,
        )  # fmt: skip
        return Paragraph(value.replace("\n", "<br/>"), style)

    width, height = landscape(A5)
    buffer = io.BytesIO()
    page = Canvas(buffer, pagesize=(width, height))
    page.setTitle(say(lang, "Bon cadeau", "Gift voucher"))

    def put(story, x, y, w, h):
        """Texte réduit s'il déborde de son cadre : un message long ne chasse rien."""
        box = KeepInFrame(w, h, story, mode="shrink", hAlign="CENTER")
        _, used = box.wrapOn(page, w, h)
        box.drawOn(page, x, y + (h - used) / 2)

    margin, band = 8 * mm, 30 * mm
    inner = width - 2 * margin
    page.setFillColor(colour)
    page.rect(margin, height - margin - band, inner, band, stroke=0, fill=1)
    page.setStrokeColor(colour)
    page.setLineWidth(1.2)
    page.rect(margin, margin, inner, height - 2 * margin)
    top = [
        line(f"<b>{hotel['name']}</b>", 13, on_colour, after=1.5),
        line(say(lang, "Bon cadeau", "Gift voucher"), 26, on_colour, "Times-Italic"),
    ]
    side = 0
    if letterhead.get("logo"):
        # Sur un cartouche blanc : un logo se lit rarement sur une bande de couleur.
        image = picture(letterhead["logo"], 38 * mm, 18 * mm)
        plate = image.drawWidth + 6 * mm
        x, y = margin + 5 * mm, height - margin - band + 4 * mm
        page.setFillColor(colors.white)
        page.roundRect(x, y, plate, band - 8 * mm, 2 * mm, stroke=0, fill=1)
        image.drawOn(page, x + 3 * mm, y + (band - 8 * mm - image.drawHeight) / 2)
        side = plate + 5 * mm
    # Le titre reste centré sur le bon, avec ou sans logo.
    put(top, margin + 6 * mm + side, height - margin - band, inner - 12 * mm - 2 * side, band)

    middle = []
    if content["to"]:
        middle.append(line(say(lang, "Pour", "For") + f" <b>{content['to']}</b>", 13, after=1.5))
    middle.append(line(f"<b>{content['value']}</b>", 34, ink, after=2))
    if content["message"]:
        middle.append(line(content["message"], 11.5, grey, "Times-Italic", after=2))
    if content["from"]:
        middle.append(line(say(lang, "De la part de", "From") + f" <b>{content['from']}</b>", 11))
    bottom = margin + 45 * mm
    put(middle, margin + 12 * mm, bottom, inner - 24 * mm, height - margin - band - bottom - 3 * mm)

    code = [
        line(say(lang, "Code à présenter au paiement", "Code to present when paying"), 8, after=1),
        line(content["code"], 17, ink, "Courier-Bold", after=1),
        line(
            say(lang, "Valable jusqu'au", "Valid until") + f" <b>{content['valid_until']}</b>", 10
        ),
    ]
    page.setDash(3, 2)
    page.setLineWidth(0.8)
    page.roundRect(width / 2 - 45 * mm, margin + 21 * mm, 90 * mm, 21 * mm, 2 * mm)
    page.setDash()
    put(code, width / 2 - 43 * mm, margin + 21 * mm, 86 * mm, 21 * mm)

    contact = " · ".join(v for v in (hotel["address"], hotel["phone"], hotel["email"]) if v)
    usage = say(
        lang,
        "Utilisable en une ou plusieurs fois. Gardez ce code pour vous : il vaut le bon.",
        "May be used in one or several payments. Keep this code private: it is the voucher.",
    )
    notes = [usage, *(template.get(key, "") for key in ("conditions", "footer")), contact]
    small = [line(note, 7.5) for note in notes if note]
    put(small, margin + 6 * mm, margin + 2 * mm, inner - 12 * mm, 17 * mm)
    page.showPage()
    page.save()
    return buffer.getvalue()
