"""Objets trouvés (spécifications du PMS, 7.8 ; lot P-L10)."""

from django.db import transaction
from django.utils import timezone

from apps.core.errors_identity import Refused
from apps.core.services import audit, events

from ..models import LostItem, Room, StayRoom
from . import rooms

Status = LostItem.Status


def register(
    *, establishment_id, description, place="", room_id=None, found_on=None, storage=""
) -> LostItem:
    """Inscrit un objet ; le dernier séjour de la chambre est rapproché comme piste."""
    description, place = (description or "").strip(), (place or "").strip()
    if not description:
        raise Refused("Décrivez l'objet.", code="DESCRIPTION_OBLIGATOIRE")
    today = rooms.today(establishment_id)
    found_on = found_on or today
    if found_on > today:
        raise Refused("La date n'est pas dans le futur.", code="DATES_INVALIDES")
    room = Room.objects.get(pk=room_id, establishment_id=establishment_id) if room_id else None
    if room is None and not place:
        raise Refused("Indiquez la chambre ou le lieu.", code="LIEU_OBLIGATOIRE")
    last = (
        StayRoom.objects.filter(room=room, start__lte=found_on)
        .select_related("stay")
        .order_by("-start")
        .first()
        if room
        else None
    )
    with transaction.atomic():
        item = LostItem.objects.create(
            establishment_id=establishment_id,
            found_on=found_on,
            place=place or f"Chambre {room.number}",
            room=room,
            reservation_id=last.stay.reservation_id if last else None,
            description=description[:500],
            storage=storage.strip()[:150],
        )
        audit.record("lost_item.add", item, after={"description": item.description})
        events.emit("lost_item.changed", payload={"item_id": str(item.pk)})
    return item


def _kept(item_id) -> LostItem:
    item = LostItem.objects.select_for_update().get(pk=item_id)
    if item.status != Status.KEPT:
        raise Refused("Cet objet n'est plus gardé.", code="OBJET_CLOS")
    return item


def give_back(item_id, *, returned_to, document_type, document_ending="", note="") -> LostItem:
    """Restitution : à qui, et sur présentation de quelle pièce."""
    returned_to, document_type = (returned_to or "").strip(), (document_type or "").strip()
    if not returned_to or not document_type:
        raise Refused("Indiquez la personne et la pièce présentée.", code="RESTITUTION_INCOMPLETE")
    with transaction.atomic():
        item = _kept(item_id)
        item.status, item.closed_at = Status.RETURNED, timezone.now()
        item.returned_to, item.document_type = returned_to[:200], document_type[:30]
        item.document_ending = document_ending.strip()[-4:]
        item.closing_note = note.strip()[:200]
        item.save()
        audit.record(
            "lost_item.return",
            item,
            before={"status": Status.KEPT},
            after={"status": item.status, "to": item.returned_to, "document": item.document_type},
        )
        events.emit("lost_item.changed", payload={"item_id": str(item.pk)})
    return item


def discard(item_id, *, note) -> LostItem:
    note = (note or "").strip()
    if not note:
        raise Refused("Le motif est obligatoire.", code="MOTIF_OBLIGATOIRE")
    with transaction.atomic():
        item = _kept(item_id)
        item.status, item.closed_at, item.closing_note = (
            Status.DISCARDED,
            timezone.now(),
            note[:200],
        )
        item.save()
        audit.record(
            "lost_item.discard",
            item,
            before={"status": Status.KEPT},
            after={"status": item.status, "note": item.closing_note},
        )
        events.emit("lost_item.changed", payload={"item_id": str(item.pk)})
    return item
