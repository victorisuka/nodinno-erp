"""Créneaux d'un dossier, usage interne et travaux ; disponibilité (8.2 à 8.4)."""

import datetime

from django.db import transaction

from apps.core.errors_identity import Refused
from apps.core.models import Establishment
from apps.core.services import audit, sequences

from ..models import Booking, ListStatus, Resource, ResourceUse, Slot, Space
from . import common, occupancy, options, spaces

LONGEST = datetime.timedelta(days=31)
OPEN = (Booking.Status.REQUEST, Booking.Status.OPTION)
# Un événement confirmé change encore de salle ou d'heure ; un avenant suit dans le devis.
EDITABLE = (*OPEN, Booking.Status.CONFIRMED)


def _space(establishment_id, space_id) -> Space:
    row = spaces.of_place(establishment_id).filter(pk=space_id).first()
    if row is None or row.status == Space.Status.ARCHIVED:
        raise Refused("Espace inconnu ou archivé.", code="ELEMENT_INCONNU")
    return row


def layout_of(space, layout, guests):
    """RG-ESP-02 : la disposition existe et les personnes y tiennent, sans dérogation."""
    found = space.layouts.filter(layout=layout).first()
    if found is None:
        raise Refused(
            f"« {space.name} » n'est pas prévue dans cette disposition.",
            code="DISPOSITION_INCONNUE",
        )
    if guests > found.capacity:
        raise Refused(
            f"« {space.name} » reçoit {found.capacity} personnes dans cette disposition,"
            f" {guests} sont prévues.",
            code="CAPACITE_DEPASSEE",
        )
    return found


def _period(establishment_id, starts_at, ends_at) -> dict:
    starts_at = common.aware(establishment_id, starts_at)
    ends_at = common.aware(establishment_id, ends_at)
    if ends_at <= starts_at:
        raise Refused("Le créneau finit avant de commencer.", code="DATES_INVALIDES")
    if ends_at - starts_at > LONGEST:
        raise Refused("Un créneau dure 31 jours au plus.", code="DATES_INVALIDES")
    place = Establishment.objects.get(pk=establishment_id)
    return {
        "starts_at": starts_at,
        "ends_at": ends_at,
        "business_date": sequences.operating_date(place, starts_at),
    }


def _resources(slot, wanted) -> None:
    quantities = {}
    for row in wanted or ():
        quantities[row["resource_id"]] = quantities.get(row["resource_id"], 0) + row["quantity"]
    kept = set(slot.resources.values_list("resource_id", flat=True))
    known = Resource.objects.filter(
        establishment_id=slot.establishment_id, pk__in=quantities, status=ListStatus.ACTIVE
    ).values_list("pk", flat=True)
    if set(quantities) - set(known) - kept:
        raise Refused("Matériel inconnu ou archivé.", code="ELEMENT_INCONNU")
    slot.resources.all().delete()
    for resource_id, quantity in quantities.items():
        ResourceUse.objects.create(slot=slot, resource_id=resource_id, quantity=quantity)


def _place(slot, booking, second_rank) -> None:
    """Écrit l'occupation, puis bloque si le dossier est en option ou confirmé."""
    occupancy.write(slot)
    if booking.status == Booking.Status.OPTION:
        options.must_be_ahead(slot)
        # Avancé, le créneau commence peut-être avant l'échéance : une option finit avant lui.
        booking.option_until = min(booking.option_until, slot.starts_at)
        occupancy.hold(slot, second_rank=second_rank)
    elif booking.status == Booking.Status.CONFIRMED:  # Vendu : jamais au second rang.
        occupancy.hold(slot)


def _stretch(booking) -> None:
    """Le dossier couvre toujours ses créneaux ; un créneau reste sur son jour de début."""
    days = list(booking.slots.values_list("business_date", flat=True))
    if days:
        booking.starts_on = min(booking.starts_on, *days)
        booking.ends_on = max(booking.ends_on, *days)
    booking.version += 1
    booking.save()


def _told(booking) -> None:
    from . import sheets

    sheets.follow_booking(booking)
    common.changed()


def _summary(slot) -> dict:
    return {
        "space": slot.space.name,
        "starts_at": slot.starts_at.isoformat(),
        "ends_at": slot.ends_at.isoformat(),
        "setup": slot.setup_minutes,
        "teardown": slot.teardown_minutes,
        "layout": slot.layout,
        "guests": slot.guests,
        "blocking": slot.is_blocking,
    }


