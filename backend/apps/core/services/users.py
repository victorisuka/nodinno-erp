"""Vie d'une adhésion et périmètre sur les personnes (spécifications CORE, 7.3)."""

from django.db import transaction
from django.utils import timezone

from ..errors_identity import Refused
from ..models import Membership, RoleAssignment
from . import audit, rights, roles
from .rights import EVERYWHERE


def _assignments(membership_id):
    return RoleAssignment.objects.filter(
        membership_id=membership_id, revoked_at=None
    ).prefetch_related("establishments")


def visible(actor, permission: str):
    """Adhésions qu'une personne voit : celles qui touchent son périmètre (RG-PER-08)."""
    scope = actor.scope(permission)
    queryset = Membership.objects.all()
    if scope == EVERYWHERE:
        return queryset
    return queryset.filter(
        pk__in=RoleAssignment.objects.filter(
            revoked_at=None, establishments__establishment_id__in=scope
        ).values("membership_id")
    )


def manageable(actor, membership_id, permission: str) -> Membership:
    """Adhésion sur laquelle on peut agir : tous ses droits tiennent dans le périmètre.

    Sans cela, le directeur d'un établissement pourrait suspendre ou réinitialiser quelqu'un
    qui agit aussi ailleurs, voire un administrateur.
    """
    membership = visible(actor, permission).select_for_update().get(pk=membership_id)
    if actor.membership_id == membership.pk:  # RG-USR-05
        raise Refused("Vous ne pouvez pas agir sur votre propre accès.")
    scope = actor.scope(permission)
    for assignment in _assignments(membership.pk).select_related("role"):
        targets = roles.covered(assignment)
        if scope != EVERYWHERE and (targets == EVERYWHERE or not targets <= scope):
            raise Refused(
                "Cette personne a des droits hors de votre périmètre.", code="PERIMETRE_DEPASSE"
            )
        # Sinon, réinitialiser son mot de passe donnerait des droits qu'on n'a pas.
        roles.check_actor_outranks(actor, assignment)
    return membership


def set_status(membership: Membership, status: str) -> None:
    allowed = {
        Membership.Status.SUSPENDED: {Membership.Status.ACTIVE},
        Membership.Status.ACTIVE: {Membership.Status.SUSPENDED},
        Membership.Status.REVOKED: {
            Membership.Status.ACTIVE,
            Membership.Status.SUSPENDED,
            Membership.Status.INVITED,
        },
    }
    if membership.status not in allowed.get(status, set()):
        raise Refused("Ce changement de statut n'est pas possible.")
    with transaction.atomic():
        if status != Membership.Status.ACTIVE:
            roles.ensure_admin_remains(excluding_membership=membership.pk)
        before = {"status": membership.status}
        membership.status = status
        membership.save()
        if status == Membership.Status.REVOKED:
            _assignments(membership.pk).update(revoked_at=timezone.now())
        audit.record("membership.status", membership, before=before, after={"status": status})
        rights.invalidate()
