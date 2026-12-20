"""Connexion et mots de passe."""

from datetime import timedelta

from django.contrib.auth.hashers import check_password, make_password
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError as DjangoValidationError
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from ..context import lookup, tenant_context
from ..errors_identity import InvalidCredentials, InvalidLink
from ..models import Membership, Organisation, PasswordResetToken, User
from . import audit, mail
from .tokens import digest, new_token

MAX_ATTEMPTS = 5  # Valeur par défaut ; chaque organisation peut l'abaisser.
LOCK_DURATION = timedelta(minutes=15)
RESET_LIFETIME = timedelta(minutes=30)


def find_by_email(email: str) -> User | None:
    email = email.strip().lower()
    if not email:
        return None
    with lookup("email", email):
        return User.objects.filter(email=email).first()


def find_organisation(code: str) -> Organisation | None:
    code = code.strip().upper()
    if not code:
        return None
    with lookup("code", code):
        return Organisation.objects.filter(code=code).first()


def find_local(organisation_code: str, username: str) -> User | None:
    organisation = find_organisation(organisation_code)
    if organisation is None:
        return None
    with tenant_context(organisation_id=organisation.id):
        membership = Membership.objects.filter(
            local_username__iexact=username.strip(),
            status__in=[Membership.Status.INVITED, Membership.Status.ACTIVE],
        ).first()
        return User.objects.filter(pk=membership.user_id).first() if membership else None


def register_failure(user: User) -> None:
    with tenant_context(user_id=user.pk):
        locked = User.objects.select_for_update().get(pk=user.pk)
        locked.failed_attempts += 1
        if locked.failed_attempts >= strictest(locked, "security.max_login_attempts"):
            locked.failed_attempts = 0
            locked.locked_until = timezone.now() + LOCK_DURATION
            audit.record("user.lock", locked)
        locked.save(update_fields=["failed_attempts", "locked_until", "updated_at"])


def is_locked(user: User) -> bool:
    return bool(user.locked_until and user.locked_until > timezone.now())


def authenticate(user: User | None, password: str) -> User:
    """Vérifie le mot de passe. Toute cause d'échec donne la même erreur."""
    if user is None:
        make_password(password)  # Même coût qu'un compte existant.
        raise InvalidCredentials
    with tenant_context(user_id=user.pk):
        valid = check_password(password, user.password)
    expired = (
        user.must_change_password
        and user.provisional_expires_at
        and user.provisional_expires_at <= timezone.now()
    )
    if is_locked(user) or not user.is_active or expired:
        raise InvalidCredentials
    if not valid:
        register_failure(user)
        raise InvalidCredentials
    return user


def complete_login(user: User) -> None:
    with tenant_context(user_id=user.pk):
        user.failed_attempts = 0
        user.locked_until = None
        user.last_login = timezone.now()
        user.save(update_fields=["failed_attempts", "locked_until", "last_login", "updated_at"])
        audit.record("user.login", user)


def strictest(user: User, key: str):
    """Règle de sécurité la plus stricte parmi les organisations de la personne.

    L'identité est commune à toutes ses organisations (D4) : chacune peut durcir la règle.
    """
    from . import parameters

    definition = parameters.definition(key)
    with tenant_context(user_id=user.pk):
        organisation_ids = list(
            Membership.unscoped.filter(
                status__in=[Membership.Status.ACTIVE, Membership.Status.INVITED]
            ).values_list("organisation_id", flat=True)
        )
    values = [definition.default]
    for organisation_id in organisation_ids:
        with tenant_context(organisation_id=organisation_id, user_id=user.pk):
            values.append(parameters.get(key))
    return max(values) if definition.stricter == "higher" else min(values)


def required_length(user: User) -> int:
    return strictest(user, "security.password_min_length")


def check_new_password(password: str, user: User) -> None:
    try:
        validate_password(password, user)
    except DjangoValidationError as error:
        raise ValidationError({"password": error.messages}) from None
    minimum = required_length(user)
    if len(password) < minimum:
        raise ValidationError(
            {"password": [f"Votre organisation exige au moins {minimum} caractères."]}
        )


def _store_password(user: User, password: str) -> None:
    """À appeler dans le contexte de la personne. Ferme ses autres sessions."""
    user.set_password(password)
    user.must_change_password = False
    user.provisional_expires_at = None
    user.failed_attempts = 0
    user.locked_until = None
    user.save()


def change_password(user: User, current: str, password: str) -> None:
    authenticate(user, current)
    if current == password:
        raise ValidationError({"password": ["Choisissez un mot de passe différent."]})
    check_new_password(password, user)
    with tenant_context(user_id=user.pk):
        first_login = user.must_change_password
        _store_password(user, password)
        audit.record("user.password_change", user)
        mail.password_changed(user)
        memberships = list(Membership.unscoped.filter(status=Membership.Status.INVITED))
    if not first_login:
        return
    # Compte local : l'adhésion devient active au premier changement de mot de passe.
    for membership in memberships:
        if membership.local_username:
            with tenant_context(organisation_id=membership.organisation_id, user_id=user.pk):
                membership.status = Membership.Status.ACTIVE
                membership.save()
                audit.record("membership.activate", membership)


def request_password_reset(email: str) -> None:
    user = find_by_email(email)
    if user is None or not user.is_active:
        return
    token, token_hash = new_token()
    with tenant_context(user_id=user.pk):
        PasswordResetToken.objects.create(
            user=user, token_hash=token_hash, expires_at=timezone.now() + RESET_LIFETIME
        )
        mail.password_reset(user, token)


def reset_password(token: str, password: str) -> None:
    token_hash = digest(token)
    with lookup("token", token_hash):
        found = PasswordResetToken.objects.filter(token_hash=token_hash).first()
    if found is None:
        raise InvalidLink
    with tenant_context(user_id=found.user_id):
        # Verrou : deux envois simultanés du même lien n'en consomment qu'un.
        row = PasswordResetToken.objects.select_for_update().get(pk=found.pk)
        user = User.objects.get(pk=row.user_id)
        if row.used_at or row.expires_at <= timezone.now() or not user.is_active:
            raise InvalidLink
        check_new_password(password, user)
        _store_password(user, password)
        PasswordResetToken.objects.filter(user=user, used_at=None).update(used_at=timezone.now())
        audit.record("user.password_reset", user)
        mail.password_changed(user)
