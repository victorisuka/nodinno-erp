"""Nature comptable des familles d'articles : elle choisit les comptes d'achat et de stock (7.4)."""

from django.db import transaction

from apps.core.errors_identity import Refused
from apps.core.services import audit
from apps.inventory.models import StockItem

from ..models import StockFamily
from . import common, ledgers


def listing(ledger) -> list[dict]:
    """Familles utilisées par les articles, et celles déjà réglées ; sans nature d'abord."""
    known = {row.name.casefold(): row for row in StockFamily.objects.filter(ledger=ledger)}
    names = {row.name.casefold(): row.name for row in known.values()}
    counts = {}
    places = ledgers.places(ledger.legal_entity_id)
    items = StockItem.objects.filter(establishment__in=places)
    for name in items.values_list("family", flat=True):
        key = name.strip().casefold()
        names.setdefault(key, name.strip())
        counts[key] = counts.get(key, 0) + 1
    rows = [
        {
            "name": name,
            "nature": known[key].nature if key in known else "",
            "items": counts.get(key, 0),
        }
        for key, name in names.items()
    ]
    return sorted(rows, key=lambda row: (row["nature"] != "", row["name"].casefold()))


def save(ledger_id, rows) -> None:
    """Vaut pour les pièces à venir et celles qui se rejouent ; les écritures passées restent."""
    with transaction.atomic():
        ledger = common.lock(ledger_id)
        known = {row.name.casefold(): row for row in StockFamily.objects.filter(ledger=ledger)}
        seen = set()
        for item in rows:
            name = item["name"].strip()
            if name.casefold() in seen:
                raise Refused(f"La famille « {name} » est citée deux fois.", code="DOUBLON")
            seen.add(name.casefold())
            row = known.get(name.casefold()) or StockFamily(ledger=ledger, name=name)
            before = row.nature
            if before == item["nature"]:
                continue
            row.nature = item["nature"]
            row.save()
            audit.record(
                "stock_family.set_nature",
                row,
                before={"nature": before},
                after={"family": name, "nature": row.nature},
            )
        common.changed()
