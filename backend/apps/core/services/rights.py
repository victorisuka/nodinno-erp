"""Calcul du droit effectif (spécifications CORE, 9.5 et 9.6).

Ce module dit quels droits une personne détient par ses rôles : c'est sur eux que portent la
délégation et le contrôle d'élévation. Le droit effectif y ajoute l'état des modules et de
l'établissement (modules.allows). Les statuts de l'identité, de l'adhésion et de l'organisation
sont vérifiés à l'entrée de la requête (tenant.py).
"""

import logging
from dataclasses import dataclass
from datetime import datetime
from uuid import UUID, uuid4

from django.core.cache import cache
from django.utils import timezone

from .. import catalogue
from ..context import current
from ..models import Establishment, Organisation, RoleAssignment

logger = logging.getLogger(__name__)

# Périmètre « toute l'organisation ».
EVERYWHERE = "*"
CACHE_SECONDS = 600


@dataclass(frozen=True)
class Grant:
    role_id: UUID
    role_name: str
    template_code: str
    establishments: frozenset | str
    valid_from: datetime | None
    valid_to: datetime | None
    permissions: dict  # code -> plafond, None = sans plafond

    def is_current(self) -> bool:
        now = timezone.now()
        return (self.valid_from is None or self.valid_from <= now) and (
            self.valid_to is None or self.valid_to > now
        )

    def covers(self, establishment_id) -> bool:
        return self.establishments == EVERYWHERE or establishment_id in self.establishments


def higher(first, second):
    """Plafond le plus élevé ; None (illimité) l'emporte."""
    return None if first is None or second is None else max(first, second)


def role_permissions(role) -> dict:
    """Permissions d'un rôle, directes ou par groupe."""
    if role.template_code == catalogue.ADMIN and role.is_locked:
        return {code: None for code in catalogue.PERMISSIONS}
    grants = {}
    for group in role.groups.all():
        for code in catalogue.GROUPS.get(group.group_code, {}).get("permissions", []):
            grants[code] = None
    for row in role.permissions.all():
        grants[row.code] = row.limit_value
    return catalogue.with_implied_views(
        {code: limit for code, limit in grants.items() if code in catalogue.PERMISSIONS}
    )


class Rights:
    def __init__(self, membership_id, grants):
        self.membership_id = membership_id
        self._grants = grants

    @property
    def grants(self):
        # La validité est évaluée à la lecture : une affectation expirée cesse aussitôt
        # de donner des droits, même depuis le cache (RG-ROL-07).
        return [g for g in self._grants if g.is_current()]

    def _granting(self, code):
        permission = catalogue.PERMISSIONS.get(code)
        if permission is None:
            return []
        return [
            g
            for g in self.grants
            if code in g.permissions
            # RG-ROL-05 : une permission d'organisation exige un périmètre d'organisation.
            and (permission.scope == catalogue.ESTABLISHMENT or g.establishments == EVERYWHERE)
        ]

    def scope(self, code):
        """EVERYWHERE, ou l'ensemble (éventuellement vide) des établissements concernés."""
        result = set()
        for grant in self._granting(code):
            if grant.establishments == EVERYWHERE:
                return EVERYWHERE
            result |= grant.establishments
        return result

    def has(self, code, establishment_id=None) -> bool:
        if establishment_id is None:
            return bool(self.scope(code))
        return any(g.covers(establishment_id) for g in self._granting(code))

    def limit(self, code, establishment_id=None):
        """Plafond applicable ; lève KeyError si la permission manque."""
        limits = [
            g.permissions[code]
            for g in self._granting(code)
            if establishment_id is None or g.covers(establishment_id)
        ]
        if not limits:
            raise KeyError(code)
        result = limits[0]
        for value in limits[1:]:
            result = higher(result, value)
        return result

    def perimeter(self):
        """Établissements couverts par au moins une affectation, ou EVERYWHERE."""
        result = set()
        for grant in self.grants:
            if grant.establishments == EVERYWHERE:
                return EVERYWHERE
            result |= grant.establishments
        return result

    def codes(self):
        return sorted({c for c in catalogue.PERMISSIONS if self.scope(c)})

    @property
    def is_admin(self) -> bool:
        return any(g.template_code == catalogue.ADMIN for g in self.grants)


def _load(membership_id) -> list[Grant]:
    assignments = (
        RoleAssignment.objects.filter(
            membership_id=membership_id, revoked_at=None, role__status="actif"
        )
        .select_related("role")
        .prefetch_related("establishments", "role__permissions", "role__groups")
    )
    children = {}
    for child_id, parent_id in Establishment.objects.exclude(parent=None).values_list(
        "id", "parent_id"
    ):
        children.setdefault(parent_id, set()).add(child_id)

    grants = []
    for assignment in assignments:
        if assignment.scope == RoleAssignment.Scope.ORGANISATION:
            establishments = EVERYWHERE
        else:
            establishments = {e.establishment_id for e in assignment.establishments.all()}
            if assignment.include_children:
                for parent_id in list(establishments):
                    establishments |= children.get(parent_id, set())
            establishments = frozenset(establishments)
        grants.append(
            Grant(
                role_id=assignment.role_id,
                role_name=assignment.role.name,
                template_code=assignment.role.template_code if assignment.role.is_locked else "",
                establishments=establishments,
                valid_from=assignment.valid_from,
                valid_to=assignment.valid_to,
                permissions=role_permissions(assignment.role),
            )
        )
    return grants


def for_membership(membership_id) -> Rights:
    organisation_id = current().organisation_id
    version = Organisation.objects.values_list("permissions_version", flat=True).get(
        pk=organisation_id
    )
    key = f"{organisation_id}:rights:{version}:{membership_id}"
    try:
        grants = cache.get(key)
    except Exception:  # Redis muet : calcul en base, jamais d'accès par défaut.
        logger.warning("Cache des droits indisponible", exc_info=True)
        grants = None
    if grants is None:
        grants = _load(membership_id)
        try:
            cache.set(key, grants, CACHE_SECONDS)
        except Exception:
            logger.warning("Cache des droits indisponible", exc_info=True)
    return Rights(membership_id, grants)


SUPPORT_EXCLUDED = {"support_access.grant", "support_access.revoke"}


def for_support(access) -> Rights:
    """Droits d'un technicien : ceux d'un administrateur, en lecture seule si l'accès l'est.

    Il ne peut jamais accorder ni prolonger lui-même son accès.
    """
    codes = [
        code
        for code in catalogue.PERMISSIONS
        if code not in SUPPORT_EXCLUDED
        and (access.level == "ecriture" or catalogue.is_reading(code))
    ]
    grant = Grant(
        role_id=access.pk,
        role_name="Accès support Nodinno",
        template_code=catalogue.ADMIN,
        establishments=EVERYWHERE,
        valid_from=access.granted_at,
        valid_to=access.ends_at,
        permissions=dict.fromkeys(codes),
    )
    return Rights(None, [grant])


def invalidate() -> None:
    """À appeler à chaque changement de rôle, d'affectation, d'établissement ou de module."""
    Organisation.objects.filter(pk=current().organisation_id).update(permissions_version=uuid4())
    # Les écrans ouverts rechargent leur contexte après validation (RG-ROL-06).
    from . import events

    events.emit("permissions.changed")
