"""Planning des chambres (spécifications du PMS, 5.3, écran E67 ; lot P-L4).

Chambres en lignes, nuits en colonnes. Tout est chargé en quelques requêtes puis assemblé
en mémoire : le planning doit rester fluide avec 100 chambres sur 4 semaines (section 16).
"""

import datetime
from collections import defaultdict

from django.db.models import Q
from django.utils import timezone

from apps.core.errors_identity import Refused

from ..models import Reservation, Room, RoomBlock, RoomType, RoomTypePeriod, StayRoom
from .availability import nights

Status = Reservation.Status
DAY = datetime.timedelta(days=1)
MAX_DAYS = 62
# Réservations montrées : celles qui retiennent leurs nuits, et les séjours terminés.
SHOWN = (Status.OPTION, Status.CONFIRMED, Status.CHECKED_IN, Status.CHECKED_OUT)


def _covers(row, day, start="valid_from", end="valid_to"):
    first, last = getattr(row, start), getattr(row, end)
    return first <= day and (last is None or last > day)


def board(establishment_id, start: datetime.date, days: int) -> dict:
    if not 1 <= days <= MAX_DAYS:
        raise Refused(f"Le planning couvre de 1 à {MAX_DAYS} nuits.", code="PERIODE_INVALIDE")
    end = start + days * DAY
    now = timezone.now()
    types = {
        t.pk: t
        for t in RoomType.objects.filter(establishment_id=establishment_id).order_by(
            "display_order", "code"
        )
    }
    rooms = list(Room.objects.filter(establishment_id=establishment_id, status=Room.Status.ACTIVE))
    periods = defaultdict(list)
    for period in RoomTypePeriod.objects.filter(room__in=rooms, valid_from__lt=end).filter(
        Q(valid_to__isnull=True) | Q(valid_to__gt=start)
    ):
        periods[period.room_id].append(period)
    blocks = list(
        RoomBlock.objects.filter(room__in=rooms, start_date__lt=end).filter(
            Q(end_date__isnull=True) | Q(end_date__gt=start)
        )
    )
    reservations = list(
        Reservation.objects.filter(
            establishment_id=establishment_id,
            status__in=SHOWN,
            arrival__lt=end,
            departure__gt=start,
        )
        .exclude(status=Status.OPTION, option_expires_at__lte=now)
        .select_related("customer", "room_type")
        .order_by("arrival", "number")
    )

    segments = defaultdict(list)
    for segment in (
        StayRoom.objects.filter(stay__reservation__in=reservations, start__lt=end, end__gt=start)
        .select_related("stay")
        .order_by("start")
    ):
        segments[segment.stay.reservation_id].append(segment)

    def type_of(room, day):
        found = next((p for p in periods[room.pk] if _covers(p, day)), None)
        return found.room_type_id if found else room.room_type_id

    order = list(types)
    rooms.sort(
        key=lambda r: (
            order.index(type_of(r, start)) if type_of(r, start) in types else 99,
            r.number,
        )
    )

    # Libres par type et par nuit : chambres du type en service, moins les nuits retenues.
    free = {pk: [] for pk in types}
    holding = [r for r in reservations if r.status != Status.CHECKED_OUT]
    for day in nights(start, end):
        blocked = {b.room_id for b in blocks if _covers(b, day, "start_date", "end_date")}
        capacity = defaultdict(int)
        for room in rooms:
            if room.pk not in blocked:
                capacity[type_of(room, day)] += 1
        taken = defaultdict(int)
        for r in holding:
            if r.arrival <= day < r.departure:
                taken[r.room_type_id] += 1
        for pk in types:
            free[pk].append(capacity[pk] - taken[pk])

    return {
        "start": start,
        "days": days,
        "types": [
            {"id": t.pk, "code": t.code, "name": t.name, "free": free[t.pk]}
            for t in types.values()
            if t.status == RoomType.Status.ACTIVE or any(free[t.pk])
        ],
        "rooms": [
            {
                "id": room.pk,
                "number": room.number,
                "floor": room.floor,
                "room_type_id": type_of(room, start),
                "cleanliness": room.cleanliness,
            }
            for room in rooms
        ],
        "blocks": [
            {
                "id": b.pk,
                "room_id": b.room_id,
                "start": b.start_date,
                "end": b.end_date,
                "reason": b.reason,
            }
            for b in blocks
        ],
        "reservations": [bar for r in reservations for bar in _bars(r, segments.get(r.pk))],
    }


def _bars(reservation, segments):
    """Une barre par réservation ; un séjour en a une par chambre occupée (RG-SEJ-04)."""
    base = {
        "id": reservation.pk,
        "number": reservation.number,
        "room_type_id": reservation.room_type_id,
        "status": reservation.status,
        "customer_name": reservation.customer.display_name,
        "persons": reservation.adults + len(reservation.children_ages or []),
        "overbooked": reservation.overbooked,
        "version": reservation.version,
    }
    if not segments:
        return [
            {
                **base,
                "room_id": reservation.room_id,
                "arrival": reservation.arrival,
                "departure": reservation.departure,
            }
        ]
    return [
        {**base, "room_id": s.room_id, "arrival": s.start, "departure": s.end} for s in segments
    ]
