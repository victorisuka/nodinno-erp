"""Console de l'équipe Nodinno (spécifications CORE, 4.4, 10.1 et 12.7).

Chaque fonction s'exécute dans `platform_context`, posé par la vue après contrôle des droits du
personnel. Une action sur une organisation est inscrite deux fois dans l'audit : dans celui de
la plateforme et dans celui du client, qui voit ainsi ce que Nodinno a fait chez lui.
"""

import secrets
from datetime import date, timedelta

from django.core.cache import cache
from django.db import connection, transaction
from django.utils import timezone

from .. import catalogue
from ..context import current, tenant_context
from ..errors_identity import Refused
from ..models import (
    AuditLog,
    Establishment,
    Membership,
    Organisation,
    OrganisationModule,
    PlatformSetting,
    PlatformStaffPermission,
    Role,
    RoleAssignment,
    SupportAccess,
    User,
)
from . import accounts, audit, events, modules, notifications, parameters, roles
from .organisations import create_organisation

ORGANISATION_FIELDS = {
    "name",
    "country",
    "language",
    "timezone",
    "contact_name",
    "contact_email",
    "contact_phone",
    "max_establishments",
    "max_users",
}


def staff_permissions(user) -> set[str]:
    if not user.is_platform_staff or user.status != User.Status.ACTIVE:
        return set()
    with tenant_context(user_id=user.pk):
        return set(PlatformStaffPermission.objects.filter(user=user).values_list("code", flat=True))


def _record_both(action, organisation, *, before=None, after=None):
    audit.record(action, organisation, before=before, after=after)
    with tenant_context(organisation_id=organisation.pk, user_id=current().user_id):
        audit.record(action, organisation, before=before, after=after)


def organisation_summary(organisation) -> dict:
    with tenant_context(organisation_id=organisation.pk, user_id=current().user_id):
        today = timezone.localdate()
        subscribed = [
            s.module_code
            for s in OrganisationModule.objects.all()
            if modules.is_subscribed((s.starts_on, s.ends_on), today)
        ]
        return {
            "id": organisation.pk,
            "code": organisation.code,
            "name": organisation.name,
            "status": organisation.status,
            "country": organisation.country,
            "language": organisation.language,
            "timezone": organisation.timezone,
            "base_currency": organisation.base_currency,
            "contact_name": organisation.contact_name,
            "contact_email": organisation.contact_email,
            "contact_phone": organisation.contact_phone,
            "max_establishments": organisation.max_establishments,
            "max_users": organisation.max_users,
            "establishments": Establishment.objects.exclude(status="ferme").count(),
            "users": Membership.objects.exclude(status=Membership.Status.REVOKED).count(),
            "modules": sorted(subscribed),
        }


def create(*, admin, modules_codes=(), **fields) -> Organisation:
    """Workflow 10.1 : organisation en préparation, rôles copiés, modules, premier admin."""
    unknown = [code for code in modules_codes if code not in catalogue.MODULES]
    if unknown:
        raise Refused(f"Modules inconnus : {', '.join(unknown)}")
    code = fields["code"].strip().upper()
    if Organisation.objects.filter(code=code).exists():
        raise Refused("Ce code est déjà utilisé.", code="CODE_EXISTANT")
    with transaction.atomic():
        organisation = create_organisation(**{**fields, "code": code})
        with tenant_context(organisation_id=organisation.pk, user_id=current().user_id):
            for module in modules_codes:
                modules.subscribe(module, starts_on=timezone.localdate())
            membership = accounts.invite(**admin)
            roles.assign(
                actor=None,
                membership_id=membership.pk,
                role_id=Role.objects.get(code=catalogue.ADMIN).pk,
                scope="organisation",
            )
        audit.record("platform.organisation.create", organisation, after={"code": code})
    return organisation


def update(organisation_id, **changes) -> Organisation:
    unknown = set(changes) - ORGANISATION_FIELDS
    if unknown:
        raise ValueError(f"Champs non modifiables : {sorted(unknown)}")
    with transaction.atomic():
        organisation = Organisation.objects.select_for_update().get(pk=organisation_id)
        before = {k: getattr(organisation, k) for k in changes}
        for name, value in changes.items():
            setattr(organisation, name, value)
        organisation.full_clean(validate_unique=False, validate_constraints=False)
        organisation.save()
        _record_both("platform.organisation.edit", organisation, before=before, after=changes)
    return organisation


TRANSITIONS = {
    "suspend": (
        {Organisation.Status.ACTIVE, Organisation.Status.SETUP},
        Organisation.Status.SUSPENDED,
    ),
    "reactivate": ({Organisation.Status.SUSPENDED}, Organisation.Status.ACTIVE),
    "terminate": (
        {Organisation.Status.ACTIVE, Organisation.Status.SETUP, Organisation.Status.SUSPENDED},
        Organisation.Status.TERMINATED,
    ),
}


