"""Profil social : règles de travail d'un pays, datées et validées par une personne (H7).

Aucune loi n'est active d'office. Les valeurs relevées pour la RDC (3.5) viennent de sources
secondaires : elles sont proposées avec leur source, sans effet avant validation (R1).
"""

import datetime
from dataclasses import dataclass, field

from django.db import transaction
from django.db.models import F, Q

from apps.core.context import current
from apps.core.errors_identity import Refused
from apps.core.models import LegalEntity, Organisation
from apps.core.services import audit

from ..models import SocialRule
from . import common

STUDY = "Mémoire de droit, Université libre de Kinshasa (source secondaire, à vérifier)"
WAGES = "WageIndicator, qui cite la loi n° 16/010 de 2016 (source secondaire, à vérifier)"
LAWYER = "Legavox, article d'avocat, art. 140 à 146 (source secondaire, à vérifier)"
OPEN = "à valider seulement si les heures se comptent aussi par jour"
OVERLAP = "Une règle est déjà validée pour cette période : retirez-la ou choisissez une autre date."


@dataclass(frozen=True)
class Definition:
    """Règle connue du code : bornes de saisie et valeurs proposées par pays."""

    maximum: int
    proposals: dict = field(default_factory=dict)
    minimum: int = 0


MIN_AGE = "min_age"
TRIAL = "trial_max_months"
LENGTH = "fixed_term_max_months"
LENGTH_APART = "fixed_term_max_months_separated"
COUNT = "fixed_term_max_count"
RENEWALS = "fixed_term_max_renewals"
REST = "min_rest_hours"
WEEK = "weekly_normal_hours"
DAILY = "daily_worker_max_days"
LEAVE_YEAR = "annual_leave_days_per_year"
LEAVE_WEEK = "leave_days_per_week"
LEAVE_SERVICE = "annual_leave_min_months"
LEAVE_SENIORITY = "annual_leave_seniority_years"
SICK_IN_LEAVE = "sickness_suspends_leave"
# Classement des heures (5.3) ; les majorations sont en pour cent.
DAY_HOURS = "daily_normal_hours"
FIRST_HOURS = "overtime_first_hours"
FIRST_RATE = "overtime_first_rate"
NEXT_RATE = "overtime_next_rate"
REST_RATE = "rest_day_rate"
HOLIDAY_RATE = "holiday_rate"
NIGHT_START = "night_starts_at"
NIGHT_END = "night_ends_at"
NIGHT_RATE = "night_rate"
WEEK_CAP = "overtime_week_cap"
YEAR_CAP = "overtime_year_cap"
RECOVERY_HOURS = "recovery_hours_per_day"
# Préavis (8.4), en jours de calendrier : base, puis jours de plus par année de service.
NOTICE_DISMISSAL = "notice_dismissal_days"
NOTICE_DISMISSAL_YEAR = "notice_dismissal_days_per_year"
NOTICE_RESIGNATION = "notice_resignation_days"
NOTICE_RESIGNATION_YEAR = "notice_resignation_days_per_year"
NOTICES = [NOTICE_DISMISSAL, NOTICE_DISMISSAL_YEAR, NOTICE_RESIGNATION, NOTICE_RESIGNATION_YEAR]
RULES = {
    MIN_AGE: Definition(30),
    TRIAL: Definition(36),
    LENGTH: Definition(120, {"CD": (24, f"{STUDY}, art. 41")}),
    LENGTH_APART: Definition(120, {"CD": (12, f"{STUDY}, art. 41")}),
    COUNT: Definition(20, {"CD": (2, STUDY)}),
    RENEWALS: Definition(20, {"CD": (1, STUDY)}),
    REST: Definition(48, {"CD": (11, "Proposition du projet : aucun texte trouvé, à confirmer")}),
    WEEK: Definition(100, {"CD": (45, WAGES)}),
    DAILY: Definition(62, {"CD": (30, STUDY)}),
    # Pour la RDC, la source se contredit (12 ou 18 jours) : rien n'est proposé (6.2).
    LEAVE_YEAR: Definition(60),
    # 6 : jours ouvrables ; 5 : ouvrés ; 7 : calendaires. Fériés exclus (RG-CGE-04).
    LEAVE_WEEK: Definition(7, {"CD": (6, LAWYER)}, minimum=5),
    LEAVE_SERVICE: Definition(24, {"CD": (12, LAWYER)}),
    # Un jour de plus par tranche de tant d'années de service.
    LEAVE_SENIORITY: Definition(40, {"CD": (5, LAWYER)}, minimum=1),
    SICK_IN_LEAVE: Definition(1),
    # Aucune durée n'est donnée par les spécifications : rien n'est proposé.
    NOTICE_DISMISSAL: Definition(730),
    NOTICE_DISMISSAL_YEAR: Definition(60),
    NOTICE_RESIGNATION: Definition(730),
    NOTICE_RESIGNATION_YEAR: Definition(60),
    DAY_HOURS: Definition(24, {"CD": (8, f"{WAGES} ; {OPEN}")}, minimum=1),
    FIRST_HOURS: Definition(100, {"CD": (6, WAGES)}),
    FIRST_RATE: Definition(300, {"CD": (30, WAGES)}),
    NEXT_RATE: Definition(300, {"CD": (60, WAGES)}),
    REST_RATE: Definition(300, {"CD": (100, WAGES)}),
    # Aucun taux propre au jour férié n'a été trouvé pour la RDC (5.3).
    HOLIDAY_RATE: Definition(300),
    NIGHT_START: Definition(23, {"CD": (19, WAGES)}),
    NIGHT_END: Definition(23, {"CD": (5, WAGES)}),
    NIGHT_RATE: Definition(300, {"CD": (25, WAGES)}),
    WEEK_CAP: Definition(100, {"CD": (12, WAGES)}),
    YEAR_CAP: Definition(2000, {"CD": (144, WAGES)}),
    # Heures travaillées un jour de repos qui donnent un jour à récupérer (RG-PTG-07).
    RECOVERY_HOURS: Definition(24, minimum=1),
}

