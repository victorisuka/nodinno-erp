"""Écritures communes aux événements : version, unicité, journal, heure du lieu."""

import datetime
from zoneinfo import ZoneInfo

from django.db import IntegrityError, transaction
from django.utils import timezone

from apps.core.errors_identity import Refused
from apps.core.models import Establishment, Membership, Organisation
from apps.core.services import audit, events, notifications
from apps.core.services.legal_entities import VersionConflict


def now() -> datetime.datetime:
    return timezone.now()


def changed() -> None:
    events.emit("events.changed")


def zone(establishment_id) -> ZoneInfo:
    place = Establishment.objects.get(pk=establishment_id)
    return ZoneInfo(place.timezone or Organisation.objects.get(pk=place.organisation_id).timezone)


def aware(establishment_id, moment: datetime.datetime) -> datetime.datetime:
    """Heure lue à l'horloge du lieu, quel que soit le fuseau de l'appareil."""
    if moment.tzinfo is None:
        return moment.replace(tzinfo=zone(establishment_id))
    return moment


def shown(establishment_id, moment) -> str:
    """Date de l'API : l'écran la montre dans le format réglé."""
    return f"{moment.astimezone(zone(establishment_id)):%Y-%m-%d à %H:%M}"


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


def closed(booking) -> Refused:
    """Pourquoi ce dossier ne change plus."""
    text = {
        "perdu": "Ce dossier est perdu : reprenez-le d'abord.",
        "annule": "Ce dossier est annulé : il ne change plus.",
        "en_cours": "L'événement est en cours : ses changements passent par le jour J.",
        "termine": "L'événement est terminé : il ne reste que son compte.",
        "clos": "Ce dossier est clos : il ne change plus.",
    }[booking.status]
    return Refused(text, code="DOSSIER_FERME")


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


def tell(user_id, kind, **params) -> None:
    """Prévient cette personne, si elle fait encore partie de l'organisation."""
    for member in Membership.objects.filter(user_id=user_id, status=Membership.Status.ACTIVE):
        notifications.notify(member.pk, kind, **params)
