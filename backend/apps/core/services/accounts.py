"""Création des comptes : invitation par e-mail ou compte local (spécifications CORE, 7.1).

Ces fonctions s'exécutent dans le contexte d'une organisation. Le contrôle de la permission
user.create et le choix du rôle arrivent avec le lot 3.
"""

import secrets
from datetime import timedelta
from uuid import uuid4

from django.utils import timezone

from ..context import current, lookup, tenant_context
from ..errors_identity import InvalidLink, Refused
from ..models import Invitation, Membership, Organisation, User
from . import audit, identity, mail
from .tokens import digest, new_token

INVITATION_LIFETIME = timedelta(hours=72)
PROVISIONAL_LIFETIME = timedelta(hours=24)


def _organisation() -> Organisation:
    return Organisation.objects.get(pk=current().organisation_id)


def _check_user_limit(organisation: Organisation) -> None:
    if organisation.max_users is None:
        return
    Organisation.objects.select_for_update().get(pk=organisation.pk)
    used = Membership.objects.exclude(status=Membership.Status.REVOKED).count()
    if used >= organisation.max_users:
        raise Refused("La limite d'utilisateurs est atteinte.", code="LIMITE_UTILISATEURS")


def _send_invitation(membership: Membership, user: User) -> None:
    token, token_hash = new_token()
    Invitation.objects.filter(membership=membership, used_at=None).update(used_at=timezone.now())
    Invitation.objects.create(
        membership=membership,
        token_hash=token_hash,
        expires_at=timezone.now() + INVITATION_LIFETIME,
    )
    mail.invitation(user, _organisation(), token)


def invite(*, email: str, first_name: str, last_name: str, job_title: str = "") -> Membership:
    email = email.strip().lower()
    with tenant_context(**vars(current())):
        organisation = _organisation()
        _check_user_limit(organisation)
        user = identity.find_by_email(email)
        if user is None:
            user = User.objects.create_user(email=email, first_name=first_name, last_name=last_name)
        if Membership.objects.filter(user=user).exists():
            raise Refused("Cette personne a déjà une adhésion dans votre organisation.")
        membership = Membership.objects.create(user=user, job_title=job_title)
        _send_invitation(membership, user)
        audit.record("membership.invite", membership, after=audit.snapshot(membership))
    return membership


def resend_invitation(membership_id) -> None:
    with tenant_context(**vars(current())):
        membership = Membership.objects.select_for_update().get(
            pk=membership_id, status=Membership.Status.INVITED, local_username=None
        )
        _send_invitation(membership, User.objects.get(pk=membership.user_id))
        audit.record("membership.invite_resend", membership)


def create_local_account(
    *, username: str, first_name: str, last_name: str, job_title: str = ""
) -> tuple[Membership, str]:
    """Renvoie le mot de passe provisoire, à afficher une seule fois."""
    username = username.strip().lower()
    with tenant_context(**vars(current())):
        _check_user_limit(_organisation())
        if not username or Membership.objects.filter(local_username__iexact=username).exists():
            raise Refused("Identifiant déjà utilisé ou vide.", code="IDENTIFIANT_EXISTANT")
        password = secrets.token_urlsafe(12)
        user = User.objects.create_user(
            password=password,
            id=uuid4(),
            first_name=first_name,
            last_name=last_name,
            status=User.Status.ACTIVE,
            must_change_password=True,
            provisional_expires_at=timezone.now() + PROVISIONAL_LIFETIME,
        )
        membership = Membership.objects.create(
            user=user, local_username=username, job_title=job_title
        )
        audit.record("membership.create_local", membership, after=audit.snapshot(membership))
    return membership, password


def reset_local_password(membership_id) -> str:
    """Un administrateur ne réinitialise que les comptes locaux de son organisation."""
    with tenant_context(**vars(current())):
        membership = Membership.objects.get(pk=membership_id, local_username__isnull=False)
        user = User.objects.select_for_update().get(pk=membership.user_id)
        if user.email_verified or membership.status == Membership.Status.REVOKED:
            raise Refused("Ce compte ne se réinitialise pas par un administrateur.")
        password = secrets.token_urlsafe(12)
        user.set_password(password)
        user.must_change_password = True
        user.provisional_expires_at = timezone.now() + PROVISIONAL_LIFETIME
        user.failed_attempts = 0
        user.locked_until = None
        user.save()
        # RG-PER-06 : le mot de passe n'apparaît jamais, seul son état change.
        audit.record(
            "user.password_provisional",
            user,
            before={"must_change_password": False},
            after={"must_change_password": True},
        )
    return password


def _pending_invitation(token: str) -> tuple[Invitation, Organisation]:
    token_hash = digest(token)
    with lookup("token", token_hash):
        row = Invitation.unscoped.filter(token_hash=token_hash).first()
    if row is None or row.used_at or row.expires_at <= timezone.now():
        raise InvalidLink
    with tenant_context(organisation_id=row.organisation_id):
        organisation = _organisation()
    if organisation.status not in (Organisation.Status.ACTIVE, Organisation.Status.SETUP):
        raise InvalidLink
    return row, organisation


def read_invitation(token: str) -> dict:
    row, organisation = _pending_invitation(token)
    with tenant_context(organisation_id=row.organisation_id):
        user = User.objects.get(pk=Membership.objects.get(pk=row.membership_id).user_id)
    return {
        "organisation": organisation.name,
        "email": user.email,
        "first_name": user.first_name,
        "last_name": user.last_name,
        "needs_password": not user.has_usable_password(),
    }


def accept_invitation(token: str, *, password="", first_name="", last_name="") -> None:
    row, _ = _pending_invitation(token)
    with tenant_context(organisation_id=row.organisation_id):
        row = Invitation.objects.select_for_update().get(pk=row.pk)
        membership = Membership.objects.get(pk=row.membership_id)
        if row.used_at or membership.status != Membership.Status.INVITED:
            raise InvalidLink
        user = User.objects.get(pk=membership.user_id)
        with tenant_context(organisation_id=row.organisation_id, user_id=user.pk):
            # Une identité existante garde son mot de passe : le lien ne permet pas de le changer.
            if not user.has_usable_password():
                identity.check_new_password(password, user)
                user.set_password(password)
                user.first_name = first_name or user.first_name
                user.last_name = last_name or user.last_name
                user.status = User.Status.ACTIVE
            user.email_verified = True
            user.save()
            membership.status = Membership.Status.ACTIVE
            membership.save()
            row.used_at = timezone.now()
            row.save()
            audit.record("membership.accept", membership)
