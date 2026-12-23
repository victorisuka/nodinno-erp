"""Événements métier du Socle (spécifications 11.3) : contenu de chaque événement publié.

Chaque fonction est appelée dans la transaction du fait. Le contenu se suffit à lui-même :
la Comptabilité doit pouvoir en tirer ses écritures sans relire les tables du Socle.
Montants en texte, à la précision de leur devise ; dates au format ISO.
"""

from collections import defaultdict
from decimal import Decimal

from django.db.models import Sum

from apps.core.services import domain_events

from ..models import InvoiceLineTax
from . import money

PRODUCER = "socle"


def _amount(value, currency) -> str:
    return str(money.quantize(Decimal(value or 0), currency))


def _publish(kind, payload, version=1):
    return domain_events.publish(kind, payload, producer=PRODUCER, version=version)


def customer_created(customer):
    _publish(
        "customer.created",
        {
            "customer_id": str(customer.pk),
            "number": customer.number,
            "kind": customer.kind,
            "category": customer.category,
            "name": customer.display_name,
            "company_id": str(customer.company_id) if customer.company_id else None,
        },
    )


def customer_merged(kept, merged):
    _publish(
        "customer.merged",
        {
            "customer_id": str(kept.pk),
            "number": kept.number,
            "merged_customer_id": str(merged.pk),
            "merged_number": merged.number,
        },
    )


def _piece(invoice) -> dict:
    code = invoice.currency
    families = defaultdict(Decimal)
    for row in invoice.lines.values("family").annotate(total=Sum("total_ht")):
        families[row["family"] or ""] += row["total"] or 0
    taxes = (
        InvoiceLineTax.objects.filter(line__invoice=invoice)
        .values("tax_code", "tax_name", "rate", "mode")
        .annotate(amount=Sum("amount"))
        .order_by("tax_code")
    )
    return {
        "invoice_id": str(invoice.pk),
        "kind": invoice.kind,
        "number": invoice.number,
        "issue_date": invoice.issue_date.isoformat(),
        "due_date": invoice.due_date.isoformat() if invoice.due_date else None,
        "legal_entity_id": str(invoice.legal_entity_id),
        "establishment_id": str(invoice.establishment_id),
        "customer_id": str(invoice.customer_id),
        "customer_number": invoice.customer_snapshot.get("number", ""),
        "currency": code,
        "main_currency": invoice.main_currency,
        "exchange_rate": str(invoice.exchange_rate),
        "total_ht": _amount(invoice.total_ht, code),
        "total_tax": _amount(invoice.total_tax, code),
        "total": _amount(invoice.total, code),
        "origin_type": invoice.origin_type,
        "origin_id": invoice.origin_id,
        # Note partagée entre payeurs : groupe et rang de la part (section 5.5).
        "billing_group_id": str(invoice.billing_group_id) if invoice.billing_group_id else None,
        "part_number": invoice.part_number,
        "families": [
            {"family": family, "total_ht": _amount(total, code)}
            for family, total in sorted(families.items())
        ],
        "taxes": [
            {
                "code": t["tax_code"],
                "name": t["tax_name"],
                "rate": str(t["rate"]),
                "mode": t["mode"],
                "amount": _amount(t["amount"], code),
            }
            for t in taxes
        ],
    }


def invoice_issued(invoice):
    _publish("invoice.issued", _piece(invoice))


def credit_note_issued(note, released):
    original = note.original_invoice
    _publish(
        "credit_note.issued",
        {
            **_piece(note),
            "original_invoice_id": str(original.pk),
            "original_number": original.number,
            "reason": note.reason,
            # Part déjà payée de la facture, redevenue crédit du client.
            "released": _amount(released, note.currency),
        },
    )


def _payment(payment) -> dict:
    method = payment.method
    return {
        "payment_id": str(payment.pk),
        "number": payment.number,
        "received_at": payment.received_at.isoformat(),
        "establishment_id": str(payment.establishment_id),
        "customer_id": str(payment.customer_id),
        "method": method.code,
        "method_kind": method.kind,
        "accounting_account": method.accounting_account,
        "amount": _amount(payment.amount, payment.currency),
        "tip": _amount(payment.tip, payment.currency),
        "currency": payment.currency,
        "main_currency": payment.main_currency,
        "exchange_rate": str(payment.exchange_rate),
        "origin_type": payment.origin_type,
        "origin_id": payment.origin_id,
        "cash_session_id": str(payment.cash_session_id) if payment.cash_session_id else None,
    }


def payment_validated(payment):
    _publish("payment.validated", _payment(payment))


def payment_allocated(payment, allocations):
    _publish(
        "payment.allocated",
        {
            **_payment(payment),
            "allocations": [
                {
                    "invoice_id": str(a.invoice_id),
                    "amount": _amount(a.amount, payment.currency),
                    "invoice_amount": _amount(a.invoice_amount, a.invoice.currency),
                    "invoice_currency": a.invoice.currency,
                    "rate": str(a.rate),
                }
                for a in allocations
            ],
        },
    )


def payment_reversed(payment, operation, unpaid_cheque):
    _publish(
        "payment.reversed",
        {
            **_payment(payment),
            "operation_id": str(operation.pk),
            "reason": operation.reason,
            "unpaid_cheque": unpaid_cheque,
        },
    )


def payment_refunded(payment, operation):
    _publish(
        "payment.refunded",
        {
            **_payment(payment),
            "operation_id": str(operation.pk),
            "refunded": _amount(operation.amount, payment.currency),
            "reason": operation.reason,
            "approval_id": str(operation.approval_id) if operation.approval_id else None,
        },
    )


def cash_session_validated(session):
    _publish(
        "cash_session.validated",
        {
            "session_id": str(session.pk),
            "establishment_id": str(session.establishment_id),
            "register": session.register.code,
            "cashier_id": str(session.opened_by_id),
            "opened_at": session.opened_at.isoformat(),
            "closed_at": session.closed_at.isoformat() if session.closed_at else None,
            "discrepancy_reason": session.discrepancy_reason,
            "counts": [
                {
                    "currency": c.currency,
                    "opening_float": _amount(c.opening_float, c.currency),
                    "expected": _amount(c.expected, c.currency),
                    "counted": _amount(c.counted, c.currency),
                    "difference": _amount(c.difference, c.currency),
                }
                for c in session.counts.order_by("currency")
            ],
        },
    )


def gift_card_sold(card):
    # Le code est un titre au porteur : il ne circule pas dans les événements.
    _publish(
        "gift_card.sold",
        {
            "gift_card_id": str(card.pk),
            "establishment_id": str(card.establishment_id),
            "amount": _amount(card.amount, card.currency),
            "currency": card.currency,
            "valid_until": card.valid_until.isoformat(),
            "sale_payment_id": str(card.sale_payment_id),
        },
    )


def gift_card_used(card, payment):
    _publish(
        "gift_card.used",
        {
            "gift_card_id": str(card.pk),
            "payment_id": str(payment.pk),
            "amount": _amount(payment.amount, card.currency),
            "currency": card.currency,
        },
    )


def exchange_rate_changed(rate):
    _publish(
        "exchange_rate.changed",
        {
            "source": rate.source,
            "target": rate.target,
            "rate": str(rate.rate),
            "valid_at": rate.valid_at.isoformat(),
        },
    )
