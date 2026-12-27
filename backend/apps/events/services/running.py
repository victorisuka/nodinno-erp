"""Jour J : commencer, suivre l'heure, prolonger, noter les consommations (12.6, E205)."""

import datetime

from django.db import transaction
from django.utils import timezone

from apps.core.errors_identity import Refused
from apps.core.services import audit

from ..models import Booking, LineFamily, Service, SheetItem, Slot
from . import account, common, occupancy, offers, options, quotes, sheets, tabs

Status = Booking.Status
# Au-delà, l'occupation suivante d'une salle ne menace plus l'événement.
AHEAD = datetime.timedelta(days=2)


def start(booking_id, *, expected_version) -> Booking:
    with transaction.atomic():
        booking = common.locked(Booking, booking_id, expected_version)
        if booking.status != Status.CONFIRMED:
            raise Refused("Seul un événement confirmé commence.", code="DEBUT_IMPOSSIBLE")
        if quotes.today(booking.establishment_id) < booking.starts_on:
            raise Refused("L'événement n'est pas encore à sa date.", code="DEBUT_IMPOSSIBLE")
        for quote in booking.quotes.filter(status=quotes.Status.PENDING):
            quotes.unsubmit(quote)
        common.apply(
            booking,
            {"status": Status.RUNNING, "started_at": timezone.now()},
            action="event.start",
        )
    return booking


def extend(booking_id, slot_id, *, expected_version, ends_at) -> Slot:
    """L'événement déborde : la salle se retient plus longtemps si le montage suivant le permet."""
    options.release_due()
    with transaction.atomic():
        booking = common.locked(Booking, booking_id)
        slot = common.locked(Slot, slot_id, expected_version)
        if slot.booking_id != booking.pk:
            raise Slot.DoesNotExist
        if booking.status != Status.RUNNING:
            raise Refused(
                "On prolonge un événement en cours ; avant, changez son créneau.",
                code="PROLONGATION_IMPOSSIBLE",
            )
        ends_at = common.aware(booking.establishment_id, ends_at)
        if not slot.ends_at < ends_at <= slot.ends_at + datetime.timedelta(days=1):
            raise Refused(
                "La nouvelle fin est après l'heure prévue, d'un jour au plus.",
                code="DATES_INVALIDES",
            )
        before, slot.ends_at = slot.ends_at, ends_at
        slot.version += 1
        slot.save()
        occupancy.write(slot)
        occupancy.hold(slot)
        booking.version += 1
        booking.save(update_fields=["version", "updated_at"])
        audit.record(
            "event.slot_extended",
            booking,
            before={"space": slot.space.name, "ends_at": before.isoformat()},
            after={"space": slot.space.name, "ends_at": ends_at.isoformat()},
        )
        sheets.follow_booking(booking)
        common.changed()
    return slot


def services(establishment_id):
    """Prestations à compter le jour J ; l'hôtel facture ses chambres lui-même."""
    rows = offers.of_place(Service, establishment_id)
    return rows.exclude(family=LineFamily.LODGING)


def consume(booking_id, *, service_id, quantity, user_id=None):
    """Consommation notée sur place, au prix habituel : la personne ne voit que la quantité."""
    with transaction.atomic():
        booking = common.locked(Booking, booking_id)
        if booking.status not in (Status.RUNNING, Status.FINISHED):
            raise Refused(
                "Les consommations se notent une fois l'événement commencé.", code="COMPTE_FERME"
            )
        service = services(booking.establishment_id).filter(pk=service_id).first()
        if service is None:
            raise Refused("Prestation inconnue ou archivée.", code="ELEMENT_INCONNU")
        return account.add_supplement(
            booking.pk,
            label=service.label,
            on_date=quotes.today(booking.establishment_id),
            quantity=quantity,
            unit_price=service.unit_price,
            sales_family=service.sales_family,
            cost=service.cost,
            user_id=user_id,
        )


def _next(slot) -> datetime.datetime | None:
    """Début du montage suivant dans la même salle."""
    _, end = occupancy.of_slot(slot)
    ids = [o.space_id for o in slot.occupations.all()]
    rows = occupancy.held(ids, end, end + AHEAD, exclude=slot.pk)
    return next((o.starts_at for o in rows), None)


def board(establishment_id, day) -> list[dict]:
    """Événements du jour, et tous ceux encore en cours : retards, étapes, montage suivant."""
    zone, now = common.zone(establishment_id), timezone.now()
    start = datetime.datetime.combine(day, datetime.time(), tzinfo=zone)
    end = datetime.datetime.combine(day + datetime.timedelta(days=1), datetime.time(), tzinfo=zone)
    rows = Booking.objects.filter(establishment_id=establishment_id)
    today = rows.filter(
        status__in=(Status.CONFIRMED, Status.RUNNING, Status.FINISHED),
        slots__occupations__starts_at__lt=end,
        slots__occupations__ends_at__gt=start,
    )
    # Un événement oublié la veille se termine encore d'ici.
    chosen = set(today.values_list("pk", flat=True)) | set(
        rows.filter(status=Status.RUNNING).values_list("pk", flat=True)
    )
    found = []
    order = rows.filter(pk__in=chosen).order_by("starts_on", "number")
    for booking in order.prefetch_related("supplements"):
        sheet = sheets.current(booking)
        found.append(
            {
                "booking": booking,
                "slots": [_place(slot, booking, now) for slot in _slots(booking)],
                "sheet_number": sheet and sheet.number,
                "stale": sheet is not None and sheets.stale(sheet, booking),
                "waiting": sheets.waiting(booking) if sheet else [],
                "steps": _steps(booking, sheet, now),
                "needs_return": account.needs_return(booking),
                "tab": _tab(booking),
            }
        )
    return found


def _tab(booking) -> dict:
    """Où en est le compte au point de vente, sans aucun montant : l'équipe n'en voit pas."""
    seen = tabs.view(booking)
    return {
        "level": seen["level"] if seen["limit"] is not None else None,
        "open_orders": len(seen["open_orders"]),
    }


def _slots(booking):
    rows = booking.slots.select_related("space").prefetch_related("occupations")
    return rows.order_by("starts_at", "pk")


def _place(slot, booking, now) -> dict:
    after = _next(slot)
    over = booking.status == Status.RUNNING and now > slot.ends_at
    teardown = datetime.timedelta(minutes=slot.teardown_minutes)
    return {
        "slot": slot,
        "over": over,
        "next_at": after,
        # Le démontage, commencé maintenant, mordrait sur le montage suivant.
        "threatened": over and after is not None and now + teardown > after,
    }


def _steps(booking, sheet, now) -> list[dict]:
    if sheet is None:
        return []
    done = {row.key: row for row in booking.steps_done.select_related("done_by")}
    rows = sheet.items.filter(kind=SheetItem.Kind.STEP).exclude(label="")
    return [
        {
            "item": item,
            "done": done.get(item.key),
            "late": item.key not in done and item.starts_at <= now,
        }
        for item in rows.order_by("starts_at", "position")
    ]
