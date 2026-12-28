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
}

CODES = list(RULES)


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
    for code, definition in RULES.items():
        proposal = definition.proposals.get(here)
        found.append(
            {
                "code": code,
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
