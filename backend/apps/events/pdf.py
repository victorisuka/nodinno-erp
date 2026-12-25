"""Devis et contrat d'événement en PDF : mêmes lignes, mêmes conditions (9.2 et 9.3).

Aucune mention légale n'est écrite ici : elles viennent du modèle de document et des conditions
saisies par l'établissement.
"""

import datetime
import io
from decimal import Decimal

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import KeepTogether, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from apps.socle.pdf import _amount, _plain, _quantity, masthead, picture
from apps.socle.services.languages import day, say

DRAFT = "projet"
FAMILIES = {
    "salle": ("Salle", "Venue"),
    "restauration": ("Restauration", "Food and drinks"),
    "materiel": ("Matériel et services", "Equipment and services"),
    "hebergement": ("Hébergement, facturé à part par l'hôtel", "Rooms, billed separately"),
    "prestataire": ("Prestataires", "Outside suppliers"),
}
LAYOUTS = {
    "theatre": ("théâtre", "theatre"),
    "classe": ("classe", "classroom"),
    "u": ("en U", "U-shape"),
    "banquet": ("banquet", "banquet"),
    "cocktail": ("cocktail", "cocktail"),
}
WIDTHS = (74, 20, 30, 18, 32)


def render(content: dict, letterhead: dict, *, mention="", agreement=None) -> bytes:
    """`agreement` : l'accord du client ; le document est alors le contrat."""
    content, legal, template = map(_plain, (content, letterhead["legal"], letterhead["template"]))
    lang, currency = content["language"], content["currency"]
    body = getSampleStyleSheet()["BodyText"]
    small = body.clone("small", fontSize=8, leading=10)
    figure = small.clone("figure", alignment=2)
    white = small.clone("white", textColor=colors.white)
    right = white.clone("right", alignment=2)
    title_style = body.clone("heading", spaceAfter=6, keepWithNext=True)
    colour = colors.HexColor(template.get("color") or "#1f2937")
    colon = say(lang, " :", ":")
    title = say(lang, "Contrat", "Contract") if agreement else say(lang, "Devis", "Quote")

    def date(value):
        return day(datetime.date.fromisoformat(value[:10]), lang)

    def moment(value):
        return say(lang, f"{date(value)} à {value[11:16]}", f"{date(value)} at {value[11:16]}")

    def money(value):
        return _amount(value, currency, lang)

    def heading(text):
        return Paragraph(f'<font color="{colour.hexval()}"><b>{text}</b></font>', title_style)

    def text(value, style=body):
        return Paragraph(value.replace("\n", "<br/>"), style)

    def bullets(rows):
        return [text(f"– {row}") for row in rows]

    hotel, client, facts = content["hotel"], content["client"], content["facts"]
    contact = " · ".join(v for v in (hotel["phone"], hotel["email"]) if v)
    sender = [f'<font size="14"><b>{hotel["name"]}</b></font>', hotel["address"], contact]
    top = [text("<br/>".join(v for v in sender if v))]
    if template.get("header"):
        top.append(text(template["header"], small))
    addressee = [f"<b>{client['name']}</b>", client["address"], client["contact"]]
    period = date(facts["starts_on"])
    if facts["ends_on"] != facts["starts_on"]:
        period += f" – {date(facts['ends_on'])}"
    about = [
        (say(lang, "Événement", "Event"), client["title"]),
        (say(lang, "Dates", "Dates"), period),
        (say(lang, "Personnes", "Guests"), str(content["guests"])),
        (say(lang, "Établi le", "Issued on"), content["day"] and date(content["day"])),
        (
            say(lang, "Valable jusqu'au", "Valid until"),
            "" if agreement or not content["valid_until"] else date(content["valid_until"]),
        ),
    ]
    story = [
        *masthead(top, letterhead.get("logo")),
        Spacer(1, 6 * mm),
        text("<br/>".join(v for v in addressee if v)),
        Spacer(1, 6 * mm),
        Paragraph(
            f'<font color="{colour.hexval()}" size="16"><b>{title} {content["number"]}</b></font>',
            body,
        ),
        Spacer(1, 2 * mm),
        text(
            f"<b>Version {content['version']}</b>"
            + "".join(f"<br/>{name}{colon} {value}" for name, value in about if value)
        ),
    ]
    if facts["slots"]:
        rows = []
        for slot in facts["slots"]:
            same = slot["starts_at"][:10] == slot["ends_at"][:10]
            end = slot["ends_at"][11:16] if same else moment(slot["ends_at"])
            layout = say(lang, *LAYOUTS[slot["layout"]]) if slot["layout"] else ""
            people = say(lang, f"{slot['guests']} personnes", f"{slot['guests']} guests")
            rows.append(
                f"{slot['space']}, {moment(slot['starts_at'])} – {end}"
                f" ({', '.join(v for v in (layout, people) if v)})"
            )
        story += [Spacer(1, 3 * mm), heading(say(lang, "Espaces", "Venues")), *bullets(rows)]
    if content["note"]:
        story += [Spacer(1, 3 * mm), text(content["note"])]

    def table(lines, *, taxed):
        heads = say(
            lang,
            [
                "Désignation",
                "Quantité",
                "Prix unitaire",
                "Remise",
                "Total" if taxed else "Total HT",
            ],
            ["Description", "Quantity", "Unit price", "Disc.", "Total" if taxed else "Net total"],
        )
        rows = [[Paragraph(f"<b>{h}</b>", white if i == 0 else right) for i, h in enumerate(heads)]]
        style = [
            ("BACKGROUND", (0, 0), (-1, 0), colour),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("LINEBELOW", (0, 1), (-1, -1), 0.25, colors.lightgrey),
        ]
        family = None
        for line in lines:
            if line["family"] != family and not taxed:
                family = line["family"]
                style.append(("SPAN", (0, len(rows)), (-1, len(rows))))
                rows.append([Paragraph(f"<b>{say(lang, *FAMILIES[family])}</b>", small)] + [""] * 4)
            label = line["label"]
            extra = [
                line["per_person"] and say(lang, "par personne", "per person"),
                line["package"],
                line["on_date"] and date(line["on_date"]),
            ]
            if any(extra):
                label += f"<br/>{' · '.join(v for v in extra if v)}"
            count = _quantity(line["quantity"])
            discount = Decimal(line["discount"])
            rows.append(
                [
                    Paragraph(label, small),
                    Paragraph(count, figure),
                    Paragraph(money(line["unit_price"]), figure),
                    Paragraph(f"{_quantity(discount)} %" if discount else "", figure),
                    Paragraph(money(line["total" if taxed else "total_ht"]), figure),
                ]
            )
        made = Table(rows, colWidths=[w * mm for w in WIDTHS], repeatRows=1)
        made.setStyle(TableStyle(style))
        return made

    def summary(rows):
        made = Table(
            [[Paragraph(a, body), Paragraph(money(b), figure)] for a, b in rows],
            colWidths=[64 * mm, 40 * mm],
            hAlign="RIGHT",
        )
        made.setStyle(TableStyle([("LINEABOVE", (0, -1), (-1, -1), 0.75, colour)]))
        return made

    order = list(FAMILIES)
    billed = sorted(
        (line for line in content["lines"] if not line["lodging"]),
        key=lambda line: order.index(line["family"]),
    )
    lodging = [line for line in content["lines"] if line["lodging"]]
    if billed:
        story += [
            Spacer(1, 4 * mm),
            table(billed, taxed=False),
            Spacer(1, 4 * mm),
            summary(
                [
                    (say(lang, "Total hors taxe", "Net total"), content["total_ht"]),
                    *((tax["name"], tax["amount"]) for tax in content["taxes"]),
                    (say(lang, "Total", "Total"), content["total"]),
                ]
            ),
        ]
    if lodging:
        story += [
            Spacer(1, 4 * mm),
            heading(say(lang, *FAMILIES["hebergement"])),
            table(lodging, taxed=True),
            Spacer(1, 2 * mm),
            text(
                say(
                    lang,
                    f"Hébergement, pour information : {money(content['total_lodging'])}. Ce"
                    " montant n'est pas compris dans le total ci-dessus.",
                    f"Rooms, for information: {money(content['total_lodging'])}. This amount is"
                    " not included in the total above.",
                ),
                small,
            ),
        ]
    if content["terms"]:
        story += _terms(content["terms"], lang, money, date, heading, text, bullets)
    for key in ("conditions", "thanks", "footer"):
        if template.get(key):
            story += [Spacer(1, 2 * mm), text(template[key], small)]
    story += [Spacer(1, 6 * mm), KeepTogether(_signature(agreement, lang, moment, text, heading))]
    issuer = [
        f"{legal.get('legal_name', '')} – {legal.get('legal_form', '')}",
        legal.get("address"),
    ]
    issuer += [f"{i.get('type')} : {i.get('value')}" for i in legal.get("identifiers", [])]
    story += [Spacer(1, 4 * mm), text(" · ".join(v for v in issuer if v), small)]
    return _build(
        story,
        title=f"{title} {content['number']}",
        foot=f"{content['number']} · v{content['version']}",
        word=say(lang, "PROJET", "DRAFT") if mention == DRAFT else "",
    )


