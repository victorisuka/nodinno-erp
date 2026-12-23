"""Date d'exploitation du point de vente (décision C9)."""

import datetime
from uuid import UUID
from zoneinfo import ZoneInfo

from django.utils import timezone

from apps.core.models import Establishment, Organisation
from apps.core.services import modules, sequences


def today(establishment_id) -> datetime.date:
    """Celle du PMS s'il est actif ici ; sinon l'horloge et l'heure de bascule du lieu."""
    state = modules.situation().state(UUID(str(establishment_id)), "pms")
    if state in modules.LIVE:
        from apps.pms.services import rooms

        return rooms.today(establishment_id)
    return sequences.operating_date(Establishment.objects.get(pk=establishment_id))


def zone(establishment_id) -> ZoneInfo:
    place = Establishment.objects.get(pk=establishment_id)
    return ZoneInfo(place.timezone or Organisation.objects.get(pk=place.organisation_id).timezone)


def local_now(establishment_id) -> datetime.datetime:
    return timezone.now().astimezone(zone(establishment_id))


def minutes(text: str) -> int:
    hour, minute = text.split(":")
    return int(hour) * 60 + int(minute)
