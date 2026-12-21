"""Événements métier : publication dans la transaction du fait, livraison jusqu'à accusé.

Spécifications du Socle, décision S8 et section 11.3 : « un événement est écrit si, et
seulement si, le fait métier est validé » et « rejoué jusqu'à accusé ». Chaque lecteur
déclaré dans un manifeste (`Subscription`) reçoit l'événement ; s'il lève une exception, la
livraison est rejouée plus tard, avec un délai croissant. Le lecteur se sert de
l'identifiant de l'événement pour ne le traiter qu'une fois.
"""

import importlib
import logging
from datetime import timedelta

from django.db import transaction
from django.utils import timezone

from .. import catalogue
from ..context import current, get_correlation_id
from ..models import DomainEvent, EventDelivery

logger = logging.getLogger(__name__)
BATCH = 200
MAX_DELAY = timedelta(hours=6)


def publish(kind: str, payload: dict, *, producer: str, version: int = 1) -> DomainEvent:
    """À appeler dans la transaction du fait métier : annulée, elle n'émet rien."""
    now = timezone.now()
    event = DomainEvent.objects.create(
        kind=kind,
        schema_version=version,
        producer=producer,
        occurred_at=now,
        payload=payload,
        correlation_id=get_correlation_id(),
    )
    readers = catalogue.subscriptions(kind)
    for subscription in readers:
        EventDelivery.objects.create(
            event=event,
            reader=subscription.reader,
            handler=subscription.handler,
            next_attempt_at=now,
        )
    if readers:
        organisation_id = str(current().organisation_id)

        def later():
            from ..tasks import deliver_events

            deliver_events.delay(organisation_id=organisation_id)

        transaction.on_commit(later)
    return event


def _handler(path: str):
    module, _, name = path.partition(":")
    return getattr(importlib.import_module(module), name)


def backoff(attempts: int) -> timedelta:
    """1, 2, 4, 8… minutes, au plus six heures."""
    return min(timedelta(minutes=2 ** max(attempts - 1, 0)), MAX_DELAY)


def deliver() -> int:
    """Livre les événements dus de l'organisation du contexte ; renvoie les accusés."""
    acknowledged = 0
    now = timezone.now()
    with transaction.atomic():
        due = list(
            EventDelivery.objects.select_for_update(skip_locked=True)
            .select_related("event")
            .filter(acknowledged_at=None, next_attempt_at__lte=now)
            .order_by("event__occurred_at")[:BATCH]
        )
        for delivery in due:
            try:
                # Un lecteur qui échoue n'annule ni les autres, ni les accusés déjà donnés.
                with transaction.atomic():
                    _handler(delivery.handler)(delivery.event)
                delivery.acknowledged_at = timezone.now()
                delivery.last_error = ""
                acknowledged += 1
            except Exception as error:  # noqa: BLE001
                logger.warning("Livraison refusée : %s → %s", delivery.event.kind, delivery.reader)
                delivery.last_error = f"{type(error).__name__}: {error}"[:2000]
            delivery.attempts += 1
            if delivery.acknowledged_at is None:
                delivery.next_attempt_at = timezone.now() + backoff(delivery.attempts)
            delivery.save(
                update_fields=[
                    "acknowledged_at",
                    "attempts",
                    "next_attempt_at",
                    "last_error",
                    "updated_at",
                ]
            )
    return acknowledged
