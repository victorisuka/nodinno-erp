"""Coûts et indicateurs d'une période (E188, section 5.4).

Un indicateur sans mesure reste vide : zéro voudrait dire « tout de suite » ou « jamais fait ».
"""

import datetime
from collections import Counter, defaultdict
from decimal import Decimal

from django.db.models import F, Q

from apps.core.errors_identity import Refused
from apps.core.models import Establishment
from apps.core.services import sequences

from ..models import BlockedPeriod, Equipment, PlanSkip, Request, WorkOrder
from . import common, room_blocks

Kind, Status = WorkOrder.Kind, WorkOrder.Status
DAY, ZERO = datetime.timedelta(days=1), Decimal(0)
MAX_DAYS = 366
# Pannes répétées : au moins trois en quatre-vingt-dix jours.
FAILURES, WINDOW = 3, 90
PARTS = ("labour", "parts", "provider", "total")


class Days:
    """Journées de l'établissement, sans relire sa fiche à chaque date."""

    def __init__(self, establishment_id, start, end):
        self.place = Establishment.objects.get(pk=establishment_id)
        self.start, self.end = start, end

    def of(self, at):
        return sequences.operating_date(self.place, at)

    def within(self, rows, field):
        """Lignes dont `field` tombe dans la période ; un jour de marge, puis la vraie journée."""
        near = rows.filter(
            **{
                f"{field}__date__gte": self.start - DAY,
                f"{field}__date__lte": self.end + DAY,
            }
        )
        return [row for row in near if self.start <= self.of(getattr(row, field)) <= self.end]


def of_period(establishment_id, *, start=None, end=None) -> dict:
    """Sans dates : les quatre-vingt-dix derniers jours."""
    end = end or common.today(establishment_id)
    start = start or end - (WINDOW - 1) * DAY
    if end < start or (end - start).days >= MAX_DAYS:
        raise Refused("La période couvre un an au plus.", code="DATES_INVALIDES")
    days = Days(establishment_id, start, end)
    today = common.today(establishment_id)
    orders = WorkOrder.objects.filter(establishment_id=establishment_id)
    closed = days.within(
        orders.filter(status=Status.CLOSED).select_related("equipment", "location"), "closed_at"
    )
    return {
        "start": start,
        "end": end,
        "currency": days.place.main_currency,
        **_takeup(days, establishment_id),
        **_repair(days, orders),
        **_preventive(days, orders, establishment_id, min(end, today)),
        **_nights(days, establishment_id),
        "costs": _sums(closed),
        "kinds": [
            {"kind": kind, **_sums(rows)}
            for kind in Kind.values
            if (rows := [row for row in closed if row.kind == kind])
        ],
        "equipment": _equipment(orders, closed),
        "repeated": _repeated(days, orders),
        "to_capitalise": [row for row in closed if row.to_capitalise],
    }


def _mean(values) -> int | None:
    """Moyenne en minutes."""
    return round(sum(values) / len(values) / 60) if values else None


def _takeup(days, establishment_id) -> dict:
    """Du signalement au début du travail. Un problème ajouté à un travail déjà commencé n'a pas
    attendu : il ne compte pas."""
    rows = Request.objects.filter(
        establishment_id=establishment_id,
        work_order__started_at__gte=F("created_at"),
    ).select_related("work_order")
    waits = [
        (row.work_order.started_at - row.created_at).total_seconds()
        for row in days.within(rows, "created_at")
    ]
    return {"takeup_minutes": _mean(waits), "takeup_count": len(waits)}


def _repair(days, orders) -> dict:
    """Du début à la fin d'une réparation, hors attente."""
    rows = orders.filter(
        kind=Kind.CORRECTIVE, status__in=(Status.DONE, Status.CLOSED), started_at__isnull=False
    )
    spent = [
        max((row.finished_at - row.started_at).total_seconds() - row.waited_seconds, 0)
        for row in days.within(rows, "finished_at")
    ]
    return {"repair_minutes": _mean(spent), "repair_count": len(spent)}


