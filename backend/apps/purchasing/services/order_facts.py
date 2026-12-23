"""Ce que voient l'acheteur et l'approbateur à côté d'une commande (spécifications, 6.2 et 10.2).

Tout est calculé à la lecture : une alerte informe, elle ne bloque jamais (RG-APP-05).
"""

from dataclasses import dataclass
from datetime import timedelta
from decimal import Decimal

from django.db.models import Sum
from django.utils import timezone

from apps.core.errors_identity import Refused
from apps.core.services import approvals, parameters
from apps.inventory.models import StockLevel
from apps.socle.services import money

from ..models import (
    PurchaseOrder,
    PurchaseOrderLine,
    PurchaseOrderVersion,
    PurchaseReceipt,
    PurchaseReceiptLine,
    SupplierItem,
)
from . import orders, progress, supplies

Content = PurchaseOrderVersion.Status
HUNDRED, ZERO = Decimal(100), Decimal(0)


def stock(item_ids) -> dict:
    """{article: quantité présente dans tous les dépôts}."""
    rows = StockLevel.objects.filter(item_id__in=item_ids).values("item_id")
    return {row["item_id"]: row["n"] for row in rows.annotate(n=Sum("quantity"))}


def incoming(item_ids, *, but=None) -> dict:
    """{article: quantité encore attendue}, en unité de stock, sans la commande `but`."""
    rows = PurchaseOrderLine.objects.filter(
        stock_item_id__in=item_ids,
        version__status=Content.CURRENT,
        version__order__status__in=PurchaseOrder.LIVE,
    ).exclude(version__order=but)
    return progress.waiting(rows)


def _net(line) -> Decimal:
    """Prix d'une unité de stock, remise déduite."""
    return line.unit_price * (1 - line.discount_percent / HUNDRED) / line.factor


@dataclass(frozen=True)
class Paid:
    """Dernier prix net d'une unité de stock, dans la devise de sa commande."""

    price: Decimal
    currency: str
    supplier: str


def last_paid(establishment_id, item_ids, *, before=None, but=None) -> dict:
    """{article: `Paid`} avant ce moment, tous fournisseurs, sans la commande `but` : le prix de
    la dernière réception ; à défaut, celui de la dernière commande accordée."""
    before = before or timezone.now()
    asked = (
        PurchaseOrderLine.objects.filter(
            stock_item_id__in=item_ids,
            unit_price__isnull=False,
            version__status=Content.CURRENT,
            version__order__establishment_id=establishment_id,
            version__order__status__in=(*PurchaseOrder.LIVE, PurchaseOrder.Status.CLOSED),
            version__approved_at__lt=before,
        )
        .exclude(version__order=but)
        .select_related("version__order__supplier")
        .order_by("stock_item_id", "-version__approved_at")
        .distinct("stock_item_id")
    )
    # Une réception contrepassée quitte l'historique des prix (7.6).
    got = (
        PurchaseReceiptLine.objects.filter(
            stock_item_id__in=item_ids,
            accepted__gt=0,
            receipt__status=PurchaseReceipt.Status.VALIDATED,
            receipt__establishment_id=establishment_id,
            receipt__validated_at__lt=before,
        )
        .exclude(receipt__order=but)
        .select_related("receipt__order__supplier")
        .order_by("stock_item_id", "-receipt__validated_at")
        .distinct("stock_item_id")
    )
    found = {}
    for row, price, owner in (
        *((row, _net(row), row.version.order) for row in asked),
        *((row, row.net_price, row.receipt.order) for row in got),
    ):
        found[row.stock_item_id] = Paid(price, owner.currency, owner.supplier.name)
    return found


def in_currency(amount, source, target) -> Decimal | None:
    """Sans taux, pas de comparaison : elle se tait plutôt que de se tromper."""
    try:
        return amount * money.rate(source, target)
    except Refused:
        return None


def _increase(order, line, past) -> Decimal | None:
    """Hausse en pour cent sur le dernier achat, par unité de stock."""
    if past is None or line.unit_price is None:
        return None
    old = in_currency(past.price, past.currency, order.currency)
    if not old:
        return None
    return ((_net(line) - old) / old * HUNDRED).quantize(Decimal("0.1"))


