"""Approbations à plusieurs étapes, communes aux modules (cahier 10.6, Achats 6 ; décision 0061).

Un module déclare ses types de pièces dans son manifeste (`ApprovalKind`), appelle `submit` et
reçoit la réponse par la fonction `decided` du type. Le CORE ne connaît ni la pièce ni sa table.
"""

import dataclasses
from dataclasses import dataclass
from datetime import timedelta
from decimal import Decimal
from uuid import UUID
from zoneinfo import ZoneInfo

from django.db import IntegrityError, transaction
from django.db.models import Q
from django.utils import timezone

from .. import catalogue
from ..context import current
from ..errors_identity import Refused
from ..models import (
    Approval,
    ApprovalDecision,
    ApprovalDelegation,
    ApprovalPolicy,
    ApprovalPolicyStep,
    ApprovalStep,
    Establishment,
    Membership,
    Organisation,
    Role,
    User,
)
from . import audit, events, notifications, parameters, rights
from .legal_entities import VersionConflict

Status = Approval.Status
Outcome = ApprovalDecision.Outcome
REMINDER = "approval.reminder_hours"
MAX_TIERS, MAX_STEPS = 10, 5
CLOSED = {
    Outcome.APPROVED: Status.APPROVED,
    Outcome.REFUSED: Status.REFUSED,
    Outcome.RETURNED: Status.RETURNED,
}
# Du plus précis au plus général : le premier trouvé dit pourquoi personne ne peut répondre.
REASONS = {
    "PLAFOND_DEPASSE": "Votre plafond d'approbation ne couvre pas ce montant.",
    "AUTO_APPROBATION": "Vous avez préparé cette pièce : une autre personne doit l'approuver.",
    "DEJA_APPROUVE": "Une même personne ne donne pas deux accords sur la même pièce.",
    "ETAPE_AUTRE_ROLE": "Cette étape attend une personne d'un autre rôle.",
}
BLOCKED = {
    "PLAFOND_DEPASSE": "approval.blocked_limit",
    "AUTO_APPROBATION": "approval.blocked_author",
    "DEJA_APPROUVE": "approval.blocked_twice",
    "ETAPE_AUTRE_ROLE": "approval.blocked_role",
}


def changed() -> None:
    events.emit("approval.changed")


def names(user_ids) -> dict:
    users = User.objects.filter(pk__in={i for i in user_ids if i})
    return {user.pk: f"{user.first_name} {user.last_name}".strip() for user in users}


def today():
    zone = Organisation.objects.values_list("timezone", flat=True).get(pk=current().organisation_id)
    return timezone.now().astimezone(ZoneInfo(zone)).date()


# Circuits.


def _place(kind, establishment_id, actor) -> None:
    """Un circuit d'organisation s'impose partout : il demande le droit partout."""
    scope = actor.scope(kind.manage)
    if scope != rights.EVERYWHERE and (establishment_id is None or establishment_id not in scope):
        raise Refused(
            "Il faut le droit de régler les circuits dans tous les établissements."
            if establishment_id is None
            else "Vous ne réglez pas les circuits de cet établissement.",
            code="DROIT_INSUFFISANT",
        )


def eligible_roles(kind) -> list:
    """Rôles actifs qui ont le droit d'approuver, avec leur plafond : (rôle, plafond)."""
    found = []
    for role in Role.objects.filter(status=Role.Status.ACTIVE).order_by("name"):
        granted = rights.role_permissions(role)
        if kind.permission in granted:
            found.append((role, granted[kind.permission]))
    return found


def tiers(policy) -> list[dict]:
    """[{up_to, steps: [rôle…]}], du plus petit montant au plus grand."""
    grouped = {}
    for step in policy.steps.select_related("role").order_by("position"):
        grouped.setdefault(step.up_to, []).append(step.role)
    ordered = sorted(grouped, key=lambda up_to: (up_to is None, up_to))
    return [{"up_to": up_to, "steps": grouped[up_to]} for up_to in ordered]


