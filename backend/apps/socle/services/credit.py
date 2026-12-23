"""Compte à crédit d'une société : encours et plafond, communs à tous les modules (EF-SOC-14).

Un module qui engage une société avant de la facturer ajoute son encours avec `add_source` : le
Socle ne connaît pas les modules.
"""

from decimal import Decimal

from . import customers, money, payments

_sources = []


def add_source(source) -> None:
    """`source(customer_id)` : montants engagés mais pas encore facturés, [(montant, devise)]."""
    if source not in _sources:
        _sources.append(source)


def exposure(customer, currency) -> Decimal:
    """Factures dues, plus ce que les modules n'ont pas encore facturé."""
    total = payments.outstanding(customer.pk, currency)
    for source in _sources:
        for amount, code in source(customer.pk):
            total += amount if code == currency else money.convert(amount, code, currency)["amount"]
    return total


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
