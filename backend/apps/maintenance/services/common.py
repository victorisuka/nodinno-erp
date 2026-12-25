"""Écritures communes à la maintenance : version, unicité, journal, personnes."""

from django.db import IntegrityError, transaction

from apps.core.errors_identity import Refused
from apps.core.models import Establishment, Membership
from apps.core.services import audit, events, modules, notifications, sequences, uploads
from apps.core.services.legal_entities import VersionConflict

from ..models import ListStatus


def changed() -> None:
    events.emit("maintenance.changed")


def today(establishment_id):
    return sequences.operating_date(Establishment.objects.get(pk=establishment_id))


def local_day(establishment_id, at):
    """Journée de l'établissement à cet instant."""
    return sequences.operating_date(Establishment.objects.get(pk=establishment_id), at)


def save(row, duplicate: str) -> None:
    """Un nom ou un code déjà pris donne un refus lisible, pas une erreur de base."""
    try:
        with transaction.atomic():
            row.save()
    except IntegrityError:
        raise Refused(duplicate, code="CODE_EXISTANT") from None


def locked(model, pk, expected_version=None):
    """Verrouille la ligne ; `None` : le geste ne dépend pas de ce que l'écran montrait."""
    row = model.objects.select_for_update().get(pk=pk)
    if expected_version is not None and row.version != expected_version:
        raise VersionConflict
    return row


def plain(value):
    return value if isinstance(value, (bool, int, type(None))) else str(value)


def apply(row, changes, *, action, duplicate="Cet élément existe déjà.") -> None:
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


def in_place(model, establishment_id, pk, label):
    """Élément actif de cet établissement ; ailleurs, il n'existe pas."""
    found = model.objects.filter(establishment_id=establishment_id, pk=pk).first()
    if found is None or found.status != ListStatus.ACTIVE:
        raise Refused(f"{label} inconnu ou archivé.", code="ELEMENT_INCONNU")
    return found


def active(establishment_id, module) -> bool:
    """Un voisin facultatif ne se consulte que s'il est actif ici."""
    return modules.situation().state(establishment_id, module) == modules.State.ACTIVE


def tell(user_ids, kind, **params) -> None:
    """Prévient ces personnes, si elles font encore partie de l'organisation."""
    for member in Membership.objects.filter(
        user_id__in=set(user_ids) - {None}, status=Membership.Status.ACTIVE
    ):
        notifications.notify(member.pk, kind, **params)


def photo(content) -> tuple[bytes, str, str]:
    body, content_type, extension = uploads.checked(content)
    if content_type != "image/jpeg":
        raise Refused("Choisissez une photo (JPEG ou PNG).", code="FICHIER_INVALIDE")
    return body, content_type, extension
