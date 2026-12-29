"""Fiche d'un client : ce que l'utilisateur a le droit d'en voir (spécifications du CRM, 3 et 12).

Le détail suit les droits, établissement par établissement. De ce qu'il ne peut pas voir,
l'utilisateur apprend une seule chose : le client est connu du groupe (3.5).
"""

import datetime
from collections import defaultdict
from decimal import Decimal

from django.db.models import Case, F, Max, Q, Sum, When
from django.utils import timezone

from apps.core.models import Establishment
from apps.core.services import audit, modules
from apps.pms.services import history as hotel
from apps.socle.models import Customer
from apps.socle.services import customers as customer_files
from apps.socle.services import history as pieces
from apps.socle.services import money

from ..models import CustomerFact, CustomerMetric, CustomerProfile, PreferenceType
from . import birthdays, complaints, loyalty, measures, tastes

Kind = CustomerFact.Kind
SUMMARY, VIEW, AMOUNTS = (
    "customer_profile.view_summary",
    "customer_profile.view",
    "customer_profile.view_amounts",
)
MONEY = [Kind.INVOICE, Kind.CREDIT_NOTE, Kind.COVERED]
# Le client est venu, ou il a payé : une simple réservation ne le rend pas « connu ».
CAME = Q(kind__in=[Kind.STAY, Kind.VISIT, Kind.EVENT, Kind.INVOICE], done=True)
PIECES = 100
# Familles utiles selon l'endroit où l'on accueille (4.2) ; trois souhaits au plus (12.4).
Family = PreferenceType.Family
USES = {
    "chambre": (Family.ROOM, Family.BEDDING),
    "table": (Family.FOOD,),
    "evenement": (Family.FOOD, Family.CONTACT),
}
SHOWN = 3
LONGEST_STAY = datetime.timedelta(days=60)
ORDERS = {
    "recent": [F("last").desc(nulls_last=True)],
    "stays": [F("stays").desc(), F("last").desc(nulls_last=True)],
    "nights": [F("nights").desc(), F("last").desc(nulls_last=True)],
    "name": ["customer__search_text"],
}


def places(held, code) -> list:
    """Établissements où l'utilisateur détient ce droit, le CRM y étant actif."""
    now = modules.situation()
    return [pk for pk in now.places if modules.allows(held, code, pk, now)]


def _totals(rows) -> dict:
    fields = ("stays", "nights", "visits", "events", "stays_year", "no_shows", "due")
    found = rows.aggregate(
        **{f: Sum(f, default=0) for f in fields}, last_visit_on=Max("last_visit_on")
    )
    return {**found, "returning": found["stays_year"] >= measures.RETURNING}


def listing(seen, *, search="", kind="", returning=False, absent_since=None, order="recent"):
    """Clients dont un fait est visible ; les mesures sont celles des établissements visibles."""
    here = Q(metrics__establishment__in=seen)
    rows = (
        CustomerProfile.objects.filter(here)
        .annotate(
            stays=Sum("metrics__stays"),
            nights=Sum("metrics__nights"),
            visits=Sum("metrics__visits"),
            events=Sum("metrics__events"),
            recent=Sum("metrics__stays_year"),
            last=Max("metrics__last_visit_on"),
        )
        .select_related("customer__company")
    )
    if search.strip():
        rows = rows.filter(customer__in=customer_files.search(search, include_archived=True))
    if kind:
        rows = rows.filter(customer__kind=kind)
    if returning:
        rows = rows.filter(recent__gte=measures.RETURNING)
    if absent_since:
        rows = rows.filter(last__lt=absent_since)
    return rows.order_by(*ORDERS[order], "pk")


def _facts(customer, seen):
    return CustomerFact.objects.filter(profile__customer=customer, establishment__in=seen)


def _elsewhere(customer, seen) -> bool:
    return (
        CustomerFact.objects.filter(CAME, profile__customer=customer)
        .exclude(establishment__in=seen)
        .exists()
    )


def detail(customer, seen) -> dict:
    facts = _facts(customer, seen)
    houses = facts.values_list("establishment_id", flat=True)
    return {
        "customer": customer,
        "contacts": list(customer.contacts.order_by("-is_primary", "created_at")),
        "measures": _totals(
            CustomerMetric.objects.filter(profile__customer=customer, establishment__in=seen)
        ),
        "elsewhere": _elsewhere(customer, seen),
        "next_reservation": hotel.next_arrival(customer.pk, seen, timezone.localdate()),
        "establishments": list(Establishment.objects.filter(pk__in=houses).order_by("name")),
        "travellers": (
            travellers(customer, seen) if customer.kind == Customer.Kind.COMPANY else []
        ),
    }


