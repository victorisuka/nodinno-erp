"""Paramétrage des tarifs : sources, plans, saisons, grille, suppléments, restrictions.

Spécifications du PMS, section 4 (lot P-L2). Un nouveau prix clôt l'ancien, il ne l'écrase
pas (RG-TAR-01) ; les réservations gardent le prix copié à leur création (décision P6).
"""

from decimal import Decimal

from django.db import IntegrityError, transaction
from django.db.models import Q

from apps.core.errors_identity import Refused
from apps.core.services import audit
from apps.core.services.legal_entities import VersionConflict

from ..models import (
    BookingSource,
    Rate,
    RatePlan,
    RoomType,
    Season,
    SeasonPeriod,
    StayRestriction,
    Supplement,
)
from .rooms import today

# Fonctions (tarif) -> [réservations confirmées touchées], branchées au lot P-L3 (RG-TAR-02).
RATE_IMPACT = []

DEFAULT_SOURCES = [
    ("COMPTOIR", "Comptoir", BookingSource.Category.DIRECT),
    ("TELEPHONE", "Téléphone", BookingSource.Category.DIRECT),
    ("EMAIL", "E-mail", BookingSource.Category.DIRECT),
    ("AGENCE", "Agence de voyage", BookingSource.Category.AGENCY),
    ("SOCIETE", "Société", BookingSource.Category.COMPANY),
    ("PLATEFORME", "Plateforme en ligne", BookingSource.Category.PLATFORM),
]
PLAN_FIELDS = {
    "name",
    "inclusions",
    "meals",
    "translations",
    "audience",
    "customer_category",
    "company_id",
    "discount_percent",
    "cancellation_hours",
    "penalty_kind",
    "penalty_value",
    "deposit_kind",
    "deposit_value",
    "deposit_due_days",
}


def defaults(establishment_id) -> None:
    """À l'activation : sources de réservation et plan « Nuitée seule » (16.2) ; rejouable."""
    for code, name, category in DEFAULT_SOURCES:
        BookingSource.objects.get_or_create(
            code=code, defaults={"name": name, "category": category}
        )
    RatePlan.objects.get_or_create(
        establishment_id=establishment_id,
        code="RO",
        defaults={"name": "Nuitée seule"},
    )


def discard(establishment_id) -> None:
    """Un brouillon supprimé n'a que le plan créé par `defaults` : aucune route ne l'ouvre."""
    RatePlan.objects.filter(establishment_id=establishment_id).delete()


# Sources (4.6).


def add_source(*, code, name, category) -> BookingSource:
    code = code.strip().upper()
    if BookingSource.objects.filter(code=code).exists():
        raise Refused(f"La source {code} existe déjà.", code="CODE_EXISTANT")
    source = BookingSource.objects.create(code=code, name=name.strip(), category=category)
    audit.record("booking_source.create", source, after={"code": code, "category": category})
    return source


def update_source(source_id, **changes) -> BookingSource:
    source = BookingSource.objects.get(pk=source_id)
    before = {k: getattr(source, k) for k in changes}
    for field in ("name", "active"):
        if field in changes:
            setattr(source, field, changes[field])
    source.save()
    audit.record("booking_source.edit", source, before=before, after=changes)
    return source


# Plans tarifaires (4.1).


def _check_plan(plan) -> None:
    from apps.socle.models import Customer

    if plan.audience == RatePlan.Audience.CATEGORY and not plan.customer_category:
        raise Refused("Choisissez la catégorie de client.", code="PLAN_INVALIDE")
    if plan.audience == RatePlan.Audience.COMPANY:
        company = Customer.objects.filter(pk=plan.company_id).first()
        if company is None or company.kind != Customer.Kind.COMPANY:
            raise Refused("Choisissez une société cliente.", code="PLAN_INVALIDE")
    plan.meals = [meal for meal in RatePlan.Meal.values if meal in plan.meals]
    if not Decimal(0) <= Decimal(plan.discount_percent) < Decimal(100):
        raise Refused("La remise est entre 0 et 100 %.", code="PLAN_INVALIDE")
    if plan.penalty_kind == RatePlan.Penalty.PERCENT and Decimal(plan.penalty_value) > 100:
        raise Refused("Une pénalité ne dépasse pas 100 % du séjour.", code="PLAN_INVALIDE")


def create_plan(*, establishment_id, code, name, **options) -> RatePlan:
    unknown = set(options) - PLAN_FIELDS
    if unknown:
        raise Refused(f"Champ inconnu : {', '.join(sorted(unknown))}.")
    plan = RatePlan(
        establishment_id=establishment_id, code=code.strip().upper(), name=name.strip(), **options
    )
    _check_plan(plan)
    with transaction.atomic():
        try:
            with transaction.atomic():
                plan.save()
        except IntegrityError:
            raise Refused(f"Le plan {plan.code} existe déjà.", code="CODE_EXISTANT") from None
        audit.record("rate_plan.create", plan, after={"code": plan.code, "name": plan.name})
    return plan


