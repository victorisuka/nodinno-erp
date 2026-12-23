"""Cycle de vie des établissements (spécifications CORE, 5 et 10.2)."""

from django.db import transaction
from django.utils import timezone

from .. import catalogue
from ..context import current
from ..errors_identity import Refused
from ..models import (
    Establishment,
    EstablishmentModule,
    LegalEntity,
    Membership,
    Organisation,
    RoleAssignment,
    RoleAssignmentEstablishment,
)
from . import approvals, audit, modules, rights, sequences
from .legal_entities import VersionConflict

Status = Establishment.Status
EDITABLE = {
    "code",
    "name",
    "type",
    "legal_entity_id",
    "parent_id",
    "address",
    "phone",
    "email",
    "timezone",
    "language",
    "main_currency",
    "accepted_currencies",
    "cutover_time",
}
# Figés après le brouillon : la numérotation reprend le code, les modules dépendent du type,
# et un changement d'entité devra être daté (RG-ETB-01, RG-ENT-02).
FROZEN = {"code", "type", "legal_entity_id"}


def _check_parent(parent_id, establishment=None) -> None:
    """Un seul niveau de rattachement, dans la même organisation (RG-ETB-03, RG-ETB-04)."""
    if parent_id is None:
        return
    parent = Establishment.objects.filter(pk=parent_id).first()
    invalid = (
        parent is None
        or parent.parent_id is not None
        or parent.status == Status.CLOSED
        or (establishment is not None and parent.pk == establishment.pk)
        or (
            establishment is not None
            and Establishment.objects.filter(parent_id=establishment.pk).exists()
        )
    )
    if invalid:
        raise Refused(
            "Ce rattachement est impossible : un seul niveau est permis.",
            code="RATTACHEMENT_INVALIDE",
        )


def _check_entity(entity_id) -> None:
    if not LegalEntity.objects.filter(pk=entity_id, status=LegalEntity.Status.ACTIVE).exists():
        raise Refused("Choisissez une entité juridique active.")


def suggested_modules(establishment) -> list[str]:
    """Modules du type, souscrits et compatibles, proposés après la création."""
    now = modules.situation(fresh=True)
    return [
        m.code
        for m in catalogue.MODULES.values()
        if establishment.type in m.suggested_for
        and establishment.type in m.types
        and modules.is_subscribed(now.subscriptions.get(m.code), timezone.localdate())
    ]


def create(**fields) -> Establishment:
    unknown = set(fields) - EDITABLE
    if unknown:
        raise ValueError(f"Champs non modifiables : {sorted(unknown)}")
    with transaction.atomic():
        organisation = Organisation.objects.select_for_update().get(pk=current().organisation_id)
        used = Establishment.objects.exclude(status=Status.CLOSED).count()
        if organisation.max_establishments is not None and used >= organisation.max_establishments:
            raise Refused("La limite d'établissements est atteinte.", code="LIMITE_ETABLISSEMENTS")
        fields["code"] = fields["code"].strip().upper()
        if Establishment.objects.filter(code=fields["code"]).exists():
            raise Refused("Ce code est déjà utilisé.", code="CODE_EXISTANT")
        _check_entity(fields["legal_entity_id"])
        _check_parent(fields.get("parent_id"))
        # Valeurs reprises de l'organisation, modifiables ensuite.
        fields["timezone"] = fields.get("timezone") or organisation.timezone
        fields["language"] = fields.get("language") or organisation.language
        fields["main_currency"] = fields.get("main_currency") or organisation.base_currency
        fields["accepted_currencies"] = fields.get("accepted_currencies") or [
            fields["main_currency"]
        ]
        establishment = Establishment(**fields)
        establishment.full_clean(
            exclude=["organisation"], validate_unique=False, validate_constraints=False
        )
        establishment.save()
        audit.record("establishment.create", establishment, after=audit.snapshot(establishment))
        rights.invalidate()
    return establishment


