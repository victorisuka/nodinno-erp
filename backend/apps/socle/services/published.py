"""Événements métier du Socle (spécifications 11.3) : contenu de chaque événement publié.

Chaque fonction est appelée dans la transaction du fait. Le contenu se suffit à lui-même :
la Comptabilité doit pouvoir en tirer ses écritures sans relire les tables du Socle.
Montants en texte, à la précision de leur devise ; dates au format ISO.
"""

from collections import defaultdict
from decimal import Decimal

from django.db.models import Sum
from django.utils import timezone

from apps.core.services import domain_events, sequences

from ..models import InvoiceLineTax, PaymentAllocation, PaymentMethod
from . import money, taxes

PRODUCER = "socle"
# Contenu complété pour la Comptabilité (lot C-L3) : taxes par famille, client, date, affectations.
COMPLETE = 2


def _amount(value, currency) -> str:
    return str(money.quantize(Decimal(value or 0), currency))


def _publish(kind, payload, version=1):
    return domain_events.publish(kind, payload, producer=PRODUCER, version=version)


def _customer(customer) -> dict:
    return {
        "customer_id": str(customer.pk),
        "customer_number": customer.number,
        "customer_name": customer.display_name,
        # Fiche générique d'un établissement : une vente sans identité (RG-CLI-07).
        "walk_in": customer.walk_in_establishment_id is not None,
    }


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


def _sales(invoice) -> list[dict]:
    """Par famille de vente : hors taxe, et chaque taxe avec son taux et sa base."""
    code, sales = invoice.currency, {}
    lines = list(invoice.lines.prefetch_related("taxes"))
    known = taxes.known(tax.tax_code for line in lines for tax in line.taxes.all())
    for line in lines:
        row = sales.setdefault(line.family, {"total_ht": Decimal(0), "taxes": {}})
        row["total_ht"] += line.total_ht
        amounts = {tax.tax_code: tax.amount for tax in line.taxes.all()}
        for tax in line.taxes.all():
            base = taxes.base_of(line.total_ht, tax.tax_code, amounts, known)
            amount, before = row["taxes"].get((tax.tax_code, tax.rate), (Decimal(0), Decimal(0)))
            row["taxes"][tax.tax_code, tax.rate] = (
                amount + tax.amount,
                None if base is None else before + base,
            )
    return [
        {
            "family": family,
            "total_ht": _amount(row["total_ht"], code),
            "taxes": [
                {
                    "code": tax,
                    "rate": str(rate),
                    "base": None if base is None else _amount(base, code),
                    "amount": _amount(value, code),
                }
                for (tax, rate), (value, base) in sorted(row["taxes"].items())
            ],
        }
        for family, row in sorted(sales.items())
    ]


def _piece(invoice) -> dict:
    code = invoice.currency
    families = defaultdict(Decimal)
    for row in invoice.lines.values("family").annotate(total=Sum("total_ht")):
        families[row["family"] or ""] += row["total"] or 0
    rates = (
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
        **_customer(invoice.customer),
        "charges_posted": invoice.charges_posted,
        "sales_point": invoice.sales_point,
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
        "sales": _sales(invoice),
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
            for t in rates
        ],
    }


def invoice_issued(invoice):
    _publish("invoice.issued", _piece(invoice), COMPLETE)


def _allocations(rows) -> list[dict]:
    """Affectations, ou libérations en négatif, avec de quoi reconnaître la facture."""
    return [
        {
            "payment_id": str(a.payment_id),
            "payment_currency": a.payment.currency,
            "payment_rate": str(a.payment.exchange_rate),
            "payment_at": a.payment.received_at.isoformat(),
            "invoice_id": str(a.invoice_id),
            "invoice_number": a.invoice.number,
            "amount": _amount(a.amount, a.payment.currency),
            "invoice_amount": _amount(a.invoice_amount, a.invoice.currency),
            "invoice_currency": a.invoice.currency,
            "invoice_rate": str(a.invoice.exchange_rate),
            "invoice_date": a.invoice.issue_date.isoformat(),
            "rate": str(a.rate),
            **_customer(a.invoice.customer),
            "payer": _customer(a.payment.customer),
        }
        for a in rows
    ]


def credit_note_issued(note, released, rows=()):
    original = note.original_invoice
    _publish(
        "credit_note.issued",
        {
            **_piece(note),
            "original_invoice_id": str(original.pk),
            "original_number": original.number,
            "original_date": original.issue_date.isoformat(),
            "reason": note.reason,
            # Part déjà payée de la facture, redevenue crédit du client.
            "released": _amount(released, note.currency),
            "allocations": _allocations(rows),
        },
        COMPLETE,
    )


