"""Notifications dans l'application (spécifications CORE, 3.10 et 12.8)."""

from django.utils import timezone

from ..models import Membership, Notification
from . import events, rights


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


def holders(permission, establishment_id) -> list[Membership]:
    """Membres actifs qui détiennent une permission dans l'établissement."""
    return [
        membership
        for membership in Membership.objects.filter(status=Membership.Status.ACTIVE)
        if rights.for_membership(membership.pk).has(permission, establishment_id)
    ]


def notify_holders(permission, establishment_id, kind, **params) -> int:
    people = holders(permission, establishment_id)
    for membership in people:
        notify(membership.pk, kind, **params)
    return len(people)
