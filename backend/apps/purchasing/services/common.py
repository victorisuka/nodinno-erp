"""Écritures communes aux achats : version, unicité, journal, écrans à jour."""

from django.db import IntegrityError, transaction

from apps.core.errors_identity import Refused
from apps.core.services import audit, events
from apps.core.services.legal_entities import VersionConflict


def changed() -> None:
    events.emit("purchasing.changed")


def save(row, duplicate: str) -> None:
    """Un nom ou un code déjà pris donne un refus lisible, pas une erreur de base."""
    try:
        with transaction.atomic():
            row.save()
    except IntegrityError:
        raise Refused(duplicate, code="CODE_EXISTANT") from None


def locked(model, pk, expected_version=None):
    row = model.objects.select_for_update().get(pk=pk)
    if expected_version is not None and row.version != expected_version:
        raise VersionConflict
    return row


def plain(value):
    return value if isinstance(value, (bool, int, list, type(None))) else str(value)


def apply(row, changes, *, action, duplicate="") -> None:
    """Modifie, incrémente la version et trace l'avant et l'après."""
    before = {field: plain(getattr(row, field)) for field in changes}
    for field, value in changes.items():
        setattr(row, field, value)
    row.version += 1
    save(row, duplicate)
    after = {field: plain(getattr(row, field)) for field in changes}
    audit.record(action, row, before=before, after=after)
    changed()
