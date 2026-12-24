"""Ce que la comptabilité demande aux Achats pour régler un fournisseur (Comptabilité, 8.4).

La comptabilité prépare et confirme le règlement ; elle le publie, et la facture se note payée.
"""

import datetime
from dataclasses import dataclass
from decimal import Decimal

from django.db import transaction
from django.utils import timezone

from apps.core.models import AuditLog
from apps.core.services import audit

from ..models import PurchaseInvoice, Supplier, SupplierBankAccount
from . import bank, common, credit_facts

Status = PurchaseInvoice.Status
Bank = SupplierBankAccount.Status
RECENT = datetime.timedelta(days=30)  # RG-TIE-05.
ZERO = Decimal(0)
# Pourquoi des coordonnées ne servent pas à un virement.
MISSING, PENDING, CHANGED, READY = "absentes", "a_valider", "recentes", "validees"


@dataclass(frozen=True)
class Payable:
    """Une facture contrôlée : ce qui reste à payer, ou ce que le fournisseur doit déduire."""

    invoice: PurchaseInvoice
    due: Decimal
    refund: Decimal


def _open(rows) -> list[Payable]:
    found = credit_facts.balances(rows.select_related("supplier"))
    return [
        # `due` d'une facture payée rappelle son montant : il ne reste rien à en régler.
        Payable(row.invoice, row.due if row.invoice.status == Status.PAYABLE else ZERO, row.refund)
        for row in found.values()
    ]


def payables(establishment_id) -> list[Payable]:
    """Factures à payer, et factures déjà payées qu'un avoir a diminuées depuis."""
    rows = PurchaseInvoice.objects.filter(
        establishment_id=establishment_id, status__in=PurchaseInvoice.SETTLED
    ).order_by("due_on", "invoiced_on", "pk")
    waiting = rows.filter(status=Status.PAYABLE) | rows.filter(
        status=Status.PAID, credit_notes__status="controle"
    )
    return [row for row in _open(waiting.distinct()) if row.due or row.refund]


def known(invoice_ids) -> dict:
    """{facture: `Payable`}, relu sous verrou : ni avoir ni autre règlement entre-temps."""
    rows = PurchaseInvoice.objects.filter(pk__in=invoice_ids)
    list(rows.select_for_update().order_by("pk"))
    return {row.invoice.pk: row for row in _open(rows)}


def number_used(supplier_id, number) -> bool:
    return (
        PurchaseInvoice.objects.filter(supplier_id=supplier_id, supplier_number=number)
        .exclude(status=Status.REJECTED)
        .exists()
    )


# Fournisseurs.


def suppliers_of(establishment_id):
    return Supplier.objects.filter(places__establishment_id=establishment_id).exclude(
        status__in=(Supplier.Status.MERGED, Supplier.Status.ARCHIVED)
    )


def creators(supplier_ids) -> set[str]:
    """Qui a créé ces fiches : ces personnes n'approuvent pas leur paiement (18.1)."""
    rows = Supplier.objects.filter(pk__in=supplier_ids)
    return {str(pk) for pk in rows.values_list("created_by_id", flat=True) if pk}


def bank_states(supplier_ids) -> dict:
    """{fournisseur: état de ses coordonnées bancaires}."""
    found, since = {}, timezone.now() - RECENT
    rows = SupplierBankAccount.objects.filter(
        supplier__in=supplier_ids, status__in=(Bank.ACTIVE, Bank.PENDING)
    )
    for row in rows:
        if row.status == Bank.PENDING:
            found.setdefault(row.supplier_id, PENDING)
        else:
            # Les premières coordonnées comptent comme un changement.
            found[row.supplier_id] = CHANGED if row.decided_at >= since else READY
    return found


def bank_details(supplier_id) -> dict:
    """En clair, pour le fichier de virements ; la consultation est journalisée."""
    row = SupplierBankAccount.objects.get(supplier_id=supplier_id, status=Bank.ACTIVE)
    return bank.reveal(row.pk)


# Règlements publiés par la comptabilité.


def on_paid(event) -> None:
    """Règlement confirmé, ou annulé avec un montant négatif. Chaque événement compte une fois."""
    data = event.payload
    if not data["invoice_id"]:
        return
    with transaction.atomic():
        row = common.locked(PurchaseInvoice, data["invoice_id"])
        if AuditLog.objects.filter(object_id=str(row.pk), after__event_id=str(event.pk)).exists():
            return
        before = {"status": row.status, "amount": str(row.paid_amount or ZERO)}
        row.paid_amount = (row.paid_amount or ZERO) + Decimal(data["amount"])
        row.status = Status.PAYABLE
        settled = row.paid_amount > 0 and not credit_facts.balance(row).due
        if settled:
            row.status, row.paid_on = Status.PAID, datetime.date.fromisoformat(data["paid_on"])
            row.payment_method, row.payment_reference = data["method"], data["reference"]
        else:
            row.paid_on, row.payment_method, row.payment_reference = None, "", ""
            row.paid_amount = row.paid_amount or None
        row.paid_by_id = data["confirmed_by"] if settled else None
        row.version += 1
        row.save()
        audit.record(
            "supplier_invoice.record_payment",
            row,
            before=before,
            after={
                "number": row.supplier_number,
                "status": row.status,
                "amount": str(row.paid_amount or ZERO),
                "reference": data["reference"],
                "event_id": str(event.pk),
            },
        )
        common.changed()
