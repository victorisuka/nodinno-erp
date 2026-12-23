"""Écritures communes aux articles et aux dépôts : version, unicité, journal."""

from django.db import IntegrityError, transaction

from apps.core.errors_identity import Refused
from apps.core.services import audit, events
from apps.core.services.legal_entities import VersionConflict


def save(row, duplicate: str) -> None:
    """Un nom ou un code déjà pris donne un refus lisible, pas une erreur de base."""
    try:
        with transaction.atomic():
            row.save()
    except IntegrityError:
        raise Refused(duplicate, code="CODE_EXISTANT") from None


def locked(model, pk, expected_version):
    row = model.objects.select_for_update().get(pk=pk)
    if row.version != expected_version:
        raise VersionConflict
    return row


def _plain(value):
    return value if isinstance(value, (bool, int, type(None))) else str(value)


def apply(row, changes, *, action, duplicate) -> None:
    """Modifie, incrémente la version et trace l'avant et l'après."""
    before = {field: _plain(getattr(row, field)) for field in changes}
    for field, value in changes.items():
        setattr(row, field, value)
    row.version += 1
    save(row, duplicate)
    after = {field: _plain(getattr(row, field)) for field in changes}
    audit.record(action, row, before=before, after=after)
    events.emit("stock.changed")
