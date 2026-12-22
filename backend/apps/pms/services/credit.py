"""Compte société : encours et plafond de crédit (9.2, RG-AGE-05, RG-FOL-07 ; lot P-L9).

Une société règle sur compte quand sa fiche du Socle porte un plafond. Au-delà, l'opération
est refusée tant qu'un responsable ne l'accepte pas, avec un motif journalisé. Les nuitées
d'un séjour déjà commencé ne sont jamais bloquées.
"""

from decimal import Decimal

from apps.core.errors_identity import Refused
from apps.core.services import audit
from apps.socle.services import customers, money, payments

from ..models import BookingSource, Folio, ReservationGroup


def exposure(customer, currency) -> Decimal:
    """Encours : factures dues, plus les folios ouverts à son nom."""
    from . import folios

    total = payments.outstanding(customer.pk, currency)
    for folio in Folio.objects.filter(
        payer_id=customer.pk, status=Folio.Status.OPEN
    ).select_related("stay__reservation"):
        due = folios.balance(folio)
        if due > 0:
            code = folio.stay.reservation.currency
            total += due if code == currency else money.convert(due, code, currency)["amount"]
    return total


def debtor(reservation):
    """Qui paiera : responsable du groupe, société qui réserve, sinon le client."""
    group = reservation.group
    if group is not None and group.billing != ReservationGroup.Billing.OCCUPANT:
        return group.leader
    if reservation.source.category == BookingSource.Category.COMPANY and reservation.agent_id:
        return reservation.agent
    return reservation.customer


def situation(customer, extra=Decimal(0), currency=None) -> dict | None:
    """Plafond, encours et dépassement ; None quand le client n'a pas de compte à crédit."""
    found = customers.credit_limit(customer)
    if found is None:
        return None
    limit, code = found
    extra = Decimal(extra)
    if extra and currency and currency != code:
        extra = money.convert(extra, currency, code)["amount"]
    used = exposure(customer, code)
    return {
        "currency": code,
        "limit": limit,
        "exposure": used,
        "projected": used + extra,
        "available": limit - used,
        "exceeded": used + extra > limit,
    }


def covers(customer) -> bool:
    """Le solde peut rester sur son compte : plafond connu et non dépassé."""
    try:
        state = situation(customer)
    except Refused:  # Taux de change absent : on ne sait pas, un responsable décide.
        return False
    return state is not None and not state["exceeded"]


def check(customer, *, target, extra=0, currency=None, accept=False, may_exceed=False, reason=""):
    """Refuse un dépassement, sauf accord explicite d'un responsable avec motif."""
    state = situation(customer, extra, currency)
    if state is None or not state["exceeded"]:
        return
    code = state["currency"]
    if not accept:
        raise Refused(
            f"Plafond de crédit de {customer.display_name} dépassé : "
            f"{state['projected']:.2f} {code} avec cette opération, pour un plafond de "
            f"{state['limit']:.2f} {code}. "
            "L'accord d'un responsable est nécessaire.",
            code="PLAFOND_DEPASSE",
        )
    reason = (reason or "").strip()
    if not may_exceed or not reason:
        raise Refused(
            "Dépasser le plafond exige un responsable et un motif.", code="ACCORD_CREDIT_REFUSE"
        )
    audit.record(
        "credit.exceeded",
        target,
        after={
            "customer": customer.number,
            "limit": str(state["limit"]),
            "projected": str(state["projected"]),
            "currency": code,
            "reason": reason,
        },
    )
