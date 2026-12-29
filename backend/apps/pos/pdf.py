"""Documents étroits de la salle : la note, provisoire, et le ticket (6.1 et 6.5).

80 mm de large, d'une seule page à la longueur du contenu, pour une imprimante à tickets. Le
ticket ne lit que la facture émise et sa copie figée ; il n'ajoute aucune mention fiscale.
"""

import io
from decimal import Decimal
from zoneinfo import ZoneInfo

from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import (
    CondPageBreak,
    HRFlowable,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

from apps.socle.pdf import _amount, _bilingual, _plain, _rows, masthead

from .models import Order

WIDTH, MARGIN = 80 * mm, 4 * mm
INNER = WIDTH - 2 * MARGIN
TEXT = ParagraphStyle("text", fontName="Helvetica", fontSize=8, leading=10)
CENTRE = TEXT.clone("centre", alignment=TA_CENTER)
TITLE = CENTRE.clone("title", fontName="Helvetica-Bold", fontSize=11, leading=14)
BODY = getSampleStyleSheet()["BodyText"]
SMALL = BODY.clone("small", fontSize=8, leading=10)
HEAD = BODY.clone("head", fontSize=11, leading=14, spaceBefore=6, spaceAfter=4)
CASH_FIGURES = ("opening", "expected", "counted", "difference")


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
    return f"{Decimal(quantity).quantize(Decimal('0.01')).normalize():f}".replace(".", ",")


def _place(order) -> str:
    where = _plain(order.outlet.name)
    if order.table_id:
        where += f" · Table {_plain(order.table.number)}"
    elif order.mode == Order.Mode.ROOM:
        where += f" · Chambre {_plain(order.room)}"
    elif order.mode == Order.Mode.TAKEAWAY:
        where += f" · À emporter, {_plain(order.contact_name)}"
    return f"{where} · Commande n° {order.number}"


def _discounted(bill, subtotal, label, loyalty) -> list:
    if not (bill.discount or bill.loyalty_discount):
        return []
    whole = bill.total + bill.discount + bill.loyalty_discount
    rows = [(subtotal, _amount(whole, bill.currency))]
    if bill.discount:
        if bill.discount_percent:
            label += f" {_count(bill.discount_percent)} %"
        rows.append((label, f"-{_amount(bill.discount, bill.currency)}"))
    if bill.loyalty_discount:
        said = f"{loyalty} ({bill.loyalty_points} points)"
        rows.append((said, f"-{_amount(bill.loyalty_discount, bill.currency)}"))
    return [_table(rows)]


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
        (
            f"{_count(line.quantity)} × {_plain(line.label)}",
            _amount(line.total + line.discount, bill.currency),
        )
        for line in bill.lines.all()
    ]
    story += [_rule(), _table(rows), *_discounted(bill, "Sous-total", "Remise", "Fidélité")]
    story += [
        _rule(),
        _table([("<b>Total</b>", _amount(bill.total, bill.currency))], bold_last=True),
    ]
    return _strip(story, "Note")


def render_room_slip(bill, charge, *, duplicate: bool) -> bytes:
    """À faire signer par le client (7.1) ; la facture viendra du folio (décision V5)."""
    return _signed_slip(
        bill,
        f"CHAMBRE {_plain(charge.room)}",
        charge.guest,
        "Mis sur la chambre, ne vaut pas facture",
        duplicate=duplicate,
        name="Chambre",
    )


def render_event_slip(bill, charge, *, duplicate: bool) -> bytes:
    """À faire signer pour l'organisateur ; la facture finale de l'événement la reprendra."""
    return _signed_slip(
        bill,
        f"ÉVÉNEMENT {_plain(charge.event_number)}",
        charge.event_title,
        "Au compte de l'événement, ne vaut pas facture",
        duplicate=duplicate,
        name="Événement",
    )


