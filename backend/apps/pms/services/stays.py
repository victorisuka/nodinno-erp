"""Séjour : arrivée, changement de chambre, prolongation, départ (spécifications, section 7).

Le séjour naît à l'arrivée et vit jusqu'au départ. Il garde chaque chambre avec ses dates :
on sait toujours où le client a dormi (RG-SEJ-04). La facture du séjour vient au lot P-L6 :
ici, le départ libère la chambre et la passe à l'état sale (RG-SEJ-05).
"""

import datetime
from zoneinfo import ZoneInfo

from django.db import transaction
from django.utils import timezone

from apps.core.errors_identity import Refused
from apps.core.services import audit, events, parameters
from apps.socle.services import customers

from ..models import Occupant, Reservation, Room, Stay, StayRoom
from . import agencies, availability, credit, folios, reservations, rooms, vigilance

Status = Reservation.Status
DAY = datetime.timedelta(days=1)


def local_date(establishment) -> datetime.date:
    """Jour du calendrier à l'hôtel : un départ à 2 h a bien consommé la nuit écoulée."""
    return timezone.localtime(timezone.now(), ZoneInfo(establishment.timezone or "UTC")).date()


def _stay(reservation_id) -> Reservation:
    reservation = Reservation.objects.select_for_update().get(pk=reservation_id)
    if reservation.status != Status.CHECKED_IN:
        raise Refused("Ce client n'est pas installé.", code="SEJOUR_INACTIF")
    return reservation


def _room(reservation, room_id) -> Room:
    room = Room.objects.select_for_update().get(
        pk=room_id, establishment_id=reservation.establishment_id
    )
    other = (
        Reservation.objects.filter(status=Status.CHECKED_IN, room=room)
        .exclude(pk=reservation.pk)
        .first()
    )
    if other is not None:
        raise Refused(
            f"La chambre {room.number} est occupée (séjour {other.number}).",
            code="CHAMBRE_OCCUPEE",
        )
    return room


def _free(reservation, room, room_type, start, end) -> None:
    free = availability.free_rooms(room_type, start, end, exclude=reservation.pk)
    if room.pk not in {r.pk for r in free}:
        raise Refused(
            f"La chambre {room.number} n'est pas libre (ou pas de ce type) sur ces nuits.",
            code="CHAMBRE_INDISPONIBLE",
        )


def _current(stay) -> StayRoom:
    return stay.rooms.order_by("-start").first()


def _publish(kind, reservation, **extra):
    reservations.publish(kind, reservation, room=reservation.room.number, **extra)


def check_in(
    reservation_id,
    *,
    room_id=None,
    accept_dirty=False,
    occupant_ids=(),
    user_id=None,
    accept_over_limit=False,
    may_exceed=False,
    credit_reason="",
):
    """Workflow 12.2 : chambre libre et active, identité vérifiée, séjour ouvert."""
    with transaction.atomic():
        reservation = Reservation.objects.select_for_update().get(pk=reservation_id)
        if reservation.status != Status.CONFIRMED:
            raise Refused(
                "Seule une réservation confirmée peut arriver (confirmez d'abord une option).",
                code="ARRIVEE_IMPOSSIBLE",
            )
        eid = reservation.establishment_id
        today = rooms.today(eid)
        if reservation.arrival > today:
            raise Refused(
                f"L'arrivée est prévue le {reservation.arrival:%d/%m/%Y}.",
                code="ARRIVEE_HORS_DATE",
            )
        if reservation.arrival < today:
            raise Refused(
                f"L'arrivée était prévue le {reservation.arrival:%d/%m/%Y} : modifiez les dates "
                "ou déclarez la non-présentation.",
                code="ARRIVEE_HORS_DATE",
            )
        vigilance.check_arrival(reservation, occupant_ids)
        if parameters.get("pms.identity_required", establishment_id=eid) and not (
            customers.has_identity(reservation.customer_id)
        ):
            raise Refused(
                "Enregistrez d'abord une pièce d'identité du client (fiche client).",
                code="IDENTITE_MANQUANTE",
            )
        room_id = room_id or reservation.room_id
        if not room_id:
            raise Refused("Attribuez une chambre.", code="CHAMBRE_OBLIGATOIRE")
        room = _room(reservation, room_id)
        _free(reservation, room, reservation.room_type, reservation.arrival, reservation.departure)
        if room.cleanliness == Room.Cleanliness.DIRTY and not accept_dirty:
            raise Refused(
                f"La chambre {room.number} est sale : confirmez pour l'attribuer quand même.",
                code="CHAMBRE_SALE",
            )
        credit.check(
            credit.debtor(reservation),
            target=reservation,
            extra=max(reservation.total - reservations.deposit_paid(reservation), 0),
            currency=reservation.currency,
            accept=accept_over_limit,
            may_exceed=may_exceed,
            reason=credit_reason,
        )
        before = reservation.room.number if reservation.room_id else None
        reservation.room, reservation.room_from = room, None
        reservation.status = Status.CHECKED_IN
        reservation.version += 1
        reservations.save(reservation)
        stay = Stay.objects.create(
            establishment_id=eid,
            reservation=reservation,
            checked_in_at=timezone.now(),
            checked_in_by_id=user_id,
        )
        StayRoom.objects.create(
            stay=stay, room=room, start=reservation.arrival, end=reservation.departure
        )
        Occupant.objects.create(stay=stay, customer_id=reservation.customer_id, primary=True)
        folios.open_for_stay(stay)
        for customer_id in dict.fromkeys(occupant_ids):
            if str(customer_id) != str(reservation.customer_id):
                Occupant.objects.create(stay=stay, customer=customers.resolve(customer_id))
        audit.record(
            "stay.check_in",
            reservation,
            before={"room": before},
            after={"room": room.number, "occupants": stay.occupants.count()},
        )
        _publish("stay.opened", reservation)
    return reservation


