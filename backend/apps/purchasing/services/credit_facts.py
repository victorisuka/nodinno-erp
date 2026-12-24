"""Avoirs attendus et reçus d'une facture, et ce qu'il reste à payer (spécifications, 9.2).

Un avoir répond à un écart de la facture, à un retour, ou à rien d'attendu. Chaque attente est
suivie seule : un geste commercial ne remplace pas l'avoir d'un retour.
"""

from collections import defaultdict
from dataclasses import dataclass, field
from decimal import Decimal

from apps.core.services import sequences
from apps.inventory.services import movements
from apps.socle.models import Currency
from apps.socle.services import money

from ..models import (
    PurchaseCreditNote,
    PurchaseInvoice,
    PurchaseReturn,
    PurchaseReturnCredit,
)

Kind = PurchaseCreditNote.Kind
ZERO, ONE = Decimal(0), Decimal(1)


@dataclass
class Expected:
    """Un avoir attendu sur une facture."""

    invoice: PurchaseInvoice
    kind: str
    amount: Decimal
    # Vide : un écart de la facture elle-même.
    source: PurchaseReturn | None = None
    received: Decimal = ZERO
    left: Decimal = ZERO


@dataclass
class Balance:
    invoice: PurchaseInvoice
    expected: list = field(default_factory=list)
    credited: Decimal = ZERO

    @property
    def awaited(self) -> Decimal:
        return sum((row.left for row in self.expected), ZERO)

    @property
    def due(self) -> Decimal:
        """À payer : ce qui attend un avoir reste en litige (8.4)."""
        left = self.invoice.total - self.credited - self.awaited
        if self.invoice.status == PurchaseInvoice.Status.PAYABLE:
            left -= self.invoice.paid_amount or ZERO  # Réglée en partie.
        return money.quantize(max(left, ZERO), self.invoice.currency)

    @property
    def refund(self) -> Decimal:
        """Déjà réglée : ce que le fournisseur doit rendre ou déduire d'un prochain règlement."""
        if self.invoice.paid_amount is None:
            return ZERO
        over = self.invoice.paid_amount - (self.invoice.total - self.credited)
        return money.quantize(max(over, ZERO), self.invoice.currency)


def balances(invoices) -> dict:
    """{facture: `Balance`}. Seul un avoir contrôlé compte (RG-RET-06)."""
    found = {row.pk: Balance(row) for row in invoices}
    if not found:
        return found
    returned, parts = {}, defaultdict(int)
    for row in PurchaseReturnCredit.objects.filter(
        invoice_line__invoice__in=found,
        return_line__purchase_return__status=PurchaseReturn.Status.VALIDATED,
    ).select_related("return_line__purchase_return", "invoice_line"):
        source, pk = row.return_line.purchase_return, row.invoice_line.invoice_id
        entry = returned.setdefault(
            (pk, source.pk), Expected(found[pk].invoice, Kind.RETURN, ZERO, source)
        )
        entry.amount += row.amount
        parts[(pk, source.pk)] += 1
    for balance in found.values():
        invoice = balance.invoice
        if invoice.status in PurchaseInvoice.SETTLED and invoice.disputed:
            balance.expected.append(Expected(invoice, Kind.GAP, invoice.disputed))
    for (pk, _), entry in returned.items():
        found[pk].expected.append(entry)
    got = defaultdict(Decimal)
    for note in PurchaseCreditNote.objects.filter(
        invoice__in=found, status=PurchaseCreditNote.Status.APPROVED
    ):
        found[note.invoice_id].credited += note.total
        got[(note.invoice_id, note.kind, note.purchase_return_id)] += note.total
    decimals = dict(Currency.objects.values_list("code", "decimals"))
    for pk, balance in found.items():
        # Le fournisseur arrondit à sa façon : une unité de compte par ligne n'est pas une dette.
        unit = ONE.scaleb(-decimals[balance.invoice.currency])
        for entry in balance.expected:
            source = entry.source.pk if entry.source else None
            entry.received = got[(pk, entry.kind, source)]
            left, allowed = entry.amount - entry.received, unit * max(parts[(pk, source)], 1)
            entry.left = left if left > allowed or not entry.received else ZERO
            entry.left = max(entry.left, ZERO)
    return found


def balance(invoice) -> Balance:
    return balances([invoice])[invoice.pk]


def expected(place) -> list[dict]:
    """Avoirs attendus et non reçus, le plus ancien d'abord (9.2)."""
    today = movements.day_of(place.pk)
    waiting = PurchaseInvoice.objects.filter(
        establishment=place, status__in=PurchaseInvoice.SETTLED
    )
    returned = PurchaseReturnCredit.objects.filter(
        invoice_line__invoice__establishment=place,
        return_line__purchase_return__status=PurchaseReturn.Status.VALIDATED,
    ).values("invoice_line__invoice_id")
    rows = list(
        (waiting.filter(disputed__gt=0) | waiting.filter(pk__in=returned)).select_related(
            "supplier"
        )
    )
    found = []
    for balance_ in balances(rows).values():
        for entry in balance_.expected:
            if not entry.left:
                continue
            invoice, source = entry.invoice, entry.source
            since = (
                source.returned_on
                if source
                else sequences.operating_date(place, invoice.approved_at)
            )
            found.append(
                {
                    "invoice_id": invoice.pk,
                    "invoice_number": invoice.supplier_number,
                    "supplier_id": invoice.supplier_id,
                    "supplier": invoice.supplier.name,
                    "kind": entry.kind,
                    "return_id": source.pk if source else None,
                    "return_number": source.number if source else "",
                    "since": since,
                    "days": max((today - since).days, 0),
                    "amount": entry.amount,
                    "received": entry.received,
                    "left": entry.left,
                    "currency": invoice.currency,
                }
            )
    return sorted(found, key=lambda row: (row["since"], row["supplier"].lower()))
