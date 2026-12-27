"""Contrat, avenant ou attestation rempli à partir d'un modèle de l'organisation (14.2)."""

import io

from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer

from apps.socle.pdf import _plain


def render(title: str, body: str) -> bytes:
    """Un paragraphe par ligne ; « # » en tête de ligne fait un intertitre."""
    styles = getSampleStyleSheet()
    text = styles["BodyText"].clone("text", fontSize=11, leading=15)
    heading = text.clone("heading", fontName="Helvetica-Bold", spaceBefore=6, keepWithNext=1)
    main = heading.clone("main", fontSize=15, leading=20, alignment=1)
    story = [Paragraph(_plain(title), main), Spacer(1, 8 * mm)]
    for line in _plain(body).replace("\r", "").split("\n"):
        if line.startswith("# "):
            story.append(Paragraph(line[2:], heading))
        elif line.strip():
            story.append(Paragraph(line, text))
        else:
            story.append(Spacer(1, 3 * mm))
    out = io.BytesIO()
    SimpleDocTemplate(
        out,
        pagesize=A4,
        title=title,
        leftMargin=22 * mm,
        rightMargin=22 * mm,
        topMargin=20 * mm,
        bottomMargin=20 * mm,
    ).build(story)
    return out.getvalue()
