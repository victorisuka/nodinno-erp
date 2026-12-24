"""Pannes signalées par le ménage : elles deviennent des demandes d'intervention (4.1, 14.4).

L'hébergement garde la panne et la chambre ; la demande porte sa référence. Réglée ici, la panne
l'est aussi là-bas.
"""

from uuid import UUID

from django.db import transaction

from apps.core.context import current

from ..models import Family, ListStatus, Location, Request
from . import common, locations, requests

PMS = "pms"
OTHER = "Autre"


def on_issue(event) -> None:
    follow(UUID(event.payload["establishment_id"]))


def _family(establishment_id) -> Family:
    """Le ménage ne choisit pas de type : « Autre », que le responsable précise en triant."""
    rows = Family.objects.filter(establishment_id=establishment_id, status=ListStatus.ACTIVE)
    return (
        rows.filter(name=OTHER).first()
        or rows.order_by("name").first()
        or Family.objects.create(establishment_id=establishment_id, name=OTHER)
    )


def follow(establishment_id) -> int:
    """Prend en charge les pannes que personne ne suit. Rejouable : une demande par panne."""
    if not (
        common.active(establishment_id, "maintenance") and common.active(establishment_id, PMS)
    ):
        return 0
    from apps.pms.services import housekeeping

    count = 0
    with transaction.atomic():
        for issue in housekeeping.unfollowed(establishment_id):
            known = Request.objects.filter(source_module=PMS, source_ref=issue["id"])
            if known.exists():
                continue
            place = _place(establishment_id, issue["room_id"])
            if place is None:
                continue
            row = requests.create(
                establishment_id,
                description=issue["description"],
                family_id=_family(establishment_id).pk,
                location_id=place.pk,
                is_blocking=issue["blocking"],
                source_module=PMS,
                source_ref=issue["id"],
                requested_by=issue["reported_by"],
            )
            housekeeping.follow(issue["id"], row.number)
            count += 1
    return count


def catch_up() -> int:
    """Pannes signalées avant l'activation de la maintenance ou de l'hébergement."""
    places = Family.objects.values_list("establishment_id", flat=True).distinct()
    return sum(follow(place) for place in list(places))


def _place(establishment_id, room_id):
    rows = Location.objects.filter(
        establishment_id=establishment_id,
        source_module=PMS,
        source_ref=room_id,
        status=ListStatus.ACTIVE,
    )
    if not rows.exists():
        locations.follow_rooms(establishment_id)
    return rows.first()


def solved(row, resolution) -> None:
    """Demande résolue : la panne est réglée, et ne retient plus la chambre (N5)."""
    if row.source_module != PMS:
        return
    from apps.pms.services import housekeeping

    housekeeping.settled(row.source_ref, resolution=resolution, user_id=current().user_id)


def left(row) -> None:
    """Demande refusée : le ménage règle la panne lui-même."""
    if row.source_module != PMS:
        return
    from apps.pms.services import housekeeping

    housekeeping.follow(row.source_ref, "")
