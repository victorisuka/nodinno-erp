"""Ce que le point de vente offre aux ressources humaines : lieux, couverts et pourboires.

Les pourboires se lisent encaissement par encaissement : qui les répartit peut ainsi ne jamais
compter deux fois le même.
"""

import datetime
from dataclasses import dataclass
from decimal import Decimal

from django.db.models import Sum

from apps.socle.models import Payment

from ..models import Bill, Order, Outlet
from . import reservations
from .bills import ORIGIN
from .clock import day_of
from .reports import SOLD

WEEKS = 4  # Mêmes jours passés qui font la moyenne.
WEEK = datetime.timedelta(days=7)


@dataclass(frozen=True)
class Tip:
    payment_id: object
    day: datetime.date
    server_id: object
    server: str
    currency: str
    amount: Decimal


def outlets(establishment_id) -> list[Outlet]:
    return list(Outlet.objects.filter(establishment_id=establishment_id).order_by("name"))


def _orders(establishment_id, outlet_id):
    rows = Order.objects.filter(
        establishment_id=establishment_id, covers__isnull=False, mode=Order.Mode.TABLE
    ).exclude(status__in=(Order.Status.CANCELLED, Order.Status.MERGED))
    return rows.filter(outlet_id=outlet_id) if outlet_id else rows


def served(establishment_id, first, last, outlet_id=None) -> dict:
    """Couverts servis par jour d'exploitation."""
    rows = _orders(establishment_id, outlet_id).filter(business_date__range=(first, last))
    return dict(rows.values_list("business_date").annotate(total=Sum("covers")))


def expected(establishment_id, first, last, outlet_id=None) -> dict:
    """{jour: {reserved, average}} ; la moyenne des quatre mêmes jours passés, sans ceux où rien
    n'a été servi. None : aucun de ces jours n'a de vente."""
    booked = {
        row["day"]: row["covers"]
        for row in reservations.calendar(establishment_id, first, last, outlet_id)
    }
    today = day_of(establishment_id)
    start = min(first, today) - (WEEKS + 1) * WEEK
    past, found = served(establishment_id, start, last, outlet_id), {}
    for step in range((last - first).days + 1):
        day = first + datetime.timedelta(days=step)
        back = day - WEEK
        while back >= today:
            back -= WEEK
        same = [past[d] for n in range(WEEKS) if past.get(d := back - n * WEEK)]
        average = round(Decimal(sum(same)) / len(same), 1) if same else None
        found[day] = {"reserved": booked.get(day, 0), "average": average}
    return found


def tips(establishment_id, *, outlet_id=None, first=None, last=None) -> list[Tip]:
    """Pourboires encaissés et gardés ; une contrepassation les retire."""
    bills = Bill.objects.filter(establishment_id=establishment_id, status__in=SOLD)
    if outlet_id:
        bills = bills.filter(order__outlet_id=outlet_id)
    if first:
        bills = bills.filter(business_date__gte=first)
    if last:
        bills = bills.filter(business_date__lte=last)
    rows = Payment.objects.filter(
        establishment_id=establishment_id, origin_type=ORIGIN, tip__gt=0
    ).exclude(status=Payment.Status.REVERSED)
    payments = {}
    for row in rows.only("pk", "origin_id", "currency", "tip"):
        payments.setdefault(row.origin_id, []).append(row)
    found = []
    wanted = bills.filter(pk__in=list(payments)).select_related("order__server")
    for bill in wanted.order_by("business_date", "settled_at"):
        server = bill.order.server
        name = f"{server.first_name} {server.last_name}".strip()
        found += [
            Tip(p.pk, bill.business_date, server.pk, name, p.currency, p.tip)
            for p in payments[str(bill.pk)]
        ]
    return found


def taken_back(payment_ids) -> set:
    """Parmi ces encaissements, ceux qui ont été contrepassés depuis."""
    rows = Payment.objects.filter(pk__in=payment_ids, status=Payment.Status.REVERSED)
    return set(rows.values_list("pk", flat=True))
