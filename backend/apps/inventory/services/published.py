"""Mouvements valorisés, publiés pour la comptabilité (Comptabilité, 7.4 et 15.6).

La valeur est celle du mouvement, à son coût du moment, dans la devise principale de
l'établissement. Un transfert ne change pas la valeur du stock : il n'est pas publié.
"""

from decimal import Decimal

from apps.core.services import domain_events
from apps.socle.services import money

from ..models import StockMovement

PRODUCER, MOVED = "inventory", "inventory.stock_moved"
# Le contenu suffit à la comptabilité depuis sa première version.
VERSION = 2
ENTRY, EXIT, LOSS, SHORTAGE, SURPLUS = CAUSES = (
    "entree",
    "sortie",
    "perte",
    "manquant",
    "excedent",
)
Kind = StockMovement.Kind
ZERO = Decimal(0)


def _cause(movement) -> tuple[str, int]:
    """Ce que raconte un mouvement, et le signe qui rend sa valeur positive : une correction ou
    une marchandise rendue garde la cause d'origine, en négatif."""
    if movement.kind == Kind.ENTRY:
        return ENTRY, 1
    if movement.kind == Kind.LOSS:
        return LOSS, -1
    if movement.kind == Kind.COUNT:
        return (SURPLUS, 1) if movement.quantity > 0 else (SHORTAGE, -1)
    return EXIT, -1


def moved(movements, *, automatic=False) -> None:
    """`automatic` : sorti par une vente ; la comptabilité regroupe ces mouvements par jour."""
    rows = [row for row in movements if row.kind != Kind.TRANSFER and row.unit_cost]
    if not rows:
        return
    first = rows[0]
    currency, values = first.establishment.main_currency, {}
    for row in rows:
        cause, sign = _cause(row)
        value = money.quantize(sign * row.quantity * row.unit_cost, currency)
        key = (cause, row.item.family.strip())
        values[key] = values.get(key, ZERO) + value
    lines = [
        {"cause": cause, "family": family, "value": str(value)}
        for (cause, family), value in sorted(values.items())
        if value
    ]
    if not lines:
        return
    domain_events.publish(
        MOVED,
        {
            "movement_id": str(first.pk),
            "establishment_id": str(first.establishment_id),
            "business_date": first.business_date.isoformat(),
            "reference": first.reference,
            "reason": first.reason,
            "source_type": first.source_type,
            "source_id": str(first.source_id) if first.source_id else None,
            "automatic": automatic,
            "currency": currency,
            "lines": lines,
        },
        producer=PRODUCER,
        version=VERSION,
    )
