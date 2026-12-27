"""Bon de lavage, remis avec le linge ; un prestataire n'a pas de compte (16.5)."""

import io

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import KeepTogether, Paragraph, SimpleDocTemplate, Spacer, Table

from apps.socle.pdf import _plain, masthead

COLUMNS = ("Linge", "Envoyé", "Propre", "À relaver", "Abîmé", "Manquant")


def render_slip(content: dict, letterhead: dict) -> bytes:
    content, template = _plain(content), _plain(letterhead["template"])
    body = getSampleStyleSheet()["BodyText"]
    small = body.clone("small", fontSize=8, leading=10)
    right = body.clone("right", alignment=2)
    colour = colors.HexColor(template.get("color") or "#1f2937")

    def text(value, style=body):
        return Paragraph(value.replace("\n", "<br/>"), style)

    hotel = content["hotel"]
    contact = " · ".join(v for v in (hotel["phone"], hotel["email"]) if v)
    sender = [f'<font size="14"><b>{hotel["name"]}</b></font>', hotel["address"], contact]
    top = [text("\n".join(v for v in sender if v))]
    if template.get("header"):
        top.append(text(template["header"], small))
    title = f"Bon de lavage {content['number']}"
    rows = [
        [text(f"<b>{name}</b>", body if i == 0 else right) for i, name in enumerate(COLUMNS)],
        *([text(v, body if i == 0 else right) for i, v in enumerate(r)] for r in content["lines"]),
        [text("<b>Total envoyé</b>"), text(f"<b>{content['total']}</b>", right), "", "", "", ""],
    ]
    table = Table(
        rows,
        colWidths=[64 * mm, *[22 * mm] * 5],
        repeatRows=1,
        style=[
            ("GRID", (0, 0), (-1, -1), 0.5, colors.grey),
            ("BACKGROUND", (0, 0), (-1, 0), colors.whitesmoke),
            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ],
    )
    signer = "du prestataire" if content["outside"] else "de la buanderie"
    signatures = Table(
        [
            [text(f"Départ : nom et signature {signer}"), text("Retour : nom et signature")],
        ],
        colWidths=[87 * mm, 87 * mm],
        rowHeights=[28 * mm],
        style=[("GRID", (0, 0), (-1, -1), 0.5, colors.grey), ("VALIGN", (0, 0), (-1, -1), "TOP")],
    )
    story = [
        *masthead(top, letterhead.get("logo")),
        Spacer(1, 8 * mm),
        Paragraph(f'<font color="{colour.hexval()}" size="16"><b>{title}</b></font>', body),
        Spacer(1, 4 * mm),
        text("\n".join(f"<b>{name} :</b> {value}" for name, value in content["facts"] if value)),
        Spacer(1, 4 * mm),
        table,
    ]
    if content["claim"]:
        story += [Spacer(1, 4 * mm), text(f"<b>{content['claim']}</b>")]
    story += [Spacer(1, 6 * mm), KeepTogether([signatures])]
    out = io.BytesIO()
    SimpleDocTemplate(
        out,
        pagesize=A4,
        title=title,
        leftMargin=18 * mm,
        rightMargin=18 * mm,
        topMargin=16 * mm,
        bottomMargin=16 * mm,
    ).build(story)
    return out.getvalue()
