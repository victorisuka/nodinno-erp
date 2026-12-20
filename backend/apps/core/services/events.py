"""Événements sortants et diffusion temps réel (spécifications CORE, 12.8 et 14.2).

L'événement est écrit dans la transaction de l'action (table d'envoi). Après validation, une
tâche Celery le diffuse aux connexions WebSocket de l'organisation ou de la personne visée.
Une action annulée n'émet donc rien.
"""

import logging
from datetime import timedelta

from asgiref.sync import async_to_sync
from channels.layers import get_channel_layer
from django.db import transaction
from django.utils import timezone

from ..context import current
from ..models import OutboxEvent

logger = logging.getLogger(__name__)
ORGANISATION = "org"
KEEP_SENT = timedelta(days=1)
MAX_ATTEMPTS = 10


def member(membership_id) -> str:
    return f"member.{membership_id}"


def group_for(organisation_id, audience: str) -> str:
    """Nom de groupe Channels ; il contient toujours l'organisation (barrière 4.2)."""
    return f"org.{organisation_id}" if audience == ORGANISATION else f"{audience}.{organisation_id}"


def emit(kind: str, audience: str = ORGANISATION, payload: dict | None = None) -> None:
    payload = payload or {}
    pending = OutboxEvent.objects.filter(
        kind=kind, audience=audience, payload=payload, sent_at=None
    )
    if not pending.exists():  # Un seul rechargement suffit pour plusieurs changements.
        OutboxEvent.objects.create(kind=kind, audience=audience, payload=payload)
    organisation_id = str(current().organisation_id)

    def send():
        from ..tasks import dispatch_events

        dispatch_events.delay(organisation_id=organisation_id)

    transaction.on_commit(send)


def dispatch() -> int:
    """Diffuse les événements en attente de l'organisation du contexte."""
    layer = get_channel_layer()
    sent = 0
    with transaction.atomic():
        rows = list(
            OutboxEvent.objects.select_for_update(skip_locked=True)
            .filter(sent_at=None, attempts__lt=MAX_ATTEMPTS)
            .order_by("created_at")[:200]
        )
        for row in rows:
            try:
                async_to_sync(layer.group_send)(
                    group_for(row.organisation_id, row.audience),
                    {"type": "event", "payload": {"type": row.kind, **row.payload}},
                )
                row.sent_at = timezone.now()
                sent += 1
            except Exception:
                logger.warning("Diffusion impossible : %s", row.kind, exc_info=True)
                row.attempts += 1
            row.save(update_fields=["sent_at", "attempts", "updated_at"])
        OutboxEvent.objects.filter(sent_at__lt=timezone.now() - KEEP_SENT).delete()
    return sent