def _preventive(days, orders, establishment_id, until) -> dict:
    """Passages dus dans la période. Un travail encore ouvert le jour même n'est pas en retard ; un
    passage manqué compte comme dû et pas fait."""
    due = on_time = 0
    for row in orders.filter(plan__isnull=False, due_on__range=(days.start, until)):
        finished = days.of(row.finished_at) if row.finished_at else None
        if finished is None and row.due_on == until and row.status in WorkOrder.LIVE:
            continue
        due += 1 + row.missed
        on_time += finished is not None and finished <= row.due_on
    skipped = PlanSkip.objects.filter(
        target__plan__establishment_id=establishment_id, due_on__range=(days.start, days.end)
    ).count()
    return {"preventive_due": due, "preventive_on_time": on_time, "preventive_skipped": skipped}


def _nights(days, establishment_id) -> dict:
    """Nuits où l'hébergement a gardé la chambre hors service pour un ordre ; deux ordres sur la
    même chambre ne la perdent qu'une fois."""
    nights = defaultdict(set)
    rows = BlockedPeriod.objects.filter(
        block__order__establishment_id=establishment_id, start_date__lte=days.end
    ).filter(Q(end_date=None) | Q(end_date__gt=days.start))
    today = room_blocks.day_of(establishment_id) if rows.exists() else None
    for row in rows.select_related("block__order__location"):
        # Une nuit se compte une fois passée.
        ends = [today, days.end + DAY, *(d for d in (row.end_date, row.block.end_date) if d)]
        day, last = max(row.start_date, days.start), min(ends)
        while day < last:
            nights[row.block.order.location].add(day)
            day += DAY
    return {
        "lost_nights": sum(map(len, nights.values())),
        "rooms": sorted(
            ({"name": place.name, "nights": len(found)} for place, found in nights.items()),
            key=lambda row: (-row["nights"], row["name"]),
        ),
    }


def _sums(rows) -> dict:
    """Total des coûts arrêtés ; `incomplete` : ordres dont une part n'a pas de prix."""
    found = {name: sum((getattr(r, f"{name}_cost") or ZERO for r in rows), ZERO) for name in PARTS}
    return {
        **found,
        "orders": len(rows),
        "incomplete": sum(bool(r.cost_missing) or r.total_cost is None for r in rows),
    }


def _equipment(orders, closed) -> list[dict]:
    """Coût de la période et depuis le début, à côté de la valeur d'achat."""
    inside = defaultdict(list)
    for row in closed:
        if row.equipment_id:
            inside[row.equipment].append(row)
    ever = defaultdict(list)
    for row in orders.filter(
        status=Status.CLOSED, equipment__in=[item.pk for item in inside]
    ).select_related(None):
        ever[row.equipment_id].append(row)
    found = [
        {
            "id": item.pk,
            "code": item.code,
            "name": item.name,
            "purchase_value": item.purchase_value,
            "orders": len(rows),
            "cost": _sums(rows)["total"],
            "total": _sums(ever[item.pk])["total"],
            "incomplete": _sums(ever[item.pk])["incomplete"],
        }
        for item, rows in inside.items()
    ]
    return sorted(found, key=lambda row: (-row["total"], row["name"]))


def _repeated(days, orders) -> list[dict]:
    """Équipements encore au parc, avec trois pannes ou plus dans les 90 jours avant la fin."""
    window = Days(days.place.pk, days.end - (WINDOW - 1) * DAY, days.end)
    rows = window.within(
        orders.filter(kind=Kind.CORRECTIVE, equipment__isnull=False)
        .exclude(status=Status.CANCELLED)
        .exclude(equipment__status=Equipment.Status.OUT)
        .select_related("equipment"),
        "created_at",
    )
    found = Counter(row.equipment for row in rows)
    return [
        {"id": item.pk, "code": item.code, "name": item.name, "failures": count}
        for item, count in found.most_common()
        if count >= FAILURES
    ]
