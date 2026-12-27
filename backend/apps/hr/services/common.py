"""Écritures communes aux ressources humaines : version, unicité, journal, chiffrement."""

import json
from zoneinfo import ZoneInfo

from django.core.serializers.json import DjangoJSONEncoder
from django.db import IntegrityError, transaction
from django.utils import timezone

from apps.core.context import current
from apps.core.errors_identity import Refused
from apps.core.models import Organisation
from apps.core.services import audit, events, mfa
from apps.core.services.legal_entities import VersionConflict

from ..models import Employee, ListStatus


def changed() -> None:
    events.emit("hr.changed")


def today():
    """Un salarié peut travailler dans plusieurs établissements : le jour est celui du siège."""
    name = Organisation.objects.values_list("timezone", flat=True).get(pk=current().organisation_id)
    return timezone.now().astimezone(ZoneInfo(name)).date()


def seal(payload: dict) -> str:
    return mfa._fernet().encrypt(json.dumps(payload, cls=DjangoJSONEncoder).encode()).decode()


def unseal(text: str) -> dict:
    return json.loads(mfa._fernet().decrypt(text.encode()))


def save(row, message: str, code="CODE_EXISTANT") -> None:
    """Une contrainte de la base donne un refus lisible, pas une erreur."""
    try:
        with transaction.atomic():
            row.save()
    except IntegrityError:
        raise Refused(message, code=code) from None


def locked(model, pk, expected_version=None):
    row = model.objects.select_for_update().get(pk=pk)
    if expected_version is not None and row.version != expected_version:
        raise VersionConflict
    return row


def open_file(employee_id, expected_version=None) -> Employee:
    """Dossier verrouillé et modifiable : un dossier archivé se réactive d'abord."""
    employee = locked(Employee, employee_id, expected_version)
    if employee.status != ListStatus.ACTIVE:
        raise Refused("Ce dossier est archivé.", code="DOSSIER_ARCHIVE")
    return employee


def plain(value):
    return value if isinstance(value, (bool, int, type(None))) else str(value)


def apply(row, changes, *, action, message, code="CODE_EXISTANT") -> None:
    """Modifie, incrémente la version et trace l'avant et l'après."""
    before = {field: plain(getattr(row, field)) for field in changes}
    for field, value in changes.items():
        setattr(row, field, value)
    row.version += 1
    save(row, message, code)
    after = {field: plain(getattr(row, field)) for field in changes}
    audit.record(action, row, before=before, after=after)
    changed()


def text(value) -> str:
    return (value or "").strip()


def needed(value, message, code="NOM_OBLIGATOIRE") -> str:
    value = text(value)
    if not value:
        raise Refused(message, code=code)
    return value
