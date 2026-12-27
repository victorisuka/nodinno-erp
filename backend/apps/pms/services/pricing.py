"""Calcul du prix d'un séjour : le service unique (spécifications du PMS, 4.5 ; RG-TAR-07).

La recherche, la réservation et la facture l'appellent tous : un écart entre eux serait un
défaut de ce service. Pour chaque nuit : tarif le plus spécifique, suppléments d'occupants,
remise du plan, puis taxes du Socle. Une nuit sans tarif refuse tout (RG-TAR-04).
"""

import datetime
from dataclasses import dataclass, field
from decimal import Decimal

from django.db.models import Q

from apps.core.errors_identity import Refused
from apps.core.models import Establishment
from apps.socle.services import money, taxes

from ..models import Rate, RatePlan, RoomType, StayRestriction, Supplement
from .tariffs import season_on

HUNDRED = Decimal(100)
ROOM_FAMILY = "hebergement"


@dataclass
class Night:
    date: datetime.date
    season: str
    base: Decimal
    supplements: Decimal
    discount: Decimal
    price: Decimal
    total_ht: Decimal
    total_tax: Decimal
    total: Decimal
    taxes: list = field(default_factory=list)


@dataclass
class Quote:
    currency: str
    nights: list
    total_ht: Decimal
    total_tax: Decimal
    total: Decimal
    violations: list


def _rate(plan, room_type, day, season):
    """Saison et jour précis, puis saison, puis jour précis, puis base (section 4.2)."""
    rows = (
        Rate.objects.filter(plan=plan, room_type=room_type, valid_from__lte=day)
        .filter(Q(valid_to__isnull=True) | Q(valid_to__gt=day))
        .filter(Q(season__isnull=True) | Q(season=season))
        .filter(Q(weekday__isnull=True) | Q(weekday=day.weekday()))
    )

    def rank(rate):
        return (rate.season_id is not None) * 2 + (rate.weekday is not None)

    return max(rows, key=rank, default=None)


def _supplement(establishment_id, kind, room_type):
    rows = Supplement.objects.filter(establishment_id=establishment_id, kind=kind).filter(
        Q(room_type=room_type) | Q(room_type__isnull=True)
    )
    # Le supplément propre au type l'emporte sur le supplément général.
    return max(rows, key=lambda s: s.room_type_id is not None, default=None)


def _child_share(supplement, age) -> Decimal:
    for band in supplement.age_bands:
        if age <= int(band["up_to_age"]):
            return Decimal(band["percent"])
    return HUNDRED


def _plan_open_to(plan, customer) -> bool:
    if plan.audience == RatePlan.Audience.ALL:
        return True
    if customer is None:
        return False
    if plan.audience == RatePlan.Audience.CATEGORY:
        return customer.category == plan.customer_category
    return plan.company_id in (customer.pk, customer.company_id)


def violations(establishment_id, plan, room_type, arrival, departure) -> list[str]:
    """Restrictions qui refusent le séjour (RG-TAR-05) ; la réservation les applique."""
    nights = (departure - arrival).days
    rows = StayRestriction.objects.filter(establishment_id=establishment_id).filter(
        Q(plan__isnull=True) | Q(plan=plan), Q(room_type__isnull=True) | Q(room_type=room_type)
    )
    found = []
    for rule in rows.filter(start_date__lte=arrival, end_date__gte=arrival):
        if rule.closed_to_arrival:
            found.append(f"arrivée interdite le {arrival:%d/%m/%Y}")
        if rule.min_stay and nights < rule.min_stay:
            found.append(f"séjour minimal de {rule.min_stay} nuits à cette date")
    for rule in rows.filter(start_date__lte=departure, end_date__gte=departure):
        if rule.closed_to_departure:
            found.append(f"départ interdit le {departure:%d/%m/%Y}")
    return list(dict.fromkeys(found))


