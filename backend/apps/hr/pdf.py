"""Contrat ou attestation rempli à partir d'un modèle, et planning à afficher (14.2)."""

import datetime
import io

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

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


DAYS = ("Lundi", "Mardi", "Mercredi", "Jeudi", "Vendredi", "Samedi", "Dimanche")


def _cell(shifts) -> str:
    """Lettre et heures, sans couleur : la feuille se lit en noir et blanc (12.3)."""
    return "<br/>".join(
        f"<b>{_plain(s['letter'])}</b> {s['starts']:%H:%M}–{s['ends']:%H:%M}".strip()
        for s in shifts
    )


def schedule(board: dict) -> bytes:
    """Planning d'une semaine, à afficher au mur. Une absence n'y a jamais de motif (4.4)."""
    text = getSampleStyleSheet()["BodyText"].clone("cell", fontSize=8, leading=10)
    title = text.clone("title", fontName="Helvetica-Bold", fontSize=14, leading=18)
    head = text.clone("head", fontName="Helvetica-Bold")
    week, shown = board["week"], board["shown"]
    dates = [week + datetime.timedelta(days=n) for n in range(7)]
    lines = [["", *(Paragraph(f"{DAYS[d.weekday()]} {d:%d/%m}", head) for d in dates)]]
    placed = {}
    for shift in board["shifts"]:
        placed.setdefault((shift["employee_id"], shift["day"]), []).append(shift)
    for person in board["people"]:
        row = [Paragraph(f"<b>{_plain(person['name'])}</b><br/>{_plain(person['position'])}", text)]
        for day in dates:
            mine = placed.get((person["id"], day))
            away = "absent" if day in person["away"] else "—"
            row.append(Paragraph(_cell(mine) if mine else away, text))
        lines.append(row)
    if any(who is None for who, _ in placed):
        lines.append(
            [Paragraph("<b>À pourvoir</b>", text)]
            + [Paragraph(_cell(placed.get((None, day), [])), text) for day in dates]
        )
    width = landscape(A4)[0] - 24 * mm
    table = Table(lines, colWidths=[width * 0.19, *[width * 0.81 / 7] * 7], repeatRows=1)
    table.setStyle(
        TableStyle(
            [
                ("GRID", (0, 0), (-1, -1), 0.5, colors.grey),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ]
        )
    )
    state = "BROUILLON, à ne pas afficher"
    if shown["status"] != "brouillon":
        state = f"version {shown['number']}"
        if shown["status"] == "remplace":
            state += " REMPLACÉE"
    name = f"{board['department']}, {board['establishment']}"
    story = [
        Paragraph(_plain(name), title),
        Paragraph(f"Semaine du {week:%d/%m/%Y}, {state}", text),
        Spacer(1, 4 * mm),
        table,
    ]
    out, edge = io.BytesIO(), 12 * mm
    SimpleDocTemplate(
        out, pagesize=landscape(A4), title=f"Planning {week}",
        leftMargin=edge, rightMargin=edge, topMargin=edge, bottomMargin=edge,
    ).build(story)  # fmt: skip
    return out.getvalue()


METHODS = {
    "individuelle": "chacun garde les siens",
    "heures": "partage selon les heures validées",
    "heures_ponderees": "partage selon les heures validées et le coefficient de la fonction",
}


def _figure(value) -> str:
    return f"{value:f}".replace(".", ",")


def tips(pool, shares, methods) -> bytes:
    """Relevé de répartition des pourboires, à montrer à l'équipe (14.2)."""
    text = getSampleStyleSheet()["BodyText"].clone("cell", fontSize=10, leading=13)
    title = text.clone("title", fontName="Helvetica-Bold", fontSize=15, leading=20)
    head = text.clone("head", fontName="Helvetica-Bold")
    right = text.clone("right", alignment=2)
    figure = head.clone("figure", alignment=2)
    lines = [
        [Paragraph("Salarié", head)]
        + [Paragraph(name, figure) for name in ("Heures", "Parts", "Montant")]
    ]
    for row in shares:
        hours, rest = divmod(row.minutes, 60)
        lines.append(
            [
                Paragraph(_plain(str(row.employee)), text),
                Paragraph(f"{hours} h {rest:02d}" if row.minutes else "–", right),
                Paragraph(_figure(row.parts.normalize()) if row.parts else "–", right),
                Paragraph(f"{_figure(row.amount)} {pool.currency}", right),
            ]
        )
    total = f"<b>{_figure(pool.amount)} {pool.currency}</b>"
    lines.append([Paragraph("<b>Total</b>", text), "", "", Paragraph(total, right)])
    table = Table(lines, colWidths=[w * mm for w in (76, 28, 28, 38)], repeatRows=1)
    table.setStyle(
        TableStyle(
            [
                ("LINEBELOW", (0, 0), (-1, -1), 0.5, colors.grey),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ]
        )
    )
    state = "CALCUL À CONFIRMER"
    if pool.distributed_at:
        state = f"Répartition confirmée le {pool.distributed_at:%d/%m/%Y}"
    about = [
        f"{pool.outlet_name}, {pool.establishment.name}",
        f"Du {pool.starts_on:%d/%m/%Y} au {pool.ends_on:%d/%m/%Y}",
        "Règle : " + " ; ".join(METHODS[m] for m in methods),
        state,
    ]
    story = [
        Paragraph("Répartition des pourboires", title),
        *(Paragraph(_plain(line), text) for line in about),
        Spacer(1, 5 * mm),
        table,
    ]
    out, edge = io.BytesIO(), 20 * mm
    SimpleDocTemplate(
        out, pagesize=A4, title="Répartition des pourboires",
        leftMargin=edge, rightMargin=edge, topMargin=edge, bottomMargin=edge,
    ).build(story)  # fmt: skip
    return out.getvalue()
