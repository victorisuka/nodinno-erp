"""Rapports du stock : valeur, consommation, rotation, pertes et écarts (EF-INV-11).

Tout se lit dans les mouvements, à leur journée d'exploitation. Chaque sortie garde le coût moyen
de son jour ; la valeur d'un jour passé est donc celle d'alors, pas celle d'aujourd'hui.
"""

from collections import defaultdict
from decimal import ROUND_HALF_UP, Decimal

from django.db.models import Case, DecimalField, F, Sum, When

from apps.core.models import Establishment, User
from apps.core.services import audit, spreadsheet
from apps.core.services.spreadsheet import MONEY, NUMBER, TEXT, Sheet

from ..models import StockItem, StockMovement, Warehouse
from . import units

Kind = StockMovement.Kind
ZERO, CENT, TENTH = Decimal(0), Decimal("0.01"), Decimal("0.1")
# Colonne du rapport : sortes de mouvement qu'elle regroupe. Un retour diminue la consommation.
FLOWS = {
    "entries": (Kind.ENTRY,),
    "consumption": (Kind.SALE, Kind.RETURN, Kind.EXIT),
    "losses": (Kind.LOSS,),
    "gaps": (Kind.COUNT,),
    "transfers": (Kind.TRANSFER,),
}
COLUMN = {kind: name for name, kinds in FLOWS.items() for kind in kinds}
WORTH = Sum(F("quantity") * F("unit_cost"), output_field=DecimalField())


def _cent(value) -> Decimal:
    return value.quantize(CENT, ROUND_HALF_UP)


def _averages(rows) -> dict:
    """Coût moyen de chaque article après son dernier mouvement de cette sélection."""
    last = rows.order_by("item_id", "-created_at", "-id").distinct("item_id")
    return dict(last.values_list("item_id", "average_cost"))


def _worth(quantity, cost) -> Decimal:
    """Comme sur l'écran du stock : une quantité négative ou sans coût ne vaut rien."""
    return _cent(quantity * cost) if cost is not None and quantity > 0 else _cent(ZERO)


def _ratio(consumed, opening, closing) -> Decimal | None:
    """Rotation : combien de fois le stock moyen a été consommé dans la période."""
    average = (opening + closing) / 2
    return (consumed / average).quantize(TENTH, ROUND_HALF_UP) if average > 0 else None


def worth(establishment_id, day) -> tuple[Decimal, int]:
    """(valeur du stock à la fin de ce jour, nombre de mouvements) : chaque mouvement arrondit sa
    valeur, et la comptabilité admet autant de petites unités d'écart."""
    rows = StockMovement.objects.filter(establishment_id=establishment_id, business_date__lte=day)
    held = dict(rows.values_list("item_id").annotate(total=Sum("quantity")).order_by())
    costs = _averages(rows)
    return sum((_worth(held[pk], costs.get(pk)) for pk in held), ZERO), rows.count()


def of_period(establishment_id, *, start, end, warehouse_id=None) -> dict:
    """`warehouse_id` : un seul dépôt ; le coût moyen reste celui de l'établissement."""
    place = Establishment.objects.get(pk=establishment_id)
    everywhere = StockMovement.objects.filter(establishment_id=establishment_id)
    rows = everywhere
    if warehouse_id:
        rows = rows.filter(warehouse_id=warehouse_id)
    inside = rows.filter(business_date__gte=start, business_date__lte=end)
    totals = (
        rows.filter(business_date__lte=end)
        .values("item_id")
        .annotate(
            closing=Sum("quantity"),
            opening=Sum(
                Case(When(business_date__lt=start, then="quantity"), default=ZERO),
                output_field=DecimalField(),
            ),
        )
    )
    then = _averages(everywhere.filter(business_date__lt=start))
    now = _averages(everywhere.filter(business_date__lte=end))
    flows, missing = defaultdict(lambda: defaultdict(Decimal)), {}
    worths = defaultdict(lambda: defaultdict(Decimal))
    for row in inside.values("item_id", "kind").annotate(
        n=Sum("quantity"), worth=WORTH, short=Sum("shortage")
    ):
        name, pk = COLUMN[row["kind"]], row["item_id"]
        flows[pk][name] += row["n"]
        worths[pk][name] += row["worth"] or ZERO
        missing[pk] = missing.get(pk, ZERO) + row["short"]
    articles = {
        item.pk: item for item in StockItem.objects.filter(establishment_id=establishment_id)
    }
    days = (end - start).days + 1
    items = []
    for total in totals:
        pk = total["item_id"]
        item, opening, closing = articles[pk], total["opening"], total["closing"]
        if not (opening or closing or pk in flows):
            continue
        used, spent = -flows[pk]["consumption"], -_cent(worths[pk]["consumption"])
        before, after = _worth(opening, then.get(pk)), _worth(closing, now.get(pk))
        items.append(
            {
                "item_id": pk,
                "code": item.code,
                "name": item.name,
                "family": item.family,
                "unit": item.unit,
                "opening": opening,
                "closing": closing,
                **{name: flows[pk][name] for name in FLOWS},
                "opening_value": before,
                "closing_value": after,
                **{f"{name}_value": _cent(worths[pk][name]) for name in FLOWS},
                "average_cost": now.get(pk),
                "rotation": _ratio(spent, before, after),
                # Jours que tiendrait ce qui reste, au rythme de la période.
                "coverage": int(closing * days / used) if used > 0 and closing > 0 else None,
                "idle": closing > 0 and used <= 0,
                "missing": missing.get(pk, ZERO),
            }
        )
    items.sort(key=lambda row: (row["family"].lower(), row["name"].lower()))
    return {
        "establishment": place.name,
        "currency": place.main_currency,
        "start": start,
        "end": end,
        "warehouse": Warehouse.objects.get(pk=warehouse_id).name if warehouse_id else "",
        "days": days,
        # Archivés compris : ils ont pu servir. Le rapport se lit sans droit sur les articles.
        "warehouses": list(
            Warehouse.objects.filter(establishment_id=establishment_id).order_by("name")
        ),
        "totals": _summary(items),
        "families": _families(items),
        "items": items,
        "losses": _details(inside, Kind.LOSS),
        "gaps": _details(inside, Kind.COUNT),
    }


