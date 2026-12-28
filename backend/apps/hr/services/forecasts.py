"""Besoin calculé d'après les prévisions des autres modules (4.2).

Le chef accepte chaque proposition ou non : rien ne s'écrit seul. Les points de ménage et le
nombre par personne se mesurent dans l'hôtel ; sans règle saisie, rien n'est proposé.
"""

import datetime
import math
from dataclasses import dataclass, field
from decimal import Decimal

from django.db import transaction

from apps.core.errors_identity import Refused
from apps.core.services import audit, modules

from ..models import Department, ListStatus, NeedSource, StaffingNeed, StaffingRule
from . import assignments, common, planning

Source = NeedSource
DAY = datetime.timedelta(days=1)
# Module qui fournit chaque prévision.
MODULES = {
    Source.ROOMS: "pms",
    Source.DESK: "pms",
    Source.COVERS: "pos",
    Source.EVENTS: "events",
}
HOTEL = (Source.ROOMS, Source.DESK)


def is_open(establishment_id, code) -> bool:
    return modules.situation().state(establishment_id, code) in modules.LIVE


def sources(establishment_id) -> list[str]:
    return [s.value for s, code in MODULES.items() if is_open(establishment_id, code)]


def outlets(establishment_id) -> list:
    if not is_open(establishment_id, "pos"):
        return []
    from apps.pos.services import staffing

    return staffing.outlets(establishment_id)


def outlet_named(establishment_id, outlet_id) -> str:
    row = next((o for o in outlets(establishment_id) if o.pk == outlet_id), None)
    if row is None:
        raise Refused("Point de vente inconnu.", code="ELEMENT_INCONNU")
    return row.name


# Règles.


def rules(establishment_id):
    return (
        StaffingRule.objects.filter(department__establishment=establishment_id)
        .select_related("department", "position")
        .order_by("department__name", "source", "outlet_name", "created_at")
    )


def _clean(establishment_id, values) -> dict:
    source = values["source"]
    if source not in sources(establishment_id):
        raise Refused(
            "Le module qui donne cette prévision n'est pas actif ici.", code="MODULE_INACTIF"
        )
    clean = {
        "department": Department.objects.get(
            pk=values["department_id"], establishment=establishment_id, status=ListStatus.ACTIVE
        ),
        "source": source,
        "position": planning._position(values["position_id"])
        if values.get("position_id")
        else None,
        "outlet_ref": None,
        "outlet_name": "",
        "team": "",
        "capacity": None,
        "departure_points": None,
        "stayover_points": None,
        "starts_at": None,
        "ends_at": None,
    }
    if source == Source.EVENTS:
        if not values.get("team"):
            raise Refused("Choisissez l'équipe de la fiche d'événement.", code="REGLE_INCOMPLETE")
        return {**clean, "team": values["team"]}
    if not values.get("capacity"):
        raise Refused("Indiquez ce qu'une personne fait en une journée.", code="REGLE_INCOMPLETE")
    if values.get("starts") is None or values.get("ends") is None:
        raise Refused("Indiquez les heures du besoin.", code="REGLE_INCOMPLETE")
    if values["starts"] == values["ends"]:
        raise Refused("Le début et la fin sont identiques.", code="HORAIRE_INVALIDE")
    clean |= {
        "capacity": values["capacity"],
        "starts_at": values["starts"],
        "ends_at": values["ends"],
    }
    if source == Source.ROOMS:
        points = values.get("departure_points"), values.get("stayover_points")
        if None in points or not any(points):
            raise Refused(
                "Indiquez les points d'un départ et d'une recouche.", code="REGLE_INCOMPLETE"
            )
        clean["departure_points"], clean["stayover_points"] = points
    if source == Source.COVERS and values.get("outlet_id"):
        clean["outlet_ref"] = values["outlet_id"]
        clean["outlet_name"] = outlet_named(establishment_id, values["outlet_id"])
    return clean


KNOWN = "Ce service a déjà une règle pour cette prévision et cette fonction."


def set_rule(establishment_id, *, pk=None, expected_version=None, **values) -> StaffingRule:
    with transaction.atomic():
        clean = _clean(establishment_id, values)
        if pk is None:
            row = StaffingRule(**clean)
            common.save(row, KNOWN)
            audit.record("staffing_rule.create", row, after=audit.snapshot(row))
            common.changed()
        else:
            rules(establishment_id).get(pk=pk)
            row = common.locked(StaffingRule, pk, expected_version)
            common.apply(row, clean, action="staffing_rule.edit", message=KNOWN)
    return row


def drop_rule(establishment_id, pk, *, expected_version) -> None:
    """Les besoins déjà acceptés restent."""
    with transaction.atomic():
        rules(establishment_id).get(pk=pk)
        row = common.locked(StaffingRule, pk, expected_version)
        audit.record("staffing_rule.delete", row, before=audit.snapshot(row))
        row.delete()
        common.changed()


# Propositions.


