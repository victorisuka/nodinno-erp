"""Services et fonctions (écran E232). Aucun n'est fourni : chaque hôtel a les siens."""

from django.db import transaction

from apps.core.errors_identity import Refused
from apps.core.services import audit

from ..models import Assignment, Department, Employee, ListStatus, Position
from . import common, scope

DEPARTMENT = "Un service actif de cet établissement porte déjà ce nom."
POSITION = "Une fonction active porte déjà ce nom."


def candidates(establishment_id):
    """Salariés qui travaillent dans cet établissement : l'un d'eux peut diriger un service."""
    rows = scope.live(Assignment.objects.filter(establishment_id=establishment_id), common.today())
    return Employee.objects.filter(
        pk__in=rows.values("employee_id"), status=ListStatus.ACTIVE
    ).order_by("last_name", "first_name", "number")


def _manager(establishment_id, employee_id):
    if employee_id is None:
        return None
    found = candidates(establishment_id).filter(pk=employee_id).first()
    if found is None:
        raise Refused(
            "Le chef du service doit travailler dans cet établissement.", code="CHEF_INVALIDE"
        )
    return found.pk


def create_department(establishment_id, *, name, manager_id=None) -> Department:
    with transaction.atomic():
        row = Department(
            establishment_id=establishment_id,
            name=common.needed(name, "Donnez un nom au service."),
            manager_id=_manager(establishment_id, manager_id),
        )
        common.save(row, DEPARTMENT)
        audit.record("hr_department.create", row, after=audit.snapshot(row))
        common.changed()
    return row


def update_department(pk, *, expected_version, name, manager_id=None) -> Department:
    with transaction.atomic():
        row = common.locked(Department, pk, expected_version)
        if manager_id != row.manager_id:
            manager_id = _manager(row.establishment_id, manager_id)
        changes = {
            "name": common.needed(name, "Donnez un nom au service."),
            "manager_id": manager_id,
        }
        common.apply(row, changes, action="hr_department.edit", message=DEPARTMENT)
    return row


def _archive(model, pk, expected_version, archived, field, action, duplicate):
    with transaction.atomic():
        row = common.locked(model, pk, expected_version)
        used = scope.live(Assignment.objects.filter(**{field: row}), common.today())
        if archived and used.exists():
            raise Refused(
                f"Des salariés sont encore affectés à « {row} ».", code="AFFECTATION_EN_COURS"
            )
        status = ListStatus.ARCHIVED if archived else ListStatus.ACTIVE
        common.apply(row, {"status": status}, action=action, message=duplicate)
    return row


def archive_department(pk, *, expected_version, archived) -> Department:
    return _archive(
        Department,
        pk,
        expected_version,
        archived,
        "department",
        "hr_department.archive" if archived else "hr_department.reactivate",
        DEPARTMENT,
    )


def create_position(*, name, category="") -> Position:
    with transaction.atomic():
        row = Position(
            name=common.needed(name, "Donnez un nom à la fonction."),
            category=common.text(category),
        )
        common.save(row, POSITION)
        audit.record("hr_position.create", row, after=audit.snapshot(row))
        common.changed()
    return row


def update_position(pk, *, expected_version, name, category="") -> Position:
    from . import accounts

    with transaction.atomic():
        row = common.locked(Position, pk, expected_version)
        changes = {
            "name": common.needed(name, "Donnez un nom à la fonction."),
            "category": common.text(category),
        }
        renamed = changes["name"] != row.name
        common.apply(row, changes, action="hr_position.edit", message=POSITION)
        if renamed:
            held = Assignment.objects.filter(position=row).values("employee_id")
            for employee in Employee.objects.filter(pk__in=held).exclude(membership=None):
                accounts.feed(employee)
    return row


def archive_position(pk, *, expected_version, archived) -> Position:
    return _archive(
        Position,
        pk,
        expected_version,
        archived,
        "position",
        "hr_position.archive" if archived else "hr_position.reactivate",
        POSITION,
    )
