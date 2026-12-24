"""Ce que les commandes engagent encore, pour la prévision de trésorerie (Comptabilité, 9.4)."""

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from ..models import PurchaseOrder, PurchaseOrderVersion
from . import invoice_facts, invoices, orders, progress, receipts

ZERO = Decimal(0)


@dataclass
class Commitment:
    number: str
    supplier: str
    currency: str
    amount: Decimal
    due_on: date


def open_orders(establishment_id, today) -> list[Commitment]:
    """Commandes approuvées, pour la part qu'aucune facture contrôlée ne couvre, taxes comprises.
    Une commande soldée n'engage que ce qui a été reçu. L'échéance suit la condition de paiement,
    comptée depuis la livraison attendue, ou depuis aujourd'hui si elle est passée."""
    rows = list(
        receipts.with_due(invoice_facts.billable(establishment_id)).select_related("supplier")
    )
    ids = [row.pk for row in rows]
    billed = invoice_facts.taken(ids, settled=True)
    got = progress.accepted(ids)
    versions = {
        version.order_id: version
        for version in PurchaseOrderVersion.objects.filter(
            order__in=ids, status=orders.Content.CURRENT
        )
        .select_related("payment_term")
        .prefetch_related("lines", "fees")
    }
    found = []
    for order in rows:
        version, amount = versions.get(order.pk), ZERO
        if version is None:
            continue
        closed = order.status == PurchaseOrder.Status.CLOSED
        for line in version.lines.all():
            key = (order.pk, line.line_key)
            ordered = progress.ordered(line)
            wanted = got.get(key, ZERO) if closed else max(ordered, got.get(key, ZERO))
            left = wanted - billed.get(key, ZERO)
            if ordered and left > invoice_facts.DUST:
                amount += (line.total_ht + line.total_tax) * left / ordered
        received = any(got.get((order.pk, line.line_key)) for line in version.lines.all())
        fees = {}
        for fee in version.fees.all():
            before = fees.get(fee.kind, (ZERO, ZERO))
            fees[fee.kind] = (
                before[0] + fee.amount,
                before[1] + fee.total_ht + fee.total_tax,
            )
        for kind, (net, gross) in fees.items():
            left = net - billed.get((order.pk, invoice_facts.fee(kind)), ZERO)
            if net and left > 0 and (received or not closed):
                amount += gross * left / net
        if amount > 0:
            day = max(order.due or today, today)
            found.append(
                Commitment(
                    number=order.number,
                    supplier=order.supplier.name,
                    currency=order.currency,
                    amount=amount.quantize(Decimal("0.01")),
                    due_on=invoices.due_date(version.payment_term, day),
                )
            )
    return found
