"""Tableau du linge (E190) : besoin, total et répartition de chaque type."""

from collections import defaultdict

from ..models import Balance, Count, Discard, LinenType, ListStatus, Place, State
from . import batches, cleaning, restock, stock
from .types import Needs


def of(establishment_id) -> dict:
    needs = Needs(establishment_id)
    found, places = defaultdict(lambda: defaultdict(int)), defaultdict(list)
    rows = Balance.objects.filter(linen_type__establishment_id=establishment_id, quantity__gt=0)
    for row in rows.select_related("place"):
        found[row.linen_type_id][row.place.state] += row.quantity
        places[row.place_id].append({"linen_type_id": row.linen_type_id, "quantity": row.quantity})
    waiting = defaultdict(int)
    for pk, quantity in Discard.objects.filter(
        establishment_id=establishment_id, status=Discard.Status.WAITING
    ).values_list("linen_type_id", "quantity"):
        waiting[pk] += quantity
    counting = set(
        Count.objects.filter(
            establishment_id=establishment_id, status__in=Count.ONGOING
        ).values_list("place_id", flat=True)
    )
    asked, in_stock = restock.asked(establishment_id), stock.active(establishment_id)
    types = []
    for row in LinenType.objects.filter(
        establishment_id=establishment_id, status=ListStatus.ACTIVE
    ).prefetch_related("allotments"):
        need, states = needs.of(row.allotments.all()), found[row.pk]
        total = sum(states.values())
        types.append(
            {
                "id": row.pk,
                "name": str(row),
                "need": need,
                "total": total,
                "missing": None if need is None else max(need - total, 0),
                "states": [{"state": s, "quantity": states[s]} for s in State.values],
                "waiting": waiting[row.pk],
                "asked": asked.get(row.pk, []),
                "linked": row.stock_item_ref is not None and in_stock,
                "uniform": row.uniform,
            }
        )
    return {
        "types": sorted(types, key=lambda t: t["name"].lower()),
        **batches.watch(establishment_id),
        "cleaning": cleaning.today(establishment_id),
        "places": [
            {
                "id": row.pk,
                "name": row.name,
                "state": row.state,
                "counting": row.pk in counting,
                "lines": places[row.pk],
            }
            for row in Place.objects.filter(
                establishment_id=establishment_id, status=ListStatus.ACTIVE
            ).order_by("name")
        ],
    }
