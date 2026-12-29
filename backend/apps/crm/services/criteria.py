"""Critères d'un segment : lire une règle, la traduire en requête, expliquer une présence.

Les critères sont fermés (K7). Aucun ne porte sur l'âge, le sexe, la nationalité, la religion, la
santé ou la liste de vigilance : un critère inconnu est refusé. Une valeur saisie n'entre dans une
requête que comme paramètre (13.1).

Règle : {"match": "all"|"any", "groups": [{"match", "exclude", "criteria": [{...}]}]}. Les groupes
sont le premier niveau, leurs critères le second ; un groupe exclu est le « sauf ».
"""

import calendar
import datetime
from dataclasses import dataclass, replace
from decimal import Decimal
from uuid import UUID

from django.db.models import (
    Avg,
    Case,
    Count,
    DecimalField,
    Exists,
    F,
    OuterRef,
    Q,
    Subquery,
    Sum,
    Value,
    When,
)
from django.db.models.functions import Coalesce

from apps.core.errors_identity import Refused
from apps.events.services import history as feasts
from apps.pms.services import history as hotel
from apps.pos.services import history as restaurant
from apps.socle.models import Customer, CustomerAddress
from apps.socle.services import languages

from ..models import (
    Campaign,
    Complaint,
    CustomerFact,
    CustomerMetric,
    CustomerPreference,
    CustomerProfile,
    LoyaltyAccount,
    LoyaltyMovement,
    Message,
    SurveyResponse,
)
from . import loyalty_program as programs
from . import tastes

Kind = CustomerFact.Kind
MATCHES = ["all", "any"]
COUNTS = ["at_least", "at_most", "exactly"]
SINCE = ["within", "older"]
OPERATORS = [*COUNTS, *SINCE]
UNITS = ["days", "months"]
MAX_GROUPS, MAX_CRITERIA, MAX_CHOICES = 5, 8, 30
MAX_COUNT, MAX_DAYS, MAX_MONTHS = 9999, 3650, 120
MAX_AMOUNT = Decimal(1_000_000_000)
ADULT = 18
MAX_CAMPAIGNS = 100


@dataclass(frozen=True)
class Scope:
    """Où l'on regarde, et depuis quel jour."""

    places: tuple
    today: datetime.date
    only: UUID | None = None  # Un seul profil : expliquer sans relire tous les clients.


@dataclass(frozen=True)
class Criterion:
    family: str
    where: object  # (scope, valeurs) → Q sur CustomerProfile.
    proof: object  # (scope, valeurs, profil) → ce qui l'explique.
    count: bool = False  # « au moins 4 »
    since: bool = False  # « depuis moins de 60 jours »
    period: bool = False  # Facultatif : « sur 12 mois ».
    choices: str = ""  # Liste où se prennent les valeurs.
    optional: bool = False  # Aucune valeur choisie : toutes.
    amounts: bool = False


def invalid(message, code="REGLE_INVALIDE"):
    raise Refused(message, code=code)


# Dates.


def months_before(day, months) -> datetime.date:
    """Le même jour, des mois plus tôt ; le 31 devient le dernier jour d'un mois plus court."""
    year, month = divmod(day.year * 12 + day.month - 1 - months, 12)
    last = calendar.monthrange(year, month + 1)[1]
    return datetime.date(year, month + 1, min(day.day, last))


def _limit(scope, v) -> datetime.date:
    if v["unit"] == "months":
        return months_before(scope.today, v["value"])
    return scope.today - datetime.timedelta(days=v["value"])


def _recent(rows, scope, v, field):
    if not v.get("months"):
        return rows
    return rows.filter(**{f"{field}__gt": months_before(scope.today, v["months"])})


# Faits.


def _facts(scope, *kinds):
    # Une personne anonymisée n'a plus de profil : ses faits ne mènent à aucun client.
    rows = CustomerFact.objects.filter(
        profile__isnull=False, establishment__in=scope.places, kind__in=kinds
    )
    return rows.filter(profile=scope.only) if scope.only else rows