def update_plan(plan_id, *, expected_version, **changes) -> RatePlan:
    """Le code ne change pas. Les réservations gardent les règles copiées à leur confirmation."""
    unknown = set(changes) - PLAN_FIELDS
    if unknown:
        raise Refused(f"Champ non modifiable : {', '.join(sorted(unknown))}.")
    with transaction.atomic():
        plan = RatePlan.objects.select_for_update().get(pk=plan_id)
        if plan.version != expected_version:
            raise VersionConflict
        before = {k: str(getattr(plan, k)) for k in changes}
        for field, value in changes.items():
            setattr(plan, field, value)
        _check_plan(plan)
        plan.version += 1
        plan.save()
        audit.record(
            "rate_plan.edit", plan, before=before, after={k: str(v) for k, v in changes.items()}
        )
    return plan


def set_plan_archived(plan_id, archived: bool) -> RatePlan:
    with transaction.atomic():
        plan = RatePlan.objects.select_for_update().get(pk=plan_id)
        plan.status = RatePlan.Status.ARCHIVED if archived else RatePlan.Status.ACTIVE
        plan.version += 1
        plan.save()
        audit.record(
            "rate_plan.archive" if archived else "rate_plan.reactivate",
            plan,
            after={"status": plan.status},
        )
    return plan


# Saisons (4.2).


def _periods(season, periods) -> None:
    SeasonPeriod.objects.filter(season=season).delete()
    for start, end in periods:
        if end < start:
            raise Refused("Une plage finit après son début.", code="PERIODE_INVALIDE")
        SeasonPeriod.objects.create(
            season=season, establishment_id=season.establishment_id, start_date=start, end_date=end
        )


def save_season(*, establishment_id, name, periods, season_id=None) -> Season:
    """Crée ou remplace une saison et ses plages ; deux saisons ne se chevauchent pas."""
    with transaction.atomic():
        try:
            with transaction.atomic():
                if season_id:
                    season = Season.objects.select_for_update().get(
                        pk=season_id, establishment_id=establishment_id
                    )
                    season.name = name.strip()
                    season.save()
                else:
                    season = Season.objects.create(
                        establishment_id=establishment_id, name=name.strip()
                    )
                _periods(season, periods)
        except IntegrityError as error:
            if "season_name" in str(error):
                raise Refused(f"La saison {name} existe déjà.", code="CODE_EXISTANT") from None
            raise Refused(
                "Une plage chevauche une autre saison de l'établissement.",
                code="SAISONS_CHEVAUCHENT",
            ) from None
        audit.record(
            "season.save",
            season,
            after={"name": season.name, "periods": [[str(s), str(e)] for s, e in periods]},
        )
    return season


def season_on(establishment_id, day) -> Season | None:
    period = (
        SeasonPeriod.objects.filter(
            establishment_id=establishment_id, start_date__lte=day, end_date__gte=day
        )
        .select_related("season")
        .first()
    )
    return period.season if period else None


# Grille (4.2, RG-TAR-01).


def set_rate(
    *, establishment_id, plan_id, room_type_id, price, valid_from, season_id=None, weekday=None
):
    """Nouveau prix à partir d'une date : il clôt le prix en vigueur, sans le réécrire."""
    plan = RatePlan.objects.get(pk=plan_id, establishment_id=establishment_id)
    room_type = RoomType.objects.get(pk=room_type_id, establishment_id=establishment_id)
    if season_id:
        Season.objects.get(pk=season_id, establishment_id=establishment_id)
    if weekday is not None and not 0 <= weekday <= 6:
        raise Refused("Jour de la semaine invalide.", code="TARIF_INVALIDE")
    if Decimal(price) < 0:
        raise Refused("Un prix n'est jamais négatif.", code="TARIF_INVALIDE")
    if valid_from < today(establishment_id):
        raise Refused("Un prix ne s'applique pas au passé.", code="DATE_PASSEE")
    key = {"plan": plan, "room_type": room_type, "season_id": season_id, "weekday": weekday}
    with transaction.atomic():
        same = Rate.objects.select_for_update().filter(**key)
        if same.filter(valid_from=valid_from).exists():
            raise Refused(
                "Un prix commence déjà à cette date : choisissez une autre date.",
                code="TARIF_EXISTANT",
            )
        running = (
            same.filter(valid_from__lt=valid_from)
            .filter(Q(valid_to__isnull=True) | Q(valid_to__gt=valid_from))
            .first()
        )
        following = same.filter(valid_from__gt=valid_from).order_by("valid_from").first()
        if running is not None:
            running.valid_to = valid_from
            running.save(update_fields=["valid_to", "updated_at"])
        rate = Rate.objects.create(
            establishment_id=establishment_id,
            price=Decimal(price),
            valid_from=valid_from,
            valid_to=following.valid_from if following else None,
            **key,
        )
        impact = [r for check in RATE_IMPACT for r in check(rate)]
        audit.record(
            "rate.set",
            rate,
            before={"price": str(running.price)} if running else None,
            after={
                "plan": plan.code,
                "type": room_type.code,
                "season": str(season_id) if season_id else None,
                "weekday": weekday,
                "price": str(rate.price),
                "from": valid_from.isoformat(),
            },
        )
    rate.impact = impact
    return rate


