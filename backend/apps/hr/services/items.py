"""Matériel remis à un salarié : badge, clés, téléphone, outils (8.2).

Un objet non rendu se note, sans aucune retenue (RG-SAL-06). Les uniformes restent à la
Blanchisserie ; on lit ceux que la personne garde, par un service, jamais par ses tables.
"""

from django.db import transaction

from apps.core.context import current
from apps.core.errors_identity import Refused
from apps.core.services import audit, modules

from ..models import IssuedItem
from . import common

MANAGE = "issued_item.manage"
Status = IssuedItem.Status


def listing(employee):
    return employee.items.select_related("issued_by", "closed_by").order_by("-issued_on", "label")


def issue(employee_id, *, label, issued_on, reference="") -> IssuedItem:
    label = common.needed(label, "Dites ce qui est remis.")
    if issued_on > common.today():
        raise Refused("La remise n'est pas dans l'avenir.", code="DATE_INVALIDE")
    with transaction.atomic():
        row = IssuedItem.objects.create(
            employee=common.open_file(employee_id),
            label=label,
            reference=common.text(reference),
            issued_on=issued_on,
            issued_by_id=current().user_id,
        )
        audit.record("issued_item.issue", row, after=audit.snapshot(row))
        common.changed()
    return row


def close(pk, *, expected_version, returned, closed_on, note="") -> IssuedItem:
    """Rendu, ou non rendu avec une explication."""
    note = common.text(note)
    if not returned and not note:
        raise Refused("Dites pourquoi cet objet n'est pas rendu.", code="MOTIF_REQUIS")
    with transaction.atomic():
        row = common.locked(IssuedItem, pk, expected_version)
        if row.status != Status.HELD:
            raise Refused("Cet objet est déjà traité.", code="OBJET_CLOS")
        if not row.issued_on <= closed_on <= common.today():
            raise Refused("La date suit la remise, au plus tard aujourd'hui.", code="DATE_INVALIDE")
        changes = {
            "status": Status.RETURNED if returned else Status.MISSING,
            "closed_on": closed_on,
            "closed_by_id": current().user_id,
            "note": note,
        }
        common.apply(row, changes, action="issued_item.close", message="Date invalide.")
    return row


def uniforms(employee) -> list[dict] | None:
    """Uniformes que la personne garde ; None si aucune blanchisserie n'est active."""
    situation = modules.situation()
    places = [pk for pk in situation.places if situation.state(pk, "laundry") in modules.LIVE]
    if not places:
        return None
    from apps.laundry.services import uniforms as laundry

    return laundry.held_by(places, membership_id=employee.membership_id, name=str(employee))