def _stays(scope):
    """Séjours terminés ; deux chambres aux mêmes dates n'en font qu'un (3.4)."""
    rows = _facts(scope, Kind.STAY).filter(done=True)
    twin = CustomerFact.objects.filter(
        profile=OuterRef("profile"),
        occurred_on=OuterRef("occurred_on"),
        kind=Kind.STAY,
        done=True,
        establishment=OuterRef("establishment"),
        ends_on=OuterRef("ends_on"),
        pk__lt=OuterRef("pk"),
    )
    return rows.filter(~Exists(twin))


def _metrics(scope):
    rows = CustomerMetric.objects.filter(establishment__in=scope.places)
    return rows.filter(profile=scope.only) if scope.only else rows


def _having(rows, total, lookup, value, key="profile") -> Q:
    found = rows.order_by().values(key).annotate(total=total).filter(**{f"total__{lookup}": value})
    return Q(**{"pk__in" if key == "profile" else "customer__in": found.values(key)})


def _counted(rows, total, v, key="profile") -> Q:
    """« Au plus » et « zéro » comptent aussi ceux qui n'ont aucun fait."""
    op, value = v["op"], v["value"]
    if op == "at_least":
        return _having(rows, total, "gte", value, key)
    over = ~_having(rows, total, "gt", value, key)
    if op == "at_most" or not value:
        return over
    return over & _having(rows, total, "gte", value, key)


def _any(rows) -> Q:
    return Q(pk__in=rows.order_by().values("profile"))


def _since(rows, field, scope, v) -> Q:
    """« Depuis 9 mois » : venu, mais plus depuis. Celui qui n'est jamais venu n'y est pas."""
    recent = _any(rows.filter(**{f"{field}__gt": _limit(scope, v)}))
    return recent if v["op"] == "within" else _any(rows) & ~recent


def _seen(rows, field) -> dict:
    last = rows.order_by(f"-{field}").values_list(field, flat=True).first()
    return {"count": rows.count(), "on": last}


def _stay_rows(scope, v):
    return _recent(_stays(scope), scope, v, "ends_on")


def _stay_proof(scope, v, profile):
    return _seen(_stay_rows(scope, v).filter(profile=profile), "ends_on")


def _stays_where(scope, v):
    if v.get("months"):
        return _counted(_stay_rows(scope, v), Count("pk"), v)
    return _counted(_metrics(scope), Sum("stays"), v)


def _nights_where(scope, v):
    if v.get("months"):
        return _counted(_stay_rows(scope, v), Sum("nights"), v)
    return _counted(_metrics(scope), Sum("nights"), v)


def _nights_proof(scope, v, profile):
    rows = _stay_rows(scope, v).filter(profile=profile)
    return {**_seen(rows, "ends_on"), "count": rows.aggregate(n=Sum("nights", default=0))["n"]}


def _last_visit_where(scope, v):
    return _since(_metrics(scope).filter(last_visit_on__isnull=False), "last_visit_on", scope, v)


def _last_visit_proof(scope, v, profile):
    known = _metrics(scope).filter(profile=profile, last_visit_on__isnull=False)
    return {"on": _seen(known, "last_visit_on")["on"]}


def _last_stay_proof(scope, v, profile):
    return {"on": _stay_proof(scope, {}, profile)["on"]}


def _in_type(scope, v):
    return _stays(scope).filter(item_ref__in=v["choices"])


def _begun(scope, v):
    return _stay_rows(scope, v).filter(
        starts_on__iso_week_day__in=[int(day) for day in v["choices"]]
    )


LENGTH = {"at_least": "nights__gte", "at_most": "nights__lte", "exactly": "nights"}


def _long(scope, v):
    return _stays(scope).filter(**{LENGTH[v["op"]]: v["value"]})


# Réservations.


def _last_sold(scope, v):
    """Le dernier séjour terminé de chacun, s'il a été vendu ainsi."""
    latest = (
        _facts(scope, Kind.STAY)
        .filter(done=True)
        .order_by("profile", "-ends_on", "-starts_on", "-main", "pk")
        .distinct("profile")
    )
    return CustomerFact.objects.filter(pk__in=latest.values("pk"), origin__in=v["choices"])


def _ahead(scope, v):
    """Jours entre la réservation et l'arrivée."""
    lookup = "gte" if v["op"] == "at_least" else "lte"
    limit = F("occurred_on") + datetime.timedelta(days=v["value"])
    return _facts(scope, Kind.RESERVATION).filter(**{f"starts_on__{lookup}": limit})