def _snapshot(policy) -> dict:
    return {
        "tiers": [
            {
                "up_to": None if tier["up_to"] is None else str(tier["up_to"]),
                "roles": [role.name for role in tier["steps"]],
            }
            for tier in tiers(policy)
        ],
        "currency": policy.currency,
    }


def _check_tiers(kind, rows) -> None:
    if not rows or len(rows) > MAX_TIERS:
        raise Refused(f"Un circuit compte de 1 à {MAX_TIERS} tranches.", code="CIRCUIT_INVALIDE")
    limits = [row["up_to"] for row in rows]
    if limits[-1] is not None or None in limits[:-1]:
        raise Refused(
            "La dernière tranche, et elle seule, n'a pas de montant : elle couvre le reste.",
            code="CIRCUIT_INVALIDE",
        )
    if any(low >= high for low, high in zip(limits[:-1], limits[1:-1], strict=False)) or any(
        limit <= 0 for limit in limits[:-1]
    ):
        raise Refused("Les montants des tranches doivent augmenter.", code="CIRCUIT_INVALIDE")
    allowed = {role.pk for role, _ in eligible_roles(kind)}
    for row in rows:
        if not 1 <= len(row["steps"]) <= MAX_STEPS:
            raise Refused(f"Une tranche compte de 1 à {MAX_STEPS} étapes.", code="CIRCUIT_INVALIDE")
        for role_id in row["steps"]:
            if role_id not in allowed:
                role = Role.objects.get(pk=role_id)  # 404 si le rôle n'est pas d'ici.
                raise Refused(
                    f"Le rôle « {role.name} » n'a pas le droit d'approuver : donnez-le-lui"
                    " d'abord.",
                    code="ROLE_SANS_DROIT",
                )


def currency_of(establishment_id) -> str:
    base = Organisation.objects.values_list("base_currency", flat=True).get(
        pk=current().organisation_id
    )
    if establishment_id is None:
        return base
    return Establishment.objects.get(pk=establishment_id).main_currency or base


def unit_of(kind, establishment_id) -> str:
    """Devise des tranches ; vide quand le circuit compte des personnes."""
    return "" if kind.counted else currency_of(establishment_id)


def set_policy(kind_code, establishment_id, rows, *, version, actor) -> ApprovalPolicy:
    """Remplace un circuit ; `rows` : [{up_to, steps: [id de rôle]}], `version` 0 à la création."""
    kind = catalogue.APPROVALS[kind_code]
    with transaction.atomic():
        currency = unit_of(kind, establishment_id)
        _place(kind, establishment_id, actor)
        _check_tiers(kind, rows)
        policy = (
            ApprovalPolicy.objects.select_for_update()
            .filter(kind=kind.code, establishment_id=establishment_id)
            .first()
        )
        if version != (policy.version if policy else 0):
            raise VersionConflict
        before = _snapshot(policy) if policy else None
        if policy is None:
            policy = ApprovalPolicy(
                kind=kind.code, establishment_id=establishment_id, currency=currency
            )
            try:
                with transaction.atomic():
                    policy.save()
            except IntegrityError:  # Deux créations au même instant.
                raise VersionConflict from None
        else:
            policy.version += 1
            policy.currency = currency
            policy.save()
            policy.steps.all().delete()
        for row in rows:
            for position, role_id in enumerate(row["steps"], start=1):
                ApprovalPolicyStep.objects.create(
                    policy=policy, up_to=row["up_to"], position=position, role_id=role_id
                )
        audit.record("approval_policy.edit", policy, before=before, after=_snapshot(policy))
        changed()
    return policy


