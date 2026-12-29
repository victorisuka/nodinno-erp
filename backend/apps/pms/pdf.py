"""PDF du PMS : confirmation de réservation (6.2) et fiche d'enregistrement (7.1).

Un document ne lit que le contenu préparé par son service. Tout texte saisi est
échappé : ReportLab interprète le balisage.
"""

import io
from xml.sax.saxutils import escape

from reportlab.graphics.shapes import Drawing, Rect
from reportlab.lib import colors
from reportlab.lib.enums import TA_RIGHT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import (
    KeepTogether,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

from apps.socle.pdf import _amount, masthead, picture
from apps.socle.services.languages import say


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
    lang = content.get("language", "fr")
    # Un groupe a une ligne par sorte de chambre ; une réservation, une ligne par prix de nuit.
    grouped = "rooms" in content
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
    story = [
        *masthead(story, letterhead.get("logo")),
        Spacer(1, 6 * mm),
        Paragraph(
            f'<font color="{colour.hexval()}" size="16"><b>'
            + say(
                lang,
                f"Confirmation de {'groupe' if grouped else 'réservation'} ",
                f"{'Group' if grouped else 'Booking'} confirmation ",
            )
            + f"{_text(content['number'])}</b></font>",
            body,
        ),
        Spacer(1, 3 * mm),
        Paragraph(
            say(
                lang,
                f"{'Responsable' if grouped else 'Client'} : ",
                f"{'Group leader' if grouped else 'Guest'}: ",
            )
            + f"<b>{_text(content['guest'])}</b>",
            body,
        ),
        Spacer(1, 3 * mm),
    ]

    def table(rows, widths, extra=(), repeat=0):
        made = Table(rows, colWidths=[w * mm for w in widths], hAlign="LEFT", repeatRows=repeat)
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

    prices = content["prices"]
    heading = [
        ("BACKGROUND", (0, 0), (-1, 0), colour),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
    ]
    if grouped:
        heads = say(lang, ["Nb", "Chambre", "Séjour"], ["No.", "Room", "Stay"])
        if prices:
            heads = heads + say(
                lang, ["HT par chambre", "Total HT"], ["Per room, excl. tax", "Total excl. tax"]
            )
        rows = [heads]
        for line in content["rooms"]:
            about = f"<b>{_text(line['type'])}</b><br/>{_text(line['formula'])}<br/>"
            row = [
                str(line["count"]),
                Paragraph(about + _text(line["people"]), small),
                Paragraph(
                    say(lang, "du ", "")
                    + line["arrival"]
                    + say(lang, "<br/>au ", "<br/>to ")
                    + line["departure"],
                    small,
                ),
            ]
            if prices:
                row += [_amount(line[key], prices["currency"], lang) for key in ("price", "total")]
            rows.append(row)
        widths = (12, 68, 30, 30, 30) if prices else (12, 118, 40)
        style = [*heading, ("ALIGN", (3, 0), (-1, -1), "RIGHT")] if prices else heading
        story += [table(rows, widths, style, repeat=1), Spacer(1, 3 * mm)]
    if prices:
        code = prices["currency"]
        if not grouped:
            header = [
                say(
                    lang,
                    ["Nuits", "Prix HT par nuit", "Total HT"],
                    ["Nights", "Per night, excl. tax", "Total excl. tax"],
                )
            ]
            rows = [
                [
                    _text(n["label"]),
                    _amount(n["price"], code, lang),
                    _amount(n["total"], code, lang),
                ]
                for n in prices["nights"]
            ]
            style = [*heading, ("ALIGN", (1, 0), (-1, -1), "RIGHT")]
            story += [table(header + rows, (90, 40, 40), style), Spacer(1, 3 * mm)]
        summary = [
            [
                say(lang, "Total hors taxe", "Total excluding tax"),
                _amount(prices["total_ht"], code, lang),
            ]
        ]
        summary += [[_text(t["name"]), _amount(t["amount"], code, lang)] for t in prices["taxes"]]
        summary.append(
            [
                say(
                    lang,
                    "Total du groupe" if grouped else "Total du séjour",
                    "Total for the group" if grouped else "Total for the stay",
                ),
                _amount(prices["total"], code, lang),
            ]
        )
        summary += [
            [_text(label), _amount(value, code, lang)] for label, value in prices["deposit"]
        ]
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
        Paragraph(
            say(
                lang,
                "Ce document confirme une réservation ; ce n'est pas une facture.",
                "This document confirms a booking; it is not an invoice.",
            ),
            small,
        ),
        Paragraph(" · ".join(_text(v) for v in issuer if v), small),
    ]
    document.build(story)
    return buffer.getvalue()