def _upcoming(scope, v):
    ended = CustomerFact.objects.filter(
        source_module=OuterRef("source_module"),
        source_ref=OuterRef("source_ref"),
        kind__in=[Kind.CANCELLATION, Kind.NO_SHOW, Kind.STAY],
    )
    return _facts(scope, Kind.RESERVATION).filter(~Exists(ended), starts_on__gte=scope.today)


def _upcoming_proof(scope, v, profile):
    rows = _upcoming(scope, v).filter(profile=profile)
    return {"on": rows.order_by("starts_on").values_list("starts_on", flat=True).first()}


def _cancelled(scope, v):
    return _recent(_facts(scope, Kind.CANCELLATION), scope, v, "occurred_on")


# Restaurant et événements.


def _visits(scope, v):
    return _recent(_facts(scope, Kind.VISIT), scope, v, "occurred_on")


def _visits_where(scope, v):
    if v.get("months"):
        return _counted(_visits(scope, v), Count("pk"), v)
    return _counted(_metrics(scope), Sum("visits"), v)


def _at_outlet(scope, v):
    return _facts(scope, Kind.VISIT).filter(item_ref__in=v["choices"])


def _feasts(scope, v):
    rows = _recent(_facts(scope, Kind.EVENT).filter(done=True), scope, v, "ends_on")
    return rows.filter(detail__in=v["choices"]) if v.get("choices") else rows


# Montants : devise principale, hors taxe, avoirs déduits. Sans taux connu, rien ne se convertit.

MONEY = DecimalField(max_digits=20, decimal_places=4)


def _pieces(scope, v):
    rows = _facts(scope, Kind.INVOICE, Kind.CREDIT_NOTE).filter(base_amount__isnull=False)
    return _recent(rows, scope, v, "occurred_on")


def _bought(scope, v):
    """Factures, chacune diminuée de ses avoirs ; annulée en entier, ce n'est plus un achat."""
    credited = (
        CustomerFact.objects.filter(
            profile=OuterRef("profile"), kind=Kind.CREDIT_NOTE, reverses=OuterRef("source_ref")
        )
        .order_by()
        .values("profile")
        .annotate(total=Sum("base_amount"))
        .values("total")
    )
    rows = _facts(scope, Kind.INVOICE).filter(base_amount__isnull=False)
    zero = Value(Decimal(0), output_field=MONEY)
    # Peu de factures ont un avoir : on ne cherche le sien que pour celles-là.
    reversed_refs = _facts(scope, Kind.CREDIT_NOTE).values("reverses")
    net = Case(
        When(
            source_ref__in=reversed_refs,
            then=F("base_amount") + Coalesce(Subquery(credited, output_field=MONEY), zero),
        ),
        default=F("base_amount"),
        output_field=MONEY,
    )
    return _recent(rows, scope, v, "occurred_on").annotate(net=net).filter(net__gt=0)


def _paid_proof(scope, v, profile):
    rows = _pieces(scope, v).filter(profile=profile)
    return {"amount": rows.aggregate(n=Sum("base_amount", default=Decimal(0)))["n"]}


def _average_proof(scope, v, profile):
    rows = _bought(scope, v).filter(profile=profile)
    return {"amount": rows.aggregate(n=Avg("net", default=Decimal(0)))["n"], "count": rows.count()}


# Profil et relation.


def _cities(v):
    condition = Q()
    for city in v["choices"]:
        condition |= Q(city__iexact=city)
    return CustomerAddress.objects.filter(condition)


def _liked(v):
    """Confirmées : un goût seulement observé n'en est pas encore un."""
    return CustomerPreference.objects.filter(code__in=v["choices"], confirmed_at__isnull=False)


def _sent(scope, v):
    """Nuits que cette société a payées, une chambre à la fois."""
    rows = CustomerFact.objects.filter(
        establishment__in=scope.places, kind=Kind.STAY, done=True, main=True, payer__isnull=False
    )
    return _recent(rows, scope, v, "ends_on")


def _sent_proof(scope, v, profile):
    rows = _sent(scope, v).filter(payer=profile.customer_id)
    return {**_seen(rows, "ends_on"), "count": rows.aggregate(n=Sum("nights", default=0))["n"]}


