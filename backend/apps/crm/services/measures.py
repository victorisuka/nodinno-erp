"""Mesures d'un client, calculées sur ses faits (spécifications du CRM, 3.4)."""

import datetime
from collections import defaultdict
from decimal import Decimal

from django.utils import timezone

from ..models import CustomerFact, CustomerMetric

Kind = CustomerFact.Kind
COUNTED = [Kind.STAY, Kind.VISIT, Kind.EVENT, Kind.NO_SHOW]
RETURNING = 2
YEAR = datetime.timedelta(days=365)


def year_before(day: datetime.date) -> datetime.date:
    try:
        return day.replace(year=day.year - 1)
    except ValueError:  # 29 février.
        return day.replace(year=day.year - 1, day=28)


def measure(facts, today) -> dict:
    """Deux chambres aux mêmes dates, pour le même client, font un seul séjour."""
    stays, last, since = {}, [], year_before(today)
    found = {"visits": 0, "events": 0, "no_shows": 0, "due": 0}
    for fact in facts:
        if fact.kind == Kind.NO_SHOW:
            found["no_shows"] += 1
            found["due"] += 1
        elif fact.kind == Kind.STAY:
            found["due"] += fact.main
            if fact.done:
                stays[fact.establishment_id, fact.starts_on, fact.ends_on] = fact.nights
                last.append(fact.ends_on)
        elif fact.kind == Kind.VISIT:
            found["visits"] += 1
            last.append(fact.occurred_on)
        elif fact.kind == Kind.EVENT and fact.done:
            found["events"] += 1
            last.append(fact.ends_on)
    recent = [end for _, _, end in stays if end > since]
    return {
        **found,
        "stays": len(stays),
        "nights": sum(stays.values()),
        "stays_year": len(recent),
        "last_visit_on": max(last, default=None),
        "refresh_on": min(recent) + YEAR if recent else None,
    }


def refresh(pairs) -> None:
    """`pairs` : (profil, établissement) dont un fait a changé."""
    today = timezone.localdate()
    for profile_id, establishment_id in pairs:
        where = {"profile_id": profile_id, "establishment_id": establishment_id}
        facts = CustomerFact.objects.filter(**where)
        if facts.exists():
            CustomerMetric.objects.update_or_create(
                **where, defaults=measure(facts.filter(kind__in=COUNTED), today)
            )
        else:
            CustomerMetric.objects.filter(**where).delete()


def roll() -> int:
    """Un séjour de plus d'un an ne fait plus un client revenu, même sans nouveau fait."""
    due = CustomerMetric.objects.filter(refresh_on__lte=timezone.localdate())
    pairs = list(due.values_list("profile_id", "establishment_id"))
    refresh(pairs)
    return len(pairs)


def amounts(facts, base, today) -> list[dict]:
    """Payé hors taxe, avoirs déduits. Un montant sans taux connu reste dans sa devise : il
    s'affiche à part, il ne s'additionne pas."""
    since, nets, years = year_before(today), defaultdict(Decimal), defaultdict(Decimal)
    for fact in facts:
        if fact.kind not in (Kind.INVOICE, Kind.CREDIT_NOTE):
            continue
        currency, amount = converted(fact, base)
        nets[currency, fact.reverses or fact.source_ref] += amount
        if fact.occurred_on > since:
            years[currency] += amount
    found = {}
    for (currency, _), net in nets.items():
        row = found.setdefault(currency, {"paid": Decimal(0), "invoices": 0})
        row["paid"] += net
        # Une facture entièrement annulée par un avoir n'est plus un achat.
        row["invoices"] += net > 0
    return [
        {
            "currency": currency,
            "paid": row["paid"],
            "year": years[currency],
            "invoices": row["invoices"],
            "average": row["paid"] / row["invoices"] if row["invoices"] else None,
        }
        for currency, row in sorted(found.items(), key=lambda item: (item[0] != base, item[0]))
    ]


def converted(fact, base):
    if fact.base_amount is None:
        return fact.currency, fact.amount
    return base, fact.base_amount
