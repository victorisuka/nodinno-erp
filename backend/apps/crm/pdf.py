"""Fichier des données d'un client, en français ou en anglais (spécifications du CRM, 11.4)."""

import io

from reportlab.graphics import renderPDF
from reportlab.graphics.barcode.qr import QrCodeWidget
from reportlab.graphics.shapes import Drawing
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.pdfgen.canvas import Canvas
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from apps.socle.pdf import _plain
from apps.socle.services.languages import say

# Rubrique : titre, têtes de colonnes, largeurs en mm.
PARTS = {
    "preferences": (
        ("Vos préférences", "Your preferences"),
        (("Préférence", "Preference"), ("Source", "Source"), ("Depuis le", "Since")),
        (90, 50, 34),
    ),
    "notes": (
        ("Remarques de nos équipes", "Notes from our teams"),
        (("Date", "Date"), ("Remarque", "Note"), ("Établissement", "Property")),
        (24, 110, 40),
    ),
    "complaints": (
        ("Vos réclamations", "Your complaints"),
        (
            ("Date", "Date"),
            ("Numéro", "Number"),
            ("Réclamation", "Complaint"),
            ("Établissement", "Property"),
        ),
        (24, 36, 80, 34),
    ),
    "history": (
        ("Votre historique", "Your history"),
        (
            ("Date", "Date"),
            ("Fait", "Event"),
            ("Référence", "Reference"),
            ("Établissement", "Property"),
            ("Montant hors taxe", "Net amount"),
        ),
        (24, 54, 38, 30, 28),
    ),
    "consents": (
        ("Vos accords de contact", "Your contact choices"),
        (
            ("Date", "Date"),
            ("Usage", "Purpose"),
            ("Contact", "Contact"),
            ("Société", "Company"),
            ("Décision", "Choice"),
        ),
        (24, 40, 52, 36, 22),
    ),
    "messages": (
        ("Messages que nous vous avons envoyés", "Messages we sent you"),
        (
            ("Date", "Date"),
            ("Message", "Message"),
            ("Usage", "Purpose"),
            ("Établissement", "Property"),
        ),
        (24, 70, 40, 40),
    ),
    "opinions": (
        ("Vos avis", "Your opinions"),
        (
            ("Date", "Date"),
            ("Notes", "Scores"),
            ("Commentaire", "Comment"),
            ("Établissement", "Property"),
        ),
        (24, 40, 76, 34),
    ),
    "loyalty": (
        ("Fidélité", "Loyalty"),
        (
            ("Date", "Date"),
            ("Mouvement", "Movement"),
            ("Référence", "Reference"),
            ("Points", "Points"),
        ),
        (24, 70, 46, 34),
    ),
}


def render_poster(hotel, name, languages) -> bytes:
    """Affiche A4 d'un questionnaire : un QR code par langue, à poser à la réception.
    `languages` : [(langue, adresse)]."""
    content = io.BytesIO()
    sheet = Canvas(content, pagesize=A4)
    width, height = A4
    sheet.setTitle(name)
    sheet.setFont("Helvetica-Bold", 28)
    sheet.drawCentredString(width / 2, height - 45 * mm, _plain(hotel))
    side = 70 * mm if len(languages) > 1 else 95 * mm
    for rank, (language, url) in enumerate(languages):
        centre = width * (2 * rank + 1) / (2 * len(languages))
        sheet.setFont("Helvetica-Bold", 20)
        sheet.drawCentredString(
            centre, height - 90 * mm, say(language, "Votre avis compte", "Tell us how it was")
        )
        widget = QrCodeWidget(url, barLevel="M")
        left, bottom, right, top = widget.getBounds()
        drawing = Drawing(
            side, side, transform=[side / (right - left), 0, 0, side / (top - bottom), 0, 0]
        )
        drawing.add(widget)
        renderPDF.draw(drawing, sheet, centre - side / 2, height - 105 * mm - side)
        sheet.setFont("Helvetica", 12)
        sheet.drawCentredString(
            centre,
            height - 115 * mm - side,
            say(language, "Moins d'une minute, sans compte.", "Less than a minute, no account."),
        )
    sheet.showPage()
    sheet.save()
    return content.getvalue()


def render_dossier(content: dict) -> bytes:
    content = _plain(content)
    lang = content["language"]
    body = getSampleStyleSheet()["BodyText"]
    small = body.clone("small", fontSize=8, leading=10)
    head = body.clone("head", spaceBefore=8, spaceAfter=4, keepWithNext=True, fontSize=12)

    def table(rows, widths, *, titled):
        made = Table(
            [[Paragraph(str(cell), small) for cell in row] for row in rows],
            colWidths=[w * mm for w in widths],
            repeatRows=1 if titled else 0,
        )
        made.setStyle(
            TableStyle(
                [
                    ("VALIGN", (0, 0), (-1, -1), "TOP"),
                    ("LINEBELOW", (0, 0), (-1, -1), 0.25, colors.lightgrey),
                ]
            )
        )
        return made

    title = say(lang, "Vos données", "Your data")
    story = [
        Paragraph(f'<font size="14"><b>{content["hotel"]}</b></font>', body),
        Paragraph(content["contact"], small),
        Spacer(1, 6 * mm),
        Paragraph(f'<font size="16"><b>{title}</b></font>', body),
        Spacer(1, 3 * mm),
        Paragraph(
            say(
                lang,
                f"Ce que {content['organisation']} garde sur vous dans sa relation client, au "
                f"{content['made_on']}.",
                f"What {content['organisation']} keeps about you in its customer files, as of "
                f"{content['made_on']}.",
            ),
            body,
        ),
        Paragraph(f"<b>{say(lang, 'Votre identité', 'Your identity')}</b>", head),
        table(
            [[f"<b>{name}</b>", value] for name, value in content["identity"]],
            (50, 124),
            titled=False,
        ),
    ]
    for name, (label, heads, widths) in PARTS.items():
        story.append(Paragraph(f"<b>{say(lang, *label)}</b>", head))
        rows = content[name]
        if rows:
            first = [f"<b>{say(lang, *pair)}</b>" for pair in heads]
            story.append(table([first, *rows], widths, titled=True))
        else:
            story.append(Paragraph(say(lang, "Rien d'enregistré.", "Nothing recorded."), small))
    story += [
        Spacer(1, 6 * mm),
        Paragraph(
            say(
                lang,
                "Ce fichier ne porte pas sur d'éventuelles consignes de santé, que l'hôtel garde "
                "à part. Demandez-les à la réception.",
                "This file does not cover any health instructions, which the hotel keeps "
                "separately. Please ask reception.",
            ),
            small,
        ),
    ]

    def page_number(canvas, document):
        canvas.setFont("Helvetica", 8)
        canvas.drawRightString(A4[0] - 18 * mm, 10 * mm, str(document.page))

    output = io.BytesIO()
    SimpleDocTemplate(
        output,
        pagesize=A4,
        title=title,
        leftMargin=18 * mm,
        rightMargin=18 * mm,
        topMargin=15 * mm,
        bottomMargin=18 * mm,
    ).build(story, onFirstPage=page_number, onLaterPages=page_number)
    return output.getvalue()
