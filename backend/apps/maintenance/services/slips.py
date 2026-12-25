"""Bon d'intervention en PDF : ce que le prestataire doit savoir, sans prix ni client."""

from apps.core.errors_identity import Refused
from apps.socle.services import documents

from .. import pdf
from ..models import ListStatus, WorkOrder
from . import common, locations


def render(order) -> dict:
    if order.assignee_kind != WorkOrder.Assignee.PROVIDER:
        raise Refused("Confiez d'abord l'ordre à un prestataire.", code="PAS_DE_PRESTATAIRE")
    if order.status == WorkOrder.Status.CANCELLED:
        raise Refused("Cet ordre est annulé.", code="ORDRE_FERME")
    hotel, item = order.establishment, order.equipment
    paths = locations.paths(order.establishment_id)
    content = {
        "hotel": {
            "name": hotel.name,
            "address": hotel.address,
            "phone": hotel.phone,
            "email": hotel.email,
        },
        "number": order.number,
        "title": order.title,
        "description": order.description if order.description != order.title else "",
        "safety": order.safety,
        "tasks": list(order.tasks.order_by("position").values_list("label", flat=True)),
        "facts": [
            ["Prestataire", order.provider_name],
            ["Contact", _contact(order)],
            ["Date prévue", f"{order.planned_on:%d/%m/%Y}" if order.planned_on else ""],
            ["Lieu", paths.get(order.location_id, order.location.name)],
            ["Équipement", f"{item.name} ({item.code})" if item else ""],
            [
                "Marque et modèle",
                " ".join(v for v in (item.brand, item.model) if v) if item else "",
            ],
            ["Numéro de série", item.serial_number if item else ""],
        ],
    }
    letterhead = documents.letterhead(hotel, "work_order")
    return {"name": f"{order.number}.pdf", "pdf": pdf.render_slip(content, letterhead)}


def _contact(order) -> str:
    """Celui du contrat de ce prestataire, si l'équipement en a un."""
    if order.equipment is None:
        return ""
    today = common.today(order.establishment_id)
    for row in order.equipment.contracts.select_related("contract"):
        contract = row.contract
        same = (
            contract.supplier_ref == order.provider_ref
            if order.provider_ref
            else contract.supplier_name == order.provider_name
        )
        ended = contract.ends_on is not None and contract.ends_on < today
        if same and contract.contact and contract.status == ListStatus.ACTIVE and not ended:
            return contract.contact
    return ""
