"""Rôles et affectations (spécifications CORE, 8 et 10.5).

`actor` est le droit effectif de la personne qui agit, ou None pour une action de la plateforme.
Toutes les fonctions s'exécutent dans le contexte d'une organisation.
"""

from decimal import Decimal

from django.db import transaction
from django.utils import timezone
from django.utils.text import slugify

from .. import catalogue
from ..context import current
from ..errors_identity import Refused
from ..models import (
    ApprovalPolicyStep,
    Establishment,
    Membership,
    Organisation,
    Role,
    RoleAssignment,
    RoleAssignmentEstablishment,
    RoleGroup,
    RolePermission,
)
from . import audit, notifications, rights
from .rights import EVERYWHERE


def _template_grants(entries) -> dict:
    grants = dict(e if isinstance(e, tuple) else (e, None) for e in entries)
    return catalogue.with_implied_views(grants)


def _copy_template(code) -> Role:
    name, entries = catalogue.TEMPLATES[code]
    role = Role.objects.create(
        code=code,
        name=name,
        template_code=code,
        template_version=catalogue.TEMPLATE_VERSION,
        is_locked=code == catalogue.ADMIN,
    )
    for permission, limit in _template_grants(entries).items():
        RolePermission.objects.create(role=role, code=permission, limit_value=limit)
    return role


def copy_templates() -> None:
    """Copie les rôles modèles dans une nouvelle organisation."""
    for code in catalogue.TEMPLATES:
        _copy_template(code)


def refresh_templates() -> list[str]:
    """Met à jour les rôles modèles restés tels quels (RG-PER-04).

    Un rôle modifié par le client n'est jamais touché : il garde son contenu, et
    l'administrateur ajoute lui-même les nouvelles permissions s'il le souhaite.
    """
    updated = []
    with transaction.atomic():
        roles_ = Role.objects.filter(
            is_locked=False, is_modified=False, status=Role.Status.ACTIVE
        ).exclude(template_code="")
        for role in roles_.select_for_update():
            template = catalogue.TEMPLATES.get(role.template_code)
            if template is None or (role.template_version or 0) >= catalogue.TEMPLATE_VERSION:
                continue
            before = rights.role_permissions(role)
            role.permissions.all().delete()
            for permission, limit in _template_grants(template[1]).items():
                RolePermission.objects.create(role=role, code=permission, limit_value=limit)
            role.template_version = catalogue.TEMPLATE_VERSION
            role.save()
            audit.record(
                "role.template_update",
                role,
                before=_serialise(before),
                after=_serialise(rights.role_permissions(role)),
            )
            updated.append(role.code)
        # Un rôle modèle ajouté au catalogue (Gouvernante…) rejoint les organisations
        # existantes ; un rôle du client qui porterait déjà ce code n'est pas touché.
        taken = set(Role.objects.values_list("code", flat=True)) | set(
            Role.objects.exclude(template_code="").values_list("template_code", flat=True)
        )
        for code in catalogue.TEMPLATES:
            if code not in taken:
                role = _copy_template(code)
                audit.record(
                    "role.template_added", role, after=_serialise(rights.role_permissions(role))
                )
                updated.append(role.code)
        if updated:
            rights.invalidate()
    return updated


def _serialise(grants: dict) -> dict:
    return {code: None if v is None else str(v) for code, v in sorted(grants.items())}


def _check_actor_holds(actor, grants: dict, establishments) -> None:
    """Personne ne transmet un droit qu'il n'a pas, ni un plafond plus élevé (RG-ROL-02)."""
    if actor is None:
        return
    for code, limit in grants.items():
        permission = catalogue.PERMISSIONS[code]
        if permission.scope == catalogue.ORGANISATION and establishments != EVERYWHERE:
            continue  # Sans effet sur ce périmètre (RG-ROL-05).
        targets = [None] if establishments == EVERYWHERE else establishments
        for target in targets:
            if establishments == EVERYWHERE:
                held = actor.scope(code) == EVERYWHERE
            else:
                held = actor.has(code, target)
            if held and permission.accepts_limit:
                mine = actor.limit(code, target)
                held = mine is None or (limit is not None and Decimal(limit) <= mine)
            if not held:
                raise Refused("Ce rôle dépasse vos propres droits.", code="ELEVATION_INTERDITE")


def covered(assignment):
    """Établissements qu'atteint une affectation existante, ou EVERYWHERE."""
    if assignment.scope == RoleAssignment.Scope.ORGANISATION:
        return EVERYWHERE
    ids = {e.establishment_id for e in assignment.establishments.all()}
    if assignment.include_children:
        ids |= set(Establishment.objects.filter(parent_id__in=ids).values_list("id", flat=True))
    return ids


