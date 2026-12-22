"""Liste d'attente (spécifications du PMS, 6.9 ; lot P-L9).

Un client s'inscrit quand le type est complet sur ses dates. À chaque libération, les
inscriptions redevenues possibles alertent les personnes qui peuvent réserver ; la chambre
n'est pas retenue : la conversion repasse par tous les contrôles d'une réservation.
"""

from django.db import transaction
from django.utils import timezone

from apps.core.errors_identity import Refused
from apps.core.services import audit, events, notifications

from ..models import RoomType, WaitlistEntry
from . import availability, reservations, rooms

Status = WaitlistEntry.Status


def free(entry) -> int:
    """Chambres libres sur toutes les nuits demandées."""
    rows = availability.nightly(entry.room_type, entry.arrival, entry.departure)
    return max(min(row["free"] for row in rows), 0)


def add(
    *,
    establishment_id,
    customer_id,
    room_type_id,
    arrival,
    departure,
    adults,
    children_ages=(),
    notes="",
) -> WaitlistEntry:
    if departure <= arrival or arrival < rooms.today(establishment_id):
        raise Refused("Dates invalides pour une attente.", code="DATES_INVALIDES")
    entry = WaitlistEntry(
        establishment_id=establishment_id,
        customer=reservations.active_customer(customer_id),
        room_type=RoomType.objects.get(pk=room_type_id, establishment_id=establishment_id),
        arrival=arrival,
        departure=departure,
        adults=adults,
        children_ages=[int(a) for a in children_ages],
        notes=notes.strip()[:300],
    )
    if free(entry):
        raise Refused(
            "Des chambres sont libres sur ces dates : réservez directement.", code="DISPONIBLE"
        )
    with transaction.atomic():
        entry.save()
        audit.record("waitlist.add", entry, after={"type": entry.room_type.code})
        events.emit("waitlist.changed", payload={"entry_id": str(entry.pk)})
    return entry


def waiting(establishment_id):
    """Inscriptions encore utiles, dans l'ordre d'inscription."""
    return (
        WaitlistEntry.objects.filter(
            establishment_id=establishment_id,
            status=Status.WAITING,
            arrival__gte=rooms.today(establishment_id),
        )
        .select_related("customer", "room_type")
        .order_by("created_at")
    )


def scan(establishment_id) -> int:
    """Alerte une fois par libération ; un type redevenu complet pourra alerter à nouveau."""
    alerted = 0
    for entry in waiting(establishment_id):
        available = free(entry) > 0
        if available and entry.alerted_at is None:
            entry.alerted_at = timezone.now()
            notifications.notify_holders(
                "reservation.create",
                establishment_id,
                "waitlist.available",
                type=entry.room_type.code,
                arrival=entry.arrival.isoformat(),
                departure=entry.departure.isoformat(),
            )
            alerted += 1
        elif not available and entry.alerted_at is not None:
            entry.alerted_at = None
        else:
            continue
        entry.save(update_fields=["alerted_at", "updated_at"])
        events.emit("waitlist.changed", payload={"entry_id": str(entry.pk)})
    return alerted


def _waiting(entry_id) -> WaitlistEntry:
    entry = WaitlistEntry.objects.select_for_update().get(pk=entry_id)
    if entry.status != Status.WAITING:
        raise Refused("Cette inscription n'est plus en attente.", code="ATTENTE_FERMEE")
    return entry


def convert(entry_id, *, plan_id, source_id, idempotency_key, **options):
    """Transforme l'inscription en réservation, si la chambre est toujours libre."""
    with transaction.atomic():
        entry = WaitlistEntry.objects.select_for_update().get(pk=entry_id)
        if entry.reservation_id:
            return entry.reservation  # Double clic : la même réservation.
        entry = _waiting(entry_id)
        reservation, _new = reservations.create(
            establishment_id=entry.establishment_id,
            customer_id=entry.customer_id,
            room_type_id=entry.room_type_id,
            plan_id=plan_id,
            source_id=source_id,
            arrival=entry.arrival,
            departure=entry.departure,
            adults=entry.adults,
            children_ages=entry.children_ages,
            notes=entry.notes,
            idempotency_key=idempotency_key,
            **options,
        )
        entry.status, entry.reservation = Status.CONVERTED, reservation
        entry.save()
        audit.record("waitlist.convert", entry, after={"reservation": reservation.number})
        events.emit("waitlist.changed", payload={"entry_id": str(entry.pk)})
    return reservation


def withdraw(entry_id) -> WaitlistEntry:
    with transaction.atomic():
        entry = _waiting(entry_id)
        entry.status = Status.CANCELLED
        entry.save()
        audit.record("waitlist.withdraw", entry, after={"status": entry.status})
        events.emit("waitlist.changed", payload={"entry_id": str(entry.pk)})
    return entry