def _signed_slip(bill, title, guest, mention, *, duplicate, name) -> bytes:
    story = [
        Paragraph(_plain(bill.establishment.name), TITLE),
        Paragraph(_place(bill.order), CENTRE),
        Paragraph(_when(bill.settled_at, bill.establishment), CENTRE),
        Spacer(1, 2 * mm),
    ]
    if duplicate:
        story.append(Paragraph("DUPLICATA", TITLE))
    story += [
        Paragraph(title, TITLE),
        Paragraph(_plain(guest), CENTRE),
        Paragraph(mention, CENTRE),
        _rule(),
        _table(
            [
                (
                    f"{_count(line.quantity)} × {_plain(line.label)}",
                    _amount(line.total, bill.currency),
                )
                for line in bill.lines.order_by("position")
            ]
        ),
        _rule(),
        _table([("<b>Total</b>", _amount(bill.total, bill.currency))], bold_last=True),
        Spacer(1, 3 * mm),
        Paragraph("Signature du client :", TEXT),
        Spacer(1, 16 * mm),
        _rule(),
    ]
    return _strip(story, name)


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
    if invoice.receipt_reference:
        label = both("Reçu provisoire", "Provisional receipt")
        story.append(Paragraph(f"{label} : {_plain(invoice.receipt_reference)}", CENTRE))
    if bill.customer_id and not bill.customer.walk_in_establishment_id:
        name = [f"{both('Client', 'Customer')} : {client.get('name', '')}"]
        name += [f"{i.get('type')} : {i.get('value')}" for i in client.get("tax_identifiers", [])]
        story += [Spacer(1, 1 * mm), *[Paragraph(row, CENTRE) for row in name]]
    # La remise de part se lit en une ligne, sous les articles à leur prix.
    cuts = dict(bill.lines.values_list("position", "discount"))
    rows = [
        (
            f"{_count(line.quantity)} × {_plain(line.label)}",
            _amount(line.total + cuts.get(line.position, 0), currency),
        )
        for line in invoice.lines.order_by("position")
    ]
    less = _discounted(
        bill,
        both("Sous-total", "Subtotal"),
        both("Remise", "Discount"),
        both("Fidélité", "Loyalty"),
    )
    _, taxes = _rows(invoice)
    totals = [(both("Total hors taxe", "Excl. tax"), _amount(invoice.total_ht, currency))]
    totals += [(_plain(name), _amount(amount, currency)) for (name, _, _), amount in taxes.items()]
    totals.append(("<b>Total</b>", _amount(invoice.total, currency)))
    story += [_rule(), _table(rows), *less, _rule(), _table(totals, bold_last=True)]
    settled = []
    for row in paid:
        shown = row["tendered"] or row["amount"] + row["tip"]
        label = _plain(row["method_name"])
        if row["reference"]:
            label += f" ({_plain(row['reference'])})"
        settled.append((label, _amount(shown, row["currency"])))
        if row["tip"]:
            tip = _amount(row["tip"], row["currency"])
            settled.append((both("dont pourboire", "including tip"), tip))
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


# Rapport de fin de service (8.4), en A4.


def _day(value) -> str:
    return f"{value[8:10]}/{value[5:7]}/{value[:4]}"


def _moment(value) -> str:
    return f"{_day(value)} {value[11:16]}"


def _signature(name, person) -> Paragraph:
    return Paragraph(f"<b>{name}</b><br/>{person}<br/><br/>Date et signature :", BODY)


def _heading(content) -> list[str]:
    session = content["session"]
    if not session:
        days = " au ".join(dict.fromkeys(_day(content[key]) for key in ("start", "end")))
        where = content["outlet"] or "Tous les points de vente"
        service = f"Service : {content['service']}" if content["service"] else ""
        return [where, service, f"Journée du {days}" if " au " not in days else f"Du {days}"]
    checked = "<b>Pas encore validée par un responsable : ce rapport peut encore changer</b>"
    if session["validated_at"]:
        checked = f"Validée par {session['validated_by']} le {_moment(session['validated_at'])}"
    return [
        f"<b>{session['register']}</b> · Caissier : {session['cashier']}",
        f"Ouverte le {_moment(session['opened_at'])}, fermée le {_moment(session['closed_at'])}",
        checked,
    ]


