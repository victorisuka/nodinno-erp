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


def moment(establishment_id, day: datetime.date, time: str) -> datetime.datetime:
    """Jour et heure lus à l'horloge du lieu, quel que soit le fuseau de l'appareil."""
    hour, minute = divmod(minutes(time), 60)
    return datetime.datetime.combine(
        day, datetime.time(hour, minute), tzinfo=zone(establishment_id)
    )


def upcoming(establishment_id, time: str) -> datetime.datetime:
    """Prochaine fois qu'il sera cette heure au lieu. Une heure à peine passée reste du jour :
    la commande se saisit parfois après coup."""
    now = local_now(establishment_id)
    found = moment(establishment_id, now.date(), time)
    if found < now - datetime.timedelta(hours=1):
        found = moment(establishment_id, now.date() + datetime.timedelta(days=1), time)
    return found
