"""Pièces d'un client, pour la relation client : la seule source de montants (CRM, décision K3).

Hors taxe, dans la devise principale de l'organisation, avec le taux copié sur la pièce : une
variation du taux ne change pas le passé. Un avoir est négatif.
"""

import datetime

from django.utils import timezone

from apps.core.context import current
from apps.core.errors_identity import Refused
from apps.core.models import Organisation

from ..models import Invoice
from . import money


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
