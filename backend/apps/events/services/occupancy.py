"""Occupation des espaces : bloquer, libérer, trouver une autre solution (8.2 et 8.3).

La contrainte d'exclusion de la base est la garantie ; les verrous d'ici rendent le refus
lisible et évitent d'y arriver.
"""

import datetime

from django.db import IntegrityError, OperationalError, transaction
from django.utils import timezone

from apps.core.errors_identity import Refused

from ..models import Booking, ListStatus, Occupation, Resource, ResourceUse, Slot, Space
from . import common, spaces

QUARTER = datetime.timedelta(minutes=15)
# Où chercher l'heure libre la plus proche.
SEARCH = datetime.timedelta(days=7)
MAX_CHOICES = 3


def window(starts_at, ends_at, setup, teardown):
    """Ce que le créneau occupe vraiment : montage et démontage compris (M8)."""
    minute = datetime.timedelta(minutes=1)
    return starts_at - setup * minute, ends_at + teardown * minute


def of_slot(slot):
    return window(slot.starts_at, slot.ends_at, slot.setup_minutes, slot.teardown_minutes)


def held(space_ids, start, end, *, exclude=None):
    """Occupations bloquantes qui chevauchent ; finir quand l'autre commence n'en est pas une."""
    rows = Occupation.objects.filter(
        space_id__in=space_ids, is_blocking=True, starts_at__lt=end, ends_at__gt=start
    )
    if exclude is not None:
        rows = rows.exclude(slot_id=exclude)
    return rows.select_related("slot__booking", "slot__space").order_by("starts_at")


def peak(resource, start, end, *, exclude=None) -> int:
    """Plus grande quantité prise au même instant ; `end` vide : sans limite."""
    rows = ResourceUse.objects.filter(resource=resource, slot__is_blocking=True)
    if exclude is not None:
        rows = rows.exclude(slot_id=exclude)
    moves = []
    for use in rows.select_related("slot"):
        begins, ends = of_slot(use.slot)
        if ends <= start or (end is not None and begins >= end):
            continue
        moves += [(max(begins, start), use.quantity), (ends, -use.quantity)]
    # À la même heure, ce qui rentre compte avant ce qui sort.
    most = now = 0
    for _, step in sorted(moves):
        now += step
        most = max(most, now)
    return most


def write(slot) -> None:
    """Lignes d'occupation du créneau, sans rien bloquer."""
    slot.occupations.all().delete()
    start, end = of_slot(slot)
    for space_id in spaces.simple_ids(slot.space):
        Occupation.objects.create(slot=slot, space_id=space_id, starts_at=start, ends_at=end)
    if slot.is_blocking:
        slot.is_blocking = False
        slot.save(update_fields=["is_blocking", "updated_at"])


def name_of(slot) -> str:
    if slot.booking_id:
        return slot.booking.title
    return slot.label


def lock(slots, *, nowait=False) -> None:
    """Retient en une fois tous les espaces et tout le matériel de ces créneaux.

    Toujours dans le même ordre : deux dossiers de plusieurs salles ne s'attendent pas l'un
    l'autre.
    """
    places = {pk for slot in slots for pk in spaces.simple_ids(slot.space)}
    kept = Space.objects.select_for_update(nowait=nowait).filter(pk__in=places)
    list(kept.order_by("pk").values_list("pk"))
    things = ResourceUse.objects.filter(slot__in=[slot.pk for slot in slots])
    kept = Resource.objects.select_for_update(nowait=nowait).filter(
        pk__in=list(things.values_list("resource_id", flat=True))
    )
    list(kept.order_by("pk").values_list("pk"))


def _check_resources(slot) -> None:
    start, end = of_slot(slot)
    for use in slot.resources.select_related("resource"):
        resource = use.resource
        stock = resource.quantity if resource.status == ListStatus.ACTIVE else 0
        left = max(stock - peak(resource, start, end, exclude=slot.pk), 0)
        if use.quantity > left:
            raise Refused(
                f"{resource.name} : il en reste {left} sur ce créneau, {use.quantity} demandé(s).",
                code="RESSOURCE_INSUFFISANTE",
            )