def change_status(organisation_id, action: str) -> Organisation:
    """Les données sont conservées ; une suspension coupe les écrans ouverts (D10)."""
    allowed, target = TRANSITIONS[action]
    with transaction.atomic():
        organisation = Organisation.objects.select_for_update().get(pk=organisation_id)
        if organisation.status not in allowed:
            raise Refused("Ce changement de statut n'est pas possible.")
        before = {"status": organisation.status}
        organisation.status = target
        organisation.save()
        _record_both(
            f"platform.organisation.{action}", organisation, before=before, after={"status": target}
        )
        if target != Organisation.Status.ACTIVE:
            with tenant_context(organisation_id=organisation.pk, user_id=current().user_id):
                events.emit("organisation.suspended")
    return organisation


def subscriptions(organisation_id) -> list[dict]:
    with tenant_context(organisation_id=organisation_id, user_id=current().user_id):
        rows = {s.module_code: s for s in OrganisationModule.objects.all()}
    today = timezone.localdate()
    return [
        {
            "module": code,
            "name": manifest.name,
            "status": manifest.status,
            "starts_on": rows[code].starts_on if code in rows else None,
            "ends_on": rows[code].ends_on if code in rows else None,
            "subscribed": code in rows
            and modules.is_subscribed((rows[code].starts_on, rows[code].ends_on), today),
        }
        for code, manifest in catalogue.MODULES.items()
    ]


def set_subscriptions(organisation_id, wanted: list[dict]) -> None:
    """Liste complète : un module absent de la liste prend fin hier (lecture seule 30 jours)."""
    codes = {row["module"] for row in wanted}
    organisation = Organisation.objects.get(pk=organisation_id)
    with tenant_context(organisation_id=organisation_id, user_id=current().user_id):
        for row in wanted:
            modules.subscribe(row["module"], starts_on=row["starts_on"], ends_on=row.get("ends_on"))
        yesterday = timezone.localdate() - timedelta(days=1)
        for existing in OrganisationModule.objects.exclude(module_code__in=codes):
            if existing.ends_on is None or existing.ends_on > yesterday:
                modules.subscribe(
                    existing.module_code,
                    starts_on=min(existing.starts_on, yesterday - timedelta(days=1)),
                    ends_on=yesterday,
                )
    audit.record("platform.subscriptions", organisation, after={"modules": sorted(codes)})


def request_support(organisation_id, *, reason, level, duration_hours) -> SupportAccess:
    staff_id = current().user_id
    organisation = Organisation.objects.get(pk=organisation_id)
    with tenant_context(organisation_id=organisation_id, user_id=staff_id):
        access = SupportAccess.objects.create(
            requested_by_id=staff_id, reason=reason, level=level, duration_hours=duration_hours
        )
        audit.record("support_access.request", access, after=audit.snapshot(access))
        admins = RoleAssignment.objects.filter(
            role__template_code=catalogue.ADMIN, role__is_locked=True, revoked_at=None
        ).values_list("membership_id", flat=True)
        for membership_id in set(admins):
            notifications.notify(membership_id, "support.requested", level=level)
    audit.record("platform.support.request", organisation, after={"level": level})
    return access


# Personnel Nodinno.


def staff_rows() -> list[dict]:
    rows = []
    for user in User.objects.filter(is_platform_staff=True).order_by("last_name", "first_name"):
        rows.append(
            {
                "id": user.pk,
                "email": user.email,
                "first_name": user.first_name,
                "last_name": user.last_name,
                "status": user.status,
                "permissions": sorted(
                    PlatformStaffPermission.objects.filter(user=user).values_list("code", flat=True)
                ),
            }
        )
    return rows


def _check_permissions(codes):
    unknown = set(codes) - set(catalogue.PLATFORM_PERMISSIONS)
    if unknown:
        raise Refused(f"Droits inconnus : {', '.join(sorted(unknown))}")


def _set_permissions(user, codes):
    PlatformStaffPermission.objects.filter(user=user).exclude(code__in=codes).delete()
    for code in codes:
        PlatformStaffPermission.objects.get_or_create(user=user, code=code)


def create_staff(*, email, first_name, last_name, permissions) -> tuple[User, str]:
    """Renvoie le mot de passe provisoire, affiché une fois ; la double authentification suit."""
    _check_permissions(permissions)
    email = email.strip().lower()
    with transaction.atomic():
        if User.objects.filter(email__iexact=email).exists():
            raise Refused("Une identité porte déjà cet e-mail.")
        password = secrets.token_urlsafe(12)
        user = User.objects.create_user(
            password=password,
            email=email,
            first_name=first_name,
            last_name=last_name,
            status=User.Status.ACTIVE,
            is_platform_staff=True,
            must_change_password=True,
            email_verified=True,
            provisional_expires_at=timezone.now() + accounts.PROVISIONAL_LIFETIME,
        )
        _set_permissions(user, permissions)
        audit.record("platform.staff.create", user, after={"permissions": sorted(permissions)})
    return user, password


