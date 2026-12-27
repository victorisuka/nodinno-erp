"""Bon d'un lot de lavage en PDF : ce qui part, puis ce qui est revenu et ce qui manque."""

from zoneinfo import ZoneInfo

from apps.core.errors_identity import Refused
from apps.core.models import Organisation
from apps.socle.services import documents

from .. import pdf
from ..models import Batch
from . import batches


def render(batch) -> dict:
    if batch.status == Batch.Status.CANCELLED:
        raise Refused("Ce lot est annulé.", code="LOT_CLOS")
    hotel = batch.establishment
    zone = ZoneInfo(hotel.timezone or Organisation.objects.get(pk=batch.organisation_id).timezone)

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
