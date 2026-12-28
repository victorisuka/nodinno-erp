"""Prévisions et réalisé offerts aux autres modules : arrivées, départs, chambres faites.

Des nombres par jour, jamais un nom ni une réservation.
"""

import datetime

from django.db.models import Count, Q

from ..models import HousekeepingTask, Reservation
from . import availability

Status = Reservation.Status
DAY = datetime.timedelta(days=1)


def movements(establishment_id, first, last) -> dict:
    """{jour: {arrivals, departures, stayovers}}, réservations confirmées et options en cours."""
    rows = Reservation.objects.filter(
        Q(pk__in=availability.occupying().values("pk")) | Q(status=Status.CHECKED_OUT),
        establishment_id=establishment_id,
        arrival__lte=last,
        departure__gte=first,
    )
    days = [first + n * DAY for n in range((last - first).days + 1)]
    found = {day: {"arrivals": 0, "departures": 0, "stayovers": 0} for day in days}
    for arrival, departure in rows.values_list("arrival", "departure"):
        for day in days:
            if day == arrival:
                found[day]["arrivals"] += 1
            elif day == departure:
                found[day]["departures"] += 1
            elif arrival < day < departure:
                found[day]["stayovers"] += 1
    return found


def cleaned(establishment_id, first, last) -> dict:
    """Chambres terminées, par nature : « depart », « recouche »…"""
    rows = HousekeepingTask.objects.filter(
        establishment_id=establishment_id,
        status=HousekeepingTask.Status.DONE,
        day__range=(first, last),
    )
    return dict(rows.values_list("reason").annotate(count=Count("pk")))