def _locked(establishment_id, expected_version=None) -> Establishment:
    establishment = Establishment.objects.select_for_update().get(pk=establishment_id)
    if expected_version is not None and establishment.version != expected_version:
        raise VersionConflict
    return establishment


def _save(establishment, action, before) -> None:
    establishment.version += 1
    establishment.full_clean(
        exclude=["organisation"], validate_unique=False, validate_constraints=False
    )
    establishment.save()
    audit.record(action, establishment, before=before, after=audit.snapshot(establishment))
    rights.invalidate()


def update(establishment_id, *, expected_version, **changes) -> Establishment:
    unknown = set(changes) - EDITABLE
    if unknown:
        raise ValueError(f"Champs non modifiables : {sorted(unknown)}")
    with transaction.atomic():
        establishment = _locked(establishment_id, expected_version)
        if establishment.status == Status.CLOSED:
            raise Refused("Un établissement fermé ne se modifie plus.", code="ETABLISSEMENT_FERME")
        changed = {k for k, v in changes.items() if getattr(establishment, k) != v}
        if establishment.status != Status.DRAFT and changed & FROZEN:
            raise Refused("Le code, le type et l'entité sont figés après la mise en service.")
        if "code" in changes:
            changes["code"] = changes["code"].strip().upper()
            if Establishment.objects.filter(code=changes["code"]).exclude(pk=establishment.pk):
                raise Refused("Ce code est déjà utilisé.", code="CODE_EXISTANT")
        if "legal_entity_id" in changed:
            _check_entity(changes["legal_entity_id"])
        if "parent_id" in changed:
            _check_parent(changes["parent_id"], establishment)
        if "main_currency" in changed and sequences.has_issued_fiscal(establishment.pk):
            raise Refused(
                "La devise principale est figée depuis la première pièce financière.",
                code="DEVISE_FIGEE",
            )
        before = audit.snapshot(establishment)
        for name, value in changes.items():
            setattr(establishment, name, value)
        _save(establishment, "establishment.edit", before)
    return establishment


MISSING_LABELS = {
    "entite_juridique": "une entité juridique active",
    "address": "l'adresse",
    "timezone": "le fuseau horaire",
    "main_currency": "la devise",
    "module_actif": "un module actif",
}


def missing_for_activation(establishment) -> list[str]:
    """Ce qui manque pour la mise en service (RG-ETB-02)."""
    missing = []
    if not LegalEntity.objects.filter(
        pk=establishment.legal_entity_id, status=LegalEntity.Status.ACTIVE
    ).exists():
        missing.append("entite_juridique")
    for name in ("address", "timezone", "main_currency"):
        if not getattr(establishment, name):
            missing.append(name)
    if not EstablishmentModule.objects.filter(
        establishment=establishment, state=EstablishmentModule.State.ACTIVE
    ).exists():
        missing.append("module_actif")
    return missing


def activate(establishment_id) -> Establishment:
    with transaction.atomic():
        establishment = _locked(establishment_id)
        if establishment.status not in (Status.DRAFT, Status.SUSPENDED):
            raise Refused("Cet établissement ne peut pas être mis en service.")
        missing = missing_for_activation(establishment)
        if missing:
            raise Refused(
                "Mise en service impossible, il manque : "
                f"{', '.join(MISSING_LABELS[m] for m in missing)}.",
                code="ACTIVATION_INCOMPLETE",
            )
        before = audit.snapshot(establishment)
        establishment.status = Status.ACTIVE
        _save(establishment, "establishment.activate", before)
        refresh_organisation()
    return establishment


def suspend(establishment_id) -> Establishment:
    with transaction.atomic():
        establishment = _locked(establishment_id)
        if establishment.status != Status.ACTIVE:
            raise Refused("Seul un établissement actif peut être suspendu.")
        before = audit.snapshot(establishment)
        establishment.status = Status.SUSPENDED
        _save(establishment, "establishment.suspend", before)
    return establishment