def _terms(terms, lang, money, date, heading, text, bullets) -> list:
    story, rows = [], []
    for step in terms["schedule"]:
        if step["moment"] == "signature":
            when = say(lang, "à la signature", "on signature")
        elif step["moment"] == "apres":
            when = say(lang, "le reste, après l'événement", "balance, after the event")
        else:
            when = say(
                lang,
                f"{step['days']} jours avant, le {date(step['due_on'])}",
                f"{step['days']} days before, on {date(step['due_on'])}",
            )
        share = f" ({step['percent'].replace('.', ',')} %)" if step["percent"] else ""
        rows.append(f"{money(step['amount'])}{share}, {when}")
    story += [Spacer(1, 4 * mm), heading(say(lang, "Échéancier", "Payment schedule"))]
    story += bullets(rows)
    rows, above = [], None
    for step in terms["cancellation"]:
        first = step["from_days"]
        if above is None:
            when = (
                say(lang, f"{first} jours avant ou plus tôt", f"{first} days before or earlier")
                if first
                else say(lang, "À tout moment", "At any time")
            )
        elif first:
            when = say(
                lang, f"De {above - 1} à {first} jours avant", f"{above - 1} to {first} days before"
            )
        else:
            when = say(lang, f"Moins de {above} jours avant", f"Less than {above} days before")
        if step["kind"] == "acompte":
            cost = say(lang, "le premier acompte est gardé", "the first deposit is kept")
        elif Decimal(step["percent"]) == 0:
            cost = say(lang, "sans frais", "free of charge")
        else:
            share = step["percent"].replace(".", ",")
            cost = say(lang, f"{share} % du total du devis", f"{share}% of the quote total")
        rows.append(f"{when}{say(lang, ' :', ':')} {cost}")
        above = first
    story += [Spacer(1, 3 * mm), heading(say(lang, "En cas d'annulation", "Cancellation"))]
    story += bullets(rows)
    for key, title in (
        ("rules", say(lang, "Règles de la salle", "Venue rules")),
        ("conditions", say(lang, "Conditions", "Terms")),
    ):
        if terms[key]:
            story += [Spacer(1, 3 * mm), heading(title), text(terms[key])]
    return story


