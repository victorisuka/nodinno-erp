"""Bon de commande en PDF : modèle de l'entité juridique, logo de l'établissement (5.3)."""

import datetime
import io
from decimal import Decimal

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from apps.inventory.models import Unit
from apps.socle.pdf import _amount, _plain, _quantity, masthead
from apps.socle.services import money
from apps.socle.services.languages import day, say

DRAFT, CANCELLED = "projet", "annulee"
MENTIONS = {DRAFT: ("PROJET", "DRAFT"), CANCELLED: ("COMMANDE ANNULÉE", "ORDER CANCELLED")}
RECEIPT_MENTIONS = {"en_controle": "PROVISOIRE", "contrepassee": "CONTREPASSÉ"}
FEES = {
    "transport": ("Transport", "Transport"),
    "manutention": ("Manutention", "Handling"),
    "douane": ("Douane", "Customs"),
    "autre": ("Autres frais", "Other charges"),
}
WIDTHS = (56, 20, 30, 26, 18, 24)


def _unit(unit, lang) -> str:
    """« Carton (24 pièces) » ou « kg »."""

    def stock(value):
        return say(lang, "pièce", "piece") if value == Unit.PIECE else value

    if not unit["name"]:
        return stock(unit["stock"])
    if not unit["stock"] or Decimal(unit["factor"]) == 1:
        return unit["name"]
    return f"{unit['name']} ({_quantity(unit['factor'])} {stock(unit['stock'])})"


def render_order(content: dict, letterhead: dict, *, mention="") -> bytes:
    content, legal, template = map(_plain, (content, letterhead["legal"], letterhead["template"]))
    lang, currency = content["language"], content["currency"]
    styles = getSampleStyleSheet()
    body = styles["BodyText"]
    small = body.clone("small", fontSize=8, leading=10)
    figure = small.clone("figure", alignment=2)
    colour = colors.HexColor(template.get("color") or "#1f2937")
    title = say(lang, "Bon de commande", "Purchase order")
    word = say(lang, *MENTIONS[mention]) if mention else ""

    def date(value):
        return day(datetime.date.fromisoformat(value), lang)

    def number(value):
        """Sans la devise, qui est en tête de colonne."""
        return _amount(value, currency, lang).removesuffix(f" {currency}")

    def price(value):
        """Un prix unitaire garde ses décimales : 0,0125 ne s'arrondit pas à 0,01."""
        value = Decimal(value)
        return number(value) if money.quantize(value, currency) == value else _quantity(value)

    hotel, supplier = content["hotel"], content["supplier"]
    contact = " · ".join(v for v in (hotel["phone"], hotel["email"]) if v)
    sender = [f'<font size="14"><b>{hotel["name"]}</b></font>', hotel["address"], contact]
    story = [Paragraph("<br/>".join(v for v in sender if v), body)]
    if template.get("header"):
        story.append(Paragraph(template["header"].replace("\n", "<br/>"), small))
    reference = content["number"] or say(lang, "sans numéro", "no number")
    facts = [
        (say(lang, "Date", "Date"), date(content["day"])),
        (
            say(lang, "Livraison souhaitée", "Requested delivery"),
            date(content["expected_on"]) if content["expected_on"] else "",
        ),
        (
            say(lang, "Lieu de livraison", "Deliver to"),
            " – ".join(v for v in (content["warehouse"], hotel["address"]) if v),
        ),
        (say(lang, "Conditions de paiement", "Payment terms"), content["payment_term"]),
        (say(lang, "Acheteur", "Buyer"), content["buyer"]),
    ]
    addressee = [f"<b>{supplier['name']}</b>", supplier["address"], supplier["contact"]]
    colon = say(lang, " :", ":")
    story = [
        *masthead(story, letterhead.get("logo")),
        Spacer(1, 6 * mm),
        Paragraph("<br/>".join(v for v in addressee if v), body),
        Spacer(1, 6 * mm),
        Paragraph(
            f'<font color="{colour.hexval()}" size="16"><b>{title} {reference}</b></font>', body
        ),
        Spacer(1, 2 * mm),
        Paragraph(
            f"<b>Version {content['version']}</b>"
            + (f' · <font color="#b91c1c"><b>{word}</b></font>' if word else "")
            + "".join(f"<br/>{name}{colon} {value}" for name, value in facts if value),
            body,
        ),
        Spacer(1, 4 * mm),
    ]
    heads = say(
        lang,
        ["Désignation", "Quantité", "Unité", f"Prix unitaire ({currency})", "Remise", "Total HT"],
        ["Description", "Quantity", "Unit", f"Unit price ({currency})", "Disc.", "Net total"],
    )
    white = small.clone("white", textColor=colors.white)
    rows = [[Paragraph(f"<b>{head}</b>", white) for head in heads]]
    for line in content["lines"]:
        label = line["label"]
        if line["reference"]:
            label += f"<br/>{say(lang, 'Réf.', 'Ref.')} {line['reference']}"
        if line["expected_on"]:
            label += f"<br/>{say(lang, 'Pour le', 'For')} {date(line['expected_on'])}"
        discount = Decimal(line["discount"])
        rows.append(
            [
                Paragraph(label, small),
                Paragraph(_quantity(line["quantity"]), figure),
                Paragraph(_unit(line["unit"], lang), small),
                Paragraph(price(line["unit_price"]), figure),
                Paragraph(f"{_quantity(discount)} %" if discount else "", figure),
                Paragraph(number(line["total"]), figure),
            ]
        )
    for fee in content["fees"]:
        rows.append(
            [
                Paragraph(say(lang, *FEES[fee["kind"]]), small),
                "",
                "",
                "",
                "",
                Paragraph(number(fee["total"]), figure),
            ]
        )
    table = Table(rows, colWidths=[w * mm for w in WIDTHS], repeatRows=1)
    table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), colour),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("LINEBELOW", (0, 1), (-1, -1), 0.25, colors.lightgrey),
            ]
        )
    )
    totals = [
        (say(lang, "Total hors taxe", "Net total"), content["total_ht"]),
        *(
            (f"{tax['name']} ({_quantity(tax['rate'])} %)", tax["amount"])
            for tax in content["taxes"]
        ),
        (say(lang, "Total", "Total"), content["total"]),
    ]
    summary = Table(
        [
            [Paragraph(name, body), Paragraph(_amount(value, currency, lang), figure)]
            for name, value in totals
        ],
        colWidths=[60 * mm, 40 * mm],
        hAlign="RIGHT",
    )
    summary.setStyle(TableStyle([("LINEABOVE", (0, -1), (-1, -1), 0.75, colour)]))
    story += [table, Spacer(1, 4 * mm), summary, Spacer(1, 4 * mm)]
    if content["note"]:
        story += [Paragraph(content["note"].replace("\n", "<br/>"), body), Spacer(1, 4 * mm)]
    for key in ("conditions", "thanks", "footer"):
        if template.get(key):
            story += [Paragraph(template[key].replace("\n", "<br/>"), small), Spacer(1, 2 * mm)]
    issuer = [
        f"{legal.get('legal_name', '')} – {legal.get('legal_form', '')}",
        legal.get("address"),
    ]
    issuer += [f"{i.get('type')} : {i.get('value')}" for i in legal.get("identifiers", [])]
    story.append(Paragraph(" · ".join(v for v in issuer if v), small))

    return _build(
        story,
        title=f"{title} {content['number']}".strip(),
        foot=f"{reference} · v{content['version']}",
        word=word,
    )


