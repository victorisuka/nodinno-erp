"""Ce qui est déjà arrivé d'une commande, compté en unité de stock.

Une ligne garde sa clé d'une version à l'autre (15.2) : les réceptions s'additionnent par clé.
"""

from decimal import Decimal

from django.db.models import F, Sum

from apps.core.errors_identity import Refused
from apps.inventory.services.units import PRECISION

from ..models import PurchaseOrder, PurchaseOrderVersion, PurchaseReceipt, PurchaseReceiptLine

ZERO = Decimal(0)
NONE, PARTIAL, COMPLETE = "aucune", "partielle", "complete"
STATES = (NONE, PARTIAL, COMPLETE)


def accepted(order_ids) -> dict:
    """{(commande, clé de ligne): quantité acceptée}, sans les réceptions contrepassées."""
    rows = (
        PurchaseReceiptLine.objects.filter(
            receipt__order__in=order_ids, receipt__status=PurchaseReceipt.Status.VALIDATED
        )
        .values("receipt__order_id", "line_key")
        .annotate(n=Sum(F("accepted") * F("factor")))
    )
    return {
        (row["receipt__order_id"], row["line_key"]): row["n"].quantize(PRECISION) for row in rows
    }


def ordered(line) -> Decimal:
    return (line.quantity * line.factor).quantize(PRECISION)


def state(version, got) -> str:
    """Avancement d'une version (décision A5) ; `got` : résultat de `accepted`."""
    lines = list(version.lines.all())
    have = [got.get((version.order_id, line.line_key), ZERO) for line in lines]
    if not any(have):
        return NONE
    whole = all(n >= ordered(line) for n, line in zip(have, lines, strict=True))
    return COMPLETE if whole else PARTIAL


def has_receipts(order, *statuses) -> bool:
    return order.receipts.filter(status__in=statuses).exists()


def covers(order, version) -> None:
    """Une version ne descend pas sous ce qui est déjà reçu (RG-BCO-04)."""
    got = accepted([order.pk])
    lines = {line.line_key: line for line in version.lines.all()}
    short = []
    for (_, key), quantity in got.items():
        line = lines.get(key)
        # Un surplus accepté ne compte pas : la quantité commandée n'a pas à le rattraper.
        if quantity > 0 and (line is None or ordered(line) < min(quantity, _asked(order, key))):
            short.append(line.label if line else _label(order, key))
    if short:
        raise Refused(
            f"Déjà reçu en plus grande quantité : {', '.join(sorted(short))}.",
            code="QUANTITE_DEJA_RECUE",
        )


def _valid_line(order, key):
    version = order.versions.filter(status=PurchaseOrderVersion.Status.CURRENT).first()
    return version.lines.filter(line_key=key).first() if version else None


def _asked(order, key) -> Decimal:
    line = _valid_line(order, key)
    return ordered(line) if line else ZERO


def _label(order, key) -> str:
    line = _valid_line(order, key)
    return line.label if line else ""


def waiting(rows) -> dict:
    """{article: quantité encore attendue} pour des lignes de versions en vigueur."""
    rows = list(rows.select_related("version"))
    got, found = accepted({row.version.order_id for row in rows}), {}
    for row in rows:
        left = ordered(row) - got.get((row.version.order_id, row.line_key), ZERO)
        if left > 0:
            found[row.stock_item_id] = found.get(row.stock_item_id, ZERO) + left
    return found


def receivable(order) -> bool:
    return order.status in PurchaseOrder.LIVE