def _complaining(scope, v):
    return Complaint.objects.filter(
        establishment__in=scope.places, status__in=Complaint.LIVE, customer__isnull=False
    )


def _written_to(scope, v):
    """Messages d'une campagne partis vers le client."""
    rows = Message.objects.filter(
        campaign__establishment__in=scope.places,
        status__in=Message.LEFT,
        customer__isnull=False,
    )
    if v["choices"]:
        rows = rows.filter(campaign__in=v["choices"])
    return _recent(rows, scope, v, "sent_at__date")


def _written_proof(scope, v, profile):
    return _seen(_written_to(scope, v).filter(customer=profile.customer_id), "sent_at__date")


def _members(v):
    rows = LoyaltyAccount.objects.filter(status=LoyaltyAccount.Status.ACTIVE)
    return rows.filter(level__in=v["choices"]) if v.get("choices") else rows


def _points_rows(v):
    """Comptes et soldes ; un compte absorbé compte avec celui qui reste."""
    mine = LoyaltyMovement.objects.filter(
        Q(account=OuterRef("pk")) | Q(account__merged_into=OuterRef("pk"))
    )
    total = mine.order_by().values(one=Value(1)).annotate(n=Sum("points")).values("n")
    return _members({}).annotate(total=Coalesce(Subquery(total), 0))


def _points_where(scope, v) -> Q:
    test = {"at_least": "gte", "at_most": "lte", "exactly": "exact"}[v["op"]]
    rows = _points_rows(v).filter(**{f"total__{test}": v["value"]})
    return Q(customer__in=rows.values("customer"))


def _points_proof(scope, v, profile) -> dict:
    row = _points_rows(v).filter(customer=profile.customer_id).first()
    return {"count": row and row.total}


def _scored(scope, v):
    """Notes de recommandation données par un lien personnel ; le QR code ne nomme personne."""
    rows = SurveyResponse.objects.filter(
        survey__establishment__in=scope.places,
        customer__isnull=False,
        **{SCORE[v["op"]]: v["value"]},
    )
    return _recent(rows, scope, v, "created_at__date")


SCORE = {"at_least": "score__gte", "at_most": "score__lte", "exactly": "score"}


def _scored_proof(scope, v, profile):
    return _seen(_scored(scope, v).filter(customer=profile.customer_id), "created_at__date")


def _of_rows(rows, field):
    return lambda scope, v, profile: _seen(rows(scope, v).filter(profile=profile), field)


def _nothing(scope, v, profile):
    return {}


# La fiche acceptait un texte libre : les mêmes débuts que `languages.code`.
SPOKEN = {languages.FRENCH: ("fr",), languages.ENGLISH: ("en", "ang")}


def _speaks(scope, v) -> Q:
    condition = Q()
    for start in (start for code in v["choices"] for start in SPOKEN[code]):
        condition |= Q(customer__language__istartswith=start)
    return condition


def _is(field):
    """Critère de la fiche : ce qu'elle porte est déjà dans la règle."""
    return lambda scope, v: Q(**{f"customer__{field}__in": v["choices"]})


