"""Date d'exploitation du point de vente (décision C9)."""

import datetime
from contextlib import contextmanager
from contextvars import ContextVar
from uuid import UUID
from zoneinfo import ZoneInfo

from django.utils import timezone

from apps.core.models import Establishment, Organisation
from apps.core.services import modules, sequences

# Moment et journée d'une opération saisie hors ligne, pendant que le serveur la rejoue.
_entry: ContextVar = ContextVar("pos_entry", default=None)


@contextmanager
def entered(at: datetime.datetime, day: datetime.date):
    """Les services datent alors ce qu'ils écrivent de la saisie, pas de la reprise (9.3)."""
    token = _entry.set((at, day))
    try:
        yield
    finally:
        _entry.reset(token)


def offline() -> bool:
    """Une opération saisie hors ligne est en train d'être rejouée."""
    return _entry.get() is not None


def now() -> datetime.datetime:
    entry = _entry.get()
    return entry[0] if entry else timezone.now()


def today(establishment_id) -> datetime.date:
    """Celle du PMS s'il est actif ici ; sinon l'horloge et l'heure de bascule du lieu."""
    entry = _entry.get()
    return entry[1] if entry else day_of(establishment_id)


def day_of(establishment_id, at=None) -> datetime.date:
    """Journée d'exploitation à cet instant. Celle du PMS est toujours la journée ouverte."""
    state = modules.situation().state(UUID(str(establishment_id)), "pms")
    if state in modules.LIVE:
        from apps.pms.services import rooms

        return rooms.today(establishment_id)
    return sequences.operating_date(Establishment.objects.get(pk=establishment_id), at)


def closed_since(establishment_id, at: datetime.datetime) -> bool:
    """Le PMS a clôturé une journée depuis cet instant : elle ne se rouvre pas (9.3)."""
    state = modules.situation().state(UUID(str(establishment_id)), "pms")
    if state not in modules.LIVE:
        return False
    from apps.pms.models import Closure

    return Closure.objects.filter(establishment_id=establishment_id, created_at__gt=at).exists()


def zone(establishment_id) -> ZoneInfo:
    place = Establishment.objects.get(pk=establishment_id)
    return ZoneInfo(place.timezone or Organisation.objects.get(pk=place.organisation_id).timezone)


def local_now(establishment_id) -> datetime.datetime:
    return now().astimezone(zone(establishment_id))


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
    current = local_now(establishment_id)
    found = moment(establishment_id, current.date(), time)
    if found < current - datetime.timedelta(hours=1):
        found = moment(establishment_id, current.date() + datetime.timedelta(days=1), time)
    return found