def _build(story, *, title, foot, word) -> bytes:
    def page(canvas, document):
        canvas.saveState()
        if word:
            # En travers de chaque page : une feuille détachée ne passe pas pour un accord.
            canvas.setFont("Helvetica-Bold", 72 if len(word) < 10 else 44)
            canvas.setFillColor(colors.Color(0.7, 0.1, 0.1, alpha=0.12))
            canvas.translate(A4[0] / 2, A4[1] / 2)
            canvas.rotate(45)
            canvas.drawCentredString(0, 0, word)
        canvas.restoreState()
        canvas.setFont("Helvetica", 8)
        canvas.drawRightString(A4[0] - 18 * mm, 10 * mm, f"{foot} · {document.page}")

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
    document.build(story, onFirstPage=page, onLaterPages=page)
    return buffer.getvalue()


RETURN_MENTIONS = {"brouillon": "PROVISOIRE", "contrepasse": "CONTREPASSÉ"}
OUTCOMES = {"avoir": "Avoir", "remplacement": "Remplacement"}
REFUSALS = {
    "casse": "cassé",
    "perime": "périmé",
    "temperature": "température",
    "qualite": "qualité",
    "erreur_article": "erreur d'article",
    "surplus": "surplus",
}
RECEIPT_WIDTHS = (62, 28, 20, 20, 20, 24)
RETURN_WIDTHS = (82, 34, 24, 34)


