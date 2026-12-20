"""Notifications dans l'application (spécifications CORE, 3.10 et 12.8)."""

from django.utils import timezone

from ..models import Notification
from . import events


def notify(membership_id, kind: str, **params) -> Notification:
    """`kind` désigne un message traduit à l'écran ; `params` le complète."""
    notification = Notification.objects.create(
        membership_id=membership_id, kind=kind, params=params
    )
    events.emit("notification.created", events.member(membership_id))
    return notification


def mark_read(membership_id, ids=None) -> int:
    queryset = Notification.objects.filter(membership_id=membership_id, read_at=None)
    if ids is not None:
        queryset = queryset.filter(pk__in=ids)
    return queryset.update(read_at=timezone.now())