def close_rate(rate_id, *, valid_to) -> Rate:
    with transaction.atomic():
        rate = Rate.objects.select_for_update().get(pk=rate_id)
        if valid_to <= rate.valid_from or valid_to < today(rate.establishment_id):
            raise Refused("Date de fin invalide.", code="PERIODE_INVALIDE")
        if rate.valid_to is not None and rate.valid_to <= valid_to:
            raise Refused("Ce prix finit déjà avant.", code="PERIODE_INVALIDE")
        before = rate.valid_to
        rate.valid_to = valid_to
        rate.save(update_fields=["valid_to", "updated_at"])
        audit.record(
            "rate.close",
            rate,
            before={"to": str(before) if before else None},
            after={"to": valid_to.isoformat()},
        )
    return rate


# Suppléments (4.3).


def _bands(bands) -> list[dict]:
    clean, last = [], -1
    for band in sorted(bands or [], key=lambda b: int(b["up_to_age"])):
        age, percent = int(band["up_to_age"]), Decimal(str(band["percent"]))
        if age <= last or age > 17 or not 0 <= percent <= 100:
            raise Refused("Tranches d'âge invalides.", code="SUPPLEMENT_INVALIDE")
        clean.append({"up_to_age": age, "percent": str(percent)})
        last = age
    return clean


def set_supplement(
    *, establishment_id, kind, price, room_type_id=None, age_bands=None
) -> Supplement:
    if Decimal(price) < 0:
        raise Refused("Un prix n'est jamais négatif.", code="SUPPLEMENT_INVALIDE")
    if room_type_id:
        RoomType.objects.get(pk=room_type_id, establishment_id=establishment_id)
    bands = _bands(age_bands) if kind == Supplement.Kind.CHILD else []
    with transaction.atomic():
        supplement, created = Supplement.objects.select_for_update().get_or_create(
            establishment_id=establishment_id,
            kind=kind,
            room_type_id=room_type_id,
            defaults={"price": Decimal(price), "age_bands": bands},
        )
        before = (
            None if created else {"price": str(supplement.price), "age_bands": supplement.age_bands}
        )
        supplement.price, supplement.age_bands = Decimal(price), bands
        supplement.save()
        audit.record(
            "supplement.set",
            supplement,
            before=before,
            after={"kind": kind, "price": str(supplement.price), "age_bands": bands},
        )
    return supplement


# Restrictions (4.4).


def add_restriction(
    *,
    establishment_id,
    start_date,
    end_date,
    plan_id=None,
    room_type_id=None,
    min_stay=None,
    closed_to_arrival=False,
    closed_to_departure=False,
    note="",
) -> StayRestriction:
    if not (min_stay or closed_to_arrival or closed_to_departure):
        raise Refused("Une restriction limite au moins quelque chose.", code="RESTRICTION_VIDE")
    if end_date < start_date:
        raise Refused("La fin est après le début.", code="PERIODE_INVALIDE")
    if plan_id:
        RatePlan.objects.get(pk=plan_id, establishment_id=establishment_id)
    if room_type_id:
        RoomType.objects.get(pk=room_type_id, establishment_id=establishment_id)
    restriction = StayRestriction.objects.create(
        establishment_id=establishment_id,
        plan_id=plan_id,
        room_type_id=room_type_id,
        start_date=start_date,
        end_date=end_date,
        min_stay=min_stay or None,
        closed_to_arrival=closed_to_arrival,
        closed_to_departure=closed_to_departure,
        note=note,
    )
    audit.record(
        "stay_restriction.create",
        restriction,
        after={"from": str(start_date), "to": str(end_date), "min_stay": min_stay},
    )
    return restriction


def remove_restriction(restriction_id) -> None:
    restriction = StayRestriction.objects.get(pk=restriction_id)
    audit.record(
        "stay_restriction.delete",
        restriction,
        before={"from": str(restriction.start_date), "to": str(restriction.end_date)},
    )
    restriction.delete()
