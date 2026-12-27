"""Contingent de chambres pour un autre module (Événements, 10.3 ; décision 0089).

Un contingent est un groupe ordinaire avec une date de libération. L'hôtel accorde ce qui est
libre, au prix négocié ; il complète les noms dans la liste des occupants. À la date dite, les
chambres sans nom reviennent à la vente, sans pénalité. Le demandeur ne connaît que sa clé
(`holder`) : il demande, suit et libère ici, sans jamais toucher à une réservation.
"""

import uuid
from collections import Counter

from django.db import transaction

from apps.core.errors_identity import Refused
from apps.core.services import audit, domain_events, sequences

from ..models import BookingSource, RatePlan, Reservation, ReservationGroup, RoomType
from . import availability, credit, groups, reservations, rooms

Status = Reservation.Status
OPEN = (Status.OPTION, Status.CONFIRMED)
HELD = (*OPEN, Status.CHECKED_IN, Status.CHECKED_OUT)
SOURCE = ("EVENEMENT", "Événement")
RELEASED = "reservation_group.released"


class _Nothing(Exception):
    """Aucune chambre libre : le groupe, encore vide, ne se crée pas."""


def choices(establishment_id) -> dict:
    """Types et plans que l'hôtel propose à une négociation."""
    return {
        "types": list(
            RoomType.objects.filter(
                establishment_id=establishment_id, status=RoomType.Status.ACTIVE
            ).order_by("display_order", "code")
        ),
        "plans": list(
            RatePlan.objects.filter(
                establishment_id=establishment_id,
                status=RatePlan.Status.ACTIVE,
                audience=RatePlan.Audience.ALL,
            ).order_by("code")
        ),
    }


def check_release(establishment_id, release_on, arrivals) -> None:
    if release_on <= rooms.clock_day(establishment_id):
        raise Refused("La date de libération est après aujourd'hui.", code="LIBERATION_INVALIDE")
    if release_on > min(arrivals):
        raise Refused(
            "La date de libération est au plus tard le jour de la première arrivée.",
            code="LIBERATION_INVALIDE",
        )


def _source() -> BookingSource:
    code, name = SOURCE
    source, _ = BookingSource.objects.get_or_create(
        code=code, defaults={"name": name, "category": BookingSource.Category.DIRECT}
    )
    return source


def _groups(holder):
    return ReservationGroup.objects.filter(holder=holder)


def _current(holder) -> ReservationGroup | None:
    """Le groupe où ajouter : il a encore une chambre et sa libération n'est pas passée."""
    found = (
        _groups(holder)
        .filter(reservations__status__in=(*OPEN, Status.CHECKED_IN))
        .select_for_update(of=("self",))
        .order_by("-created_at")
    )
    return next((g for g in found if groups.awaits(g)), None)


def request(*, establishment_id, holder, name, leader_id, billing, release_on, lines) -> list[dict]:
    """Accorde ce qui est libre et le dit ligne par ligne : [{granted, reason}].

    `lines` : [{room_type_id, plan_id, arrival, departure, rooms, adults, price}]. L'appelant
    tient sa propre demande sous verrou : c'est elle qui empêche un double envoi.
    """
    check_release(establishment_id, release_on, [line["arrival"] for line in lines])
    leader = reservations.active_customer(leader_id)
    answers = []
    try:
        with transaction.atomic():
            group = _current(holder)  # Le groupe avant les types, comme un ajout de la réception.
            # Dans un ordre fixe : deux contingents ne se bloquent pas l'un l'autre.
            list(
                RoomType.objects.select_for_update()
                .filter(pk__in={line["room_type_id"] for line in lines})
                .order_by("pk")
            )
            known = list(group.reservations.filter(status__in=OPEN)) if group else []
            if group is None:
                number, _value, _period = sequences.take(establishment_id, "reservation_group")
                group = ReservationGroup.objects.create(
                    establishment_id=establishment_id,
                    number=number,
                    name=name[:150],
                    leader=leader,
                    billing=billing,
                    release_on=release_on,
                    holder=holder,
                    idempotency_key=f"contingent:{uuid.uuid4()}",
                )
            made = []
            for line in lines:
                booked, reason = _grant(group, line, groups.MAX_ROOMS - len(known) - len(made))
                made += booked
                answers.append({"granted": len(booked), "reason": reason})
            if not made:
                raise _Nothing
            credit.check(
                credit.debtor(made[0]),
                target=group,
                extra=sum(r.total for r in [*known, *made]),
                currency=made[0].currency,
            )
            audit.record(
                "group.allotment",
                group,
                before={"rooms": len(known)},
                after={
                    "number": group.number,
                    "holder": holder,
                    "rooms": len(known) + len(made),
                    "release_on": str(group.release_on),
                },
            )
    except _Nothing:
        pass
    return answers