def remove_policy(kind_code, establishment_id, *, version, actor) -> None:
    """L'établissement reprend le circuit de l'organisation (RG-APP-04)."""
    kind = catalogue.APPROVALS[kind_code]
    with transaction.atomic():
        policy = ApprovalPolicy.objects.select_for_update().get(
            kind=kind.code, establishment_id=establishment_id
        )
        _place(kind, establishment_id, actor)
        if policy.version != version:
            raise VersionConflict
        audit.record("approval_policy.remove", policy, before=_snapshot(policy))
        policy.delete()
        changed()


def discard(establishment_id) -> None:
    """Un établissement brouillon supprimé emporte ses circuits."""
    ApprovalPolicy.objects.filter(establishment_id=establishment_id).delete()


def _policy_for(kind, establishment_id):
    rows = ApprovalPolicy.objects.filter(kind=kind.code)
    return (
        rows.filter(establishment_id=establishment_id).first()
        or rows.filter(establishment_id=None).first()
    )


def circuit(kind_code, establishment_id, amount, currency) -> list:
    """Rôles à solliciter pour ce montant ; refus sans circuit utilisable (RG-APP-04)."""
    policy = _policy_for(catalogue.APPROVALS[kind_code], establishment_id)
    if policy is None:
        raise Refused(
            "Aucun circuit d'approbation n'est réglé pour cet établissement.", code="CIRCUIT_ABSENT"
        )
    if policy.currency != currency:
        raise Refused(
            f"Le circuit d'approbation est en {policy.currency} et le montant en {currency} :"
            " réglez un circuit pour cet établissement.",
            code="CIRCUIT_AUTRE_DEVISE",
        )
    return next(
        tier["steps"] for tier in tiers(policy) if tier["up_to"] is None or amount <= tier["up_to"]
    )


# Qui peut répondre.


@dataclass(frozen=True)
class Power:
    """Accord possible ; `behalf` est la personne qui a délégué son pouvoir, s'il y a lieu."""

    behalf: Membership | None = None


@dataclass
class People:
    """Membres, droits et délégations du moment, lus une seule fois par appel."""

    members: dict = dataclasses.field(default_factory=dict)
    delegations: dict = dataclasses.field(default_factory=dict)
    _rights: dict = dataclasses.field(default_factory=dict)

    @classmethod
    def load(cls):
        now, day = timezone.now(), today()
        rows = Membership.objects.filter(
            Q(valid_from=None) | Q(valid_from__lte=now),
            Q(valid_to=None) | Q(valid_to__gt=now),
            status=Membership.Status.ACTIVE,
        )
        found = cls(members={row.pk: row for row in rows})
        for row in ApprovalDelegation.objects.filter(
            revoked_at=None, starts_on__lte=day, ends_on__gte=day
        ):
            found.delegations.setdefault(row.delegate_id, []).append(row.delegator_id)
        return found

    def rights(self, membership_id):
        if membership_id not in self._rights:
            self._rights[membership_id] = rights.for_membership(membership_id)
        return self._rights[membership_id]


def open_step(approval):
    """Étape qui attend une réponse : la dernière sollicitée d'une demande en attente."""
    if approval.status != Status.PENDING:
        return None
    return [step for step in approval.steps.all() if step.asked_at][-1]