CRITERIA = {
    "stays": Criterion("stays", _stays_where, _stay_proof, count=True, period=True),
    "nights": Criterion("stays", _nights_where, _nights_proof, count=True, period=True),
    "last_visit": Criterion("stays", _last_visit_where, _last_visit_proof, since=True),
    "last_stay": Criterion(
        "stays",
        lambda scope, v: _since(_facts(scope, Kind.STAY).filter(done=True), "ends_on", scope, v),
        _last_stay_proof,
        since=True,
    ),
    "room_type": Criterion(
        "stays",
        lambda scope, v: _any(_in_type(scope, v)),
        _of_rows(_in_type, "ends_on"),
        choices="room_types",
    ),
    "arrival_days": Criterion(
        "stays",
        lambda scope, v: _counted(_begun(scope, v), Count("pk"), v),
        _of_rows(_begun, "starts_on"),
        count=True,
        period=True,
        choices="days",
    ),
    "stay_length": Criterion(
        "stays", lambda scope, v: _any(_long(scope, v)), _of_rows(_long, "ends_on"), count=True
    ),
    "sent_nights": Criterion(
        "stays",
        lambda scope, v: _counted(_sent(scope, v), Sum("nights"), v, key="payer"),
        _sent_proof,
        count=True,
        period=True,
    ),
    "booking_source": Criterion(
        "bookings",
        lambda scope, v: _any(_last_sold(scope, v)),
        _of_rows(_last_sold, "ends_on"),
        choices="sources",
    ),
    "lead_time": Criterion(
        "bookings",
        lambda scope, v: _any(_ahead(scope, v)),
        _of_rows(_ahead, "starts_on"),
        count=True,
    ),
    "upcoming_stay": Criterion(
        "bookings", lambda scope, v: _any(_upcoming(scope, v)), _upcoming_proof
    ),
    "cancellations": Criterion(
        "bookings",
        lambda scope, v: _counted(_cancelled(scope, v), Count("pk"), v),
        _of_rows(_cancelled, "occurred_on"),
        count=True,
        period=True,
    ),
    "visits": Criterion(
        "restaurant", _visits_where, _of_rows(_visits, "occurred_on"), count=True, period=True
    ),
    "last_meal": Criterion(
        "restaurant",
        lambda scope, v: _since(_facts(scope, Kind.VISIT), "occurred_on", scope, v),
        lambda scope, v, profile: {
            "on": _seen(_facts(scope, Kind.VISIT).filter(profile=profile), "occurred_on")["on"]
        },
        since=True,
    ),
    "outlet": Criterion(
        "restaurant",
        lambda scope, v: _any(_at_outlet(scope, v)),
        _of_rows(_at_outlet, "occurred_on"),
        choices="outlets",
    ),
    "event": Criterion(
        "events",
        lambda scope, v: _any(_feasts(scope, v)),
        _of_rows(_feasts, "ends_on"),
        period=True,
        choices="event_types",
        optional=True,
    ),
    "paid": Criterion(
        "amounts",
        lambda scope, v: _counted(_pieces(scope, v), Sum("base_amount"), v),
        _paid_proof,
        count=True,
        period=True,
        amounts=True,
    ),
    "average": Criterion(
        "amounts",
        lambda scope, v: _counted(_bought(scope, v), Avg("net"), v),
        _average_proof,
        count=True,
        period=True,
        amounts=True,
    ),
    "kind": Criterion("profile", _is("kind"), _nothing, choices="kinds"),
    "language": Criterion("profile", _speaks, _nothing, choices="languages"),
    "city": Criterion(
        "profile",
        lambda scope, v: Q(customer__in=_cities(v).values("customer")),
        _nothing,
        choices="cities",
    ),
    "company": Criterion("profile", _is("company"), _nothing, choices="companies"),
    "preference": Criterion(
        "profile",
        lambda scope, v: Q(customer__in=_liked(v).values("customer")),
        _nothing,
        choices="preferences",
    ),
    "open_complaint": Criterion(
        "relation",
        lambda scope, v: Q(customer__in=_complaining(scope, v).values("customer")),
        _nothing,
    ),
    # 7.6 : « ont reçu la campagne A ».
    "campaign": Criterion(
        "relation",
        lambda scope, v: Q(customer__in=_written_to(scope, v).values("customer")),
        _written_proof,
        period=True,
        choices="campaigns",
        optional=True,
    ),
    # 6.2 : membre, niveau, solde. Le programme est celui du groupe.
    "member": Criterion(
        "loyalty",
        lambda scope, v: Q(customer__in=_members(v).values("customer")),
        _nothing,
        choices="levels",
        optional=True,
    ),
    "points": Criterion("loyalty", _points_where, _points_proof, count=True),
    # 9.2 : « ont donné une note d'au plus 6 ».
    "score": Criterion(
        "relation",
        lambda scope, v: Q(customer__in=_scored(scope, v).values("customer")),
        _scored_proof,
        count=True,
        period=True,
    ),
}


# Valeurs proposées.


