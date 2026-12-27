"""Imprimés de la blanchisserie : bon d'un lot de lavage, ticket d'un client et étiquettes."""

from apps.core.errors_identity import Refused
from apps.core.services import parameters
from apps.socle.services import documents, money

from .. import pdf
from ..models import Batch, Ticket
from . import batches, common, tickets


def render(batch) -> dict:
    if batch.status == Batch.Status.CANCELLED:
        raise Refused("Ce lot est annulé.", code="LOT_CLOS")
    hotel = batch.establishment
    zone = common.zone(hotel)

    def moment(value):
        return f"{value.astimezone(zone):%d/%m/%Y %H:%M}" if value else ""

    lines = batch.lines.select_related("linen_type").prefetch_related("discards")
    lines = sorted(lines, key=lambda line: str(line.linen_type).lower())
    provider = batch.provider_name or batch.to_place.provider_name
    contact = batch.to_place.provider_contact if provider == batch.to_place.provider_name else ""
    claimed = sum(batches.loss(line)["to_claim"] for line in lines)
    content = {
        "hotel": {
            "name": hotel.name,
            "address": hotel.address,
            "phone": hotel.phone,
            "email": hotel.email,
        },
        "number": batch.number,
        "facts": [
            ["Prestataire", provider],
            ["Contact", contact],
            ["Buanderie", "" if provider else batch.to_place.name],
            ["Parti le", moment(batch.sent_at)],
            ["Retour prévu le", moment(batch.due_at)],
            ["Reçu le", moment(batch.received_at)],
            ["Poids", f"{batch.weight:f} kg".replace(".", ",") if batch.weight else ""],
            ["Remarque", batch.note],
        ],
        "lines": [
            [
                str(line.linen_type),
                *(
                    "" if value is None else str(value)
                    for value in (line.sent, line.clean, line.rewash, line.damaged, line.missing)
                ),
            ]
            for line in lines
        ],
        "total": str(sum(line.sent for line in lines)),
        "claim": f"{claimed} pièce(s) manquante(s) à nous rendre ou à nous expliquer."
        if claimed
        else "",
        "outside": bool(provider),
    }
    letterhead = documents.letterhead(hotel, "laundry_batch")
    return {"name": f"{batch.number}.pdf", "pdf": pdf.render_slip(content, letterhead)}


# Linge des clients.


def _figure(value, currency) -> str:
    return f"{money.quantize(value, currency)}".replace(".", ",")


def render_ticket(ticket) -> dict:
    """Ticket remis au client ; le plafond de dédommagement y figure s'il est fixé (7.5)."""
    if ticket.status == Ticket.Status.CANCELLED:
        raise Refused("Ce ticket est annulé.", code="TICKET_AVANCE")
    hotel, currency = ticket.establishment, ticket.currency
    zone = common.zone(hotel)
    lines = ticket.lines.filter(withdrawn=False).order_by("position")
    cap = parameters.get(tickets.CLAIM_CAP, hotel.pk)
    content = {
        "hotel": {
            "name": hotel.name,
            "address": hotel.address,
            "phone": hotel.phone,
            "email": hotel.email,
        },
        "number": ticket.number,
        "facts": [
            ["Client", ticket.guest],
            ["Chambre", ticket.room],
            ["Déposé le", f"{ticket.created_at.astimezone(zone):%d/%m/%Y %H:%M}"],
            ["Retour promis le", f"{ticket.promised_at.astimezone(zone):%d/%m/%Y %H:%M}"],
            ["Service", "Express" if ticket.express else ""],
            ["Consigne", ticket.instructions],
        ],
        "lines": [
            [
                f"{line.name}, {tickets.SERVICE_NAMES[line.service]}",
                ", ".join(filter(None, (line.colour, line.brand, line.condition))),
                str(line.quantity),
                _figure(line.unit_price, currency),
                _figure(line.total, currency),
            ]
            for line in lines
        ],
        "total_label": f"Total, taxes comprises, en {currency}",
        "total": _figure(ticket.total, currency),
        "conditions": [
            f"En cas de perte ou de dommage, le dédommagement est limité à {cap} {currency}."
        ]
        if cap
        else [],
    }
    letterhead = documents.letterhead(hotel, "laundry_ticket")
    return {"name": f"{ticket.number}.pdf", "pdf": pdf.render_ticket(content, letterhead)}


def render_labels(ticket) -> dict:
    """Une étiquette par pièce, sans le nom du client (16.5)."""
    lines = ticket.lines.filter(withdrawn=False).order_by("position")
    whole = [line for line in lines for _ in range(line.quantity)]
    room = f"Chambre {ticket.room} · " if ticket.room else ""
    labels = [
        (
            ticket.number,
            f"{rank} / {len(whole)}",
            f"{room}{line.name}, {tickets.SERVICE_NAMES[line.service]}",
        )
        for rank, line in enumerate(whole, start=1)
    ]
    return {
        "name": f"{ticket.number}-etiquettes.pdf",
        "pdf": pdf.render_labels(f"Étiquettes {ticket.number}", labels),
    }
