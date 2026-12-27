"""Compte de paiement : proposé par l'un, accordé par un autre, annoncé au salarié (15.3)."""

from django.db import transaction
from django.utils import timezone

from apps.core.context import current
from apps.core.errors_identity import Refused
from apps.core.models import Membership
from apps.core.services import audit, notifications
from apps.socle.services import customers

from ..models import Employee, EmployeeBank
from . import assignments, common

Kind, Status = EmployeeBank.Kind, EmployeeBank.Status


def rows(employee):
    """Sans les numéros : seuls les derniers caractères s'affichent."""
    return employee.bank_accounts.select_related("proposed_by", "decided_by").order_by(
        "-created_at"
    )


def tells(employee) -> bool:
    """Le salarié a un compte actif : il reçoit l'avis. Sinon, on le prévient de vive voix."""
    return Membership.objects.filter(
        pk=employee.membership_id, status=Membership.Status.ACTIVE
    ).exists()


def _warn(employee, kind) -> None:
    if tells(employee):
        notifications.notify(employee.membership_id, kind)


def _clean(kind, *, holder, institution, account) -> dict:
    details = {
        "holder": common.needed(holder, "Indiquez le titulaire du compte.", "COMPTE_INVALIDE"),
        "institution": common.needed(
            institution, "Indiquez la banque ou l'opérateur.", "COMPTE_INVALIDE"
        ),
    }
    if kind == Kind.MOBILE:
        details["account"] = customers.normalise_phone(common.text(account))
    else:
        details["account"] = "".join(common.text(account).split())
        if len(details["account"]) < 5:
            raise Refused("Le numéro de compte est trop court.", code="COMPTE_INVALIDE")
    return details


def propose(employee_id, *, kind, **details) -> EmployeeBank:
    details = _clean(kind, **details)
    with transaction.atomic():
        employee = common.open_file(employee_id)
        if employee.bank_accounts.filter(status=Status.PENDING).exists():
            raise Refused("Un changement attend déjà un accord.", code="PROPOSITION_EN_ATTENTE")
        row = EmployeeBank.objects.create(
            employee=employee,
            kind=kind,
            details_encrypted=common.seal(details),
            hint=details["account"][-4:],
            proposed_by_id=current().user_id,
        )
        # Ni le compte ni la banque dans le journal, plus largement lu.
        audit.record("employee.edit_bank", employee, after={"account": f"…{row.hint}"})
        place = assignments.pick(employee.assignments.all(), common.today())
        paid = employee.membership_id
        for member in notifications.holders("employee.approve_bank", place.establishment_id):
            if str(member.user_id) != str(row.proposed_by_id) and member.pk != paid:
                notifications.notify(member.pk, "employee.bank_pending", name=str(employee))
        # Prévenu dès la demande : une fraude s'arrête avant l'accord.
        _warn(employee, "employee.bank_asked")
        common.changed()
    return row


def reveal(row) -> dict:
    """En clair ; la consultation est journalisée, sans la valeur."""
    audit.record("employee.view_bank", row.employee, after={"account": f"…{row.hint}"})
    return common.unseal(row.details_encrypted)


def decide(account_id, *, accepted: bool) -> EmployeeBank:
    """L'accord vient d'une autre personne, qui n'est pas non plus le salarié payé."""
    with transaction.atomic():
        employee_id = EmployeeBank.objects.values_list("employee_id", flat=True).get(pk=account_id)
        employee = common.locked(Employee, employee_id)
        row = EmployeeBank.objects.select_for_update().get(pk=account_id)
        if row.status != Status.PENDING:
            raise Refused("Ce changement a déjà reçu une réponse.", code="PROPOSITION_TRAITEE")
        user_id = str(current().user_id)
        paid = Membership.objects.filter(pk=employee.membership_id, user_id=user_id).exists()
        if accepted and (paid or str(row.proposed_by_id) == user_id):
            raise Refused("Une autre personne doit valider ce changement.", code="AUTO_APPROBATION")
        if accepted:
            employee.bank_accounts.filter(status=Status.ACTIVE).update(status=Status.REPLACED)
        row.status = Status.ACTIVE if accepted else Status.REJECTED
        row.decided_by_id, row.decided_at = user_id, timezone.now()
        row.save()
        action = "employee.approve_bank" if accepted else "employee.reject_bank"
        audit.record(action, employee, after={"account": f"…{row.hint}"})
        if accepted:
            _warn(employee, "employee.bank_changed")
        common.changed()
    return row