def standing(approval, step, membership_id, people) -> Power | str:
    """Pouvoir d'une personne sur une étape, avec ses droits actuels, ou la raison du refus.

    Déléguer prête un rôle et un plafond, pas la permission : la personne doit déjà l'avoir
    dans l'établissement. Seules les délégations directes comptent (RG-APP-06).
    """
    permission = catalogue.APPROVALS[approval.kind].permission
    place = approval.establishment_id
    member = people.members.get(membership_id)
    if member is None or not people.rights(membership_id).has(permission, place):
        return "ETAPE_AUTRE_ROLE"
    # D'abord le rôle : sans lui, être l'auteur n'explique pas pourquoi l'étape attend.
    holders = []
    for holder_id in [membership_id, *people.delegations.get(membership_id, [])]:
        holder = people.members.get(holder_id)
        held = people.rights(holder_id) if holder else None
        if (
            held
            and held.has(permission, place)
            and any(g.role_id == step.role_id and g.covers(place) for g in held.grants)
        ):
            holders.append((holder, held.limit(permission, place)))
    if not holders:
        return "ETAPE_AUTRE_ROLE"
    done = list(approval.decisions.all())
    used = {d.user_id for d in done} | {d.on_behalf_of_id for d in done}
    if str(member.user_id) in approval.authors:
        return "AUTO_APPROBATION"
    if member.user_id in used:
        return "DEJA_APPROUVE"
    last = step.position == max(s.position for s in approval.steps.all())
    reason = None
    for holder, limit in holders:
        # Le pouvoir d'un auteur, ou déjà utilisé, ne revient pas par un délégué.
        if str(holder.user_id) in approval.authors:
            reason = reason or "AUTO_APPROBATION"
        elif holder.user_id in used:
            reason = reason or "DEJA_APPROUVE"
        elif last and limit is not None and approval.amount > limit:
            reason = "PLAFOND_DEPASSE"
        else:
            return Power(None if holder.pk == membership_id else holder)
    return reason


def _able(approval, step, people) -> tuple[list, str]:
    """Personnes qui peuvent répondre et, s'il n'y en a pas, la raison la plus précise."""
    able, reasons = [], {"ETAPE_AUTRE_ROLE"}
    for membership_id in people.members:
        found = standing(approval, step, membership_id, people)
        if isinstance(found, Power):
            able.append(membership_id)
        else:
            reasons.add(found)
    return able, next(code for code in REASONS if code in reasons)


# Demandes.


def _loaded(approvals):
    return approvals.select_related("establishment").prefetch_related("steps", "decisions")


def _facts(approval) -> dict:
    return {"reference": approval.reference, "title": approval.title}


def _warn_blocked(approval, step, reason, people) -> None:
    """Personne ne peut répondre : les administrateurs le savent aussitôt, avec la raison."""
    for membership_id in people.members:
        if people.rights(membership_id).is_admin:
            notifications.notify(
                membership_id, BLOCKED[reason], role=step.role_name, **_facts(approval)
            )
    audit.record("approval.blocked", approval, after={"step": step.position, "reason": reason})


def _ask(approval, step, people, kind="approval.asked") -> None:
    able, reason = _able(approval, step, people)
    for membership_id in able:
        notifications.notify(membership_id, kind, **_facts(approval))
    if not able:
        _warn_blocked(approval, step, reason, people)


def _again(approval) -> Approval:
    return _loaded(Approval.objects.filter(pk=approval.pk)).get()


def submit(
    kind_code,
    *,
    establishment_id,
    object_id,
    reference,
    amount: Decimal,
    currency,
    authors,
    title="",
    version=1,
) -> Approval:
    """Ouvre le circuit d'une pièce. `amount` est converti par le module dans la devise principale
    de l'établissement ; `authors` : utilisateurs qui ont créé ou modifié cette version."""
    roles = circuit(kind_code, establishment_id, amount, currency)
    author_ids = sorted({str(UUID(str(user_id))) for user_id in [*authors, current().user_id]})
    with transaction.atomic():
        try:
            with transaction.atomic():
                approval = Approval.objects.create(
                    kind=kind_code,
                    establishment_id=establishment_id,
                    object_id=object_id,
                    object_version=version,
                    reference=reference,
                    title=title,
                    amount=amount,
                    currency=currency,
                    requested_by_id=current().user_id,
                    authors=author_ids,
                )
        except IntegrityError:
            raise Refused(
                "Cette pièce attend déjà une approbation.", code="VERSION_EN_ATTENTE"
            ) from None
        for position, role in enumerate(roles, start=1):
            ApprovalStep.objects.create(
                approval=approval,
                position=position,
                role=role,
                role_name=role.name,
                asked_at=timezone.now() if position == 1 else None,
            )
        audit.record(
            "approval.submit",
            approval,
            after={
                "reference": reference,
                "version": version,
                "amount": str(amount),
                "currency": currency,
                "roles": [role.name for role in roles],
            },
        )
        approval, people = _again(approval), People.load()
        first, *others = approval.steps.all()
        _ask(approval, first, people)
        # Une étape suivante sans issue se signale tout de suite, pas après le premier accord.
        for step in others:
            able, reason = _able(approval, step, people)
            if not able:
                _warn_blocked(approval, step, reason, people)
        changed()
    return approval