def _grant(group, line, places) -> tuple[list, str]:
    """Chambres accordées sur une ligne, et pourquoi il en manque."""
    wanted = line["rooms"]
    try:
        room_type = RoomType.objects.get(
            pk=line["room_type_id"], establishment_id=group.establishment_id
        )
    except RoomType.DoesNotExist:
        return [], "Ce type de chambre n'existe plus."
    per_night = availability.nightly(room_type, line["arrival"], line["departure"])
    free = max(min(row["free"] for row in per_night), 0)
    count = min(wanted, free, max(places, 0))
    if not count:
        return [], _missing(per_night, wanted, free)
    try:
        with transaction.atomic():
            made = groups._book(
                group,
                [{**line, "rooms": count}],
                key=f"contingent:{group.pk}:{uuid.uuid4().hex}",
                source_id=_source().pk,
                arrival=line["arrival"],
                departure=line["departure"],
                agreed_price=line["price"],
                awaiting_name=True,
            )
    except Refused as error:
        return [], str(error.detail)
    except RatePlan.DoesNotExist:
        return [], "Ce plan tarifaire n'existe plus."
    return made, "" if count == wanted else _missing(per_night, wanted, free)


def _missing(per_night, wanted, free) -> str:
    if free >= wanted:
        return f"Un groupe compte au plus {groups.MAX_ROOMS} chambres."
    short = [f"{row['date']:%d/%m/%Y}" for row in per_night if row["free"] < wanted]
    return (
        f"{free} chambre(s) libre(s) pour {wanted} demandée(s) :"
        f" il en manque le {', '.join(short[:5])}."
    )


def situation(holder) -> dict:
    """Où en est le contingent : rien n'est copié chez le demandeur, tout se relit ici."""
    found = list(_groups(holder).order_by("created_at"))
    rows = (
        Reservation.objects.filter(group__in=found)
        .select_related("room_type")
        .order_by("arrival", "room_type__display_order", "room_type__code", "departure")
    )
    lines = {}
    for row in rows:
        key = (row.room_type_id, row.arrival, row.departure)
        line = lines.setdefault(
            key,
            {
                "room_type_id": row.room_type_id,
                "room_type": row.room_type.name,
                "arrival": row.arrival,
                "departure": row.departure,
                "held": 0,
                "named": 0,
                "arrived": 0,
                "freed": 0,
            },
        )
        if row.status not in HELD:
            line["freed"] += 1
            continue
        arrived = row.status in (Status.CHECKED_IN, Status.CHECKED_OUT)
        line["held"] += 1
        line["arrived"] += arrived
        line["named"] += arrived or not row.awaiting_name
    for line in lines.values():
        line["unnamed"] = line["held"] - line["named"]
    return {
        "groups": [{"id": g.pk, "number": g.number, "release_on": g.release_on} for g in found],
        "lines": list(lines.values()),
        "unnamed": sum(line["unnamed"] for line in lines.values()),
    }


def postpone(holder, release_on) -> None:
    """Avance ou recule la libération, tant qu'elle n'est pas passée."""
    with transaction.atomic():
        for group in _groups(holder).select_for_update().order_by("pk"):
            waiting = group.reservations.filter(awaiting_name=True, status__in=OPEN)
            arrivals = list(waiting.values_list("arrival", flat=True))
            if not arrivals or group.release_on == release_on:
                continue
            check_release(group.establishment_id, release_on, arrivals)
            before, group.release_on = group.release_on, release_on
            group.save(update_fields=["release_on", "updated_at"])
            audit.record(
                "group.release_date",
                group,
                before={"release_on": str(before)},
                after={"release_on": str(release_on)},
            )


def release(holder, *, reason, everything=False) -> int:
    """Rend à la vente les chambres sans nom ; `everything` : toutes celles à venir.

    Sans pénalité de l'hôtel : le demandeur applique la sienne.
    """
    return sum(
        _release(group, reason, everything=everything, automatic=False)
        for group in _groups(holder).order_by("pk")
    )


def _release(group, reason, *, everything, automatic) -> int:
    with transaction.atomic():
        group = ReservationGroup.objects.select_for_update().get(pk=group.pk)
        rows = group.reservations.filter(status__in=OPEN)
        if not everything:
            rows = rows.filter(awaiting_name=True)
        freed = Counter()
        for row in rows.order_by("number"):
            reservations.cancel(row.pk, reason=reason, held=None, waive=True, may_waive=True)
            freed[(str(row.room_type_id), row.arrival.isoformat(), row.departure.isoformat())] += 1
        count = sum(freed.values())
        if count:
            audit.record("group.release", group, after={"rooms": count, "reason": reason})
            domain_events.publish(
                RELEASED,
                {
                    "group_id": str(group.pk),
                    "number": group.number,
                    "establishment_id": str(group.establishment_id),
                    "holder": group.holder,
                    "automatic": automatic,
                    "rooms": count,
                    "lines": [
                        {"room_type_id": kind, "arrival": first, "departure": last, "rooms": n}
                        for (kind, first, last), n in sorted(freed.items())
                    ],
                },
                producer="pms",
            )
    return count


def release_due() -> int:
    """Chaque minute : la date venue, les chambres sans nom reviennent à la vente."""
    waiting = ReservationGroup.objects.filter(
        release_on__isnull=False,
        reservations__awaiting_name=True,
        reservations__status__in=OPEN,
    ).distinct()
    return sum(
        _release(group, "Date de libération atteinte", everything=False, automatic=True)
        for group in waiting.order_by("pk")
        if not groups.awaits(group)
    )
