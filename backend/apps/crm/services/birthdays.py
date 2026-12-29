"""Anniversaire donné par le client : jour et mois, sans l'année (spécifications du CRM, 4.4).

Il ne vient jamais de la date de naissance d'une pièce d'identité, recueillie pour un autre usage.
"""

import datetime
from zoneinfo import ZoneInfo

from django.db import transaction
from django.utils import timezone

from apps.core.errors_identity import Refused
from apps.core.models import Establishment
from apps.core.services import audit, events, modules, notifications
from apps.pms.services import history as hotel
from apps.socle.models import Customer
from apps.socle.services import customers

from ..models import CustomerProfile
from . import tastes

# Le matin, à l'heure de l'hôtel (14.3).
MORNING = range(6, 12)
LONGEST = 366


def _date(year, month, day) -> datetime.date:
    """Né un 29 février, on le fête le 28 les autres années."""
    try:
        return datetime.date(year, month, day)
    except ValueError:
        return datetime.date(year, month, day - 1)


def between(profile, start, end) -> datetime.date | None:
    """Son prochain anniversaire entre ces deux jours compris."""
    if profile is None or profile.birthday_day is None:
        return None
    for year in range(start.year, end.year + 1):
        day = _date(year, profile.birthday_month, profile.birthday_day)
        if start <= day <= end:
            return day
    return None


def record(customer_id, *, day, month) -> None:
    try:
        datetime.date(2000, month, day)
    except ValueError:
        raise Refused("Cette date n'existe pas.", code="DATE_IMPOSSIBLE") from None
    with transaction.atomic():
        customer = tastes.subject(customer_id)
        if customer.kind != Customer.Kind.PERSON:
            raise Refused("Une société n'a pas d'anniversaire.", code="CLIENT_SOCIETE")
        profile, _ = CustomerProfile.objects.get_or_create(customer=customer)
        profile.birthday_day, profile.birthday_month = day, month
        profile.save(update_fields=["birthday_day", "birthday_month", "updated_at"])
        # Sans la valeur : le journal ne sert pas à la retrouver.
        audit.record("customer_birthday.record", customer, after={"known": True})
        events.emit("crm.changed")


def forget(customer_id) -> None:
    with transaction.atomic():
        customer = customers.resolve(customer_id)
        found = CustomerProfile.objects.filter(customer=customer, birthday_day__isnull=False)
        if found.update(birthday_day=None, birthday_month=None, greeted_on=None):
            audit.record("customer_birthday.forget", customer, after={"known": False})
            events.emit("crm.changed")


def merged(keep, drop) -> None:
    """Avant que l'historique ne réunisse les profils : la date de la fiche gardée l'emporte."""
    old = CustomerProfile.objects.filter(customer=drop, birthday_day__isnull=False).first()
    if old is None:
        return
    profile, _ = CustomerProfile.objects.get_or_create(customer=keep)
    if profile.birthday_day is None:
        profile.birthday_day, profile.birthday_month = old.birthday_day, old.birthday_month
        profile.greeted_on = old.greeted_on
        profile.save()


def greet(now=None) -> int:
    """Prévient la réception, une fois, des clients présents dont c'est l'anniversaire. Le message
    cite la chambre, pas le nom : il survivrait à l'anonymisation du client."""
    now, count, situation = now or timezone.now(), 0, modules.situation(fresh=True)
    for house in Establishment.objects.filter(status=Establishment.Status.ACTIVE):
        local = now.astimezone(ZoneInfo(house.timezone or "UTC"))
        if local.hour not in MORNING or any(
            situation.state(house.pk, module) != modules.State.ACTIVE for module in ("crm", "pms")
        ):
            continue
        day = local.date()
        for customer_id, number, room in hotel.in_house(house.pk):
            customer = customers.resolve(customer_id)
            profile = CustomerProfile.objects.filter(customer=customer).first()
            if between(profile, day, day) is None or profile.greeted_on == day:
                continue
            profile.greeted_on = day
            profile.save(update_fields=["greeted_on", "updated_at"])
            notifications.notify_holders(
                "stay.check_in", house.pk, "guest.birthday", room=room, number=number
            )
            count += 1
    return count
