"""Lieux du linge (6.2). L'état du linge est celui de son lieu (RG-LIN-06)."""

from django.db import transaction

from apps.core.errors_identity import Refused
from apps.core.services import audit

from ..models import Balance, Count, ListStatus, Place, State
from . import common

DUPLICATE = "Un lieu actif porte déjà ce nom."
FIRST = (
    ("Lingerie centrale", State.CLEAN),
    ("Chambres", State.IN_SERVICE),
    ("Local de linge sale", State.DIRTY),
    ("Buanderie", State.WASHING),
    ("Couture", State.REPAIR),
)


def defaults(establishment_id) -> None:
    """Un lieu par état, à l'activation du module ; rejouable."""
    if not Place.objects.filter(establishment_id=establishment_id).exists():
        for name, state in FIRST:
            Place.objects.create(establishment_id=establishment_id, name=name, state=state)


def discard(establishment_id) -> None:
    """Un brouillon supprimé n'a que les lieux de `defaults` : aucune route ne l'ouvre."""
    Place.objects.filter(establishment_id=establishment_id).delete()


def create(establishment_id, *, name, state) -> Place:
    name = common.needed(name, "Donnez un nom au lieu.", "NOM_OBLIGATOIRE")
    with transaction.atomic():
        row = Place(establishment_id=establishment_id, name=name, state=state)
        common.save(row, DUPLICATE)
        audit.record("linen_place.create", row, after={"name": name, "state": state})
        common.changed()
    return row


def _empty(row, message) -> None:
    """Rien n'y entre pendant le geste : chaque mouvement verrouille aussi ses lieux."""
    if (
        Balance.objects.filter(place=row, quantity__gt=0).exists()
        or Count.objects.filter(place=row, status__in=Count.ONGOING).exists()
    ):
        raise Refused(message, code="LIEU_OCCUPE")


def update(place_id, *, expected_version, name, state) -> Place:
    name = common.needed(name, "Donnez un nom au lieu.", "NOM_OBLIGATOIRE")
    with transaction.atomic():
        row = common.locked(Place, place_id, expected_version)
        if state != row.state:
            _empty(
                row,
                f"« {row.name} » contient du linge ou un inventaire en cours : videz-le avant de"
                " changer son état.",
            )
        common.apply(
            row, {"name": name, "state": state}, action="linen_place.edit", duplicate=DUPLICATE
        )
    return row


def set_archived(place_id, *, expected_version, archived) -> Place:
    with transaction.atomic():
        row = common.locked(Place, place_id, expected_version)
        if archived:
            _empty(row, f"« {row.name} » contient du linge ou un inventaire en cours : videz-le.")
        status = ListStatus.ARCHIVED if archived else ListStatus.ACTIVE
        common.apply(
            row,
            {"status": status},
            action="linen_place.archive" if archived else "linen_place.reactivate",
            duplicate=DUPLICATE,
        )
    return row