@dataclass
class Proposal:
    """Personnes à prévoir un jour, entre deux heures, avec ce qui l'explique."""

    day: datetime.date
    source: str
    starts: datetime.time
    ends: datetime.time
    position: object
    count: int = 0
    reasons: list = field(default_factory=list)

    @property
    def slot(self) -> tuple:
        return self.day, self.starts, self.ends, self.position and self.position.pk

    @property
    def key(self) -> str:
        return "|".join(str(v or "") for v in (self.source, *self.slot))


def points(rule, departures, stayovers) -> Decimal:
    return departures * rule.departure_points + stayovers * rule.stayover_points


def _load(rule, day, seen) -> tuple:
    """(charge du jour, ce qui l'explique)"""
    if rule.source == Source.COVERS:
        known = seen[day]
        load = max(Decimal(known["reserved"]), known["average"] or Decimal(0))
        return load, {"reserved": known["reserved"], "average": known["average"]}
    known = seen[day]
    if rule.source == Source.DESK:
        load = known["arrivals"] + known["departures"]
        return Decimal(load), {
            "arrivals": known["arrivals"],
            "departures": known["departures"],
        }
    load = points(rule, known["departures"], known["stayovers"])
    return load, {
        "departures": known["departures"],
        "stayovers": known["stayovers"],
        "points": load,
    }


def proposals(department, week) -> list[Proposal]:
    """Propositions des jours à venir de cette semaine, sommées par créneau."""
    place = department.establishment_id
    first, last = max(week, common.today()), week + 6 * DAY
    if first > last:
        return []
    found, hotel = {}, None

    def add(source, day, starts, ends, position, count, reason):
        row = Proposal(day, source, starts, ends, position)
        row = found.setdefault(row.key, row)
        row.count += count
        row.reasons.append(reason)

    for rule in rules(place).filter(department=department):
        if not is_open(place, MODULES[rule.source]):
            continue
        if rule.source == Source.EVENTS:
            _events(rule, first, last, add)
            continue
        if rule.source == Source.COVERS:
            from apps.pos.services import staffing

            seen = staffing.expected(place, first, last, rule.outlet_ref)
        else:
            if hotel is None:
                from apps.pms.services import forecasts

                hotel = forecasts.movements(place, first, last)
            seen = hotel
        for day in sorted(seen):
            load, reason = _load(rule, day, seen)
            if load > 0:
                count = math.ceil(load / rule.capacity)
                reason |= {"capacity": rule.capacity, "outlet": rule.outlet_name}
                add(rule.source, day, rule.starts_at, rule.ends_at, rule.position, count, reason)
    return sorted(found.values(), key=lambda p: (p.day, p.starts, p.key))


def _events(rule, first, last, add) -> None:
    from apps.events.services import sheets

    place = rule.department.establishment
    tz = planning.zone(place)
    for item in sheets.staff(place.pk, rule.team, first, last):
        starts, ends = item.starts_at.astimezone(tz), item.ends_at.astimezone(tz)
        reason = {"event": item.sheet.booking.title, "label": item.label, "people": item.guests}
        clock = [m.time().replace(second=0, microsecond=0) for m in (starts, ends)]
        if clock[0] != clock[1]:
            add(rule.source, starts.date(), *clock, rule.position, item.guests, reason)


def shown(department, week) -> list[dict]:
    """Chaque proposition, à côté du besoin déjà enregistré pour ce créneau."""
    rows = StaffingNeed.objects.filter(
        department=department, work_date__range=(week, week + 6 * DAY)
    )
    known = {planning._slot(need): need.required for need in rows}
    return [
        {
            "key": p.key,
            "day": p.day,
            "source": p.source,
            "starts": p.starts,
            "ends": p.ends,
            "position": p.position.name if p.position else "",
            "count": p.count,
            "current": known.get(p.slot),
            "reasons": p.reasons,
        }
        for p in proposals(department, week)
    ]


def accept(rights, department_id, week, keys) -> int:
    """Recalcule, puis remplace le besoin du même créneau ; les autres restent."""
    with transaction.atomic():
        department = assignments.writable(rights, department_id, planning.PLAN)
        wanted = [p for p in proposals(department, week) if p.key in set(keys)]
        if len(wanted) != len(set(keys)):
            raise Refused(
                "Les prévisions ont changé : relisez les propositions.", code="PREVISION_CHANGEE"
            )
        for p in wanted:
            StaffingNeed.objects.filter(
                department=department,
                work_date=p.day,
                starts_at=p.starts,
                ends_at=p.ends,
                position=p.position,
            ).delete()
            StaffingNeed.objects.create(
                department=department,
                work_date=p.day,
                starts_at=p.starts,
                ends_at=p.ends,
                position=p.position,
                required=p.count,
                source=p.source,
                suggested=p.count,
            )
        after = {"week": str(week), "accepted": len(wanted)}
        audit.record("staffing_need.accept", department, after=after)
        common.changed()
    return len(wanted)