def check_actor_outranks(actor, assignment) -> None:
    """On n'agit que sur des droits qu'on pourrait soi-même donner (RG-ROL-02)."""
    _check_actor_holds(actor, rights.role_permissions(assignment.role), covered(assignment))


def _validated_grants(permissions: dict, groups: list) -> dict:
    unknown = [c for c in permissions if c not in catalogue.PERMISSIONS]
    unknown += [g for g in groups if g not in catalogue.GROUPS]
    if unknown:
        raise Refused(f"Éléments inconnus : {', '.join(unknown)}")
    grants = {}
    for code, limit in permissions.items():
        if limit is not None and not catalogue.PERMISSIONS[code].accepts_limit:
            raise Refused(f"{code} n'accepte pas de plafond.")
        if limit is not None and Decimal(limit) < 0:
            raise Refused("Un plafond ne peut pas être négatif.")
        grants[code] = limit
    return grants


def _effective(permissions: dict, groups: list) -> dict:
    grants = {c: None for g in groups for c in catalogue.GROUPS[g]["permissions"]}
    return catalogue.with_implied_views({**grants, **permissions})


def _write_content(role: Role, permissions: dict, groups: list) -> None:
    role.permissions.all().delete()
    role.groups.all().delete()
    for code, limit in permissions.items():
        RolePermission.objects.create(role=role, code=code, limit_value=limit)
    for group in set(groups):
        RoleGroup.objects.create(role=role, group_code=group)


def create_role(*, actor, name: str, permissions: dict, groups=(), description="") -> Role:
    with transaction.atomic():
        permissions = _validated_grants(permissions, list(groups))
        _check_actor_holds(actor, _effective(permissions, list(groups)), EVERYWHERE)
        code = slugify(name)[:60]
        if not code or Role.objects.filter(code=code).exists():
            raise Refused("Un rôle porte déjà ce nom.")
        role = Role.objects.create(code=code, name=name, description=description)
        _write_content(role, permissions, list(groups))
        audit.record("role.create", role, after=_serialise(rights.role_permissions(role)))
    return role


def _editable(role_id, actor) -> Role:
    role = Role.objects.select_for_update().get(pk=role_id)
    if role.is_locked:
        raise Refused("Ce rôle est verrouillé.", code="ROLE_VERROUILLE")
    mine = (
        actor is not None
        and RoleAssignment.objects.filter(
            role=role, membership_id=actor.membership_id, revoked_at=None
        ).exists()
    )
    if mine:  # RG-USR-05
        raise Refused("Vous ne pouvez pas modifier un de vos propres rôles.")
    return role


def impact(role_id, *, permissions: dict, groups=()) -> dict:
    """Personnes touchées et droits gagnés ou perdus, avant enregistrement."""
    role = Role.objects.get(pk=role_id)
    before = set(rights.role_permissions(role))
    after = set(_effective(_validated_grants(permissions, list(groups)), list(groups)))
    people = (
        RoleAssignment.objects.filter(role=role, revoked_at=None)
        .values("membership_id")
        .distinct()
        .count()
    )
    return {"people": people, "gained": sorted(after - before), "lost": sorted(before - after)}


def update_role(role_id, *, actor, name: str, permissions: dict, groups=(), description="") -> Role:
    with transaction.atomic():
        role = _editable(role_id, actor)
        permissions = _validated_grants(permissions, list(groups))
        before = rights.role_permissions(role)
        after = _effective(permissions, list(groups))
        # Retirer un droit est toujours permis ; en ajouter ou en élever exige de l'avoir.
        added = {
            c: v
            for c, v in after.items()
            if c not in before or rights.higher(v, before[c]) != before[c]
        }
        _check_actor_holds(actor, added, EVERYWHERE)
        role.name, role.description, role.is_modified = name, description, True
        role.save()
        _write_content(role, permissions, list(groups))
        audit.record("role.edit", role, before=_serialise(before), after=_serialise(after))
        rights.invalidate()
    return role


def archive_role(role_id, *, actor) -> None:
    with transaction.atomic():
        role = _editable(role_id, actor)
        if RoleAssignment.objects.filter(role=role, revoked_at=None).exists():  # RG-ROL-04
            raise Refused("Retirez d'abord ce rôle aux personnes qui l'ont.")
        if ApprovalPolicyStep.objects.filter(role=role).exists():
            raise Refused(
                "Ce rôle donne un accord dans un circuit d'approbation : retirez-l'en d'abord.",
                code="ROLE_DANS_CIRCUIT",
            )
        before = {"status": role.status}
        role.status = Role.Status.ARCHIVED
        role.save()
        audit.record("role.archive", role, before=before, after={"status": role.status})
        rights.invalidate()


def risks(membership_id) -> list[str]:
    """Cumuls à risque (RG-ROL-08). Le blocage réglable viendra avec les paramètres (lot 5)."""
    held = {c for g in rights.for_membership(membership_id).grants for c in g.permissions}
    return [f"{a} + {b}" for a, b in catalogue.RISKY_PAIRS if a in held and b in held]


