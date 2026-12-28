"""Primes, indemnités, acomptes, avances et retenues : saisir, accorder, arrêter (7.1).

L'auteur n'accorde pas sa saisie (RG-EVP-05) et personne ne saisit ni n'accorde pour soi.
"""

from django.db import transaction
from django.utils import timezone

from apps.core.context import current
from apps.core.errors_identity import Refused
from apps.core.services import audit, files, notifications, uploads
from apps.socle.models import Currency

from ..models import ListStatus, PayrollEntry, PayrollRubric
from . import common, payroll_locks, planning, scope

VIEW, CREATE, APPROVE = "payroll_item.view", "payroll_item.create", "payroll_item.approve"
Status, Kind = PayrollEntry.Status, PayrollRubric.Kind
NAME_TAKEN = "Une rubrique active porte déjà ce nom."


# Rubriques.


def add_rubric(*, name, kind) -> PayrollRubric:
    row = PayrollRubric(name=common.needed(name, "Donnez un nom à cette rubrique."), kind=kind)
    with transaction.atomic():
        common.save(row, NAME_TAKEN)
        audit.record("payroll_rubric.create", row, after=audit.snapshot(row))
        common.changed()
    return row


def update_rubric(pk, *, expected_version, name, archived=False) -> PayrollRubric:
    """La nature d'une rubrique ne change pas : ce qui est transmis garde son sens."""
    with transaction.atomic():
        row = common.locked(PayrollRubric, pk, expected_version)
        changes = {
            "name": common.needed(name, "Donnez un nom à cette rubrique."),
            "status": ListStatus.ARCHIVED if archived else ListStatus.ACTIVE,
        }
        common.apply(row, changes, action="payroll_rubric.update", message=NAME_TAKEN)
    return row


# Montants.


def visible(rights, entity_id, code=VIEW):
    return PayrollEntry.objects.filter(
        legal_entity=entity_id, employee__in=scope.employees(rights, code).values("pk")
    ).select_related("employee", "rubric", "created_by", "decided_by")


def is_own(rights, employee) -> bool:
    return employee.membership_id is not None and employee.membership_id == rights.membership_id


def _not_own(rights, employee) -> None:
    if is_own(rights, employee):
        raise Refused(
            "Personne ne saisit ni n'accorde un montant pour soi.", code="APPROBATION_PROPRE"
        )


def _trace(row) -> dict:
    """Sans le montant : le journal se lit plus largement que la paie."""
    return {
        "employee": str(row.employee_id),
        "rubric": str(row.rubric_id),
        "starts_on": str(row.starts_on),
        "ends_on": str(row.ends_on or ""),
        "status": row.status,
    }


def propose(
    rights,
    entity_id,
    establishment_id,
    *,
    employee_id,
    rubric_id,
    amount,
    currency,
    starts_on,
    note,
    repeats=False,
    ends_on=None,
    content=None,
) -> PayrollEntry:
    note = common.needed(note, "Dites à quoi correspond ce montant.", "MOTIF_REQUIS")
    if amount <= 0:
        raise Refused("Le montant est positif.", code="MONTANT_INVALIDE")
    if ends_on and (not repeats or ends_on < starts_on):
        raise Refused("La fin suit le début d'un montant répété.", code="PERIODE_INVALIDE")
    currency = currency.upper()
    known = Currency.objects.filter(code=currency).values_list("decimals", flat=True).first()
    if known is None:
        raise Refused("Devise inconnue.", code="DEVISE_INCONNUE")
    if amount != round(amount, known):
        raise Refused(f"Le {currency} compte {known} décimales au plus.", code="MONTANT_INVALIDE")
    with transaction.atomic():
        scope.employees(rights, CREATE).get(pk=employee_id)
        employee = common.open_file(employee_id)
        _not_own(rights, employee)
        payroll_locks.guard(rights, establishment_id, entity_id, starts_on)
        rubric = PayrollRubric.objects.get(pk=rubric_id, status=ListStatus.ACTIVE)
        if rubric.kind == Kind.DEDUCTION and content is None:
            raise Refused("Une retenue demande une pièce.", code="PIECE_REQUISE")
        contracts = planning.People([employee.pk], starts_on, starts_on)
        signed = contracts.contracts.get(employee.pk, [])
        contract = next(
            (
                c
                for c in contracts.covering(employee.pk, starts_on)
                if c.legal_entity_id == entity_id
            ),
            None,
        )
        if signed and contract is None:
            raise Refused(
                "Aucun contrat avec cette société ne couvre cette date.", code="CONTRAT_INACTIF"
            )
        file = None
        if content is not None:
            body, kind, extension = uploads.checked(content)
            name = f"paie-{employee.number}.{extension}"
            file = files.store(body, name=name, content_type=kind)
        row = PayrollEntry.objects.create(
            employee=employee,
            legal_entity_id=entity_id,
            contract=contract,
            rubric=rubric,
            amount=amount,
            currency=currency,
            starts_on=starts_on,
            repeats=repeats,
            ends_on=ends_on,
            note=note,
            file=file,
            created_by_id=current().user_id,
        )
        audit.record("payroll_item.create", row, after=_trace(row))
        for member in notifications.holders(APPROVE, establishment_id):
            if member.pk not in (rights.membership_id, employee.membership_id):
                notifications.notify(member.pk, "employee.pay_asked")
        common.changed()
    return row