def render_receipt(content: dict, letterhead: dict, *, mention="") -> bytes:
    """Bon de réception : pièce interne, sans aucun prix, que le livreur peut signer (7.1)."""
    content = _plain(content)

    def cells(line):
        # Pas encore compté : une case à remplir à la main.
        return [
            "" if line[key] is None else _quantity(line[key])
            for key in ("delivered", "refused", "accepted")
        ]

    return _slip(
        content,
        letterhead,
        title="Bon de réception",
        facts=[
            ("Reçu le", _date(content["received_on"])),
            ("Fournisseur", content["supplier"]),
            ("Commande", content["order"]),
            ("Bon de livraison", content["delivery_note"]),
            ("Validé par", content["validated_by"]),
            ("Surplus accepté", content["excess_reason"]),
            ("Contrepassé", content["reversal_reason"]),
        ],
        heads=("Livré", "Refusé", "Accepté"),
        cells=cells,
        about="Refus",
        widths=RECEIPT_WIDTHS,
        signers=("Le livreur", "Le réceptionnaire"),
        word=RECEIPT_MENTIONS.get(mention, ""),
    )


def render_return(content: dict, letterhead: dict, *, mention="") -> bytes:
    """Bon de retour, sans aucun prix : le livreur signe ce qu'il remporte (9.1)."""
    content = _plain(content)
    return _slip(
        content,
        letterhead,
        title="Bon de retour",
        facts=[
            ("Rendu le", _date(content["returned_on"])),
            ("Fournisseur", content["supplier"]),
            ("Commande", content["order"]),
            ("Réception", content["receipt"]),
            ("Bon de livraison", content["delivery_note"]),
            ("Demandé au fournisseur", OUTCOMES[content["outcome"]]),
            ("Validé par", content["validated_by"]),
            ("Remarque", content["note"]),
            ("Contrepassé", content["reversal_reason"]),
        ],
        heads=("Rendu",),
        cells=lambda line: [_quantity(line["quantity"])],
        about="Motif",
        widths=RETURN_WIDTHS,
        signers=("Le livreur", "Le magasinier"),
        word=RETURN_MENTIONS.get(mention, ""),
    )


def _date(value) -> str:
    return day(datetime.date.fromisoformat(value), "fr")


def _slip(
    content, letterhead, *, title, facts, heads, cells, about, widths, signers, word
) -> bytes:
    """Bon interne de marchandise : en-tête, faits, lignes et deux signatures."""
    template = _plain(letterhead["template"])
    styles = getSampleStyleSheet()
    body = styles["BodyText"]
    small = body.clone("small", fontSize=8, leading=10)
    figure = small.clone("figure", alignment=2)
    colour = colors.HexColor(template.get("color") or "#1f2937")
    reference = content["number"] or "à valider"
    hotel = content["hotel"]
    sender = [f'<font size="14"><b>{hotel["name"]}</b></font>', hotel["address"]]
    story = [
        *masthead([Paragraph("<br/>".join(v for v in sender if v), body)], letterhead.get("logo")),
        Spacer(1, 6 * mm),
        Paragraph(
            f'<font color="{colour.hexval()}" size="16"><b>{title} {reference}</b></font>',
            body,
        ),
        Spacer(1, 2 * mm),
        Paragraph("<br/>".join(f"{name} : {value}" for name, value in facts if value), body),
        Spacer(1, 4 * mm),
    ]
    white = small.clone("white", textColor=colors.white)
    names = ["Désignation", "Unité", *heads, "Dépôt"]
    rows = [[Paragraph(f"<b>{name}</b>", white) for name in names]]
    for line in content["lines"]:
        details = [
            f"Lot {line['lot']}" if line["lot"] else "",
            f"Périme le {_date(line['expires_on'])}" if line["expires_on"] else "",
            f"{_quantity(line['temperature'])} °C" if line.get("temperature") else "",
            f"{about} : {REFUSALS[line['reason']]}" if line["reason"] else "",
        ]
        rows.append(
            [
                Paragraph("<br/>".join([line["label"], *(v for v in details if v)]), small),
                Paragraph(_unit(line["unit"], "fr"), small),
                *(Paragraph(value, figure) for value in cells(line)),
                Paragraph(line["warehouse"], small),
            ]
        )
    table = Table(rows, colWidths=[w * mm for w in widths], repeatRows=1)
    table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), colour),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("LINEBELOW", (0, 1), (-1, -1), 0.25, colors.lightgrey),
            ]
        )
    )
    signatures = Table(
        [[Paragraph(name, small) for name in signers]],
        colWidths=[87 * mm, 87 * mm],
        rowHeights=[24 * mm],
    )
    signatures.setStyle(
        TableStyle(
            [
                ("BOX", (0, 0), (-1, -1), 0.25, colors.lightgrey),
                ("INNERGRID", (0, 0), (-1, -1), 0.25, colors.lightgrey),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ]
        )
    )
    story += [table, Spacer(1, 8 * mm), signatures]
    return _build(story, title=f"{title} {content['number']}".strip(), foot=reference, word=word)
