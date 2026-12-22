"""Disponibilité par nuit et par type, jamais stockée (spécifications du PMS, section 5).

Disponible une nuit = chambres actives du type cette nuit-là (historique des types), moins
celles hors service, moins les réservations actives du type qui occupent la nuit. Une nuit
va de l'arrivée incluse au départ exclu (RG-DIS-02). Une option échue ne compte plus, même
si la tâche qui l'annule n'est pas encore passée (RG-DIS-05).
"""

import datetime

from django.db.models import Q
from django.db.models.functions import Coalesce
from django.utils import timezone

from apps.core.errors_identity import Refused

from ..models import RatePlan, Reservation, Room, RoomBlock, RoomType, RoomTypePeriod
from . import pricing

Status = Reservation.Status
DAY = datetime.timedelta(days=1)


def occupying(now=None):
    """Réservations qui retiennent leurs nuits : confirmées, arrivées, options non échues."""
    now = now or timezone.now()
    return Reservation.objects.filter(
        Q(status__in=[Status.CONFIRMED, Status.CHECKED_IN])
        | Q(status=Status.OPTION, option_expires_at__gt=now)
    )


def room_claims(rows=None):
    """Réservations avec la date depuis laquelle elles retiennent leur chambre."""
    rows = occupying() if rows is None else rows
    return rows.filter(room__isnull=False).annotate(claim=Coalesce("room_from", "arrival"))


def nights(arrival, departure):
    day = arrival
    while day < departure:
        yield day
        day += DAY


def _rooms_of_type(room_type, day):
    """Chambres actives du type cette nuit-là, hors celles hors service."""
    period_rooms = (
        RoomTypePeriod.objects.filter(room_type=room_type, valid_from__lte=day)
        .filter(Q(valid_to__isnull=True) | Q(valid_to__gt=day))
        .values("room_id")
    )
    blocked = (
        RoomBlock.objects.filter(start_date__lte=day)
        .filter(Q(end_date__isnull=True) | Q(end_date__gt=day))
        .values("room_id")
    )
    return Room.objects.filter(pk__in=period_rooms, status=Room.Status.ACTIVE).exclude(
        pk__in=blocked
    )


def nightly(room_type, arrival, departure, *, exclude=None) -> list[dict]:
    """Par nuit : capacité, nuits déjà prises, nombre libre (peut être négatif)."""
    rows = []
    active = occupying().filter(room_type=room_type)
    if exclude is not None:
        active = active.exclude(pk=exclude)
    for day in nights(arrival, departure):
        capacity = _rooms_of_type(room_type, day).count()
        taken = active.filter(arrival__lte=day, departure__gt=day).count()
        rows.append({"date": day, "capacity": capacity, "taken": taken, "free": capacity - taken})
    return rows


def free_rooms(room_type, arrival, departure, *, exclude=None) -> list[Room]:
    """Chambres attribuables sur tout le séjour : du type chaque nuit, libres, en service.

    Inspectées puis propres d'abord ; une chambre sale vient en dernier (RG-HSK-02).
    """
    candidates = None
    for day in nights(arrival, departure):
        ids = set(_rooms_of_type(room_type, day).values_list("pk", flat=True))
        candidates = ids if candidates is None else candidates & ids
    taken = room_claims().filter(claim__lt=departure, departure__gt=arrival)
    if exclude is not None:
        taken = taken.exclude(pk=exclude)
    rooms = Room.objects.filter(pk__in=candidates or []).exclude(pk__in=taken.values("room_id"))
    order = {Room.Cleanliness.INSPECTED: 0, Room.Cleanliness.CLEAN: 1, Room.Cleanliness.DIRTY: 2}
    return sorted(rooms, key=lambda r: (order.get(r.cleanliness, 3), r.number))


def search(*, establishment_id, arrival, departure, adults, children_ages=(), customer_id=None):
    """E66 : par type compatible, chambres libres sur toute la période et prix par plan."""
    if departure <= arrival:
        raise Refused("Au moins une nuit : le départ suit l'arrivée.", code="DATES_INVALIDES")
    children = len(children_ages)
    types = RoomType.objects.filter(
        establishment_id=establishment_id,
        status=RoomType.Status.ACTIVE,
        max_adults__gte=adults,
        max_children__gte=children,
        max_occupancy__gte=adults + children,
    ).order_by("display_order", "code")
    plans = list(
        RatePlan.objects.filter(
            establishment_id=establishment_id, status=RatePlan.Status.ACTIVE
        ).order_by("code")
    )
    results = []
    for room_type in types:
        per_night = nightly(room_type, arrival, departure)
        free = min(row["free"] for row in per_night)
        blocking = next((row["date"] for row in per_night if row["free"] <= 0), None)
        offers = []
        for plan in plans:
            try:
                quoted = pricing.quote(
                    establishment_id=establishment_id,
                    room_type_id=room_type.pk,
                    plan_id=plan.pk,
                    arrival=arrival,
                    departure=departure,
                    adults=adults,
                    children_ages=children_ages,
                    customer_id=customer_id,
                )
            except Refused as error:
                if error.detail.code in ("PLAN_RESERVE",):
                    continue
                offers.append({"plan": plan, "quote": None, "error": str(error.detail)})
                continue
            offers.append({"plan": plan, "quote": quoted, "error": ""})
        results.append(
            {
                "room_type": room_type,
                "free": max(free, 0),
                "blocking_night": blocking,
                "offers": offers,
            }
        )
    return results