def _locked(rights, entity_id, pk, expected_version, code) -> PayrollEntry:
    visible(rights, entity_id, code).get(pk=pk)
    row = common.locked(PayrollEntry, pk, expected_version)
    _not_own(rights, row.employee)
    return row


def _apply(row, action, changes) -> None:
    before = _trace(row)
    for field, value in changes.items():
        setattr(row, field, value)
    row.version += 1
    row.save()
    extra = {"reason": row.answer} if changes.get("answer") else {}
    audit.record(f"payroll_item.{action}", row, before=before, after=_trace(row) | extra)
    common.changed()


def decide(rights, entity_id, pk, *, expected_version, accepted, answer="") -> PayrollEntry:
    answer = common.text(answer)
    if not accepted and not answer:
        raise Refused("Dites pourquoi en quelques mots.", code="MOTIF_REQUIS")
    with transaction.atomic():
        row = _locked(rights, entity_id, pk, expected_version, APPROVE)
        if row.status != Status.PROPOSED:
            raise Refused("Ce montant a déjà reçu sa réponse.", code="DEMANDE_CLOSE")
        if row.created_by_id == current().user_id:
            raise Refused("Une autre personne donne l'accord.", code="APPROBATION_PROPRE")
        changes = {
            "status": Status.APPROVED if accepted else Status.REFUSED,
            "decided_by_id": current().user_id,
            "decided_at": timezone.now(),
            "answer": answer,
        }
        _apply(row, "approve" if accepted else "refuse", changes)
        author = notifications.Membership.objects.filter(
            user=row.created_by_id, status=notifications.Membership.Status.ACTIVE
        ).first()
        if author and not accepted:
            notifications.notify(author.pk, "employee.pay_refused")
    return row


def stop(rights, entity_id, pk, *, expected_version, ends_on) -> PayrollEntry:
    """Dernier jour d'un montant répété."""
    with transaction.atomic():
        row = _locked(rights, entity_id, pk, expected_version, CREATE)
        if row.status != Status.APPROVED or not row.repeats:
            raise Refused("Seul un montant répété et accordé s'arrête.", code="DEMANDE_CLOSE")
        if ends_on < row.starts_on or (row.ends_on and ends_on > row.ends_on):
            raise Refused(
                "La fin suit le début, et ne prolonge pas l'accord.", code="PERIODE_INVALIDE"
            )
        _apply(row, "stop", {"ends_on": ends_on})
    return row


def cancel(rights, entity_id, pk, *, expected_version, reason) -> PayrollEntry:
    """Déjà transmis à la paie, il revient par une ligne inverse dans la période suivante."""
    reason = common.needed(reason, "Dites pourquoi en quelques mots.", "MOTIF_REQUIS")
    with transaction.atomic():
        row = _locked(rights, entity_id, pk, expected_version, CREATE)
        if row.status not in (Status.PROPOSED, Status.APPROVED):
            raise Refused("Ce montant est déjà fermé.", code="DEMANDE_CLOSE")
        _apply(row, "cancel", {"status": Status.CANCELLED, "answer": reason})
    return row