# Fiche d'enregistrement (7.1).

GREY, PALE, RULE = (colors.HexColor(c) for c in ("#6b7280", "#f3f4f6", "#c9ced6"))
WIDTH = 178  # Largeur utile, en millimètres.


def _box() -> Drawing:
    """Case à cocher, dessinée : la police courante n'en a pas."""
    box = Drawing(9, 9)
    box.add(Rect(0.5, 0, 8, 8, strokeColor=GREY, strokeWidth=0.8, fillColor=None))
    return box


def render_registration(content: dict, letterhead: dict) -> bytes:
    """Fiche A4 bilingue : valeurs connues imprimées, cases vides à remplir à la main."""
    legal, template = letterhead["legal"], letterhead["template"]
    colour = colors.HexColor(template.get("color") or "#1f2937")
    base = getSampleStyleSheet()["BodyText"].clone("base", spaceBefore=0, spaceAfter=0)
    label = base.clone("label", fontSize=6.5, leading=8, textColor=GREY)
    value = base.clone("value", fontSize=9.5, leading=11.5, fontName="Helvetica-Bold")
    small = base.clone("small", fontSize=8, leading=10)
    right = base.clone("right", alignment=TA_RIGHT, leading=14)

    def cell(french, english, known="", *, room=16):
        """Libellé dans les deux langues ; `room` garde la place d'écrire si rien n'est connu."""
        known = _text(known)
        return [
            Paragraph(f"{french} / <i>{english}</i>" if english else french, label),
            Paragraph(known, value) if known else Spacer(1, room),
        ]

    def section(french, english):
        bar = Table(
            [
                [
                    Paragraph(
                        f'<font color="white"><b>{french}</b>  /  <i>{english}</i></font>', small
                    )
                ]
            ],
            colWidths=[WIDTH * mm],
        )
        bar.setStyle(
            TableStyle(
                [
                    ("BACKGROUND", (0, 0), (-1, -1), colour),
                    ("TOPPADDING", (0, 0), (-1, -1), 2),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
                ]
            )
        )
        return [Spacer(1, 2.5 * mm), bar]

    def grid(cells, widths, extra=(), *, inner=0.5):
        table = Table([cells], colWidths=[w * mm for w in widths])
        table.setStyle(
            TableStyle(
                [
                    ("BOX", (0, 0), (-1, -1), 0.5, RULE),
                    *([("INNERGRID", (0, 0), (-1, -1), inner, RULE)] if inner else []),
                    ("VALIGN", (0, 0), (-1, -1), "TOP"),
                    ("TOPPADDING", (0, 0), (-1, -1), 2),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
                    *extra,
                ]
            )
        )
        return table

    hotel, stay, guest = content["hotel"], content["stay"], content["guest"]
    document = guest["document"]
    contact = " · ".join(_text(v) for v in (hotel["phone"], hotel["email"]) if v)
    lines = [_text(hotel["address"]), contact, _text(template.get("header"))]
    logo = letterhead.get("logo")
    mark = [picture(logo, 34 * mm, 17 * mm)] if logo else []
    for image in mark:
        image.hAlign = "LEFT"
    top = Table(
        [
            [
                *mark,
                [
                    Paragraph(
                        _text(hotel["name"]),
                        base.clone("hotel", fontSize=15, leading=18, fontName="Helvetica-Bold"),
                    ),
                    *[Paragraph(line, small) for line in lines if line],
                ],
                [
                    Paragraph(
                        f'<font color="{colour.hexval()}" size="13"><b>FICHE D\'ENREGISTREMENT'
                        "</b></font>",
                        right,
                    ),
                    Paragraph(
                        f'<font color="{GREY.hexval()}"><i>Registration card</i></font>', right
                    ),
                    Paragraph(f"N° <b>{_text(content['number'])}</b>", right),
                ],
            ]
        ],
        colWidths=[38 * mm, 66 * mm, 74 * mm] if logo else [98 * mm, 80 * mm],
    )
    top.setStyle(
        TableStyle(
            [
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("LEFTPADDING", (0, 0), (0, 0), 0),
                ("RIGHTPADDING", (-1, 0), (-1, 0), 0),
                ("LINEBELOW", (0, 0), (-1, -1), 1.5, colour),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
            ]
        )
    )

    def joined(*parts):
        return " · ".join(str(p) for p in parts if p)

    shade = [("BACKGROUND", (0, 0), (-1, -1), PALE)]
    story = [
        top,
        *section("SÉJOUR", "Stay"),
        grid(
            [
                cell("Arrivée", "Arrival", joined(stay["arrival"], stay["arrival_time"])),
                cell(
                    "Départ, au plus tard",
                    "Departure, latest",
                    joined(stay["departure"], stay["check_out_time"]),
                ),
                cell("Nuits", "Nights", stay["nights"]),
                cell("Adultes", "Adults", stay["adults"]),
                cell("Enfants", "Children", str(stay["children"])),
            ],
            (50, 50, 26, 26, 26),
            shade,
        ),
        grid(
            [
                cell("Chambre", "Room", stay["room"]),
                cell("Type de chambre", "Room type", stay["room_type"]),
            ],
            (50, 128),
            shade,
        ),
        *section("CLIENT", "Guest"),
        grid(
            [
                cell("Nom", "Surname", guest.get("last_name")),
                cell("Prénom(s)", "First name(s)", guest.get("first_name")),
            ],
            (89, 89),
        ),
        grid(
            [
                cell("Date de naissance", "Date of birth", guest.get("birth_date")),
                cell("Lieu de naissance", "Place of birth"),
                cell("Nationalité", "Nationality", guest.get("nationality")),
            ],
            (50, 78, 50),
        ),
        grid(
            [
                cell("Profession", "Occupation"),
                cell("Société ou organisme", "Company", guest.get("company")),
            ],
            (89, 89),
        ),
        grid([cell("Adresse du domicile", "Home address", guest.get("address"))], (WIDTH,)),
        grid(
            [
                cell("Téléphone", "Phone", guest.get("phone")),
                cell("E-mail", "", guest.get("email")),
            ],
            (68, 110),
        ),
        *section("PIÈCE D'IDENTITÉ", "Identity document"),
        grid(
            [
                cell("Type de pièce", "Document type", document.get("type")),
                cell("Numéro", "Number", document.get("number")),
                cell("Pays", "Country", document.get("country")),
            ],
            (60, 78, 40),
        ),
        grid(
            [
                cell("Délivrée le", "Date of issue"),
                cell("Délivrée à", "Place of issue"),
                cell("Valable jusqu'au", "Expiry date", document.get("valid_until")),
            ],
            (60, 78, 40),
        ),
        *section("VOYAGE", "Journey"),
        grid(
            [
                cell("Venant de", "Coming from"),
                cell("Allant à", "Going to"),
                cell("Immatriculation du véhicule", "Vehicle plate"),
            ],
            (60, 60, 58),
        ),
        grid(
            [
                Paragraph("Motif du séjour / <i>Purpose</i>", small),
                *[
                    flowable
                    for french, english in (
                        ("Tourisme", "Leisure"),
                        ("Affaires", "Business"),
                        ("Famille", "Family"),
                        ("Autre", "Other"),
                    )
                    for flowable in (_box(), Paragraph(f"{french} / <i>{english}</i>", small))
                ],
            ],
            (46, *(6, 27) * 4),
            [
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("RIGHTPADDING", (1, 0), (-1, 0), 0),
                ("LEFTPADDING", (2, 0), (2, 0), 4),
                ("TOPPADDING", (0, 0), (-1, -1), 4),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
            ],
            inner=0,
        ),
    ]

    rows = [
        [
            " ".join(v for v in (p["last_name"], p["first_name"]) if v),
            p["birth_date"],
            p["nationality"],
            joined(p["document"].get("type"), p["document"].get("number")),
        ]
        for p in content["companions"]
    ] + [[""] * 4] * content["blank_companions"]
    if rows:
        head = [
            Paragraph(f"{french} / <i>{english}</i>", label)
            for french, english in (
                ("Nom et prénom(s)", "Full name"),
                ("Né(e) le", "Date of birth"),
                ("Nationalité", "Nationality"),
                ("Pièce d'identité", "Identity document"),
            )
        ]
        body = [[Paragraph(_text(v), small) if v else Spacer(1, 12) for v in row] for row in rows]
        table = Table([head, *body], colWidths=[w * mm for w in (66, 32, 28, 52)], repeatRows=1)
        table.setStyle(
            TableStyle(
                [
                    ("GRID", (0, 0), (-1, -1), 0.5, RULE),
                    ("BACKGROUND", (0, 0), (-1, 0), PALE),
                    ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                    ("TOPPADDING", (0, 0), (-1, -1), 2),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 2),
                ]
            )
        )
        story += [*section("PERSONNES QUI ACCOMPAGNENT", "Accompanying persons"), table]

    for index, row in enumerate(content.get("consents", ())):
        # Oui et non côte à côte, à la même taille : rien n'est coché d'avance.
        cells = [
            [
                Paragraph(_text(choice), small),
                _box(),
                Paragraph("Oui / <i>Yes</i>", small),
                _box(),
                Paragraph("Non / <i>No</i>", small),
            ]
            for choice in row["choices"]
        ]
        # Deux choix par ligne : la signature reste d'ordinaire sur la même page.
        cells += [[""] * 5] * (len(cells) % 2)
        answers = Table(
            [left + right for left, right in zip(cells[::2], cells[1::2], strict=True)],
            colWidths=[w * mm for w in (46, 6, 15.5, 6, 15.5) * 2],
        )
        answers.setStyle(
            TableStyle(
                [
                    ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                    ("TOPPADDING", (0, 0), (-1, -1), 1.5),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 1.5),
                    ("LEFTPADDING", (0, 0), (-1, -1), 2),
                    ("RIGHTPADDING", (0, 0), (-1, -1), 2),
                    ("LINEBELOW", (0, 0), (-1, -1), 0.5, RULE),
                ]
            )
        )
        story.append(
            KeepTogether(
                [
                    *(section("ACCORD DE CONTACT", "Contact preferences") if index == 0 else []),
                    Spacer(1, 1.5 * mm),
                    Paragraph(f"<b>{_text(row['title'])}</b><br/>{_text(row['body'])}", small),
                    answers,
                ]
            )
        )

    conditions = _text(template.get("conditions"))
    if conditions:
        story += [
            *section("CONDITIONS DU SÉJOUR", "Terms of stay"),
            Spacer(1, 1 * mm),
            Paragraph(conditions, small),
        ]
    french = "Je certifie l'exactitude des renseignements portés sur cette fiche"
    english = "I certify that the information given on this card is correct"
    if conditions:
        french += " et j'accepte les conditions du séjour ci-dessus"
        english += " and I accept the terms of stay above"
    signatures = grid(
        [
            cell("Fait à, le", "Place and date", room=24 * mm),
            cell("Signature du client", "Guest signature", room=24 * mm),
            cell("Visa de la réception", "Front desk", room=24 * mm),
        ],
        (45, 80, 53),
    )
    story.append(
        KeepTogether(
            [
                Spacer(1, 3 * mm),
                Paragraph(f"{french}.<br/><i>{english}.</i>", small),
                Spacer(1, 2 * mm),
                signatures,
            ]
        )
    )
    if template.get("footer"):
        story += [Spacer(1, 2 * mm), Paragraph(_text(template["footer"]), small)]

    issuer = [
        " – ".join(v for v in (legal.get("legal_name"), legal.get("legal_form")) if v),
        legal.get("address"),
        *[f"{i.get('type')} : {i.get('value')}" for i in legal.get("identifiers", [])],
    ]
    mention = Paragraph(
        " · ".join(_text(v) for v in issuer if v),
        base.clone("mention", fontSize=6.5, leading=8, textColor=GREY),
    )

    def bottom(canvas, page):
        canvas.saveState()
        _, height = mention.wrap(130 * mm, 14 * mm)
        mention.drawOn(canvas, 16 * mm, 14 * mm - height)
        canvas.setFont("Helvetica", 6.5)
        canvas.setFillColor(GREY)
        canvas.drawRightString(
            194 * mm, 14 * mm - 7, f"Imprimée le {content['printed_at']} · page {page.page}"
        )
        canvas.restoreState()

    buffer = io.BytesIO()
    SimpleDocTemplate(
        buffer,
        pagesize=A4,
        leftMargin=16 * mm - 6,  # Le cadre de ReportLab ajoute 6 points de chaque côté.
        rightMargin=16 * mm - 6,
        topMargin=11 * mm - 6,
        bottomMargin=15 * mm - 6,
        title=f"Fiche d'enregistrement {content['number']}",
    ).build(story, onFirstPage=bottom, onLaterPages=bottom)
    return buffer.getvalue()