def _booking(booking_id) -> Booking:
    booking = common.locked(Booking, booking_id)
    if booking.status not in EDITABLE:
        raise common.closed(booking)
    return booking


def _event_values(establishment_id, values) -> dict:
    space = _space(establishment_id, values["space_id"])
    layout = layout_of(space, values["layout"], values["guests"])
    setup, teardown = values.get("setup_minutes"), values.get("teardown_minutes")
    return {
        "space": space,
        "layout": layout.layout,
        "guests": values["guests"],
        "setup_minutes": layout.setup_minutes if setup is None else setup,
        "teardown_minutes": layout.teardown_minutes if teardown is None else teardown,
        **_period(establishment_id, values["starts_at"], values["ends_at"]),
    }


def add(booking_id, *, second_rank=False, resources=(), created_by=None, **values) -> Slot:
    options.release_due()
    with transaction.atomic():
        booking = _booking(booking_id)
        slot = Slot.objects.create(
            establishment_id=booking.establishment_id,
            booking=booking,
            created_by_id=created_by,
            **_event_values(booking.establishment_id, values),
        )
        _resources(slot, resources)
        _place(slot, booking, second_rank)
        _stretch(booking)
        audit.record("event.slot_added", booking, after=_summary(slot))
        _told(booking)
    return slot


def update(slot_id, *, expected_version, second_rank=False, resources=(), **values) -> Slot:
    options.release_due()
    booking_id = Slot.objects.get(pk=slot_id, booking__isnull=False).booking_id
    with transaction.atomic():
        booking = _booking(booking_id)
        slot = common.locked(Slot, slot_id, expected_version)
        before = _summary(slot)
        freed = occupancy.release([slot])
        for field, value in _event_values(slot.establishment_id, values).items():
            setattr(slot, field, value)
        slot.version += 1
        slot.save()
        _resources(slot, resources)
        _place(slot, booking, second_rank)
        _stretch(booking)
        audit.record("event.slot_edited", booking, before=before, after=_summary(slot))
        _told(booking)
        occupancy.promote(freed)
    return slot


def remove(slot_id, *, expected_version) -> None:
    booking_id = Slot.objects.get(pk=slot_id, booking__isnull=False).booking_id
    with transaction.atomic():
        booking = _booking(booking_id)
        slot = common.locked(Slot, slot_id, expected_version)
        if booking.status != Booking.Status.REQUEST and booking.slots.count() == 1:
            raise Refused(
                "Une option garde au moins un créneau : libérez l'option d'abord."
                if booking.status == Booking.Status.OPTION
                else "Un événement confirmé garde au moins un créneau.",
                code="OPTION_SANS_CRENEAU",
            )
        before = _summary(slot)
        freed = occupancy.release([slot])
        slot.delete()
        booking.version += 1
        booking.save()
        audit.record("event.slot_removed", booking, before=before)
        _told(booking)
        occupancy.promote(freed)


# Sans client : usage interne, travaux.


def block(establishment_id, *, space_id, kind, label, starts_at, ends_at, created_by=None) -> Slot:
    if kind not in (Slot.Kind.INTERNAL, Slot.Kind.WORKS):
        raise Refused("Un blocage est un usage interne ou des travaux.", code="BLOCAGE_INVALIDE")
    options.release_due()
    with transaction.atomic():
        slot = Slot.objects.create(
            establishment_id=establishment_id,
            space=_space(establishment_id, space_id),
            kind=kind,
            label=common.needed(label, "Dites pourquoi l'espace est bloqué.", "MOTIF_OBLIGATOIRE"),
            created_by_id=created_by,
            **_period(establishment_id, starts_at, ends_at),
        )
        occupancy.write(slot)
        occupancy.hold(slot)
        audit.record("event_space.block", slot.space, after={**_summary(slot), "why": slot.label})
        common.changed()
    return slot


def unblock(slot_id, *, expected_version) -> None:
    with transaction.atomic():
        slot = common.locked(Slot, slot_id, expected_version)
        if slot.booking_id:
            raise Slot.DoesNotExist
        audit.record(
            "event_space.unblock", slot.space, before={**_summary(slot), "why": slot.label}
        )
        freed = occupancy.release([slot])
        slot.delete()
        common.changed()
        occupancy.promote(freed)


# Lecture : calendrier et disponibilité.


