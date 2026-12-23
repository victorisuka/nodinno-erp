"""Plan de salle (4.1) : zones et tables dessinées par un responsable, état calculé en service."""

from django.db import transaction

from apps.core.errors_identity import Refused
from apps.core.services import audit, events

from ..models import Area, Order, Outlet, RecordStatus, Table
from . import common, reservations

ACTIVE, ARCHIVED = RecordStatus.ACTIVE, RecordStatus.ARCHIVED
# Cases occupées par une table (largeur, hauteur) et taille de la grille d'une zone.
SIZES = {"carree": (2, 2), "ronde": (2, 2), "longue": (4, 2)}
COLUMNS, ROWS = 24, 24


def plan(outlet) -> list[dict]:
    """Zones actives dans l'ordre, chacune avec ses tables."""
    tables = {}
    for table in outlet.tables.filter(status=ACTIVE).order_by("y", "x"):
        tables.setdefault(table.area_id, []).append(table)
    areas = outlet.areas.filter(status=ACTIVE).order_by("position", "name")
    return [{"id": a.pk, "name": a.name, "tables": tables.get(a.pk, [])} for a in areas]


def _cells(table):
    width, height = SIZES[table["shape"]]
    return {(table["x"] + i, table["y"] + j) for i in range(width) for j in range(height)}


def _check(areas) -> None:
    names, numbers = set(), set()
    for area in areas:
        area["name"] = area["name"].strip()
        if area["name"].casefold() in names:
            raise Refused(f"La zone {area['name']} est présente deux fois.", code="PLAN_INVALIDE")
        names.add(area["name"].casefold())
        taken = set()
        for table in area["tables"]:
            table["number"] = table["number"].strip()
            number = table["number"]
            if number.casefold() in numbers:
                raise Refused(f"La table {number} est présente deux fois.", code="PLAN_INVALIDE")
            numbers.add(number.casefold())
            cells = _cells(table)
            if any(x >= COLUMNS or y >= ROWS for x, y in cells):
                raise Refused(f"La table {number} sort du plan.", code="PLAN_INVALIDE")
            if cells & taken:
                raise Refused(f"La table {number} en recouvre une autre.", code="PLAN_INVALIDE")
            taken |= cells


def _row(known, given_id, new):
    if not given_id:
        return new
    if str(given_id) not in known:
        raise Refused("Une zone ou une table du plan est inconnue.", code="PLAN_INVALIDE")
    return known[str(given_id)]


def save(outlet_id, *, expected_version, areas) -> Outlet:
    """Le plan reçu remplace l'ancien ; ce qui n'y est plus est archivé, jamais effacé."""
    _check(areas)
    with transaction.atomic():
        outlet = common.locked(Outlet, outlet_id, expected_version)
        known_areas = {str(a.pk): a for a in outlet.areas.all()}
        known = {str(t.pk): t for t in outlet.tables.all()}
        before = sorted(t.number for t in known.values() if t.status == ACTIVE)
        kept = {str(t["id"]) for a in areas for t in a["tables"] if t.get("id")}
        busy = Table.objects.filter(
            outlet=outlet, status=ACTIVE, orders__status=Order.Status.OPEN
        ).exclude(pk__in=kept)
        if busy.exists():
            raise Refused(
                f"Une commande est ouverte sur : {common.names(busy.distinct())}.",
                code="TABLE_OCCUPEE",
            )
        expected = reservations.expected_tables(outlet, kept)
        if expected:
            raise Refused(
                f"Une réservation attend la table : {', '.join(expected)}.", code="TABLE_RESERVEE"
            )
        # Tout est archivé puis remis : deux tables peuvent ainsi échanger leur numéro.
        outlet.areas.filter(status=ACTIVE).update(status=ARCHIVED)
        outlet.tables.filter(status=ACTIVE).update(status=ARCHIVED)
        for position, given in enumerate(areas):
            area = _row(known_areas, given.get("id"), Area(outlet=outlet))
            area.name, area.position, area.status = given["name"], position, ACTIVE
            area.save()
            for row in given["tables"]:
                table = _row(known, row.get("id"), Table(outlet=outlet))
                table.area, table.status = area, ACTIVE
                for field in ("number", "seats", "shape", "x", "y"):
                    setattr(table, field, row[field])
                table.save()
        outlet.version += 1
        outlet.save()
        after = sorted(t["number"] for a in areas for t in a["tables"])
        audit.record(
            "outlet.floor_plan", outlet, before={"tables": before}, after={"tables": after}
        )
        events.emit("order.changed")
    return outlet