def closure_blockers(establishment) -> list[str]:
    """Raisons qui empêchent la fermeture (RG-ETB-07)."""
    blockers = [
        f"Établissement rattaché actif : {child.name}"
        for child in Establishment.objects.filter(parent_id=establishment.pk).exclude(
            status=Status.CLOSED
        )
    ]
    now = modules.situation(fresh=True)
    for module in catalogue.MODULES.values():
        if module.blockers and now.state(establishment.pk, module.code) in modules.LIVE:
            blockers += [f"{module.name} : {b}" for b in module.blockers(establishment.pk)]
    return blockers


def close(establishment_id) -> Establishment:
    with transaction.atomic():
        establishment = _locked(establishment_id)
        if establishment.status == Status.DRAFT:
            raise Refused("Un brouillon se supprime au lieu d'être fermé.")
        if establishment.status == Status.CLOSED:
            raise Refused("Cet établissement est déjà fermé.")
        blockers = closure_blockers(establishment)
        if blockers:
            raise Refused(
                f"Fermeture impossible : {'; '.join(blockers)}.", code="FERMETURE_BLOQUEE"
            )
        before = audit.snapshot(establishment)
        establishment.status = Status.CLOSED
        _save(establishment, "establishment.close", before)
    return establishment


def delete(establishment_id) -> None:
    """Seul un brouillon qui n'a jamais servi se supprime (RG-ETB-06)."""
    with transaction.atomic():
        establishment = _locked(establishment_id)
        if establishment.status != Status.DRAFT:
            raise Refused("Un établissement qui a servi se ferme.")
        if Establishment.objects.filter(parent_id=establishment.pk).exists():
            raise Refused("Détachez d'abord les établissements rattachés.")
        if RoleAssignmentEstablishment.objects.filter(establishment=establishment).exists():
            raise Refused("Retirez d'abord les rôles donnés sur cet établissement.")
        audit.record("establishment.delete", establishment, before=audit.snapshot(establishment))
        rows = EstablishmentModule.objects.filter(establishment=establishment)
        for code in rows.values_list("module_code", flat=True):
            manifest = catalogue.MODULES.get(code)
            if manifest and manifest.discard:
                manifest.discard(establishment.pk)
        rows.delete()
        approvals.discard(establishment.pk)
        establishment.delete()
        rights.invalidate()


def setup_status() -> dict:
    """Étapes de démarrage restantes (RG-ORG-02)."""
    steps = {
        "legal_entity": LegalEntity.objects.filter(status=LegalEntity.Status.ACTIVE).exists(),
        "establishment": Establishment.objects.filter(status=Status.ACTIVE).exists(),
        "module": EstablishmentModule.objects.filter(
            state=EstablishmentModule.State.ACTIVE
        ).exists(),
        "administrator": _has_active_admin(),
    }
    status = Organisation.objects.values_list("status", flat=True).get(pk=current().organisation_id)
    return {"status": status, "steps": [{"code": k, "done": v} for k, v in steps.items()]}


def _has_active_admin() -> bool:
    return RoleAssignment.objects.filter(
        role__is_locked=True,
        role__template_code=catalogue.ADMIN,
        scope=RoleAssignment.Scope.ORGANISATION,
        revoked_at=None,
        membership__status=Membership.Status.ACTIVE,
    ).exists()


def refresh_organisation() -> None:
    """Une organisation en préparation devient active quand tout est prêt (RG-ORG-02)."""
    organisation = Organisation.objects.select_for_update().get(pk=current().organisation_id)
    if organisation.status != Organisation.Status.SETUP:
        return
    if all(step["done"] for step in setup_status()["steps"]):
        before = {"status": organisation.status}
        organisation.status = Organisation.Status.ACTIVE
        organisation.save()
        audit.record(
            "organisation.activate", organisation, before=before, after={"status": "active"}
        )