def between(establishment_id, start, end):
    """Créneaux qui touchent la période, sans ceux des dossiers perdus ou annulés."""
    rows = (
        Slot.objects.filter(establishment_id=establishment_id)
        .exclude(booking__status__in=(Booking.Status.LOST, Booking.Status.CANCELLED))
        .filter(occupations__starts_at__lt=end, occupations__ends_at__gt=start)
    )
    return rows.distinct().order_by("starts_at", "pk")


def availability(
    establishment_id,
    *,
    starts_at,
    ends_at,
    layout="",
    guests=0,
    setup_minutes=None,
    teardown_minutes=None,
    slot_id=None,
) -> dict:
    """Ce que chaque espace permet sur ce créneau, avec les solutions de rechange (8.3)."""
    period = _period(establishment_id, starts_at, ends_at)
    starts_at, ends_at = period["starts_at"], period["ends_at"]
    rows = []
    found = (
        spaces.of_place(establishment_id)
        .exclude(status=Space.Status.ARCHIVED)
        .prefetch_related("layouts", "parts__simple")
        .order_by("code")
    )
    for space in found:
        match = next((x for x in space.layouts.all() if x.layout == layout), None)
        default = (match.setup_minutes, match.teardown_minutes) if match else (0, 0)
        setup = default[0] if setup_minutes is None else setup_minutes
        teardown = default[1] if teardown_minutes is None else teardown_minutes
        start, end = occupancy.window(starts_at, ends_at, setup, teardown)
        ids = spaces.simple_ids(space)
        conflicts = {o.slot_id: o for o in occupancy.held(ids, start, end, exclude=slot_id)}
        if not spaces.usable(space):
            state = "indisponible"
        elif layout and match is None:
            state = "sans_disposition"
        elif match and guests > match.capacity:
            state = "trop_petit"
        elif conflicts:
            state = "occupe"
        else:
            state = "libre"
        rows.append(
            {
                "space": space,
                "state": state,
                "capacity": match.capacity if match else None,
                "setup_minutes": setup,
                "teardown_minutes": teardown,
                "conflicts": [
                    {
                        "label": occupancy.name_of(o.slot),
                        "kind": o.slot.kind,
                        "starts_at": o.starts_at,
                        "ends_at": o.ends_at,
                    }
                    for o in conflicts.values()
                ],
                "nearest": [
                    {"starts_at": a, "ends_at": b}
                    for a, b in (
                        occupancy.nearest(ids, starts_at, ends_at, setup, teardown, exclude=slot_id)
                        if state == "occupe"
                        else ()
                    )
                ],
                "warnings": warnings(space, starts_at, ends_at),
            }
        )
    # Le matériel sort aussi pendant le montage, quand sa durée est donnée.
    start, end = occupancy.window(starts_at, ends_at, setup_minutes or 0, teardown_minutes or 0)
    return {"spaces": rows, "resources": _left(establishment_id, start, end, slot_id)}


def _left(establishment_id, starts_at, ends_at, slot_id) -> list[dict]:
    rows = Resource.objects.filter(establishment_id=establishment_id, status=ListStatus.ACTIVE)
    return [
        {
            "id": r.pk,
            "name": r.name,
            "quantity": r.quantity,
            "left": max(r.quantity - occupancy.peak(r, starts_at, ends_at, exclude=slot_id), 0),
        }
        for r in rows.order_by("name")
    ]


def warnings(space, starts_at, ends_at) -> list[str]:
    """Horaires de l'espace : une information, l'établissement reste juge."""
    zone = common.zone(space.establishment_id)
    start, end = starts_at.astimezone(zone), ends_at.astimezone(zone)
    found = []
    if space.opens_at and space.closes_at and space.opens_at != space.closes_at:
        opening = start.replace(
            hour=space.opens_at.hour, minute=space.opens_at.minute, second=0, microsecond=0
        )
        if start < opening:  # Avant l'ouverture, on est peut-être encore dans la veille.
            opening -= datetime.timedelta(days=1)
        closing = opening.replace(hour=space.closes_at.hour, minute=space.closes_at.minute)
        if closing <= opening:
            closing += datetime.timedelta(days=1)
        if end - start < datetime.timedelta(days=1) and not opening <= start < end <= closing:
            found.append("hors_horaires")
    if space.quiet_from:
        quiet = start.replace(
            hour=space.quiet_from.hour, minute=space.quiet_from.minute, second=0, microsecond=0
        )
        # Une limite à 1 h du matin est celle de la nuit qui suit.
        if quiet <= start:
            quiet += datetime.timedelta(days=1)
        if end > quiet:
            found.append("bruit")
    return found