def choices(places) -> dict:
    """Ce qu'on peut choisir pour ces établissements : {liste: {valeur: libellé}}. Un libellé vide
    se traduit à l'écran."""

    def named(rows):
        several = len(places) > 1
        return {
            str(row["id"]): f"{row['name']} ({row['establishment__name']})"
            if several
            else row["name"]
            for row in rows
        }

    known = CustomerAddress.objects.filter(
        customer__in=_profiles(places).values("customer")
    ).exclude(city="")
    cities = {}
    for city in known.order_by("city").values_list("city", flat=True).distinct():
        cities.setdefault(city.strip().casefold(), city.strip())
    return {
        "room_types": named(hotel.room_types(places)),
        "outlets": named(restaurant.outlets(places)),
        "days": {str(day): "" for day in range(1, 8)},
        "sources": dict.fromkeys(hotel.SOURCES, ""),
        "event_types": dict.fromkeys(feasts.TYPES, ""),
        "kinds": dict.fromkeys(Customer.Kind.values, ""),
        "languages": dict.fromkeys(languages.CHOICES, ""),
        "campaigns": {
            str(pk): name
            for pk, name in Campaign.objects.filter(
                establishment__in=places, launched_at__isnull=False
            )
            .order_by("-launched_at")
            .values_list("pk", "name")[:MAX_CAMPAIGNS]
        },
        "levels": {
            row["key"]: row["name"]["fr"]
            for rules in programs.published().order_by("-number")[:1]
            for row in rules.levels
        },
        "cities": {city: city for city in cities.values()},
        "preferences": {
            taste.code: taste.label
            for taste in tastes.catalogue().values()
            if taste.status == tastes.Status.ACTIVE and not taste.client_only
        },
    }


def _profiles(places):
    return CustomerProfile.objects.filter(
        pk__in=CustomerMetric.objects.filter(establishment__in=places).values("profile")
    )


# Lire une règle.


def read(rule, places, *, kept=None) -> dict:
    """La règle dans sa forme gardée, sans rien d'inconnu ; sinon, refus. `kept` : la règle déjà
    enregistrée, dont une valeur retirée depuis reste acceptée."""
    offered = choices(places)
    before = _chosen(kept) if kept else {}
    groups = rule["groups"]
    if not groups or len(groups) > MAX_GROUPS:
        invalid(f"Une règle compte de un à {MAX_GROUPS} groupes.")
    if all(group["exclude"] for group in groups):
        invalid("Dites d'abord qui est dans le segment, puis qui en sort.")
    return {
        "match": rule["match"],
        "groups": [
            {
                "match": group["match"],
                "exclude": bool(group["exclude"]),
                "criteria": _criteria(group["criteria"], offered, before),
            }
            for group in groups
        ],
    }


def _chosen(rule) -> dict:
    found = {}
    for group in rule["groups"]:
        for row in group["criteria"]:
            found.setdefault(row["criterion"], set()).update(row.get("choices", ()))
    return found


def _criteria(rows, offered, before) -> list[dict]:
    if not rows or len(rows) > MAX_CRITERIA:
        invalid(f"Un groupe compte de un à {MAX_CRITERIA} critères.")
    return [_criterion(row, offered, before) for row in rows]


def _criterion(row, offered, before) -> dict:
    code = row["criterion"]
    known = CRITERIA.get(code)
    if known is None:
        invalid("Ce critère n'existe pas : un segment ne s'en sert jamais.", "CRITERE_INTERDIT")
    found = {"criterion": code}
    if known.count:
        found |= _count(row, known, code)
    if known.since:
        found |= _age(row)
    if known.period and row.get("months"):
        found["months"] = _whole(row["months"], 1, MAX_MONTHS)
    if known.choices:
        found["choices"] = _choices(row, known, offered, before.get(code, set()))
    return found


def _whole(value, low, high) -> int:
    if value is None or value != int(value) or not low <= value <= high:
        invalid(f"Un nombre entier est attendu, de {low} à {high}.")
    return int(value)


def _count(row, known, code) -> dict:
    op, value = row.get("op"), row.get("value")
    if op not in COUNTS or (op == "exactly" and code in ("lead_time", "paid", "average")):
        invalid("Dites « au moins » ou « au plus ».")
    if known.amounts:
        if value is None or not 0 <= value <= MAX_AMOUNT or (op == "at_least" and not value):
            invalid("Donnez un montant.")
        return {"op": op, "value": str(value)}
    # « Au moins zéro » ne trie personne ; un séjour dure au moins une nuit.
    low = 1 if op == "at_least" or code == "stay_length" else 0
    return {"op": op, "value": _whole(value, low, MAX_DAYS if code == "lead_time" else MAX_COUNT)}


