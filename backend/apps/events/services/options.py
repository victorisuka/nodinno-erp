"""Options : prendre, prolonger, libérer, alerter (RG-ESP-03 ; 8.2)."""

import datetime

from django.db import transaction
from django.utils import timezone

from apps.core.errors_identity import Refused
from apps.core.services import audit, parameters

from ..models import Booking
from . import common, occupancy

Status = Booking.Status
DAYS = "events.option_days"
# Le commercial est prévenu la veille.
NOTICE = datetime.timedelta(hours=24)


def must_be_ahead(slot) -> None:
    if slot.starts_at <= timezone.now():
        raise Refused("On ne pose pas d'option sur un créneau passé.", code="DATE_PASSEE")


def default_until(booking) -> datetime.datetime:
    """Durée réglée, sans dépasser le début du premier créneau."""
    days = parameters.get(DAYS, booking.establishment_id)
    end = timezone.now() + datetime.timedelta(days=days)
    first = booking.slots.order_by("starts_at").first()
    return min(end, first.starts_at) if first else end


def _deadline(booking, until, first):
    if until is None:
        return default_until(booking)
    until = common.aware(booking.establishment_id, until)
    if until <= timezone.now():
        raise Refused("L'échéance de l'option est déjà passée.", code="OPTION_ECHUE")
    if until > first.starts_at:
        raise Refused("Une option finit avant le début du créneau.", code="DATES_INVALIDES")
    return until


def take(booking_id, *, expected_version, until=None, second_rank=False) -> Booking:
    """Bloque tous les créneaux du dossier, ou se met derrière si on l'accepte."""
    release_due()
    with transaction.atomic():
        booking = common.locked(Booking, booking_id, expected_version)
        if booking.status != Status.REQUEST:
            raise Refused("Seule une demande reçoit une option.", code="OPTION_IMPOSSIBLE")
        slots = list(booking.slots.select_related("space").order_by("starts_at"))
        if not slots:
            raise Refused("Choisissez d'abord un espace et un créneau.", code="OPTION_SANS_CRENEAU")
        for slot in slots:
            must_be_ahead(slot)
        until = _deadline(booking, until, slots[0])
        occupancy.lock(slots)
        ranks = [occupancy.hold(slot, second_rank=second_rank) for slot in slots]
        common.apply(
            booking,
            {
                "status": Status.OPTION,
                "option_until": until,
                "option_taken_at": timezone.now(),
                "option_warned": False,
            },
            action="event.option",
        )
        if not all(ranks):
            audit.record("event.second_rank", booking, after={"waiting": ranks.count(False)})
    return booking


def extend(booking_id, *, expected_version, until) -> Booking:
    with transaction.atomic():
        booking = common.locked(Booking, booking_id, expected_version)
        # L'échéance passée a déjà libéré l'espace, même si la tâche n'est pas encore venue.
        if booking.status != Status.OPTION or booking.option_until <= timezone.now():
            raise Refused("Cette option est échue : posez-en une nouvelle.", code="OPTION_ECHUE")
        first = booking.slots.order_by("starts_at").first()
        common.apply(
            booking,
            {"option_until": _deadline(booking, until, first), "option_warned": False},
            action="event.option_extended",
        )
    return booking


def drop(booking, *, action, status=Status.REQUEST, **changes) -> None:
    """L'espace se libère, le dossier reste ; le second rang passe devant."""
    slots = list(booking.slots.select_related("space"))
    freed = occupancy.release(slots)
    common.apply(
        booking,
        {
            "status": status,
            "option_until": None,
            "option_taken_at": None,
            "option_warned": False,
            **changes,
        },
        action=action,
    )
    occupancy.promote(freed)


def release(booking_id, *, expected_version) -> Booking:
    with transaction.atomic():
        booking = common.locked(Booking, booking_id, expected_version)
        if booking.status != Status.OPTION:
            raise Refused("Ce dossier n'a pas d'option.", code="OPTION_IMPOSSIBLE")
        drop(booking, action="event.option_released")
    return booking


def release_due() -> int:
    """Libère les options échues. Appelée aussi avant de bloquer : une minute de retard de la
    tâche ne fait pas refuser le client suivant."""
    due = Booking.objects.filter(status=Status.OPTION, option_until__lte=timezone.now())
    count = 0
    for pk in due.order_by("option_until").values_list("pk", flat=True):
        with transaction.atomic():
            booking = due.select_for_update(skip_locked=True).filter(pk=pk).first()
            if booking is None:
                continue
            drop(booking, action="event.option_expired")
            _tell(booking, "events.option_released")
            count += 1
    return count


def warn() -> int:
    """Vingt-quatre heures avant l'échéance, une seule fois."""
    now = timezone.now()
    soon = Booking.objects.filter(
        status=Status.OPTION,
        option_warned=False,
        option_until__gt=now,
        option_until__lte=now + NOTICE,
    )
    count = 0
    for pk in soon.values_list("pk", flat=True):
        with transaction.atomic():
            booking = soon.select_for_update(skip_locked=True).filter(pk=pk).first()
            if booking is None:
                continue
            booking.option_warned = True
            booking.save(update_fields=["option_warned", "updated_at"])
            # Une option prise pour moins d'un jour n'a pas besoin d'une alerte immédiate.
            if booking.option_until - booking.option_taken_at > NOTICE:
                until = common.shown(booking.establishment_id, booking.option_until)
                _tell(booking, "events.option_ending", until=until)
                count += 1
    return count


def _tell(booking, kind, **params) -> None:
    common.tell(booking.owner_id, kind, number=booking.number, title=booking.title, **params)


def follow() -> int:
    return release_due() + warn() + occupancy.promote()
