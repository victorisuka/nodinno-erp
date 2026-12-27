"""Sortie du linge : rebut, perte ou vol (RG-LIN-04). L'auteur ne s'approuve pas (16.5)."""

from django.db import transaction
from django.utils import timezone

from apps.core.context import current
from apps.core.errors_identity import Refused
from apps.core.services import audit, notifications

from ..models import Discard, LinenType, Movement, Place, UniformIssue
from . import common, movements

APPROVE = "linen.discard"
SOURCE = "linen_discard"
Status = Discard.Status


def pending(establishment_id) -> list[str]:
    rows = Discard.objects.filter(establishment_id=establishment_id, status=Status.WAITING)
    return [
        f"Sortie à approuver : {row.quantity} × {row.linen_type}"
        for row in rows.select_related("linen_type").order_by("requested_at")
    ]


def request(
    establishment_id,
    *,
    gesture_id,
    linen_type_id,
    place_id,
    quantity,
    cause,
    reason,
    batch_line=None,
    uniform_issue=None,
) -> Discard:
    """Sous le seuil, le linge sort tout de suite ; au-delà, il attend un accord.

    `batch_line`, `uniform_issue` : linge d'un lot de lavage ou remis à une personne, qui ont déjà
    contrôlé le nombre."""
    reason = common.needed(reason, "Indiquez pourquoi ce linge sort.", "MOTIF_OBLIGATOIRE")
    with transaction.atomic():
        linen_type = movements.lock_types(establishment_id, [linen_type_id]).get(linen_type_id)
        done = Discard.objects.filter(gesture_id=gesture_id).first()
        if done:
            return done
        common.known(LinenType, establishment_id, linen_type_id, "Type de linge")
        place = common.known(Place, establishment_id, place_id, "Lieu")
        if batch_line is None and uniform_issue is None:
            movements.check_free(linen_type, place, quantity)
        row = Discard(
            establishment_id=establishment_id,
            linen_type=linen_type,
            place=place,
            batch_line=batch_line,
            uniform_issue=uniform_issue,
            quantity=quantity,
            cause=cause,
            reason=reason,
            gesture_id=gesture_id,
            requested_by_id=current().user_id,
        )
        if quantity <= common.threshold(establishment_id):
            _leave(row, linen_type)
        else:
            row.save()
            notifications.notify_holders(
                APPROVE,
                establishment_id,
                "laundry.discard_waiting",
                quantity=quantity,
                linen=str(linen_type),
                place=place.name,
            )
        audit.record("linen.discard_request", row, after=_trace(row))
        common.changed()
    return row


def _trace(row) -> dict:
    return {
        "linen": str(row.linen_type),
        "place": row.place.name,
        "quantity": row.quantity,
        "cause": row.cause,
        "status": row.status,
    }


def _leave(row, linen_type) -> None:
    row.movement = movements.write(
        linen_type,
        kind=Movement.Kind.EXIT,
        quantity=row.quantity,
        from_place=row.place,
        owned=row.batch_line_id is not None or row.uniform_issue_id is not None,
        cause=row.cause,
        note=row.reason,
        unit_cost=linen_type.replacement_cost,
        source_type=SOURCE,
        source_id=row.pk,
    )
    row.status = Status.DONE
    row.save()


def _waiting(discard_id) -> tuple[Discard, LinenType]:
    found = Discard.objects.get(pk=discard_id)
    types = movements.lock_types(found.establishment_id, [found.linen_type_id])
    row = Discard.objects.select_for_update().get(pk=discard_id)
    if row.status != Status.WAITING:
        raise Refused("Cette sortie est déjà décidée.", code="SORTIE_DECIDEE")
    if row.requested_by_id == current().user_id:
        raise Refused(
            "Vous avez demandé cette sortie : une autre personne la décide.",
            code="AUTEUR_DE_LA_DEMANDE",
        )
    row.decided_at, row.decided_by_id = timezone.now(), current().user_id
    return row, types[row.linen_type_id]


def approve(discard_id) -> Discard:
    with transaction.atomic():
        row, linen_type = _waiting(discard_id)
        _leave(row, linen_type)
        audit.record("linen.discard_approve", row, after=_trace(row))
        common.changed()
    return row


def refuse(discard_id, *, reason) -> Discard:
    """Le linge reste compté où il était."""
    reason = common.needed(reason, "Indiquez pourquoi vous refusez.", "MOTIF_OBLIGATOIRE")
    with transaction.atomic():
        row, _ = _waiting(discard_id)
        row.status, row.refusal = Status.REFUSED, reason
        row.save()
        if row.uniform_issue_id is not None:
            # La perte n'est pas admise : la personne doit encore ces pièces.
            issue = UniformIssue.objects.select_for_update().get(pk=row.uniform_issue_id)
            issue.lost, issue.version = issue.lost - row.quantity, issue.version + 1
            issue.save()
        audit.record("linen.discard_refuse", row, after={**_trace(row), "reason": reason})
        common.changed()
    return row
