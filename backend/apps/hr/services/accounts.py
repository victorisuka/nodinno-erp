"""Compte de la personne (EF-HR-02) : lié, invité ou retiré. HR ne donne aucun rôle."""

from django.db import transaction

from apps.core.errors_identity import Refused
from apps.core.models import Membership
from apps.core.services import accounts as core_accounts
from apps.core.services import audit

from ..models import Employee
from . import assignments, common, leaving


def free():
    """Comptes de l'organisation qui ne sont liés à aucun salarié."""
    taken = Employee.objects.exclude(membership=None).values("membership_id")
    return (
        Membership.objects.filter(status__in=(Membership.Status.ACTIVE, Membership.Status.INVITED))
        .exclude(pk__in=taken)
        .select_related("user")
    )


def feed(employee) -> None:
    """L'adhésion du CORE porte le matricule et la fonction du moment (3.2)."""
    if employee.membership_id is None:
        return
    member = Membership.objects.select_for_update().get(pk=employee.membership_id)
    current = assignments.current(employee, common.today())
    title = current.position.name if current else member.job_title
    if (member.employee_number, member.job_title) != (employee.number, title):
        member.employee_number, member.job_title = employee.number, title
        member.save(update_fields=["employee_number", "job_title", "updated_at"])


def _attach(employee, membership_id) -> None:
    before = employee.membership_id
    common.apply(
        employee,
        {"membership_id": membership_id},
        action="employee.account",
        message="Ce compte est déjà lié à un autre salarié.",
        code="COMPTE_DEJA_LIE",
    )
    if before and before != membership_id:
        Membership.objects.filter(pk=before).update(employee_number="")
    feed(employee)


def link(employee_id, *, expected_version, membership_id) -> Employee:
    """Lier un compte existant ; vide : le détacher, sans toucher à ses droits."""
    with transaction.atomic():
        employee = common.open_file(employee_id, expected_version)
        leaving.refuse(employee_id)
        if membership_id is not None and membership_id != employee.membership_id:
            member = Membership.objects.filter(pk=membership_id).first()
            if member is None or member.status not in (
                Membership.Status.ACTIVE,
                Membership.Status.INVITED,
            ):
                raise Refused("Ce compte n'est pas utilisable.", code="ELEMENT_INCONNU")
        _attach(employee, membership_id)
    return employee


def invite(employee_id, *, expected_version, email) -> Employee:
    """Invitation par e-mail, sans aucun rôle : l'administrateur les donne ensuite."""
    with transaction.atomic():
        employee = common.open_file(employee_id, expected_version)
        leaving.refuse(employee_id)
        if employee.membership_id:
            raise Refused("Ce salarié a déjà un compte.", code="COMPTE_DEJA_LIE")
        member = core_accounts.invite(
            email=email, first_name=employee.first_name, last_name=employee.last_name
        )
        _attach(employee, member.pk)
        audit.record("employee.invite", employee)
    return employee
