"""Rapport de la blanchisserie : produits au kilo lavé, entrées, sorties, usure (6.1, 6.5)."""

import datetime
from collections import defaultdict
from decimal import Decimal

from apps.core.errors_identity import Refused
from apps.core.models import Establishment
from apps.socle.services import money

from ..models import Balance, Batch, BatchLine, LinenType, Movement
from . import common

Kind = Movement.Kind
LONGEST = datetime.timedelta(days=366)
RATIO = Decimal("0.0001")
TENTH = Decimal("0.1")


def of(establishment_id, *, start, end) -> dict:
    if end < start:
        raise Refused("La fin précède le début.", code="PERIODE_INVALIDE")
    if end - start > LONGEST:
        raise Refused("Choisissez au plus un an.", code="PERIODE_INVALIDE")
    hotel = Establishment.objects.get(pk=establishment_id)
    zone = common.zone(hotel)
    since = datetime.datetime.combine(start, datetime.time.min, zone)
    until = datetime.datetime.combine(end + datetime.timedelta(days=1), datetime.time.min, zone)
    return {
        "currency": hotel.main_currency,
        **_washing(establishment_id, since, until, hotel.main_currency),
        "linen": _linen(establishment_id, start, end, since, until, hotel.main_currency),
    }


def _total(costs, currency):
    """Un coût inconnu rend le total inconnu, pas plus petit."""
    if any(cost is None for cost in costs):
        return None
    return money.quantize(sum(costs, Decimal(0)), currency)


def _washing(establishment_id, since, until, currency) -> dict:
    """Lots lavés à l'hôtel, par programme."""
    rows = Batch.objects.filter(
        establishment_id=establishment_id,
        status=Batch.Status.CLOSED,
        provider_name="",
        closed_at__gte=since,
        closed_at__lt=until,
    ).prefetch_related("products")
    groups, without = defaultdict(list), 0
    for batch in rows:
        if batch.program_id is None:
            without += 1
        else:
            groups[batch.program_id].append(batch)
    programs = []
    for batches in groups.values():
        last = max(batches, key=lambda b: b.closed_at)
        weights = [batch.weight for batch in batches]
        weight = None if None in weights else sum(weights)
        products = defaultdict(list)
        for batch in batches:
            for line in batch.products.all():
                products[(line.name, line.unit)].append(line)
        programs.append(
            {
                "name": last.program_name,
                "batches": len(batches),
                "cycles": sum(batch.cycles or 0 for batch in batches) or None,
                "weight": weight,
                "products": [
                    _product(name, unit, lines, weight, currency)
                    for (name, unit), lines in sorted(products.items())
                ],
            }
        )
    return {
        "programs": sorted(programs, key=lambda p: p["name"].lower()),
        "without_program": without,
    }


def _product(name, unit, lines, weight, currency) -> dict:
    planned, used = sum(x.planned for x in lines), sum(x.used for x in lines)
    return {
        "name": name,
        "unit": unit,
        "planned": planned,
        "used": used,
        "gap_percent": ((used - planned) * 100 / planned).quantize(TENTH) if planned else None,
        "per_kilo": (used / weight).quantize(RATIO) if weight else None,
        "cost": _total([x.cost if x.used else Decimal(0) for x in lines], currency),
    }


def _linen(establishment_id, start, end, since, until, currency) -> list[dict]:
    """Par type : ce qui est entré, sorti et lavé. Un mouvement annulé ne compte pas."""
    moves = Movement.objects.filter(
        establishment_id=establishment_id,
        on_date__gte=start,
        on_date__lte=end,
        reversal=None,
        kind__in=[Kind.ENTRY, Kind.EXIT, Kind.COUNT],
    )
    by_type = defaultdict(list)
    for row in moves:
        by_type[row.linen_type_id].append(row)
    washed = defaultdict(int)
    for line in BatchLine.objects.filter(
        batch__establishment_id=establishment_id,
        batch__received_at__gte=since,
        batch__received_at__lt=until,
    ):
        washed[line.linen_type_id] += line.sent - line.missing
    present = defaultdict(int)
    for row in Balance.objects.filter(linen_type__establishment_id=establishment_id):
        present[row.linen_type_id] += row.quantity
    found = []
    for linen_type in LinenType.objects.filter(establishment_id=establishment_id):
        rows, total = by_type[linen_type.pk], present[linen_type.pk]
        if not (rows or total or washed[linen_type.pk]):
            continue
        out = [row for row in rows if row.kind == Kind.EXIT]
        gaps = [row for row in rows if row.kind == Kind.COUNT]
        count = washed[linen_type.pk]
        found.append(
            {
                "name": str(linen_type),
                "entered": sum(row.quantity for row in rows if row.kind == Kind.ENTRY),
                "left": [
                    {"cause": cause, "quantity": sum(r.quantity for r in out if r.cause == cause)}
                    for cause in sorted({row.cause for row in out})
                ],
                "gap": sum(r.quantity if r.to_place_id else -r.quantity for r in gaps),
                "cost": _total(
                    [
                        None if row.unit_cost is None else row.quantity * row.unit_cost
                        for row in [*out, *(r for r in gaps if r.from_place_id)]
                    ],
                    currency,
                ),
                "washed": count,
                "total": total,
                # Autant de pièces au bout de leur vie que de vies de lavage consommées.
                "worn": round(Decimal(count) / linen_type.life_washes)
                if linen_type.life_washes
                else None,
            }
        )
    return sorted(found, key=lambda row: row["name"].lower())
