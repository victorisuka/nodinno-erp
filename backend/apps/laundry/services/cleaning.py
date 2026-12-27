"""Linge des chambres après le ménage (6.2, RG-LIN-07) : le sale part, le propre arrive.

Le ménage n'est jamais bloqué : ce qui manque est noté, et l'inventaire corrige les écarts.
"""

from uuid import UUID, uuid5

from django.db import transaction

from apps.core.services import parameters

from ..models import Allotment, LinenType, ListStatus, Movement, Place, RoomChange, State
from . import common, movements

AUTO = "laundry.auto_after_housekeeping"
SOURCE = "room_cleaning"
STATES = (State.CLEAN, State.IN_SERVICE, State.DIRTY)
MISSING = {
    State.CLEAN: "aucun lieu de linge propre choisi",
    State.IN_SERVICE: "aucun lieu de linge en service choisi",
    State.DIRTY: "aucun lieu de linge sale choisi",
}


def on_finished(event) -> None:
    """Le ménage d'une chambre est terminé dans l'hébergement."""
    data = event.payload
    here = UUID(data["establishment_id"])
    if not data["linen_changed"] or not common.active(here, "laundry"):
        return
    if parameters.get(AUTO, here):
        change(
            here,
            task_id=UUID(data["task_id"]),
            room=data["number"],
            floor=data["floor"],
            room_type_id=UUID(data["room_type_id"]),
        )


def allotted(establishment_id, room_type_id) -> dict:
    """{type de linge: pièces} d'une chambre de ce type, pour un jeu."""
    wanted = {}
    rows = LinenType.objects.filter(
        establishment_id=establishment_id, status=ListStatus.ACTIVE
    ).prefetch_related("allotments")
    for linen_type in rows:
        for row in linen_type.allotments.all():
            if row.target == Allotment.Target.ROOM or (
                row.target == Allotment.Target.ROOM_TYPE and row.target_ref == room_type_id
            ):
                wanted[linen_type.pk] = wanted.get(linen_type.pk, 0) + row.quantity
    return wanted


def places_for(establishment_id, floor) -> dict:
    """{état: lieu} pour cet étage : le sien, sinon celui de tous, sinon le seul qui existe."""
    rows = Place.objects.filter(
        establishment_id=establishment_id, status=ListStatus.ACTIVE, state__in=STATES
    )
    found = {}
    for state in STATES:
        here = [row for row in rows if row.state == state]
        chosen = {row.floor: row for row in here if row.after_cleaning}
        place = chosen.get(floor.strip()) or chosen.get("")
        found[state] = place or (here[0] if len(here) == 1 else None)
    return found


def change(establishment_id, *, task_id, room, floor, room_type_id) -> RoomChange | None:
    wanted = allotted(establishment_id, room_type_id)
    if not wanted:
        return None
    with transaction.atomic():
        types = movements.lock_types(establishment_id, wanted)
        done = RoomChange.objects.filter(task_ref=task_id).first()
        if done:
            return done
        places = places_for(establishment_id, floor)
        for pk in sorted((p.pk for p in places.values() if p), key=str):
            movements.lock_place(establishment_id, pk)
        problems = [MISSING[state] for state in STATES if places[state] is None]
        collected = placed = 0
        for pk, quantity in sorted(wanted.items(), key=lambda row: str(row[0])):
            linen_type = types[pk]
            collected += _take(
                linen_type, quantity, places[State.IN_SERVICE], places[State.DIRTY], task_id, room
            )
            fresh = _take(
                linen_type, quantity, places[State.CLEAN], places[State.IN_SERVICE], task_id, room
            )
            placed += fresh
            if fresh < quantity and places[State.CLEAN] and places[State.IN_SERVICE]:
                problems.append(f"{quantity - fresh} × {linen_type}")
        row = RoomChange.objects.create(
            establishment_id=establishment_id,
            task_ref=task_id,
            room=room,
            on_date=common.today(establishment_id),
            wanted=sum(wanted.values()),
            placed=placed,
            collected=collected,
            problem=", ".join(problems)[:300],
        )
        common.changed()
    return row


def _take(linen_type, wanted, source, target, task_id, room) -> int:
    """Déplace ce qui est là, au plus la dotation."""
    if source is None or target is None:
        return 0
    quantity = min(wanted, movements.free(linen_type, source))
    if quantity:
        movements.write(
            linen_type,
            kind=Movement.Kind.MOVE,
            quantity=quantity,
            from_place=source,
            to_place=target,
            note=f"Ménage de la chambre {room}",
            gesture_id=uuid5(task_id, target.state),
            source_type=SOURCE,
            source_id=task_id,
        )
    return quantity


def today(establishment_id) -> dict:
    """Pour le tableau : chambres servies aujourd'hui, et celles où il a manqué du linge."""
    rows = RoomChange.objects.filter(
        establishment_id=establishment_id, on_date=common.today(establishment_id)
    ).order_by("room")
    return {
        "automatic": bool(parameters.get(AUTO, establishment_id)),
        "rooms": len(rows),
        "problems": [{"room": row.room, "problem": row.problem} for row in rows if row.problem],
    }