def assign(
    *,
    actor,
    membership_id,
    role_id,
    scope: str,
    establishment_ids=(),
    include_children=False,
    valid_from=None,
    valid_to=None,
) -> RoleAssignment:
    with transaction.atomic():
        membership = Membership.objects.get(pk=membership_id)
        if membership.status == Membership.Status.REVOKED:
            raise Refused("Cette adhésion est révoquée.")
        if actor is not None and actor.membership_id == membership.pk:
            raise Refused("Vous ne pouvez pas modifier vos rôles.", code="AUTO_AFFECTATION")
        role = Role.objects.get(pk=role_id, status=Role.Status.ACTIVE)
        ids = set(establishment_ids)
        if scope == RoleAssignment.Scope.ORGANISATION:
            ids, include_children, targets = set(), False, EVERYWHERE
        else:
            if not ids or Establishment.objects.filter(pk__in=ids).count() != len(ids):
                raise Refused("Choisissez des établissements de l'organisation.")
            targets = set(ids)
            if include_children:
                targets |= set(
                    Establishment.objects.filter(parent_id__in=ids).values_list("id", flat=True)
                )
        if actor is not None:
            mine = actor.scope("role.assign")
            if mine != EVERYWHERE and (targets == EVERYWHERE or not targets <= mine):
                raise Refused("Ce périmètre dépasse le vôtre.", code="PERIMETRE_DEPASSE")
        _check_actor_holds(actor, rights.role_permissions(role), targets)
        if valid_from and valid_to and valid_to <= valid_from:
            raise Refused("La fin doit suivre le début.")
        if role.template_code in catalogue.TIME_LIMITED and valid_to is None:
            raise Refused(
                f"Le rôle « {role.name} » se donne avec une date de fin.",
                code="DATE_FIN_OBLIGATOIRE",
            )
        assignment = RoleAssignment.objects.create(
            membership=membership,
            role=role,
            scope=scope,
            include_children=include_children,
            valid_from=valid_from,
            valid_to=valid_to,
        )
        for establishment_id in ids:
            RoleAssignmentEstablishment.objects.create(
                assignment=assignment, establishment_id=establishment_id
            )
        audit.record(
            "role.assign",
            assignment,
            after={
                **audit.snapshot(assignment),
                "establishments": sorted(str(i) for i in ids),
            },
        )
        notifications.notify(membership.pk, "role.assigned", role=role.name)
        rights.invalidate()
    return assignment


def permanent_admins():
    """Affectations qui font un administrateur actif et permanent."""
    return RoleAssignment.objects.filter(
        role__is_locked=True,
        role__template_code=catalogue.ADMIN,
        scope=RoleAssignment.Scope.ORGANISATION,
        revoked_at=None,
        valid_to=None,
        membership__status=Membership.Status.ACTIVE,
        membership__valid_to=None,
    )


def ensure_admin_remains(excluding_membership=None, excluding_assignment=None) -> None:
    """Une organisation garde un administrateur actif et permanent (RG-ORG-04, RG-USR-06)."""
    # Sérialise deux retraits simultanés des deux derniers administrateurs.
    Organisation.objects.select_for_update().get(pk=current().organisation_id)
    remaining = permanent_admins()
    if excluding_membership:
        remaining = remaining.exclude(membership_id=excluding_membership)
    if excluding_assignment:
        remaining = remaining.exclude(pk=excluding_assignment)
    if not remaining.exists():
        raise Refused(
            "L'organisation doit garder un administrateur actif.", code="DERNIER_ADMINISTRATEUR"
        )


def revoke_assignment(assignment_id, *, actor) -> None:
    with transaction.atomic():
        assignment = (
            RoleAssignment.objects.select_for_update(of=("self",))
            .select_related("role")
            .get(pk=assignment_id, revoked_at=None)
        )
        if actor is not None:
            if actor.membership_id == assignment.membership_id:
                raise Refused("Vous ne pouvez pas modifier vos rôles.", code="AUTO_AFFECTATION")
            mine = actor.scope("role.assign")
            targets = covered(assignment)
            if mine != EVERYWHERE and (targets == EVERYWHERE or not targets <= mine):
                raise Refused("Ce périmètre dépasse le vôtre.", code="PERIMETRE_DEPASSE")
            check_actor_outranks(actor, assignment)
        if assignment.role.is_locked:
            ensure_admin_remains(excluding_assignment=assignment.pk)
        assignment.revoked_at = timezone.now()
        assignment.save()
        audit.record("role.unassign", assignment, before=audit.snapshot(assignment))
        notifications.notify(assignment.membership_id, "role.removed", role=assignment.role.name)
        rights.invalidate()