def update_staff(user_id, *, permissions) -> None:
    _check_permissions(permissions)
    with transaction.atomic():
        user = User.objects.select_for_update().get(pk=user_id, is_platform_staff=True)
        if str(user.pk) == str(current().user_id) and "platform_staff.manage" not in permissions:
            raise Refused("Vous ne pouvez pas retirer votre propre droit de gérer le personnel.")
        before = sorted(
            PlatformStaffPermission.objects.filter(user=user).values_list("code", flat=True)
        )
        _set_permissions(user, permissions)
        if not PlatformStaffPermission.objects.filter(code="platform_staff.manage").exists():
            raise Refused("Il faut garder au moins une personne qui gère le personnel.")
        audit.record(
            "platform.staff.edit",
            user,
            before={"permissions": before},
            after={"permissions": sorted(permissions)},
        )


def disable_user(user_id) -> None:
    """Désactive une identité partout ; ses écrans ouverts sont fermés (session.revoked)."""
    if str(user_id) == str(current().user_id):
        raise Refused("Vous ne pouvez pas désactiver votre propre identité.")
    with transaction.atomic():
        user = User.objects.select_for_update().get(pk=user_id)
        before = {"status": user.status}
        user.status = User.Status.DISABLED
        user.save()
        audit.record("platform.user.disable", user, before=before, after={"status": user.status})
        # Gestionnaire sans filtre : la console n'a pas d'organisation dans son contexte.
        for membership in Membership.unscoped.filter(user=user):
            with tenant_context(
                organisation_id=membership.organisation_id, user_id=current().user_id
            ):
                audit.record(
                    "platform.user.disable",
                    membership,
                    before=before,
                    after={"status": user.status},
                )
                events.emit("session.revoked", events.member(membership.pk))


# Paramètres et supervision.


def platform_settings() -> list[dict]:
    stored = {row.key: row for row in PlatformSetting.objects.all()}
    rows = []
    for setting in catalogue.SETTINGS.values():
        if "plateforme" not in setting.levels:
            continue
        row = stored.get(setting.key)
        secret = setting.type == "secret"
        rows.append(
            {
                "key": setting.key,
                "module": setting.module,
                "label": setting.label,
                "type": setting.type,
                "default": None if secret else setting.default,
                "minimum": setting.minimum,
                "maximum": setting.maximum,
                "choices": list(setting.choices),
                "stricter": setting.stricter,
                "levels": list(setting.levels),
                "value": parameters.MASK
                if secret and row
                else (row.value if row else setting.default),
                "origin": "plateforme" if row else parameters.DEFAULT,
                "own": None if row is None else (parameters.MASK if secret else row.value),
                "locked": bool(row and row.is_locked),
                "locked_above": False,
            }
        )
    return rows


def update_platform_settings(*, values=None, locks=None) -> None:
    values, locks = values or {}, locks or {}
    with transaction.atomic():
        for key in {*values, *locks}:
            row = PlatformSetting.objects.filter(key=key).first()
            value = values.get(key, row.value if row else None)
            if key in values and values[key] is None:
                if row:
                    row.delete()
                audit.record("platform.setting.edit", _platform_marker(), after={"key": key})
                continue
            if value is None:
                raise Refused(f"Donnez une valeur à {key} avant de la verrouiller.")
            locked = locks.get(key, row.is_locked if row else False)
            if row and key not in values:
                row.is_locked = locked
                row.save()
            else:
                parameters.set_platform(key, value, locked=locked)
            audit.record(
                "platform.setting.edit",
                _platform_marker(),
                after={"key": key, "locked": locked},
            )


def _platform_marker():
    """L'audit plateforme se rattache à la personne qui agit."""
    return User.objects.get(pk=current().user_id)


def audit_logs():
    return AuditLog.objects.filter(organisation=None).order_by("-created_at", "id")


def health() -> dict:
    result = {}
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
        result["database"] = "ok"
    except Exception:
        result["database"] = "indisponible"
    try:
        cache.set("nodinno:health", "ok", 5)
        result["cache"] = "ok" if cache.get("nodinno:health") == "ok" else "indisponible"
    except Exception:
        result["cache"] = "indisponible"
    result["organisations"] = Organisation.objects.count()
    result["date"] = date.today().isoformat()
    return result