def quote(
    *,
    establishment_id,
    room_type_id,
    plan_id,
    arrival,
    departure,
    adults,
    children_ages=(),
    extra_beds=0,
    customer_id=None,
    agreed_price=None,
) -> Quote:
    """`agreed_price` : prix négocié de la chambre pour ses adultes. Il remplace le tarif, le
    supplément d'adulte et la remise du plan ; enfants et lits d'appoint s'y ajoutent."""
    establishment = Establishment.objects.get(pk=establishment_id)
    currency = establishment.main_currency or "USD"
    if departure <= arrival:
        raise Refused("Au moins une nuit : le départ suit l'arrivée.", code="DATES_INVALIDES")
    if (departure - arrival).days > 365:
        raise Refused("Un séjour ne dépasse pas un an.", code="DATES_INVALIDES")
    room_type = RoomType.objects.filter(pk=room_type_id, establishment_id=establishment_id).first()
    plan = RatePlan.objects.filter(pk=plan_id, establishment_id=establishment_id).first()
    if room_type is None or room_type.status != RoomType.Status.ACTIVE:
        raise Refused("Type de chambre inconnu ou archivé.", code="TYPE_INCONNU")
    if plan is None or plan.status != RatePlan.Status.ACTIVE:
        raise Refused("Plan tarifaire inconnu ou archivé.", code="PLAN_INCONNU")
    children_ages = [int(age) for age in children_ages]
    if (
        adults < 1
        or adults > room_type.max_adults
        or len(children_ages) > room_type.max_children
        or adults + len(children_ages) > room_type.max_occupancy
    ):
        raise Refused(
            f"Capacité du type {room_type.code} dépassée (RG-RES-02).", code="CAPACITE_DEPASSEE"
        )
    customer = None
    if customer_id:
        from apps.socle.services import customers

        customer = customers.resolve(customer_id)
    if not _plan_open_to(plan, customer):
        raise Refused("Ce plan est réservé à d'autres clients.", code="PLAN_RESERVE")

    adult_extra = _supplement(establishment_id, Supplement.Kind.ADULT, room_type)
    child = _supplement(establishment_id, Supplement.Kind.CHILD, room_type)
    bed = _supplement(establishment_id, Supplement.Kind.BED, room_type)
    extra_adults = max(adults - room_type.base_occupancy, 0)
    nights, missing = [], []
    day = arrival
    while day < departure:
        season = season_on(establishment_id, day)
        rate = _rate(plan, room_type, day, season) if agreed_price is None else None
        if rate is None and agreed_price is None:
            missing.append(day)
            day += datetime.timedelta(days=1)
            continue
        base = rate.price if rate else Decimal(agreed_price)
        extras = Decimal(0)
        if rate and adult_extra and extra_adults:
            extras += adult_extra.price * extra_adults
        if child:
            extras += sum(
                (child.price * _child_share(child, age) / HUNDRED for age in children_ages),
                Decimal(0),
            )
        if bed and extra_beds:
            extras += bed.price * extra_beds
        gross = money.quantize(base + extras, currency)
        percent = plan.discount_percent if rate else Decimal(0)
        discount = money.quantize(gross * percent / HUNDRED, currency)
        price = gross - discount
        computed = taxes.calculate(
            [taxes.Line(quantity=1, unit_price=price, family=ROOM_FAMILY, label="Nuitée")],
            establishment_id=establishment_id,
            currency=currency,
            on_date=day,
            customer_id=customer.pk if customer else None,
        )
        nights.append(
            Night(
                date=day,
                season=season.name if season else "",
                base=base,
                supplements=money.quantize(extras, currency),
                discount=discount,
                price=price,
                total_ht=computed["total_ht"],
                total_tax=computed["total_tax"],
                total=computed["total"],
                taxes=computed["lines"][0]["taxes"],
            )
        )
        day += datetime.timedelta(days=1)
    if missing:
        listed = ", ".join(f"{d:%d/%m/%Y}" for d in missing[:5])
        raise Refused(
            f"Aucun tarif pour {room_type.code} / {plan.code} : {listed}"
            + (" …" if len(missing) > 5 else "")
            + ".",
            code="TARIF_ABSENT",
        )
    return Quote(
        currency=currency,
        nights=nights,
        total_ht=sum((n.total_ht for n in nights), Decimal(0)),
        total_tax=sum((n.total_tax for n in nights), Decimal(0)),
        total=sum((n.total for n in nights), Decimal(0)),
        violations=violations(establishment_id, plan, room_type, arrival, departure),
    )
