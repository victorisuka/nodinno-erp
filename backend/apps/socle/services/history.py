"""Pièces d'un client, pour la relation client : la seule source de montants (CRM, décision K3).

Hors taxe, dans la devise principale de l'organisation, avec le taux copié sur la pièce : une
variation du taux ne change pas le passé. Un avoir est négatif.
"""

import datetime
from decimal import Decimal

from django.db.models import Sum
from django.utils import timezone

from apps.core.context import current
from apps.core.errors_identity import Refused
from apps.core.models import Organisation

from ..models import Customer, Invoice, InvoiceLine, SalesFamily
from . import invoices, money, payments


def piece_ids(establishment_id):
    return (
        Invoice.objects.filter(establishment_id=establishment_id)
        .exclude(status=Invoice.Status.DRAFT)
        .values_list("pk", flat=True)
    )


def base_currency() -> str:
    return Organisation.objects.values_list("base_currency", flat=True).get(
        pk=current().organisation_id
    )


def _in_base(piece, amount, day):
    """Vide quand aucun taux n'existait : le montant reste alors dans sa devise."""
    base = base_currency()
    if piece.currency == base:
        return amount
    if piece.main_currency == base and piece.exchange_rate is not None:
        return money.quantize(amount * piece.exchange_rate, base)
    try:
        # Autre devise de comptes : le taux connu le jour de la facture.
        end_of_day = datetime.datetime.combine(
            day, datetime.time.max, timezone.get_current_timezone()
        )
        return money.quantize(amount * money.rate(piece.currency, base, end_of_day), base)
    except Refused:
        return None


def of_piece(invoice_id) -> list[dict]:
    piece = (
        Invoice.objects.select_related("customer", "original_invoice")
        .filter(pk=invoice_id)
        .exclude(status=Invoice.Status.DRAFT)
        .first()
    )
    if piece is None or piece.customer.walk_in_establishment_id:
        return []
    credit = piece.kind == Invoice.Kind.CREDIT_NOTE
    origin = piece.original_invoice if credit else piece
    amount = -piece.total_ht if credit else piece.total_ht
    return [
        {
            "kind": "credit_note" if credit else "invoice",
            "customer_id": piece.customer_id,
            "establishment_id": piece.establishment_id,
            "occurred_on": piece.issue_date,
            "reference": piece.number,
            "amount": amount,
            "currency": piece.currency,
            "base_amount": _in_base(piece, amount, origin.issue_date),
            "reverses": str(origin.pk) if credit else "",
            "origin_type": origin.origin_type,
            "origin_id": origin.origin_id,
        }
    ]


def sale(piece_id) -> dict | None:
    """Une facture telle qu'elle est aujourd'hui, avoirs déduits, pour la fidélité. Un avoir mène à
    la facture qu'il corrige."""
    piece = Invoice.objects.exclude(status=Invoice.Status.DRAFT).filter(pk=piece_id).first()
    if piece is None:
        return None
    if piece.kind == Invoice.Kind.CREDIT_NOTE:
        piece = piece.original_invoice
    nets = {
        family: _in_base(piece, amount, piece.issue_date)
        for family, amount in invoices.net_by_family(piece.pk).items()
    }
    return {
        "id": piece.pk,
        "number": piece.number,
        "customer_id": piece.customer_id,
        "establishment_id": piece.establishment_id,
        "day": piece.issue_date,
        "made_by": piece.created_by_id,
        "settled": payments.balance_due(piece) <= 0,
        "origin_type": piece.origin_type,
        "origin_id": piece.origin_id,
        # Sans taux connu, le montant ne se convertit pas : il ne donne aucun point.
        "families": nets if None not in nets.values() else None,
    }


def sold(establishment_ids, since, *, without=()) -> dict:
    """Ventes hors taxe à des personnes connues depuis cette date, par famille, dans la devise
    principale. Une pièce sans taux vers cette devise n'est pas comptée."""
    base, found = base_currency(), {}
    rows = (
        InvoiceLine.objects.filter(
            invoice__establishment__in=establishment_ids,
            invoice__issue_date__gt=since,
            invoice__customer__kind=Customer.Kind.PERSON,
            invoice__customer__walk_in_establishment=None,
        )
        .exclude(invoice__status=Invoice.Status.DRAFT)
        .exclude(invoice__origin_type__in=without)
        .order_by()
        .values_list(
            "family",
            "invoice__kind",
            "invoice__currency",
            "invoice__main_currency",
            "invoice__exchange_rate",
        )
        .annotate(total=Sum("total_ht"))
    )
    for family, kind, currency, main, rate, total in rows:
        if currency != base:
            if main != base or rate is None:
                continue
            total = total * rate
        sign = -1 if kind == Invoice.Kind.CREDIT_NOTE else 1
        found[family] = found.get(family, Decimal(0)) + sign * total
    return {family: money.quantize(total, base) for family, total in found.items()}


def families() -> dict:
    return dict(SalesFamily.objects.order_by("name").values_list("code", "name"))


def of_origin(origin_type, origin_id) -> list[str]:
    """Factures émises pour cet objet d'un module."""
    rows = Invoice.objects.filter(
        origin_type=origin_type, origin_id=str(origin_id), kind=Invoice.Kind.INVOICE
    ).exclude(status=Invoice.Status.DRAFT)
    return [str(pk) for pk in rows.values_list("pk", flat=True)]


def loyalty(note_id) -> dict | None:
    """Remise de fidélité de la facture qu'un avoir corrige, et ce que ses avoirs en ont repris."""
    note = Invoice.objects.filter(pk=note_id, kind=Invoice.Kind.CREDIT_NOTE).first()
    original = note and note.original_invoice
    if original is None or not original.loyalty_ref:
        return None

    def total(rows) -> Decimal:
        return rows.aggregate(n=Sum("loyalty_amount"))["n"] or Decimal(0)

    amount = total(original.lines)
    notes = InvoiceLine.objects.filter(invoice__original_invoice=original)
    credited = total(notes.exclude(invoice__status=Invoice.Status.DRAFT))
    if not amount:
        return None
    return {
        "ref": original.loyalty_ref,
        "amount": amount,
        "credited": credited,
        "number": note.number,
    }