def _line_alerts(line, supply, increase, threshold) -> list[dict]:
    found = []

    def add(code, **values):
        found.append({"code": code, "line_key": line.line_key, "label": line.label, **values})

    if line.agreed_price is not None and line.unit_price is not None:
        if line.unit_price > line.agreed_price:
            add("prix_convenu", value=supplies.plain(line.agreed_price))
    if increase is not None and increase > threshold:
        add("hausse", value=supplies.plain(increase))
    if supply and supply.factor == line.factor:
        if supply.minimum and line.quantity < supply.minimum:
            add("minimum", value=supplies.plain(supply.minimum))
        if supply.multiple and line.quantity % supply.multiple:
            add("multiple", value=supplies.plain(supply.multiple))
    return found


def split(order, version) -> dict | None:
    """Plusieurs commandes rapprochées dont la somme demanderait d'autres accords (RG-APP-05)."""
    days = parameters.get("purchasing.split_window_days", order.establishment_id)
    if not days or not version.total:
        return None
    main = order.establishment.main_currency
    moment = version.submitted_at or timezone.now()
    amount = version.base_total
    if amount is None:
        amount = in_currency(version.total, order.currency, main)
    others = PurchaseOrderVersion.objects.filter(
        order__establishment_id=order.establishment_id,
        order__supplier_id=order.supplier_id,
        order__status__in=(*PurchaseOrder.ONGOING, PurchaseOrder.Status.CLOSED),
        status__in=(Content.PENDING, Content.CURRENT),
        submitted_at__gte=moment - timedelta(days=days),
        submitted_at__lte=moment,
    ).exclude(order=order)
    # Une commande en révision compte une fois, pour son montant le plus haut.
    totals = {}
    for row in others:
        totals[row.order_id] = max(totals.get(row.order_id, ZERO), row.base_total or ZERO)
    if amount is None or not totals:
        return None
    whole = amount + sum(totals.values())
    try:
        alone, together = (
            approvals.circuit(orders.KIND, order.establishment_id, value, main)
            for value in (amount, whole)
        )
    except Refused:
        return None
    if [role.pk for role in alone] == [role.pk for role in together]:
        return None
    return {
        "code": "fractionnement",
        "line_key": None,
        "label": "",
        "value": str(money.quantize(whole, main)),
        "currency": main,
        "count": len(totals) + 1,
    }


def of(order, version) -> dict:
    """Repères par ligne et alertes d'une version ; seulement tant qu'elle se décide."""
    lines = list(version.lines.all())
    ids = {line.stock_item_id for line in lines if line.stock_item_id}
    present, expected = stock(ids), incoming(ids, but=order)
    past = last_paid(order.establishment_id, ids, before=version.submitted_at, but=order)
    known = {
        row.stock_item_id: row
        for row in SupplierItem.objects.filter(supplier_id=order.supplier_id, stock_item__in=ids)
    }
    threshold = parameters.get("purchasing.price_alert_percent", order.establishment_id)
    marks, alerts = {}, []
    for line in lines:
        last = past.get(line.stock_item_id)
        increase = _increase(order, line, last)
        marks[line.line_key] = {
            "stock": present.get(line.stock_item_id, ZERO) if line.stock_item_id else None,
            "incoming": expected.get(line.stock_item_id, ZERO) if line.stock_item_id else None,
            "increase": increase,
            "last_supplier": last.supplier if last else "",
        }
        alerts += _line_alerts(line, known.get(line.stock_item_id), increase, threshold)
    supplier = order.supplier
    if supplier.minimum_order and (supplier.currency or order.currency) == order.currency:
        if version.total_ht < supplier.minimum_order:
            minimum = money.quantize(supplier.minimum_order, order.currency)
            alerts.append(
                {
                    "code": "minimum_commande",
                    "line_key": None,
                    "label": "",
                    "value": str(minimum),
                    "currency": order.currency,
                }
            )
    close = split(order, version)
    return {"marks": marks, "alerts": [*alerts, *([close] if close else [])]}