def _age(row) -> dict:
    if row.get("op") not in SINCE or row.get("unit") not in UNITS:
        invalid("Dites depuis combien de jours ou de mois.")
    high = MAX_DAYS if row["unit"] == "days" else MAX_MONTHS
    return {"op": row["op"], "unit": row["unit"], "value": _whole(row.get("value"), 1, high)}


def _choices(row, known, offered, before) -> list:
    asked = list(dict.fromkeys(row.get("choices") or ()))
    if not asked and not known.optional:
        invalid("Choisissez au moins une valeur.")
    if len(asked) > MAX_CHOICES:
        invalid(f"Choisissez {MAX_CHOICES} valeurs au plus.")
    if known.choices == "companies":
        allowed = companies(asked)
    else:
        allowed = offered[known.choices]
    if known.choices == "preferences":
        _refuse_private(asked)
    if set(asked) - set(allowed) - before:
        invalid("Une valeur choisie n'existe plus : choisissez-la de nouveau.")
    return asked


def _refuse_private(codes) -> None:
    """Un souhait que seul le client peut dire (un repas lié à sa religion) ne cible personne."""
    known = tastes.catalogue()
    if any(code in known and known[code].client_only for code in codes):
        invalid("Cette préférence ne sert pas à choisir des clients.", "CRITERE_INTERDIT")


def companies(ids) -> dict:
    """{identifiant: nom} des sociétés citées."""
    try:
        keys = [UUID(str(pk)) for pk in ids]
    except ValueError:
        return {}
    rows = Customer.objects.filter(pk__in=keys, kind=Customer.Kind.COMPANY)
    return {str(row.pk): row.display_name for row in rows}


def uses_amounts(rule) -> bool:
    return any(
        CRITERIA[row["criterion"]].amounts for group in rule["groups"] for row in group["criteria"]
    )


# Traduire.


def values(row) -> dict:
    """Un critère gardé, prêt à servir : les montants redeviennent des nombres exacts."""
    if CRITERIA[row["criterion"]].amounts:
        return {**row, "value": Decimal(row["value"])}
    return row


def _where(row, scope) -> Q:
    return CRITERIA[row["criterion"]].where(scope, values(row))


def _joined(conditions, match) -> Q:
    found = conditions[0]
    for condition in conditions[1:]:
        found = found & condition if match == "all" else found | condition
    return found


def _group(group, scope) -> Q:
    return _joined([_where(row, scope) for row in group["criteria"]], group["match"])


def population(scope):
    """Clients connus de ces établissements. Ni archivé, ni anonymisé, ni de passage (RG-SEG-02) ;
    ni enfant : l'âge ne choisit personne, il écarte les mineurs (RG-PRF-06)."""
    adult = months_before(scope.today, ADULT * 12)
    return _profiles(scope.places).filter(
        Q(customer__birth_date=None) | Q(customer__birth_date__lte=adult),
        customer__status=Customer.Status.ACTIVE,
        customer__walk_in_establishment=None,
    )


def matching(rule, scope):
    """Profils désignés par la règle."""
    chosen = [_group(group, scope) for group in rule["groups"] if not group["exclude"]]
    rows = population(scope).filter(_joined(chosen, rule["match"]))
    for group in rule["groups"]:
        if group["exclude"]:
            rows = rows.filter(~_group(group, scope))
    return rows


def explain(rule, scope, profile) -> list[dict]:
    """Pourquoi ce client est dans le segment : les critères remplis et ce qui le montre. Vide
    quand il ne remplit plus la règle."""
    scope = replace(scope, only=profile.pk)
    if not matching(rule, scope).filter(pk=profile.pk).exists():
        return []
    mine = CustomerProfile.objects.filter(pk=profile.pk)
    found = []
    for group in rule["groups"]:
        if group["exclude"] or not mine.filter(_group(group, scope)).exists():
            continue
        for row in group["criteria"]:
            if mine.filter(_where(row, scope)).exists():
                proof = CRITERIA[row["criterion"]].proof(scope, values(row), profile)
                found.append({"count": None, "on": None, "amount": None, **proof, "rule": row})
    return found