def render_report(content, title, letterhead) -> bytes:
    """Un bloc par sujet ; un bloc vide ne s'imprime pas."""
    content, legal, template, title = map(
        _plain, (content, letterhead["legal"], letterhead["template"], title)
    )
    colour = colors.HexColor(template.get("color") or "#1f2937")
    name = "Rapport de fin de service" if content["session"] else "Rapport des ventes"
    story = [
        *masthead(
            [Paragraph(f'<font size="14"><b>{content["establishment"]}</b></font>', BODY)],
            letterhead.get("logo"),
        ),
        Spacer(1, 6 * mm),
        Paragraph(f'<font color="{colour.hexval()}" size="16"><b>{name}</b></font>', BODY),
        Spacer(1, 2 * mm),
        Paragraph("<br/>".join(fact for fact in _heading(content) if fact), BODY),
        Spacer(1, 3 * mm),
    ]

    def block(heading, columns, rows, *, bold=()):
        """`columns` : (titre, largeur en mm, chiffre) ; les textes longs vont à la ligne."""
        if not rows:
            return
        titled = any(column[0] for column in columns)
        cells = [
            [
                value if figure else Paragraph(str(value), SMALL)
                for value, (_, _, figure) in zip(row, columns, strict=True)
            ]
            for row in rows
        ]
        table = Table(
            [*([[column[0] for column in columns]] if titled else []), *cells],
            colWidths=[column[1] * mm for column in columns],
            repeatRows=int(titled),
            hAlign="LEFT",
        )
        style = [
            ("FONTSIZE", (0, 0), (-1, -1), 8),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("LINEBELOW", (0, int(titled)), (-1, -1), 0.25, colors.lightgrey),
        ]
        if titled:
            style += [("BACKGROUND", (0, 0), (-1, 0), colour)]
            style += [("TEXTCOLOR", (0, 0), (-1, 0), colors.white)]
        style += [
            ("ALIGN", (i, 0), (i, -1), "RIGHT") for i, column in enumerate(columns) if column[2]
        ]
        style += [("FONTNAME", (0, row), (-1, row), "Helvetica-Bold") for row in bold]
        table.setStyle(TableStyle(style))
        story.extend(
            [
                CondPageBreak(30 * mm),
                Paragraph(f"<b>{heading}</b>", HEAD),
                table,
                Spacer(1, 3 * mm),
            ]
        )

    if not content["sales"]:
        story.append(Paragraph("Aucune vente réglée sur ce périmètre.", BODY))
    for sale in content["sales"]:
        code = sale["currency"]

        def amount(value, code=code):
            return _amount(value, code) if value is not None else "–"

        rows = [
            ("Additions réglées", sale["bills"]),
            ("Commandes", sale["orders"]),
            ("Couverts", sale["covers"]),
            ("Addition moyenne par commande", amount(sale["average"])),
            ("Ventes hors taxe", amount(sale["total_ht"])),
            *((tax["name"], amount(tax["amount"])) for tax in sale["taxes"]),
            ("<b>Total des ventes</b>", amount(sale["total"])),
        ]
        bold = [len(rows) - 1]
        less = [("Remboursements", "refunded"), ("Imputations annulées", "room_reversed")]
        less = [(name, f"-{amount(sale[key])}") for name, key in less if Decimal(sale[key])]
        if less:
            rows += [*less, ("<b>Net</b>", amount(sale["net"]))]
            bold.append(len(rows) - 1)
        block(f"Ventes en {code}", [("", 90, False), ("", 50, True)], rows, bold=bold)
        block(
            f"Par serveur ({code})",
            [
                ("Serveur", 60, False),
                ("Commandes", 24, True),
                ("Couverts", 22, True),
                ("Ventes", 34, True),
                ("Moyenne", 34, True),
            ],
            [
                (r["name"], r["orders"], r["covers"], amount(r["total"]), amount(r["average"]))
                for r in sale["servers"]
            ],
        )
        for key, heading in (("families", "Par famille"), ("items", "Par article")):
            block(
                f"{heading} ({code})",
                [
                    ("Famille" if key == "families" else "Article", 82, False),
                    ("Quantité", 24, True),
                    ("Hors taxe", 34, True),
                    ("Total", 34, True),
                ],
                [
                    (r["name"], _count(r["quantity"]), amount(r["total_ht"]), amount(r["total"]))
                    for r in sale[key]
                ],
            )
    block(
        "Paiements",
        [
            ("Moyen", 60, False),
            ("Nombre", 24, True),
            ("Montant", 45, True),
            ("Pourboires en plus", 45, True),
        ],
        [
            (
                r["method"],
                r["count"],
                _amount(r["amount"], r["currency"]),
                _amount(r["tips"], r["currency"]),
            )
            for r in content["payments"]
        ],
    )
    block(
        "Pourboires, hors chiffre d'affaires",
        [("Serveur", 84, False), ("Montant", 45, True)],
        [(r["server"], _amount(r["amount"], r["currency"])) for r in content["tips"]],
    )
    block(
        "Mis sur la chambre, hors encaissements",
        [
            ("Heure", 26, False),
            ("Commande", 20, True),
            ("Chambre et client", 58, False),
            ("Montant", 32, True),
            ("Par", 38, False),
        ],
        [
            (
                _moment(r["at"]),
                r["order"],
                f"{r['room']} · {r['guest']}"
                + (f"<br/>Annulée : {r['reason']}" if r["reversed"] else ""),
                _amount(r["amount"], r["currency"]),
                r["by"],
            )
            for r in content["rooms"]
        ],
    )
    block(
        "Au compte d'un événement, hors encaissements",
        [
            ("Heure", 26, False),
            ("Commande", 20, True),
            ("Événement", 58, False),
            ("Montant", 32, True),
            ("Par", 38, False),
        ],
        [
            (
                _moment(r["at"]),
                r["order"],
                f"{r['event']} · {r['title']}"
                + (f"<br/>Annulée : {r['reason']}" if r["reversed"] else ""),
                _amount(r["amount"], r["currency"]),
                r["by"],
            )
            for r in content["events"]
        ],
    )
    block(
        "Compris dans un séjour ou un événement, hors ventes",
        [
            ("Repas ou événement", 40, False),
            ("Article", 60, False),
            ("Quantité", 24, True),
            ("Au prix de la carte", 45, True),
        ],
        [
            (r["meal"], r["item"], r["quantity"], _amount(r["value"], r["currency"]))
            for r in content["included"]
        ],
    )
    block(
        "Remises et offerts, hors ventes",
        [
            ("Heure", 26, False),
            ("Commande", 20, True),
            ("Article", 44, False),
            ("Montant", 26, True),
            ("Motif", 30, False),
            ("Par, accord", 28, False),
        ],
        [
            (
                _moment(r["at"]),
                r["order"],
                (f"{r['quantity']} × {r['item']}" if r["item"] else "Toute l'addition")
                + (" (offert)" if r["kind"] == "offert" else " (remise)"),
                _amount(r["amount"], r["currency"]),
                r["reason"],
                ", ".join(v for v in (r["by"], r["approved_by"]) if v),
            )
            for r in content["discounts"]
        ],
    )
    block(
        "Parts non payées",
        [
            ("Commande", 20, True),
            ("Facture et client", 58, False),
            ("Reste dû", 32, True),
            ("Motif", 38, False),
            ("Par", 26, False),
        ],
        [
            (
                r["order"],
                " · ".join(v for v in (r["invoice"], r["customer"]) if v),
                _amount(r["amount"], r["currency"]),
                r["reason"],
                r["by"],
            )
            for r in content["unpaid"]
        ],
    )
    block(
        "Annulations",
        [
            ("Heure", 26, False),
            ("Commande", 20, True),
            ("Article", 44, False),
            ("Montant", 26, True),
            ("Motif", 30, False),
            ("Par, accord", 28, False),
        ],
        [
            (
                _moment(r["at"]),
                r["order"],
                f"{r['quantity']} × {r['item']}" + (" (déjà préparé)" if r["prepared"] else ""),
                _amount(r["amount"], r["currency"]),
                r["reason"],
                ", ".join(v for v in (r["by"], r["approved_by"]) if v),
            )
            for r in content["cancellations"]
        ],
    )
    block(
        "Remboursements",
        [
            ("Heure", 26, False),
            ("Facture et avoir", 50, False),
            ("Montant", 28, True),
            ("Motif", 42, False),
            ("Par", 28, False),
        ],
        [
            (
                _moment(r["at"]),
                f"{r['invoice']}<br/>{r['credit_note']}",
                _amount(r["amount"], r["currency"]),
                r["reason"],
                r["by"],
            )
            for r in content["refunds"]
        ],
    )
    block(
        "Caisse : espèces du tiroir",
        [
            ("Devise", 24, False),
            ("Fonds de départ", 37, True),
            ("Attendu", 37, True),
            ("Compté", 37, True),
            ("Écart", 37, True),
        ],
        [
            (r["currency"], *(_amount(r[k], r["currency"]) for k in CASH_FIGURES))
            for r in content["cash"]
        ],
    )
    session = content["session"]
    if session:
        if session["reason"]:
            story.append(Paragraph(f"<b>Motif de l'écart :</b> {session['reason']}", BODY))
        boxes = [
            _signature("Caissier", session["cashier"]),
            _signature("Responsable", session["validated_by"]),
        ]
        signatures = Table([boxes], colWidths=[87 * mm] * 2, rowHeights=[30 * mm])
        grid = [("GRID", (0, 0), (-1, -1), 0.5, colors.grey), ("VALIGN", (0, 0), (-1, -1), "TOP")]
        signatures.setStyle(TableStyle(grid))
        story += [Spacer(1, 3 * mm), signatures, Spacer(1, 3 * mm)]
    issuer = [legal.get("legal_name"), legal.get("legal_form"), "Document interne"]
    story.append(Paragraph(" · ".join(part for part in issuer if part), SMALL))

    def page_number(canvas, document):
        canvas.setFont("Helvetica", 8)
        canvas.drawRightString(A4[0] - 18 * mm, 10 * mm, f"{name} · {document.page}")

    buffer = io.BytesIO()
    SimpleDocTemplate(
        buffer,
        pagesize=A4,
        leftMargin=18 * mm,
        rightMargin=18 * mm,
        topMargin=16 * mm,
        bottomMargin=16 * mm,
        title=f"{name} – {title}",
    ).build(story, onFirstPage=page_number, onLaterPages=page_number)
    return buffer.getvalue()
