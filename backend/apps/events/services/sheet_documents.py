"""Fiche d'une équipe en PDF, à imprimer. Document interne, en français, sans aucun prix."""

import datetime
import io
from itertools import groupby

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from apps.socle.pdf import _plain

from ..pdf import LAYOUTS
from . import common

TEAMS = {
    "salle": "Salle et accueil",
    "cuisine": "Cuisine et bar",
    "technique": "Technique",
    "hebergement": "Hébergement",
}
SECTIONS = {
    "allergie": "Allergies",
    "personnes": "Personnes",
    "espace": "Espaces",
    "prestation": "Prestations",
    "materiel": "Matériel",
    "chambres": "Chambres",
    "personnel": "Personnel demandé",
    "consigne": "Consignes",
    "etape": "Déroulé",
}
WIDTH = 174 * mm


def _day(value) -> str:
    return f"{datetime.date.fromisoformat(value[:10]):%d/%m/%Y}"


def _moment(value) -> str:
    return f"{_day(value)} {value[11:16]}"


def _until(start, end) -> str:
    return end[11:16] if start[:10] == end[:10] else _moment(end)


def _number(value) -> str:
    return value.replace(".", ",")


def _text(entry) -> str:
    kind, label = entry["kind"], entry["label"]
    if kind == "allergie":
        return f"<b>{label}</b> : {entry['quantity']} personne(s)"
    if kind == "personnes":
        return f"<b>{entry['quantity']}</b> personnes garanties"
    if kind == "espace":
        layout = LAYOUTS[entry["layout"]][0] if entry["layout"] else ""
        return (
            f"<b>{label}</b>, {_moment(entry['starts_at'])} – "
            f"{_until(entry['starts_at'], entry['ends_at'])}"
            f"<br/>{layout}, {entry['quantity']} personnes · montage dès"
            f" {_moment(entry['held_from'])} · libre à {_moment(entry['held_to'])}"
        )
    if kind == "materiel":
        return f"{_number(entry['quantity'])} × {label} ({entry['space']})"
    if kind == "personnel":
        hours = f"{_moment(entry['starts_at'])} – {_until(entry['starts_at'], entry['ends_at'])}"
        return f"{entry['quantity']} × {label}, {hours}"
    if kind == "chambres":
        nights = f"du {_day(entry['on_date'])} au {_day(entry['to_date'])}"
        return f"{entry['quantity']} × {label}, {nights}"
    if kind == "prestation":
        when = f" ({_day(entry['on_date'])})" if entry["on_date"] else ""
        return f"{_number(entry['quantity'])} × {label}{when}"
    return label.replace("\n", "<br/>")


def render(booking, sheet, part) -> bytes:
    body = getSampleStyleSheet()["BodyText"].clone("body", fontSize=11, leading=14)
    small = body.clone("small", fontSize=9, leading=11)
    title = body.clone("title", fontSize=16, leading=20)
    head = body.clone("head", spaceBefore=8, spaceAfter=3, keepWithNext=True)
    alert = body.clone("alert", textColor=colors.HexColor("#991b1b"))
    known = _plain(
        {
            "title": booking.title,
            "customer": booking.customer.display_name,
            "contact": " ".join(v for v in (booking.contact_name, booking.contact_phone) if v),
        }
    )
    entries = [_plain({k: v for k, v in e.items() if k != "done"}) for e in part["entries"]]
    changed = {c["after"]["key"] for c in part["changes"] if c["after"]}
    published = sheet.published_at.astimezone(common.zone(booking.establishment_id))
    about = [f"{booking.number} · client : {known['customer']}"]
    if known["contact"]:
        about.append(f"Contact sur place : {known['contact']}")
    about.append(f"Version {sheet.number}, diffusée le {published:%d/%m/%Y à %H:%M}")
    story = [
        Paragraph(f"<b>{TEAMS[part['team']]}</b> – {known['title']}", title),
        Paragraph("<br/>".join(about), small),
    ]
    for kind, rows in groupby(entries, key=lambda e: e["kind"]):
        rows = list(rows)
        story.append(Paragraph(f"<b>{SECTIONS[kind]}</b>", alert if kind == "allergie" else head))
        lines = [
            [
                Paragraph(_moment(row["starts_at"]) if kind == "etape" else "–", small),
                Paragraph(
                    ("<b>[modifié]</b> " if row["key"] in changed else "") + _text(row), body
                ),
            ]
            for row in rows
        ]
        narrow = 32 * mm if kind == "etape" else 6 * mm
        table = Table(lines, colWidths=[narrow, WIDTH - narrow])
        style = [
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("LINEBELOW", (0, 0), (-1, -1), 0.25, colors.lightgrey),
        ]
        if kind == "allergie":  # Vu avant tout le reste (RG-EXE-04).
            style.append(("BOX", (0, 0), (-1, -1), 1.5, colors.HexColor("#991b1b")))
        table.setStyle(TableStyle(style))
        story.append(table)
    removed = [_plain(c["before"]) for c in part["changes"] if c["change"] == "retiree"]
    if removed:
        story.append(Paragraph("<b>Retiré depuis la dernière lecture</b>", head))
        story += [Paragraph(f"<strike>{_text(row)}</strike>", body) for row in removed]
    story.append(Spacer(1, 6 * mm))

    def foot(canvas, document):
        canvas.setFont("Helvetica", 8)
        canvas.drawRightString(
            A4[0] - 18 * mm, 10 * mm, f"{booking.number} · v{sheet.number} · {document.page}"
        )

    out = io.BytesIO()
    SimpleDocTemplate(
        out,
        pagesize=A4,
        title=f"Fiche {booking.number}",
        leftMargin=18 * mm,
        rightMargin=18 * mm,
        topMargin=16 * mm,
        bottomMargin=16 * mm,
    ).build(story, onFirstPage=foot, onLaterPages=foot)
    return out.getvalue()