def _close(approval, status) -> None:
    approval.status = status
    approval.closed_at = timezone.now()
    approval.save()


def _tell_requester(approval) -> None:
    member = Membership.objects.filter(
        user_id=approval.requested_by_id, status=Membership.Status.ACTIVE
    ).first()
    if member:
        kinds = {
            Status.APPROVED: "approval.approved",
            Status.REFUSED: "approval.refused",
            Status.RETURNED: "approval.returned",
        }
        notifications.notify(member.pk, kinds[approval.status], **_facts(approval))


def decide(approval_id, outcome, *, membership_id, comment="") -> Approval:
    """Approuve, refuse ou renvoie l'étape en cours, avec les droits du moment (RG-APP-02)."""
    comment = comment.strip()
    with transaction.atomic():
        Approval.objects.select_for_update().get(pk=approval_id)
        approval = _loaded(Approval.objects.filter(pk=approval_id)).get()
        step = open_step(approval)
        if step is None:
            raise Refused("Cette demande a déjà reçu sa réponse.", code="DEMANDE_CLOSE")
        people = People.load()
        power = standing(approval, step, membership_id, people)
        if not isinstance(power, Power):
            raise Refused(REASONS[power], code=power)
        if outcome != Outcome.APPROVED and not comment:
            raise Refused("Dites pourquoi en quelques mots.", code="MOTIF_REQUIS")
        ApprovalDecision.objects.create(
            approval=approval,
            step=step,
            outcome=outcome,
            user_id=people.members[membership_id].user_id,
            on_behalf_of_id=power.behalf.user_id if power.behalf else None,
            amount=approval.amount,
            object_version=approval.object_version,
            comment=comment,
        )
        audit.record(
            f"approval.{Outcome(outcome).name.lower()}",
            approval,
            after={
                "reference": approval.reference,
                "version": approval.object_version,
                "step": step.position,
                "role": step.role_name,
                "amount": str(approval.amount),
                "on_behalf_of": str(power.behalf.user_id) if power.behalf else None,
                "comment": comment,
            },
        )
        following = next((s for s in approval.steps.all() if s.position == step.position + 1), None)
        if outcome == Outcome.APPROVED and following:
            following.asked_at = timezone.now()
            following.save()
            approval = _again(approval)
            _ask(approval, open_step(approval), people)
        else:
            _close(approval, CLOSED[Outcome(outcome)])
            _tell_requester(approval)
            handler = catalogue.APPROVALS[approval.kind].decided
            if handler:
                handler(approval)
        changed()
    return _again(approval)


def cancel(kind_code, object_id) -> None:
    """La pièce est retirée ou annulée par son module : la demande se ferme sans réponse."""
    with transaction.atomic():
        approval = (
            Approval.objects.select_for_update()
            .filter(kind=kind_code, object_id=object_id, status=Status.PENDING)
            .first()
        )
        if approval:
            _close(approval, Status.CANCELLED)
            audit.record("approval.cancel", approval, after=_facts(approval))
            changed()


def for_object(kind_code, object_id):
    """Demandes d'une pièce, la plus récente d'abord."""
    return _loaded(Approval.objects.filter(kind=kind_code, object_id=object_id)).order_by(
        "-created_at"
    )