def change_room(
    reservation_id, *, room_id, reason, charge_difference=False, preview=False, may_overbook=False
) -> dict:
    """Workflow 12.3 : motif, chambre libre sur les nuits restantes, historique gardé.

    Vers un autre type, le prix des nuits restantes n'est recalculé que si le surclassement
    est facturé ; sinon l'amélioration est offerte au prix d'origine.
    """
    reason = (reason or "").strip()
    if not reason:
        raise Refused("Le motif est obligatoire.", code="MOTIF_OBLIGATOIRE")
    with transaction.atomic():
        reservation = _stay(reservation_id)
        today = rooms.today(reservation.establishment_id)
        if today >= reservation.departure:
            raise Refused("Il ne reste aucune nuit à passer.", code="SEJOUR_TERMINE")
        since = max(today, reservation.arrival)
        if str(room_id) == str(reservation.room_id):
            raise Refused("Le client est déjà dans cette chambre.", code="MEME_CHAMBRE")
        room = _room(reservation, room_id)
        new_type = rooms.type_on(room, since) or room.room_type
        old_total, old_room = reservation.total, reservation.room
        if new_type.pk != reservation.room_type_id:
            reservation.room_type = new_type
            reservations.check_availability(reservation, may_overbook=may_overbook, since=since)
            if charge_difference:
                reservation.agreed_price = None  # Négocié pour l'ancien type.
                quote = reservations.quote_nights(reservation, since, reservation.departure)
                reservations.drop_nights(reservation, since)
                reservations.add_nights(reservation, quote)
        _free(reservation, room, new_type, since, reservation.departure)
        result = {
            "old_total": old_total,
            "new_total": reservation.total,
            "currency": reservation.currency,
        }
        if preview:
            transaction.set_rollback(True)
            return result
        stay = reservation.stay
        current = _current(stay)
        if current.start >= since:
            # Changement le jour même de l'entrée dans la chambre : aucune nuit n'y est passée.
            current.room, current.reason = room, reason
            current.save()
        else:
            current.end = since
            current.save()
            StayRoom.objects.create(
                stay=stay, room=room, start=since, end=reservation.departure, reason=reason
            )
        reservation.room, reservation.room_from = room, since
        reservation.version += 1
        reservations.save(reservation)
        rooms.set_cleanliness(old_room, Room.Cleanliness.DIRTY, reason="Changement de chambre")
        audit.record(
            "stay.change_room",
            reservation,
            before={"room": old_room.number, "total": str(old_total)},
            after={"room": room.number, "total": str(reservation.total), "reason": reason},
        )
        _publish("stay.room_changed", reservation, previous_room=old_room.number, reason=reason)
        result["reservation"] = reservation
    return result


