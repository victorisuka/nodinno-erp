from django.db import transaction

from ..models import LegalEntity
from . import audit


class VersionConflict(Exception):
    """L'objet a changé depuis sa lecture (verrou optimiste)."""


EDITABLE = {
    "legal_name",
    "legal_form",
    "legal_identifiers",
    "head_office_address",
    "accounting_currency",
    "fiscal_year_start_month",
    "fiscal_year_start_day",
}


def create_legal_entity(**fields) -> LegalEntity:
    unknown = set(fields) - EDITABLE
    if unknown:
        raise ValueError(f"Champs non modifiables : {sorted(unknown)}")
    with transaction.atomic():
        entity = LegalEntity(**fields)
        entity.full_clean(
            exclude=["organisation"], validate_unique=False, validate_constraints=False
        )
        entity.save()
        audit.record("legal_entity.create", entity, after=audit.snapshot(entity))
    return entity


def _locked(entity_id, expected_version) -> LegalEntity:
    entity = LegalEntity.objects.select_for_update().get(pk=entity_id)
    if entity.version != expected_version:
        raise VersionConflict
    return entity


def update_legal_entity(entity_id, *, expected_version, **changes) -> LegalEntity:
    unknown = set(changes) - EDITABLE
    if unknown:
        raise ValueError(f"Champs non modifiables : {sorted(unknown)}")
    with transaction.atomic():
        entity = _locked(entity_id, expected_version)
        before = audit.snapshot(entity)
        for name, value in changes.items():
            setattr(entity, name, value)
        entity.version += 1
        entity.full_clean(
            exclude=["organisation"], validate_unique=False, validate_constraints=False
        )
        entity.save()
        audit.record("legal_entity.edit", entity, before=before, after=audit.snapshot(entity))
    return entity


def archive_legal_entity(entity_id, *, expected_version) -> LegalEntity:
    # RG-ENT-03 (établissement actif rattaché) : à contrôler quand les établissements existeront.
    with transaction.atomic():
        entity = _locked(entity_id, expected_version)
        before = audit.snapshot(entity)
        entity.status = LegalEntity.Status.ARCHIVED
        entity.version += 1
        entity.save()
        audit.record("legal_entity.archive", entity, before=before, after=audit.snapshot(entity))
    return entity
