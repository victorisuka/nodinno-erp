"""Numérotation des pièces, par établissement et par exercice (spécifications CORE, 3.10).

`next_number` s'appelle dans la transaction de la pièce : le compteur est verrouillé jusqu'à la
validation, et une annulation rend le numéro. Une pièce fiscale reste ainsi sans trou.
"""

import datetime
from zoneinfo import ZoneInfo

from django.db import IntegrityError, transaction
from django.utils import timezone

from .. import catalogue
from ..errors_identity import Refused
from ..models import Establishment, LegalEntity, NumberSequence, Organisation
from . import audit, modules

TOKENS = ("{ETB}", "{YYYY}", "{YY}", "{N}")


def operating_date(establishment, at=None) -> datetime.date:
    """Date d'exploitation : heure locale et heure de bascule (RG-ETB-09)."""
    zone = (
        establishment.timezone
        or Organisation.objects.get(pk=establishment.organisation_id).timezone
    )
    local = (at or timezone.now()).astimezone(ZoneInfo(zone))
    day = local.date()
    return day - datetime.timedelta(days=1) if local.time() < establishment.cutover_time else day


def fiscal_year(establishment, day) -> int:
    """Année où commence l'exercice de l'entité juridique qui contient ce jour."""
    entity = LegalEntity.objects.get(pk=establishment.legal_entity_id)
    start = (entity.fiscal_year_start_month, entity.fiscal_year_start_day)
    return day.year if (day.month, day.day) >= start else day.year - 1


def _type(code):
    found = catalogue.SEQUENCES.get(code)
    if found is None:
        raise Refused(f"Type de pièce inconnu : {code}")
    return found


def _period(sequence_type, establishment, day) -> str:
    return str(fiscal_year(establishment, day)) if sequence_type.yearly else ""


def render(pattern, padding, number, establishment, year) -> str:
    return (
        pattern.replace("{ETB}", establishment.code)
        .replace("{YYYY}", str(year))
        .replace("{YY}", str(year)[-2:])
        .replace("{N}", str(number).zfill(padding))
    )


def _row(sequence_type, establishment, period, *, lock):
    """Compteur de la période ; reprend le format de la précédente, sinon celui du module."""
    queryset = NumberSequence.objects.filter(
        establishment=establishment, document_type=sequence_type.code
    )
    if lock:
        queryset = queryset.select_for_update()
    row = queryset.filter(period=period).first()
    if row is not None:
        return row
    previous = queryset.order_by("-period").first()
    try:
        with transaction.atomic():
            return NumberSequence.objects.create(
                establishment=establishment,
                document_type=sequence_type.code,
                period=period,
                pattern=previous.pattern if previous else sequence_type.pattern,
                padding=previous.padding if previous else sequence_type.padding,
            )
    except IntegrityError:  # Créé au même instant par une autre transaction.
        return queryset.get(period=period)


def take(establishment_id, document_type, *, day=None, at=None) -> tuple[str, int, str]:
    """Numéro formaté, sa valeur et sa période. `day` impose la date d'exploitation."""
    sequence_type = _type(document_type)
    if not transaction.get_connection().in_atomic_block:
        raise RuntimeError("Un numéro se prend dans la transaction de la pièce.")
    establishment = Establishment.objects.get(pk=establishment_id)
    day = day or operating_date(establishment, at)
    period = _period(sequence_type, establishment, day)
    row = _row(sequence_type, establishment, period, lock=True)
    row.last_number += 1
    row.save(update_fields=["last_number", "updated_at"])
    formatted = render(
        row.pattern, row.padding, row.last_number, establishment, fiscal_year(establishment, day)
    )
    return formatted, row.last_number, period


def next_number(establishment_id, document_type, at=None) -> str:
    return take(establishment_id, document_type, at=at)[0]


def _usable(establishment):
    now = modules.situation(fresh=True)
    for sequence_type in catalogue.SEQUENCES.values():
        if now.state(establishment.pk, sequence_type.module) in modules.LIVE:
            yield sequence_type


def listing(establishment) -> list[dict]:
    day = operating_date(establishment)
    year = fiscal_year(establishment, day)
    rows = []
    for sequence_type in _usable(establishment):
        period = _period(sequence_type, establishment, day)
        row = (
            NumberSequence.objects.filter(
                establishment=establishment, document_type=sequence_type.code, period=period
            ).first()
            or NumberSequence.objects.filter(
                establishment=establishment, document_type=sequence_type.code
            )
            .order_by("-period")
            .first()
        )
        pattern = row.pattern if row else sequence_type.pattern
        padding = row.padding if row else sequence_type.padding
        used = row.last_number if row and row.period == period else 0
        rows.append(
            {
                "document_type": sequence_type.code,
                "label": sequence_type.label,
                "fiscal": sequence_type.fiscal,
                "period": period,
                "pattern": pattern,
                "padding": padding,
                "last_number": used,
                "next": render(pattern, padding, used + 1, establishment, year),
            }
        )
    return rows


def update(establishment, document_type, *, pattern, padding) -> None:
    sequence_type = _type(document_type)
    if sequence_type not in list(_usable(establishment)):
        raise Refused("Ce module n'est pas utilisable dans cet établissement.")
    if "{N}" not in pattern or len(pattern) > 60:
        raise Refused("Le format doit contenir {N} et tenir en 60 caractères.")
    if not 1 <= padding <= 12:
        raise Refused("Le nombre de chiffres va de 1 à 12.")
    with transaction.atomic():
        day = operating_date(establishment)
        row = _row(
            sequence_type, establishment, _period(sequence_type, establishment, day), lock=True
        )
        if sequence_type.fiscal and row.last_number > 0:
            raise Refused(
                "Une numérotation fiscale ne change pas en cours d'exercice.",
                code="NUMEROTATION_FIGEE",
            )
        before = {"pattern": row.pattern, "padding": row.padding}
        row.pattern, row.padding = pattern, padding
        row.save()
        audit.record(
            "sequence.edit", row, before=before, after={"pattern": pattern, "padding": padding}
        )


def has_issued(establishment_id) -> bool:
    """Une pièce numérotée fige le code de l'établissement (RG-ETB-01)."""
    return NumberSequence.objects.filter(
        establishment_id=establishment_id, last_number__gt=0
    ).exists()


def has_issued_fiscal(establishment_id) -> bool:
    """Une pièce fiscale émise fige la devise principale de l'établissement (RG-DEV-05)."""
    fiscal = [code for code, kind in catalogue.SEQUENCES.items() if kind.fiscal]
    return NumberSequence.objects.filter(
        establishment_id=establishment_id, document_type__in=fiscal, last_number__gt=0
    ).exists()
