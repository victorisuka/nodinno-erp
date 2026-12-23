"""Postes de préparation. Leur sortie est l'écran ; l'impression viendra avec l'agent (C2)."""

from django.db import transaction

from apps.core.services import audit

from ..models import PreparationTicket, RecordStatus, Station
from . import common, recipes

DUPLICATE = "Un poste actif porte déjà ce nom."
DEFAULTS = ("Cuisine", "Bar")


def defaults(establishment_id) -> None:
    """Deux postes de départ, à l'activation du module ; rejouable."""
    if not Station.objects.filter(establishment_id=establishment_id).exists():
        for name in DEFAULTS:
            Station.objects.create(establishment_id=establishment_id, name=name)


def discard(establishment_id) -> None:
    """Un brouillon supprimé n'a que les postes de `defaults` : aucune route ne l'ouvre."""
    Station.objects.filter(establishment_id=establishment_id).delete()


def create(*, establishment_id, name) -> Station:
    with transaction.atomic():
        station = Station(establishment_id=establishment_id, name=name.strip())
        common.save(station, DUPLICATE)
        audit.record("station.create", station, after={"name": station.name})
    return station


def update(station_id, *, expected_version, **changes) -> Station:
    """`warehouse_id` : dépôt du module Stock où le poste se sert ; vide, celui par défaut."""
    if "name" in changes:
        changes["name"] = changes["name"].strip()
    with transaction.atomic():
        station = common.locked(Station, station_id, expected_version)
        recipes.check_place(station.establishment_id, changes.get("warehouse_id"))
        common.apply(station, changes, action="station.edit", duplicate=DUPLICATE)
    return station


def _users(station):
    active = {"status": RecordStatus.ACTIVE}
    categories = station.categories.filter(**active).order_by("name")
    items = station.items.filter(**active).order_by("name")
    found = []
    if categories:
        found.append(f"poste des familles {common.names(categories)}")
    if items:
        found.append(f"poste des articles {common.names(items)}")
    waiting = [PreparationTicket.Status.SENT, PreparationTicket.Status.STARTED]
    if station.tickets.filter(status__in=waiting).exists():
        found.append("des envois y sont en préparation")
    return found


def set_archived(station_id, archived: bool) -> Station:
    return common.set_archived(
        Station, station_id, archived, resource="station", duplicate=DUPLICATE, blockers=_users
    )
