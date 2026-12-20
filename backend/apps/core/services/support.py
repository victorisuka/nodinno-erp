"""Accès support : demandé par Nodinno, accordé et retiré par le client (spécifications 4.4)."""

from datetime import timedelta

from django.db import transaction
from django.utils import timezone

from ..context import current
from ..errors_identity import Refused
from ..models import SupportAccess
from . import audit, events

Status = SupportAccess.Status


def active_for(user_id):
    """Accès accordé et en cours pour cette personne, dans l'organisation du contexte."""
    return (
        SupportAccess.objects.filter(
            requested_by_id=user_id, status=Status.GRANTED, ends_at__gt=timezone.now()
        )
        .order_by("-ends_at")
        .first()
    )


def _locked(access_id) -> SupportAccess:
    return SupportAccess.objects.select_for_update().get(pk=access_id)


def grant(access_id) -> SupportAccess:
    with transaction.atomic():
        access = _locked(access_id)
        if access.status != Status.REQUESTED:
            raise Refused("Cette demande n'est plus en attente.")
        before = audit.snapshot(access)
        access.status = Status.GRANTED
        access.decided_by_id = current().user_id
        access.granted_at = timezone.now()
        access.ends_at = access.granted_at + timedelta(hours=access.duration_hours)
        access.save()
        audit.record("support_access.grant", access, before=before, after=audit.snapshot(access))
    return access


def revoke(access_id) -> SupportAccess:
    """Refuse une demande, ou retire aussitôt un accès en cours."""
    with transaction.atomic():
        access = _locked(access_id)
        before = audit.snapshot(access)
        if access.status == Status.REQUESTED:
            access.status = Status.REFUSED
        elif access.status == Status.GRANTED and access.ends_at > timezone.now():
            access.status = Status.REVOKED
            access.ends_at = timezone.now()
        else:
            raise Refused("Cet accès n'est plus en cours.")
        access.decided_by_id = current().user_id
        access.save()
        audit.record("support_access.revoke", access, before=before, after=audit.snapshot(access))
        # Les écrans du technicien revérifient leur accès au prochain message.
        events.emit("permissions.changed")
    return access