VALUES = ["opening_value", *(f"{name}_value" for name in FLOWS), "closing_value"]


def _summary(items) -> dict:
    found = {key: sum((row[key] for row in items), _cent(ZERO)) for key in VALUES}
    moved = found["opening_value"] + sum(found[f"{name}_value"] for name in FLOWS)
    # Arrondis, et articles entrés sans coût puis valorisés par un achat.
    found["other_value"] = found["closing_value"] - moved
    found["rotation"] = _ratio(
        -found["consumption_value"], found["opening_value"], found["closing_value"]
    )
    found["without_cost"] = sum(
        1 for row in items if row["closing"] > 0 and row["average_cost"] is None
    )
    return found


def _families(items) -> list[dict]:
    groups = defaultdict(list)
    for row in items:
        groups[row["family"]].append(row)
    return [{"name": name, **_summary(rows)} for name, rows in groups.items()]


def _details(rows, kind) -> list[dict]:
    found = spreadsheet.limited(
        rows.filter(kind=kind).select_related("item", "warehouse").order_by("-created_at", "-id")
    )
    people = User.objects.filter(pk__in={row.created_by_id for row in found if row.created_by_id})
    names = {user.pk: f"{user.first_name} {user.last_name}".strip() for user in people}
    return [
        {
            "id": row.pk,
            "day": row.business_date,
            "name": row.item.name,
            "unit": row.item.unit,
            "warehouse": row.warehouse.name,
            "quantity": row.quantity,
            "value": None if row.unit_cost is None else _cent(row.quantity * row.unit_cost),
            "reason": row.reason,
            # Vide : perte demandée par le point de vente.
            "by": "" if row.source_type and kind == Kind.LOSS else names.get(row.created_by_id, ""),
        }
        for row in found
    ]


def workbook(establishment_id, content) -> dict:
    """Les mêmes chiffres, une feuille par bloc ; l'export laisse une trace."""
    money = content["currency"]
    content = {
        **content,
        **{
            key: [{**row, "unit": units.label(row["unit"])} for row in content[key]]
            for key in ("items", "losses", "gaps")
        },
    }
    value = [
        (f"Début ({money})", MONEY),
        ("Entrées", MONEY),
        ("Consommation", MONEY),
        ("Pertes", MONEY),
        ("Écarts d'inventaire", MONEY),
        ("Transferts", MONEY),
        (f"Fin ({money})", MONEY),
    ]
    detail = [
        ("Date", spreadsheet.DATE),
        ("Article", TEXT),
        ("Dépôt", TEXT),
        ("Quantité", NUMBER),
        ("Unité", TEXT),
        (f"Valeur ({money})", MONEY),
        ("Motif", TEXT),
        ("Par", TEXT),
    ]
    keys = ("day", "name", "warehouse", "quantity", "unit", "value", "reason", "by")
    head = [("Famille", TEXT), ("Code", TEXT), ("Article", TEXT), ("Unité", TEXT)]
    named = ("family", "code", "name", "unit")
    quantities = ["opening", *FLOWS, "closing"]
    sheets = [
        Sheet(
            "Valeur par famille",
            [("Famille", TEXT), *value],
            [
                [row["name"] or "Sans famille", *(row[key] for key in VALUES)]
                for row in [*content["families"], {**content["totals"], "name": "Total"}]
            ],
        ),
        Sheet(
            "Valeur par article",
            [*head, *value],
            [[row[key] for key in (*named, *VALUES)] for row in content["items"]],
        ),
        Sheet(
            "Quantités",
            [
                *head,
                ("Début", NUMBER),
                *((title, NUMBER) for title, _ in value[1:-1]),
                ("Fin", NUMBER),
                ("Vendu sans stock", NUMBER),
            ],
            [[row[key] for key in (*named, *quantities, "missing")] for row in content["items"]],
        ),
        Sheet(
            "Rotation",
            [*head, ("Rotation", NUMBER), ("Jours de stock", NUMBER), ("Sans consommation", TEXT)],
            [
                [
                    *(row[key] for key in named),
                    row["rotation"],
                    row["coverage"],
                    "oui" if row["idle"] else "",
                ]
                for row in content["items"]
            ],
        ),
        Sheet("Pertes", detail, [[row[key] for key in keys] for row in content["losses"]]),
        Sheet(
            "Écarts d'inventaire", detail, [[row[key] for key in keys] for row in content["gaps"]]
        ),
    ]
    place = Establishment.objects.get(pk=establishment_id)
    period = {"from": str(content["start"]), "to": str(content["end"])}
    audit.record("stock_report.export", place, after={**period, "warehouse": content["warehouse"]})
    return {
        "name": f"stock-{content['start']}-{content['end']}.xlsx",
        "content": spreadsheet.build(sheets),
    }