def travellers(company, seen) -> list[dict]:
    """Voyageurs d'une société : ceux qui lui sont rattachés, et ceux dont elle a payé le séjour."""
    paid_for = CustomerFact.objects.filter(
        kind=Kind.COVERED, payer=company, establishment__in=seen, profile__isnull=False
    ).values("profile")
    rows = listing(seen).filter(Q(customer__company=company) | Q(pk__in=paid_for))
    return [
        {
            "customer_id": row.customer_id,
            "name": row.customer.display_name,
            "stays": row.stays,
            "nights": row.nights,
            "last_visit_on": row.last,
        }
        for row in rows[:PIECES]
    ]


def timeline(customer, seen, *, kinds=(), establishment_id=None):
    """Le fil daté, sans montant : une facture prise en charge par un autre n'y figure pas."""
    rows = _facts(customer, seen).exclude(kind=Kind.COVERED).select_related("establishment")
    if kinds:
        rows = rows.filter(kind__in=kinds)
    if establishment_id:
        rows = rows.filter(establishment=establishment_id)
    # Le même jour, ce qui a suivi la réservation se lit avant elle.
    booked = Case(When(kind=Kind.RESERVATION, then=1), default=0)
    return rows.order_by("-occurred_on", "-ends_on", "source_ref", booked, "kind")


def amounts(customer, seen) -> dict:
    """Montants d'un client, hors taxe ; chaque consultation est journalisée (15.3)."""
    base, today = pieces.base_currency(), timezone.localdate()
    facts = list(
        _facts(customer, seen)
        .filter(kind__in=MONEY)
        .select_related("establishment", "payer")
        .order_by("-occurred_on", "-reference")
    )
    covered = defaultdict(Decimal)
    for fact in facts:
        if fact.kind == Kind.COVERED:
            currency, amount = measures.converted(fact, base)
            covered[
                bool(customer.company_id) and fact.payer_id == customer.company_id, currency
            ] += amount
    totals = [
        {
            **row,
            "paid": shown(row["paid"], row["currency"]),
            "year": shown(row["year"], row["currency"]),
            "average": None if row["average"] is None else shown(row["average"], row["currency"]),
        }
        for row in measures.amounts(facts, base, today)
    ]
    audit.record("customer_profile.view_amounts", customer, after={"establishments": len(seen)})
    return {
        "totals": totals,
        "covered": [
            {"own_company": own, "currency": currency, "amount": shown(amount, currency)}
            for (own, currency), amount in sorted(covered.items(), reverse=True)
            if amount
        ],
        "pieces": [
            {
                "kind": fact.kind,
                "occurred_on": fact.occurred_on,
                "reference": fact.reference,
                "establishment": fact.establishment.name,
                "amount": shown(fact.amount, fact.currency),
                "currency": fact.currency,
                "payer": fact.payer.display_name if fact.payer else "",
            }
            for fact in facts[:PIECES]
        ],
        "pieces_total": len(facts),
    }


def shown(amount, currency) -> str:
    return str(money.quantize(amount, currency))


def summary(customer, establishment_id, *, use="", start=None, end=None) -> dict:
    """À l'accueil : ce qui aide à recevoir, sans montant ni détail d'un autre établissement."""
    here = CustomerMetric.objects.filter(
        profile__customer=customer, establishment=establishment_id
    ).first()
    profile = CustomerProfile.objects.filter(customer=customer).first()
    start = start or tastes.today(establishment_id)
    # Assez pour un séjour, trop peu pour chercher une date de naissance de proche en proche.
    end = min(max(end or start, start), start + LONGEST_STAY)
    return {
        "stays": here.stays if here else 0,
        "visits": here.visits if here else 0,
        "events": here.events if here else 0,
        "last_visit_on": here.last_visit_on if here else None,
        "returning": bool(here) and here.stays_year >= measures.RETURNING,
        "elsewhere": _elsewhere(customer, [establishment_id]),
        "preferences": tastes.useful(customer, USES[use], SHOWN) if use else [],
        "birthday": birthdays.between(profile, start, end),
        "complaint": complaints.open_for(customer, establishment_id),
        "loyalty": loyalty.summary(customer, establishment_id),
    }