CODES = list(RULES)
# Ordre et regroupement à l'écran.
BY_THEME = {
    "contrats": [MIN_AGE, TRIAL, LENGTH, LENGTH_APART, COUNT, RENEWALS, DAILY, *NOTICES],
    "travail": [WEEK, REST],
    "heures": CODES[CODES.index(DAY_HOURS) :],
    "conges": [LEAVE_YEAR, LEAVE_WEEK, LEAVE_SERVICE, LEAVE_SENIORITY, SICK_IN_LEAVE],
}
THEMES = list(BY_THEME)


def _valid():
    return SocialRule.objects.filter(withdrawn=False)


def value(code, *, country, legal_entity_id, day) -> int | None:
    """Règle en vigueur ce jour : celle de la société, sinon celle du pays, sinon aucune."""
    rows = (
        _valid()
        .filter(country=country, code=code, valid_from__lte=day)
        .filter(Q(valid_to__isnull=True) | Q(valid_to__gte=day))
        .filter(Q(legal_entity_id=legal_entity_id) | Q(legal_entity__isnull=True))
        .order_by(F("legal_entity_id").asc(nulls_last=True))
    )
    return rows.values_list("value", flat=True).first()


class Book:
    """Toutes les règles du pays lues une fois, pour classer beaucoup de journées."""

    def __init__(self):
        self.rows = {}
        rules = _valid().filter(country=country())
        for row in rules.order_by(F("legal_entity_id").asc(nulls_last=True)):
            self.rows.setdefault(row.code, []).append(row)

    def get(self, code, legal_entity_id, day) -> int | None:
        for row in self.rows.get(code, ()):
            mine = row.legal_entity_id in (None, legal_entity_id)
            if mine and row.valid_from <= day and (row.valid_to is None or day <= row.valid_to):
                return row.value
        return None


def country() -> str:
    """Pays de l'organisation : le CORE n'en connaît qu'un par organisation."""
    return Organisation.objects.values_list("country", flat=True).get(pk=current().organisation_id)


def listing() -> list[dict]:
    """Chaque règle connue, ce qui est validé et ce qui est proposé."""
    grouped, here = {}, country()
    rows = SocialRule.objects.filter(country=here).select_related("legal_entity", "validated_by")
    for row in rows.order_by("-valid_from", "-created_at"):
        grouped.setdefault(row.code, []).append(row)
    found = []
    for theme, code in ((theme, code) for theme, codes in BY_THEME.items() for code in codes):
        definition = RULES[code]
        proposal = definition.proposals.get(here)
        found.append(
            {
                "code": code,
                "theme": theme,
                "minimum": definition.minimum,
                "maximum": definition.maximum,
                "proposal": proposal and {"value": proposal[0], "source": proposal[1]},
                "rows": grouped.get(code, []),
            }
        )
    return found


def add(*, code, value, valid_from, source, legal_entity_id=None) -> SocialRule:
    """Valide une règle. Celle qui était sans fin s'arrête la veille."""
    definition = RULES.get(code)
    if definition is None:
        raise Refused("Règle inconnue.", code="ELEMENT_INCONNU")
    if not definition.minimum <= value <= definition.maximum:
        raise Refused(
            f"La valeur va de {definition.minimum} à {definition.maximum}.", code="VALEUR_INVALIDE"
        )
    source = common.needed(source, "Indiquez la source de cette règle.", "SOURCE_OBLIGATOIRE")
    if legal_entity_id and not LegalEntity.objects.filter(pk=legal_entity_id).exists():
        raise Refused("Société inconnue.", code="ELEMENT_INCONNU")
    here = country()
    with transaction.atomic():
        before = (
            _valid()
            .select_for_update()
            .filter(
                country=here,
                code=code,
                legal_entity_id=legal_entity_id,
                valid_from__lt=valid_from,
            )
            .filter(Q(valid_to__isnull=True) | Q(valid_to__gte=valid_from))
            .first()
        )
        if before:
            before.valid_to = valid_from - datetime.timedelta(days=1)
            before.save()
        row = SocialRule(
            country=here,
            code=code,
            value=value,
            valid_from=valid_from,
            source=source,
            legal_entity_id=legal_entity_id,
            validated_by_id=current().user_id,
        )
        common.save(row, OVERLAP, "REGLE_CHEVAUCHANTE")
        audit.record("social_rule.validate", row, after=audit.snapshot(row))
        common.changed()
    return row


def withdraw(pk) -> SocialRule:
    """Règle validée par erreur : elle ne compte plus, mais reste lisible."""
    with transaction.atomic():
        row = SocialRule.objects.select_for_update().get(pk=pk)
        if row.withdrawn:
            raise Refused("Cette règle est déjà retirée.", code="REGLE_RETIREE")
        row.withdrawn = True
        row.save()
        audit.record("social_rule.withdraw", row, before={"value": row.value, "code": row.code})
        common.changed()
    return row
