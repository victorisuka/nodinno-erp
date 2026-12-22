"""PDF de la confirmation de réservation (spécifications du PMS, 6.2).

Le document ne lit que le contenu figé par `services/confirmations.py`. Tout texte saisi est
échappé : ReportLab interprète le balisage.
"""

import io
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from apps.socle.pdf import _amount


def _text(value) -> str:
    return escape(str(value or "")).replace("\n", "<br/>")


def render_confirmation(content: dict, letterhead: dict) -> bytes:
    styles = getSampleStyleSheet()
    body = styles["BodyText"]
    small = body.clone("small", fontSize=8, leading=10)
    legal, template = letterhead["legal"], letterhead["template"]
    colour = colors.HexColor(template.get("color") or "#1f2937")
    buffer = io.BytesIO()
    document = SimpleDocTemplate(
        buffer,
        pagesize=A4,
        leftMargin=18 * mm,
        rightMargin=18 * mm,
        topMargin=16 * mm,
        bottomMargin=16 * mm,
        title=content["number"],
    )
    hotel = content["hotel"]
    contact = " · ".join(_text(v) for v in (hotel["phone"], hotel["email"]) if v)
    story = [
        Paragraph(
            f'<font size="14"><b>{_text(hotel["name"])}</b></font>'
            + "".join(f"<br/>{line}" for line in (_text(hotel["address"]), contact) if line),
            body,
        )
    ]
    if template.get("header"):
        story.append(Paragraph(_text(template["header"]), small))
    story += [
        Spacer(1, 6 * mm),
        Paragraph(
            f'<font color="{colour.hexval()}" size="16"><b>Confirmation de réservation '
            f"{_text(content['number'])}</b></font>",
            body,
        ),
        Spacer(1, 3 * mm),
        Paragraph(f"Client : <b>{_text(content['guest'])}</b>", body),
        Spacer(1, 3 * mm),
    ]

    def table(rows, widths, extra=()):
        made = Table(rows, colWidths=[w * mm for w in widths], hAlign="LEFT", repeatRows=0)
        made.setStyle(
            TableStyle(
                [
                    ("FONTSIZE", (0, 0), (-1, -1), 9),
                    ("LINEBELOW", (0, 0), (-1, -1), 0.25, colors.lightgrey),
                    ("VALIGN", (0, 0), (-1, -1), "TOP"),
                    *extra,
                ]
            )
        )
        return made

    facts = [[label, Paragraph(_text(value), body)] for label, value in content["facts"]]
    story += [table(facts, (45, 125)), Spacer(1, 6 * mm)]

    if content["prices"]:
        prices = content["prices"]
        code = prices["currency"]
        header = [["Nuits", "Prix HT par nuit", "Total HT"]]
        rows = [
            [_text(n["label"]), _amount(n["price"], code), _amount(n["total"], code)]
            for n in prices["nights"]
        ]
        style = [
            ("BACKGROUND", (0, 0), (-1, 0), colour),
            ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
            ("ALIGN", (1, 0), (-1, -1), "RIGHT"),
        ]
        story += [table(header + rows, (90, 40, 40), style), Spacer(1, 3 * mm)]
        summary = [["Total hors taxe", _amount(prices["total_ht"], code)]]
        summary += [[_text(t["name"]), _amount(t["amount"], code)] for t in prices["taxes"]]
        summary.append(["Total du séjour", _amount(prices["total"], code)])
        summary += [[_text(label), _amount(value, code)] for label, value in prices["deposit"]]
        total_row = len(prices["taxes"]) + 1
        story += [
            table(
                summary,
                (130, 40),
                [
                    ("ALIGN", (1, 0), (1, -1), "RIGHT"),
                    ("FONTNAME", (0, total_row), (-1, total_row), "Helvetica-Bold"),
                ],
            ),
            Spacer(1, 6 * mm),
        ]

    for line in content["terms"]:
        story.append(Paragraph(_text(line), body))
    for key in ("bank_details", "conditions", "thanks", "footer"):
        if template.get(key):
            story += [Spacer(1, 2 * mm), Paragraph(_text(template[key]), small)]
    issuer = [
        f"{legal.get('legal_name', '')} – {legal.get('legal_form', '')}",
        legal.get("address"),
    ]
    issuer += [f"{i.get('type')} : {i.get('value')}" for i in legal.get("identifiers", [])]
    story += [
        Spacer(1, 6 * mm),
        Paragraph("Ce document confirme une réservation ; ce n'est pas une facture.", small),
        Paragraph(" · ".join(_text(v) for v in issuer if v), small),
    ]
    document.build(story)
    return buffer.getvalue()