def change_departure(reservation_id, *, departure, preview=False, may_overbook=False) -> dict:
    """Prolongation ou départ anticipé (7.4) : seules les nuits concernées changent de prix."""
    with transaction.atomic():
        reservation = _stay(reservation_id)
        today = rooms.today(reservation.establishment_id)
        old_departure, old_total = reservation.departure, reservation.total
        if departure == old_departure:
            raise Refused("Le départ est déjà à cette date.", code="DATES_INVALIDES")
        if departure > old_departure:
            reservation.departure = departure
            reservations.check_availability(
                reservation, may_overbook=may_overbook, since=old_departure
            )
            try:
                _free(
                    reservation, reservation.room, reservation.room_type, old_departure, departure
                )
            except Refused:
                raise Refused(
                    f"La chambre {reservation.room.number} n'est pas libre sur les nuits "
                    "ajoutées : changez d'abord de chambre.",
                    code="CHAMBRE_INDISPONIBLE",
                ) from None
            reservations.add_nights(
                reservation, reservations.quote_nights(reservation, old_departure, departure)
            )
        else:
            if departure <= today or departure <= reservation.arrival:
                raise Refused(
                    "Pour partir aujourd'hui, enregistrez le départ.", code="DATES_INVALIDES"
                )
            reservation.departure = departure
            reservations.drop_nights(reservation, departure)
        result = {
            "old_total": old_total,
            "new_total": reservation.total,
            "currency": reservation.currency,
        }
        if preview:
            transaction.set_rollback(True)
            return result
        reservation.version += 1
        reservations.save(reservation)
        current = _current(reservation.stay)
        current.end = departure
        current.save()
        audit.record(
            "stay.change_departure",
            reservation,
            before={"departure": str(old_departure), "total": str(old_total)},
            after={"departure": str(departure), "total": str(reservation.total)},
        )
        reservations.publish("reservation.modified", reservation)
        result["reservation"] = reservation
    return result


def check_out(
    reservation_id, *, held, user_id=None, allow_unpaid=False, may_allow=False, reason=""
) -> Reservation:
    """Départ (7.5, workflow 12.4) : nuits non consommées retirées, nuitées postées, solde
    nul (sauf départ non soldé autorisé), chaque folio facturé par le Socle, chambre sale.
    """
    with transaction.atomic():
        reservation = _stay(reservation_id)
        day = local_date(reservation.establishment)
        if day > reservation.departure:
            raise Refused(
                f"Le départ était prévu le {reservation.departure:%d/%m/%Y} : prolongez "
                "d'abord le séjour.",
                code="DEPART_DEPASSE",
            )
        planned = reservation.departure
        departure = max(day, reservation.arrival + DAY)
        stay = reservation.stay
        current = _current(stay)
        if departure < planned:
            reservation.departure = departure
            reservations.drop_nights(reservation, departure)
            if current.start >= departure:
                current.delete()
                current = _current(stay)
            current.end = departure
            current.save()
        folios.post_nights(stay, reservation.departure)
        folios.settle_for_departure(
            stay, held=held, allow_unpaid=allow_unpaid, may_allow=may_allow, reason=reason
        )
        reservation.status = Status.CHECKED_OUT
        reservation.version += 1
        reservation.save()
        stay.checked_out_at, stay.checked_out_by_id = timezone.now(), user_id
        stay.save()
        room = reservation.room
        rooms.set_cleanliness(room, Room.Cleanliness.DIRTY, reason="Départ")
        audit.record(
            "stay.check_out",
            reservation,
            after={
                "departure": str(reservation.departure),
                "early": reservation.departure < planned,
                "total": str(reservation.total),
            },
        )
        _publish("stay.closed", reservation, early=reservation.departure < planned)
        agencies.sync(reservation)
        events.emit("room.changed", payload={"room_id": str(room.pk)})
    return reservation


def day_lists(establishment_id) -> dict:
    """Listes du jour (7.6) : arrivées, départs, clients présents, non présentés."""
    today = rooms.today(establishment_id)
    base = (
        Reservation.objects.filter(establishment_id=establishment_id)
        .select_related("customer", "room_type", "room", "plan", "source")
        .order_by("room__number", "number")
    )
    return {
        "date": today,
        "arrivals": list(base.filter(status__in=[Status.OPTION, Status.CONFIRMED], arrival=today)),
        "departures": list(base.filter(status=Status.CHECKED_IN, departure__lte=today)),
        "in_house": list(base.filter(status=Status.CHECKED_IN)),
        "no_shows": list(base.filter(status=Status.CONFIRMED, arrival__lt=today)),
    }
