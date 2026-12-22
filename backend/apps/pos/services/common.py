"""Écritures communes aux éléments de configuration : version, unicité, archivage."""

from django.db import IntegrityError, transaction

from apps.core.errors_identity import Refused
from apps.core.services import audit
from apps.core.services.legal_entities import VersionConflict

from ..models import RecordStatus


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


def plain(value):
    """Valeur lisible dans le journal."""
    return value if isinstance(value, (bool, int, list, dict, type(None))) else str(value)


def apply(row, changes, *, action, duplicate) -> None:
    """Modifie, incrémente la version et trace l'avant et l'après."""
    before = {field: plain(getattr(row, field)) for field in changes}
    for field, value in changes.items():
        setattr(row, field, value)
    row.version += 1
    save(row, duplicate)
    after = {field: plain(getattr(row, field)) for field in changes}
    audit.record(action, row, before=before, after=after)


def set_archived(model, pk, archived, *, resource, duplicate, blockers=None, needs=None):
    """`blockers(row)` donne ce qui empêche l'archivage, `needs(row)` la réactivation."""
    with transaction.atomic():
        row = model.objects.select_for_update().get(pk=pk)
        status = RecordStatus.ARCHIVED if archived else RecordStatus.ACTIVE
        if row.status == status:
            return row
        reasons = (blockers if archived else needs) or (lambda _: [])
        found = reasons(row)
        if found:
            verb = "Archivage" if archived else "Réactivation"
            raise Refused(f"{verb} impossible : {' ; '.join(found)}.", code="ELEMENT_UTILISE")
        apply(
            row,
            {"status": status},
            action=f"{resource}.{'archive' if archived else 'reactivate'}",
            duplicate=duplicate,
        )
    return row


def names(rows, limit=5) -> str:
    """« Bière, Eau et 3 autres » : assez pour agir, sans noyer le message."""
    found = [str(row) for row in rows]
    more = len(found) - limit
    return ", ".join(found[:limit]) + (f" et {more} de plus" if more > 0 else "")
