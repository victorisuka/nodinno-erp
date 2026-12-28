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


def is_last_admin(membership_id) -> bool:
    """Sans cette personne, l'organisation n'aurait plus d'administrateur (RG-USR-06)."""
    return not roles.permanent_admins().exclude(membership_id=membership_id).exists()


def end_access(membership_id, until):
    """Fixe la fin de l'adhésion, pour le module du personnel ; ne la repousse jamais.

    Rend la fin qui valait avant, à remettre par `restore_access`.
    """
    with transaction.atomic():
        roles.ensure_admin_remains(excluding_membership=membership_id)
        membership = Membership.objects.select_for_update().get(pk=membership_id)
        before = membership.valid_to
        if before is None or until < before:
            _set_end(membership, until)
    return before


def restore_access(membership_id, until) -> None:
    with transaction.atomic():
        membership = Membership.objects.select_for_update().get(pk=membership_id)
        if membership.valid_to != until:
            _set_end(membership, until)


def _set_end(membership, until) -> None:
    before = {"valid_to": membership.valid_to and membership.valid_to.isoformat()}
    membership.valid_to = until
    membership.save(update_fields=["valid_to", "updated_at"])
    after = {"valid_to": until and until.isoformat()}
    audit.record("membership.end", membership, before=before, after=after)
    rights.invalidate()


def access_over(membership) -> bool:
    return membership.valid_to is not None and membership.valid_to <= timezone.now()


def set_status(membership: Membership, status: str) -> None:
    if status == Membership.Status.ACTIVE == membership.status and access_over(membership):
        # De retour après un départ : l'administrateur rouvre l'accès, avec ses rôles.
        return _set_end(membership, None)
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
