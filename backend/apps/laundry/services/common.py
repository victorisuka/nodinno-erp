"""Écritures communes à la blanchisserie : version, unicité, journal."""

from zoneinfo import ZoneInfo

from django.db import IntegrityError, transaction

from apps.core.errors_identity import Refused
from apps.core.models import Establishment, Organisation
from apps.core.services import audit, events, modules, parameters, sequences
from apps.core.services.legal_entities import VersionConflict

from ..models import ListStatus

THRESHOLD, SETS = "laundry.approval_pieces", "laundry.linen_sets"
LOSS_ALERT = "laundry.loss_alert_percent"


def changed() -> None:
    events.emit("laundry.changed")


def today(establishment_id):
    return sequences.operating_date(Establishment.objects.get(pk=establishment_id))


def threshold(establishment_id) -> int:
    """Au-delà de ce nombre de pièces, une sortie s'approuve et un écart s'explique."""
    return parameters.get(THRESHOLD, establishment_id)


def save(row, duplicate: str) -> None:
    """Un nom déjà pris donne un refus lisible, pas une erreur de base."""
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
    return value if isinstance(value, (bool, int, type(None))) else str(value)


def apply(row, changes, *, action, duplicate) -> None:
    """Modifie, incrémente la version et trace l'avant et l'après."""
    before = {field: plain(getattr(row, field)) for field in changes}
    for field, value in changes.items():
        setattr(row, field, value)
    row.version += 1
    save(row, duplicate)
    after = {field: plain(getattr(row, field)) for field in changes}
    audit.record(action, row, before=before, after=after)
    changed()


def text(value) -> str:
    return (value or "").strip()


def needed(value, message, code) -> str:
    value = text(value)
    if not value:
        raise Refused(message, code=code)
    return value


def known(model, establishment_id, pk, label):
    """Élément actif de cet établissement ; ailleurs, il n'existe pas."""
    found = model.objects.filter(
        establishment_id=establishment_id, pk=pk, status=ListStatus.ACTIVE
    ).first()
    if found is None:
        raise Refused(f"{label} inconnu ou archivé.", code="ELEMENT_INCONNU")
    return found


def active(establishment_id, module) -> bool:
    return modules.situation().state(establishment_id, module) == modules.State.ACTIVE


def pms(establishment_id):
    """Chambres de l'hébergement, s'il est actif ici ; sinon rien, et les nombres se saisissent."""
    if not active(establishment_id, "pms"):
        return None
    from apps.pms.services import rooms

    return rooms


def stays(establishment_id):
    """Séjours de l'hébergement, s'il est actif ici ; sinon rien : le client paie directement."""
    if not active(establishment_id, "pms"):
        return None
    from apps.pms.services import dining

    return dining


def zone(establishment) -> ZoneInfo:
    name = establishment.timezone or Organisation.objects.values_list("timezone", flat=True).get(
        pk=establishment.organisation_id
    )
    return ZoneInfo(name)


def suppliers(establishment_id) -> list[dict]:
    """Fournisseurs des Achats que cet établissement utilise."""
    if not active(establishment_id, "purchasing"):
        return []
    from apps.purchasing.services import suppliers as registry

    rows = registry.search(establishment_id=establishment_id)
    return [{"id": row.pk, "name": row.name} for row in rows]
