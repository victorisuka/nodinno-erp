"""Ce qu'une facture fournisseur coûte vraiment, pour un module qui la répartit (Maintenance, 5.3).

Hors taxe récupérable, dans la devise de l'établissement, au taux de la facture. Seulement une
facture bonne à payer ou payée : avant, son montant peut encore changer.
"""

from decimal import Decimal

from django.db.models import Q

from apps.socle.services import money

from ..models import PurchaseInvoice, Supplier

LIMIT = 50


def _rows(establishment_id, supplier_id=None):
    """`supplier_id` : seulement ce fournisseur, ou la fiche qui l'a absorbé."""
    rows = PurchaseInvoice.objects.filter(
        establishment_id=establishment_id, status__in=PurchaseInvoice.SETTLED
    )
    if supplier_id:
        merged = Supplier.objects.filter(pk=supplier_id, merged_into__isnull=False)
        rows = rows.filter(
            Q(supplier_id=supplier_id) | Q(supplier_id__in=merged.values("merged_into_id"))
        )
    return rows


def _shown(row) -> dict:
    amount = sum(
        (
            line.total_ht + (Decimal(0) if line.tax_recoverable else line.total_tax)
            for line in row.lines.all()
        ),
        Decimal(0),
    )
    currency = row.base_currency or row.currency
    return {
        "id": row.pk,
        "number": row.supplier_number,
        "supplier": row.supplier.name,
        "invoiced_on": row.invoiced_on,
        "amount": money.quantize(amount * (row.exchange_rate or 1), currency),
        "currency": currency,
    }


def listing(establishment_id, query="", *, supplier_id=None) -> list[dict]:
    rows = _rows(establishment_id, supplier_id)
    if query:
        rows = rows.filter(Q(supplier_number__icontains=query) | Q(supplier__name__icontains=query))
    rows = rows.select_related("supplier").prefetch_related("lines")
    return [_shown(row) for row in rows.order_by("-invoiced_on", "-created_at")[:LIMIT]]


def locked(establishment_id, invoice_id, *, supplier_id=None) -> dict | None:
    row = _rows(establishment_id, supplier_id).select_for_update().filter(pk=invoice_id).first()
    return _shown(row) if row else None
