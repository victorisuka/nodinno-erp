import base64
import hashlib
import secrets
import time

import pyotp
from cryptography.fernet import Fernet
from django.conf import settings
from django.utils import timezone

from ..context import tenant_context
from ..errors_identity import InvalidCode, Refused
from ..models import Membership, UserMfa
from . import audit, rights
from .tokens import digest


def _fernet() -> Fernet:
    key = hashlib.sha256(settings.FIELD_ENCRYPTION_KEY.encode()).digest()
    return Fernet(base64.urlsafe_b64encode(key))


def is_enabled(user) -> bool:
    with tenant_context(user_id=user.pk):
        return UserMfa.objects.filter(user=user, confirmed_at__isnull=False).exists()


def _matching_step(mfa: UserMfa, code: str) -> int | None:
    totp = pyotp.TOTP(_fernet().decrypt(mfa.secret.encode()).decode())
    now = int(time.time())
    for offset in (-1, 0, 1):
        step = now // totp.interval + offset
        # Un code déjà accepté n'est pas rejouable.
        if step > mfa.last_used_step and secrets.compare_digest(
            totp.at(step * totp.interval), code
        ):
            return step
    return None


def verify(user, code: str) -> bool:
    """Accepte un code TOTP, ou un code de secours qui est alors consommé."""
    code = code.strip().replace(" ", "")
    with tenant_context(user_id=user.pk):
        mfa = UserMfa.objects.select_for_update().filter(user=user).first()
        if mfa is None or mfa.confirmed_at is None:
            return False
        step = _matching_step(mfa, code)
        if step is not None:
            mfa.last_used_step = step
        elif digest(code.lower()) in mfa.recovery_hashes:
            mfa.recovery_hashes.remove(digest(code.lower()))
        else:
            return False
        mfa.save()
    return True


def start_setup(user) -> tuple[str, str]:
    if is_enabled(user):
        raise Refused("La double authentification est déjà active.")
    secret = pyotp.random_base32()
    with tenant_context(user_id=user.pk):
        UserMfa.objects.update_or_create(
            user=user, defaults={"secret": _fernet().encrypt(secret.encode()).decode()}
        )
    uri = pyotp.TOTP(secret).provisioning_uri(
        name=user.email or str(user), issuer_name="Nodinno ERP"
    )
    return secret, uri


def confirm_setup(user, code: str) -> list[str]:
    """Active le second facteur et renvoie les codes de secours, affichés une seule fois."""
    with tenant_context(user_id=user.pk):
        mfa = UserMfa.objects.select_for_update().filter(user=user, confirmed_at=None).first()
        step = _matching_step(mfa, code.strip()) if mfa else None
        if step is None:
            raise InvalidCode
        codes = [secrets.token_hex(5) for _ in range(10)]
        mfa.recovery_hashes = [digest(c) for c in codes]
        mfa.last_used_step = step
        mfa.confirmed_at = timezone.now()
        mfa.save()
        audit.record("mfa.enable", user)
    return codes


def _is_organisation_admin(user) -> bool:
    with tenant_context(user_id=user.pk):
        organisation_ids = list(
            Membership.unscoped.filter(status=Membership.Status.ACTIVE).values_list(
                "organisation_id", flat=True
            )
        )
    for organisation_id in organisation_ids:
        with tenant_context(organisation_id=organisation_id, user_id=user.pk):
            membership = Membership.objects.get(user=user)
            if rights.for_membership(membership.pk).is_admin:
                return True
    return False


def disable(user) -> None:
    if user.is_platform_staff or _is_organisation_admin(user):  # RG-USR-09
        raise Refused("La double authentification est obligatoire pour ce compte.")
    with tenant_context(user_id=user.pk):
        UserMfa.objects.filter(user=user).delete()
        audit.record("mfa.disable", user)