def cash_account(establishment_id, currency) -> str:
    """Compte réglé sur le moyen « espèces » de cette devise, s'il l'est."""
    rows = PaymentMethod.objects.filter(
        establishment_id=establishment_id,
        kind=PaymentMethod.Kind.CASH,
        currency=currency,
        active=True,
    )
    return rows.order_by("code").values_list("accounting_account", flat=True).first() or ""


def _payment(payment, at=None) -> dict:
    """`at` : moment du fait raconté, si ce n'est pas celui de l'encaissement."""
    method, details = payment.method, payment.details or {}
    change = None
    if details.get("change_currency", payment.currency) != payment.currency:
        change = {
            "tendered": details["tendered"],
            "amount": details["change"],
            "currency": details["change_currency"],
            "accounting_account": cash_account(
                payment.establishment_id, details["change_currency"]
            ),
        }
    return {
        "payment_id": str(payment.pk),
        "number": payment.number,
        "received_at": payment.received_at.isoformat(),
        "establishment_id": str(payment.establishment_id),
        "business_date": sequences.operating_date(
            payment.establishment, at or payment.received_at
        ).isoformat(),
        **_customer(payment.customer),
        "method": method.code,
        "method_kind": method.kind,
        "accounting_account": method.accounting_account,
        # Celle de la banque ou de l'opérateur : elle se retrouve sur le relevé.
        "reference": payment.reference,
        "amount": _amount(payment.amount, payment.currency),
        "tip": _amount(payment.tip, payment.currency),
        "currency": payment.currency,
        "main_currency": payment.main_currency,
        "exchange_rate": str(payment.exchange_rate),
        "origin_type": payment.origin_type,
        "origin_id": payment.origin_id,
        "cash_session_id": str(payment.cash_session_id) if payment.cash_session_id else None,
        # Monnaie rendue dans une autre devise : deux tiroirs bougent.
        "change": change,
    }


def payment_validated(payment, allocations=()):
    """`allocations` : factures réglées par le même geste."""
    _publish(
        "payment.validated",
        {**_payment(payment, payment.validated_at), "allocations": _allocations(allocations)},
        COMPLETE,
    )


def payment_allocated(payment, allocations, direct=False):
    """`direct` : faite avec l'encaissement, déjà racontée par `payment.validated`."""
    _publish(
        "payment.allocated",
        {
            **_payment(payment, timezone.now()),
            "direct": direct,
            "allocations": _allocations(allocations),
        },
        COMPLETE,
    )


def payment_reversed(payment, operation, unpaid_cheque):
    _publish(
        "payment.reversed",
        {
            **_payment(payment, operation.created_at),
            "operation_id": str(operation.pk),
            "reason": operation.reason,
            "unpaid_cheque": unpaid_cheque,
            "allocations": _allocations(
                PaymentAllocation.objects.filter(operation=operation)
                .select_related("invoice__customer", "payment__customer")
                .order_by("created_at", "id")
            ),
        },
        COMPLETE,
    )


def payment_refunded(payment, operation):
    _publish(
        "payment.refunded",
        {
            **_payment(payment, operation.created_at),
            "operation_id": str(operation.pk),
            "refunded": _amount(operation.amount, payment.currency),
            "reason": operation.reason,
            "approval_id": str(operation.approval_id) if operation.approval_id else None,
        },
        COMPLETE,
    )


def cash_moved(movement, origin=None):
    """Dépôt, retrait ou dépense de caisse ; les encaissements ont leur propre événement."""
    session = movement.session
    _publish(
        "cash_movement.recorded",
        {
            "movement_id": str(movement.pk),
            "session_id": str(session.pk),
            "establishment_id": str(session.establishment_id),
            "register": session.register.code,
            "kind": movement.kind,
            "amount": _amount(movement.amount, movement.currency),
            "currency": movement.currency,
            "accounting_account": cash_account(session.establishment_id, movement.currency),
            "reason": movement.reason,
            "reference": movement.reference,
            "business_date": sequences.operating_date(session.establishment).isoformat(),
            **({"origin": origin} if origin else {}),
        },
        COMPLETE,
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
            "business_date": sequences.operating_date(
                session.establishment, session.closed_at
            ).isoformat(),
            "discrepancy_reason": session.discrepancy_reason,
            "counts": [
                {
                    "currency": c.currency,
                    "opening_float": _amount(c.opening_float, c.currency),
                    "expected": _amount(c.expected, c.currency),
                    "counted": _amount(c.counted, c.currency),
                    "difference": _amount(c.difference, c.currency),
                    "accounting_account": cash_account(session.establishment_id, c.currency),
                }
                for c in session.counts.order_by("currency")
            ],
        },
        COMPLETE,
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
