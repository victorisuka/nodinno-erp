"""« Mon espace » : chacun lit ce qui est gardé sur lui, sans permission particulière (10.1).

Toute lecture part du dossier lié au compte : aucun identifiant de salarié n'est reçu.
"""

from django.utils import timezone

from apps.core.services import modules

from ..models import (
    Assignment,
    ContractVersion,
    Employee,
    EmployeeDocument,
    Schedule,
    ScheduleNotice,
    Shift,
)
from . import common, contracts, planning, scope


def active(writing=False) -> bool:
    """Le module est ouvert dans au moins un établissement ; en lecture seule, on lit encore."""
    states = (modules.State.ACTIVE,) if writing else modules.LIVE
    situation = modules.situation()
    return any(situation.state(pk, "hr") in states for pk in situation.places)


def file_of(membership_id) -> Employee | None:
    if membership_id is None:
        return None
    return Employee.objects.filter(membership_id=membership_id).first()


def shifts(employee):
    """Créneaux publiés en vigueur ; un brouillon ne se voit jamais ici."""
    rows = Shift.objects.filter(employee=employee, in_force=True)
    return rows.select_related("position", "schedule__department__establishment").order_by(
        "starts_at"
    )


def coming(employee, count=5):
    return list(shifts(employee).filter(ends_at__gt=timezone.now())[:count])


def to_confirm(employee):
    rows = ScheduleNotice.objects.filter(
        employee=employee,
        late=True,
        seen_at=None,
        schedule__week__gte=planning.monday(common.today()),
    )
    order = ("schedule__week", "schedule__department")
    latest = rows.order_by(*order, "-schedule__number").distinct(*order)
    return latest.select_related("schedule__department")


def confirm(employee, pk) -> None:
    """Confirmer la dernière version confirme aussi les précédentes de cette semaine."""
    notice = ScheduleNotice.objects.select_related("schedule").get(pk=pk, employee=employee)
    ScheduleNotice.objects.filter(
        employee=employee,
        seen_at=None,
        schedule__department=notice.schedule.department_id,
        schedule__week=notice.schedule.week,
    ).update(seen_at=timezone.now())
    common.changed()


def teams(employee, week):
    """Plannings publiés des services où la personne est affectée cette semaine-là."""
    last = week + 6 * planning.DAY
    mine = scope.live(Assignment.objects.filter(employee=employee), week).filter(
        starts_on__lte=last
    )
    return (
        Schedule.objects.filter(
            week=week, status=Schedule.Status.PUBLISHED, department__in=mine.values("department")
        )
        .select_related("department__establishment")
        .order_by("department__name")
    )


def signed_contracts(employee):
    rows = employee.contracts.filter(signed_on__isnull=False).exclude(
        status=contracts.Status.ABANDONED
    )
    return rows.select_related("legal_entity").prefetch_related("versions__position")


def terms(employee, pk) -> ContractVersion:
    """Conditions signées d'un de ses contrats."""
    return ContractVersion.objects.select_related("contract", "file").get(
        pk=pk, contract__in=signed_contracts(employee).values("pk"), signed_on__isnull=False
    )


def documents(employee):
    return EmployeeDocument.objects.filter(employee=employee).order_by("category", "-created_at")
