"""Bon d'intervention remis au prestataire, qui n'a pas de compte (sections 5 et 16.3)."""

import io

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import KeepTogether, Paragraph, SimpleDocTemplate, Spacer, Table

from apps.socle.pdf import _plain, masthead


def render_slip(content: dict, letterhead: dict) -> bytes:
    content, template = _plain(content), _plain(letterhead["template"])
    body = getSampleStyleSheet()["BodyText"]
    small = body.clone("small", fontSize=8, leading=10)
    colour = colors.HexColor(template.get("color") or "#1f2937")

    def heading(text):
        return Paragraph(f'<font color="{colour.hexval()}"><b>{text}</b></font>', body)

    def text(value):
        return Paragraph(value.replace("\n", "<br/>"), body)

    hotel = content["hotel"]
    contact = " · ".join(v for v in (hotel["phone"], hotel["email"]) if v)
    sender = [f'<font size="14"><b>{hotel["name"]}</b></font>', hotel["address"], contact]
    top = [text("\n".join(v for v in sender if v))]
    if template.get("header"):
        top.append(Paragraph(template["header"].replace("\n", "<br/>"), small))
    title = f"Bon d'intervention {content['number']}"
    story = [
        *masthead(top, letterhead.get("logo")),
        Spacer(1, 8 * mm),
        Paragraph(f'<font color="{colour.hexval()}" size="16"><b>{title}</b></font>', body),
        Spacer(1, 4 * mm),
        text("\n".join(f"<b>{name} :</b> {value}" for name, value in content["facts"] if value)),
        Spacer(1, 4 * mm),
        heading("Travail demandé"),
        text(content["title"]),
    ]
    if content["description"]:
        story.append(text(content["description"]))
    if content["safety"]:
        story += [Spacer(1, 3 * mm), heading("Consignes de sécurité"), text(content["safety"])]
    if content["tasks"]:
        story += [Spacer(1, 3 * mm), heading("Points à vérifier")]
        rows = [["", text(task)] for task in content["tasks"]]
        story.append(
            Table(
                rows,
                colWidths=[7 * mm, 160 * mm],
                style=[
                    ("VALIGN", (0, 0), (-1, -1), "TOP"),
                    ("BOX", (0, 0), (0, -1), 0.5, colors.grey),
                    ("INNERGRID", (0, 0), (0, -1), 0.5, colors.grey),
                ],
            )
        )
    blank = [
        [text("Arrivée (date et heure)"), text("Départ (date et heure)")],
        [text("Travail fait, pièces posées"), ""],
        [text("Nom et signature du prestataire"), text("Nom et signature de l'établissement")],
    ]
    report = Table(
        blank,
        colWidths=[85 * mm, 85 * mm],
        rowHeights=[16 * mm, 45 * mm, 28 * mm],
        style=[
            ("GRID", (0, 0), (-1, -1), 0.5, colors.grey),
            ("SPAN", (0, 1), (1, 1)),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ],
    )
    story += [Spacer(1, 6 * mm), KeepTogether([heading("À remplir sur place"), report])]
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