def hold(slot, *, second_rank=False) -> bool:
    """Bloque les espaces du créneau. Pris : refus, ou attente au second rang.

    Renvoie vrai si le créneau bloque.
    """
    if slot.is_blocking:
        return True
    if not spaces.usable(slot.space):
        raise Refused(f"« {slot.space.name} » n'est pas disponible.", code="ESPACE_INDISPONIBLE")
    ids = spaces.simple_ids(slot.space)
    start, end = of_slot(slot)
    with transaction.atomic():
        lock([slot])
        taken = held(ids, start, end, exclude=slot.pk).first()
        if taken is not None:
            if second_rank:
                return False
            raise _occupied(slot, taken)
        _check_resources(slot)
        try:
            with transaction.atomic():
                slot.occupations.update(is_blocking=True)
        except IntegrityError:
            if second_rank:
                return False
            raise _occupied(slot, None) from None
        slot.is_blocking = True
        slot.save(update_fields=["is_blocking", "updated_at"])
    return True


def _occupied(slot, taken) -> Refused:
    if taken is None:
        text = f"« {slot.space.name} » vient d'être prise sur ce créneau."
    else:
        place = slot.establishment_id
        text = (
            f"« {slot.space.name} » est prise du {common.shown(place, taken.starts_at)} au"
            f" {common.shown(place, taken.ends_at)}, montage et démontage compris"
            f" ({name_of(taken.slot)})."
        )
    return Refused(text, code="ESPACE_OCCUPE")


def release(slots) -> set:
    """Rend les espaces de ces créneaux ; renvoie ceux qui se libèrent."""
    freed = set()
    for slot in slots:
        if slot.is_blocking:
            freed |= set(spaces.simple_ids(slot.space))
            slot.occupations.update(is_blocking=False)
            slot.is_blocking = False
            slot.save(update_fields=["is_blocking", "updated_at"])
    return freed


def promote(space_ids=None) -> int:
    """Une option de second rang passe devant quand la première tombe (8.2).

    La plus ancienne d'abord. Un dossier qu'une autre personne modifie est laissé : la tâche
    planifiée y revient.
    """
    waiting = Slot.objects.filter(
        booking__status=Booking.Status.OPTION, is_blocking=False, ends_at__gt=timezone.now()
    )
    if space_ids is not None:
        if not space_ids:
            return 0
        waiting = waiting.filter(occupations__space_id__in=space_ids).distinct()
    count = 0
    order = waiting.order_by("booking__option_taken_at", "starts_at")
    for slot_id, booking_id in order.values_list("pk", "booking_id"):
        with transaction.atomic():
            booking = (
                Booking.objects.select_for_update(skip_locked=True)
                .filter(
                    pk=booking_id,
                    status=Booking.Status.OPTION,
                    option_until__gt=timezone.now(),
                )
                .first()
            )
            slot = Slot.objects.select_related("space", "booking").filter(pk=slot_id).first()
            if booking is None or slot is None or slot.is_blocking:
                continue
            try:
                # Sans attendre un espace que quelqu'un réserve : la tâche y reviendra.
                with transaction.atomic():
                    lock([slot], nowait=True)
                moved = hold(slot, second_rank=True)
            except OperationalError, Refused:
                # Aussi : espace devenu indisponible, ou matériel pris.
                continue
            if moved:
                count += 1
                common.tell(
                    booking.owner_id,
                    "events.option_promoted",
                    number=booking.number,
                    title=booking.title,
                    space=slot.space.name,
                )
                common.changed()
    return count


def nearest(space_ids, starts_at, ends_at, setup, teardown, *, exclude=None) -> list:
    """Heures libres les plus proches, de même durée, arrondies au quart d'heure."""
    start, end = window(starts_at, ends_at, setup, teardown)
    length, before = end - start, starts_at - start
    now = timezone.now()
    busy = [
        (o.starts_at, o.ends_at)
        for o in held(space_ids, start - SEARCH, end + SEARCH, exclude=exclude)
    ]
    found = set()
    for taken_from, taken_to in busy:
        for candidate in (_up(taken_to), _down(taken_from - length)):
            free = all(candidate >= b or candidate + length <= a for a, b in busy)
            if free and candidate + before >= now and abs(candidate - start) <= SEARCH:
                found.add(candidate)
    close = sorted(found, key=lambda c: (abs(c - start), c))[:MAX_CHOICES]
    return [(c + before, c + before + (ends_at - starts_at)) for c in close]


def _down(moment):
    epoch = datetime.datetime(2000, 1, 1, tzinfo=datetime.UTC)
    return moment - (moment - epoch) % QUARTER


def _up(moment):
    down = _down(moment)
    return down if down == moment else down + QUARTER
