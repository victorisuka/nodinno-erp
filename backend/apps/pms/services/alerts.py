"""Notifications aux personnes qui détiennent une permission dans l'établissement."""

from apps.core.models import Membership
from apps.core.services import notifications, rights


def holders(permission, establishment_id) -> list[Membership]:
    return [
        membership
        for membership in Membership.objects.filter(status=Membership.Status.ACTIVE)
        if rights.for_membership(membership.pk).has(permission, establishment_id)
    ]


def notify_holders(permission, establishment_id, kind, **params) -> int:
    people = holders(permission, establishment_id)
    for membership in people:
        notifications.notify(membership.pk, kind, **params)
    return len(people)