def _signature(agreement, lang, moment, text, heading) -> list:
    if agreement is None:
        blank = Table(
            [
                [
                    text(say(lang, "Date", "Date")),
                    text(say(lang, "Nom et signature du client", "Client name and signature")),
                ]
            ],
            colWidths=[50 * mm, 124 * mm],
            rowHeights=[28 * mm],
            style=[
                ("GRID", (0, 0), (-1, -1), 0.5, colors.grey),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ],
        )
        return [heading(say(lang, "Bon pour accord", "Agreed and accepted")), blank]
    who, when = _plain(agreement["name"]), moment(agreement["at"])
    signature = agreement["signature"]
    how = (
        say(lang, f"Signé par {who} le {when}.", f"Signed by {who} on {when}.")
        if signature
        else say(
            lang,
            f"Accord écrit de {who}, reçu le {when} et joint au dossier.",
            f"Written agreement from {who}, received on {when} and kept on file.",
        )
    )
    proof = say(lang, "Empreinte du devis accepté (SHA-256) :", "Accepted quote (SHA-256):")
    found = [heading(say(lang, "Accord du client", "Client agreement")), text(how)]
    if signature:
        found.append(picture(signature, 70 * mm, 30 * mm))
    return [*found, text(f'<font size="7">{proof} {agreement["sha256"]}</font>')]


def _build(story, *, title, foot, word) -> bytes:
    def page(canvas, document):
        if word:
            # En travers de chaque page : un projet ne passe pas pour une offre.
            canvas.saveState()
            canvas.setFont("Helvetica-Bold", 72)
            canvas.setFillColor(colors.Color(0.7, 0.1, 0.1, alpha=0.12))
            canvas.translate(A4[0] / 2, A4[1] / 2)
            canvas.rotate(45)
            canvas.drawCentredString(0, 0, word)
            canvas.restoreState()
        canvas.setFont("Helvetica", 8)
        canvas.drawRightString(A4[0] - 18 * mm, 10 * mm, f"{foot} · {document.page}")

    out = io.BytesIO()
    SimpleDocTemplate(
        out,
        pagesize=A4,
        title=title,
        leftMargin=18 * mm,
        rightMargin=18 * mm,
        topMargin=16 * mm,
        bottomMargin=16 * mm,
    ).build(story, onFirstPage=page, onLaterPages=page)
    return out.getvalue()