def answerable(approval, membership_id) -> bool:
    """Cette personne peut-elle répondre maintenant à cette demande ?"""
    step = open_step(approval)
    if step is None or membership_id is None:
        return False
    return isinstance(standing(approval, step, membership_id, People.load()), Power)


def late(step) -> bool:
    return step.reminded_at is not None


def remind() -> int:
    """Un seul rappel par étape, après le délai de l'établissement (EF-TRA-52)."""
    count, people = 0, None
    waiting = _loaded(Approval.objects.filter(status=Status.PENDING))
    for approval in waiting:
        step = open_step(approval)
        hours = parameters.get(REMINDER, approval.establishment_id)
        if step.reminded_at or step.asked_at > timezone.now() - timedelta(hours=hours):
            continue
        with transaction.atomic():
            # Repris sous verrou : une réponse a pu arriver, ou un autre rappel partir.
            Approval.objects.select_for_update().get(pk=approval.pk)
            approval = _again(approval)
            step = open_step(approval)
            if (
                step is None
                or step.reminded_at
                or step.asked_at > timezone.now() - timedelta(hours=hours)
            ):
                continue
            people = people or People.load()
            step.reminded_at = timezone.now()
            step.save()
            _ask(approval, step, people, "approval.reminder")
            changed()
            count += 1
    return count


# Délégations.


def _codes(held) -> dict:
    """Permissions d'approuver détenues et leur périmètre."""
    codes = {kind.permission for kind in catalogue.APPROVALS.values()}
    return {code: held.scope(code) for code in codes if held.scope(code)}


def _meets(first, second) -> bool:
    return any(
        code in second
        and (rights.EVERYWHERE in (first[code], second[code]) or first[code] & second[code])
        for code in first
    )


def delegates(membership_id) -> list[Membership]:
    """Personnes à qui ce pouvoir peut se prêter : elles approuvent déjà au même endroit."""
    people = People.load()
    mine = _codes(people.rights(membership_id))
    return [
        row
        for row in people.members.values()
        if row.pk != membership_id and _meets(mine, _codes(people.rights(row.pk)))
    ]


def delegate(membership, delegate_id, *, starts_on, ends_on, reason="") -> ApprovalDelegation:
    if ends_on < starts_on or ends_on < today():
        raise Refused("La période doit finir aujourd'hui ou plus tard.", code="PERIODE_INVALIDE")
    other = Membership.objects.get(pk=delegate_id)
    if not _codes(rights.for_membership(membership.pk)):
        raise Refused("Vous n'avez aucun pouvoir d'approbation à déléguer.", code="DROIT_REQUIS")
    if other.pk not in {row.pk for row in delegates(membership.pk)}:
        raise Refused(
            "Cette personne n'a pas le droit d'approuver dans vos établissements.",
            code="DELEGUE_SANS_DROIT",
        )
    with transaction.atomic():
        row = ApprovalDelegation.objects.create(
            delegator=membership,
            delegate=other,
            starts_on=starts_on,
            ends_on=ends_on,
            reason=reason.strip(),
        )
        audit.record("approval_delegation.create", row, after=audit.snapshot(row))
        notifications.notify(
            other.pk,
            "approval.delegated",
            name=names([membership.user_id]).get(membership.user_id, ""),
            start=starts_on.isoformat(),
            end=ends_on.isoformat(),
        )
        changed()
    return row


def revoke(delegation_id, *, membership_id, is_admin) -> None:
    """Par la personne qui a délégué, ou par un administrateur."""
    with transaction.atomic():
        row = ApprovalDelegation.objects.select_for_update().get(pk=delegation_id)
        if row.delegator_id != membership_id and not is_admin:
            raise ApprovalDelegation.DoesNotExist
        if row.revoked_at is None:
            row.revoked_at = timezone.now()
            row.save()
            audit.record("approval_delegation.revoke", row, after={"revoked": True})
            changed()
