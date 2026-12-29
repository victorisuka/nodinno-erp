"""Événements d'un client, pour la relation client (spécifications du CRM, 3.2).

Le titre du dossier porte souvent un nom : il ne sort pas d'ici. Aucun montant non plus.
"""

from zoneinfo import ZoneInfo

from ..models import Booking

Status, TYPES = Booking.Status, Booking.Type.values


def booking_ids(establishment_id):
    return Booking.objects.filter(
        establishment_id=establishment_id, confirmed_at__isnull=False
    ).values_list("pk", flat=True)


def of_booking(booking_id) -> list[dict]:
    row = (
        Booking.objects.select_related("establishment")
        .filter(pk=booking_id, confirmed_at__isnull=False)
        .first()
    )
    if row is None:
        return []
    cancelled = row.status == Status.CANCELLED
    day = row.starts_on
    if cancelled and row.cancelled_at:
        day = row.cancelled_at.astimezone(ZoneInfo(row.establishment.timezone)).date()
    return [
        {
            "kind": "event_cancelled" if cancelled else "event",
            "customer_id": row.customer_id,
            "establishment_id": row.establishment_id,
            "occurred_on": day,
            "starts_on": row.starts_on,
            "ends_on": row.ends_on,
            "reference": row.number,
            "detail": row.type,
            "done": row.status == Status.CLOSED,
            "covers": row.present or row.guaranteed or row.expected,
        }
    ]
