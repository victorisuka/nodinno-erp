"""Affectations : où travaille un salarié, à quel poste, pendant quelle période."""

import datetime

from django.db import transaction

from apps.core.errors_identity import Refused
from apps.core.services import audit, modules

from ..models import Assignment, Department, ListStatus, Position
from . import common, contracts, leaving, scope

ONE_DAY = datetime.timedelta(days=1)
OVERLAP = (
    "Cette période chevauche une autre affectation : une seule principale à la fois, et une seule "
    "fois la même fonction dans un service."
)
OVERLAP_CODE = "AFFECTATION_CHEVAUCHANTE"


def pick(rows, day):
    """Celle qui décrit la personne ce jour : la principale en cours, une autre en cours, la
    prochaine, sinon la dernière."""

    def rank(row):
        started = row.starts_on <= day
        ended = row.ends_on is not None and row.ends_on < day
        if started and not ended:
            return (0, not row.is_main, -row.starts_on.toordinal())
        if not started:
            return (1, not row.is_main, row.starts_on.toordinal())
        return (2, -row.ends_on.toordinal(), not row.is_main)

    return min(rows, key=rank, default=None)


def current(employee, day):
    """Affectation en cours ce jour, ou rien."""
    row = pick(employee.assignments.select_related("position"), day)
    if row is None or row.starts_on > day or (row.ends_on and row.ends_on < day):
        return None
    return row


def writable(rights, department_id, code) -> Department:
    """Service où la personne qui saisit exerce ce droit."""
    row = scope.departments(rights, code).filter(pk=department_id, status=ListStatus.ACTIVE).first()
    if row is None:
        raise Refused("Service inconnu ou archivé.", code="ELEMENT_INCONNU")
    if modules.situation().state(row.establishment_id, "hr") != modules.State.ACTIVE:
        raise Refused(
            "Les ressources humaines ne sont pas actives dans cet établissement.",
            code="MODULE_INACTIF",
        )
    return row


def _position(position_id) -> Position:
    row = Position.objects.filter(pk=position_id, status=ListStatus.ACTIVE).first()
    if row is None:
        raise Refused("Fonction inconnue ou archivée.", code="ELEMENT_INCONNU")
    return row


def _dates(starts_on, ends_on) -> None:
    if ends_on is not None and ends_on < starts_on:
        raise Refused("La fin précède le début.", code="PERIODE_INVALIDE")


def _follow(employee) -> None:
    from . import accounts

    accounts.feed(employee)
    common.changed()


def add(
    employee,
    rights,
    *,
    department_id,
    position_id,
    starts_on,
    ends_on=None,
    is_main=True,
    seconded=False,
    code="employee.edit",
) -> Assignment:
    """Nouvelle affectation. Une nouvelle principale termine la veille celle qui était sans fin."""
    with transaction.atomic():
        employee = common.open_file(employee.pk)
        _dates(starts_on, ends_on)
        leaving.check(employee.pk, ends_on)
        department, position = writable(rights, department_id, code), _position(position_id)
        if is_main:
            open_ended = employee.assignments.filter(
                is_main=True, ends_on=None, starts_on__lt=starts_on
            ).first()
            if open_ended:
                common.apply(
                    open_ended,
                    {"ends_on": starts_on - ONE_DAY},
                    action="hr_assignment.edit",
                    message=OVERLAP,
                    code=OVERLAP_CODE,
                )
        contract, seconded = contracts.covering(
            employee, department.establishment.legal_entity_id, starts_on, ends_on, seconded
        )
        row = Assignment(
            employee=employee,
            contract=contract,
            seconded=seconded,
            establishment_id=department.establishment_id,
            department=department,
            position=position,
            starts_on=starts_on,
            ends_on=ends_on,
            is_main=is_main,
        )
        common.save(row, OVERLAP, OVERLAP_CODE)
        audit.record("hr_assignment.create", row, after=audit.snapshot(row))
        _follow(employee)
    return row


def update(pk, *, expected_version, position_id, starts_on, ends_on, is_main) -> Assignment:
    """Le service ne change pas : on termine l'affectation et on en ouvre une autre."""
    with transaction.atomic():
        row = common.locked(Assignment, pk, expected_version)
        employee = common.open_file(row.employee_id)
        _dates(starts_on, ends_on)
        leaving.check(employee.pk, ends_on)
        if position_id != row.position_id:
            _position(position_id)
        changes = {
            "position_id": position_id,
            "starts_on": starts_on,
            "ends_on": ends_on,
            "is_main": is_main,
        }
        common.apply(row, changes, action="hr_assignment.edit", message=OVERLAP, code=OVERLAP_CODE)
        _follow(employee)
    return row


def remove(pk, *, expected_version) -> None:
    """Une saisie par erreur s'efface ; la seule affectation d'un salarié se corrige."""
    with transaction.atomic():
        row = common.locked(Assignment, pk, expected_version)
        employee = common.open_file(row.employee_id)
        if not employee.assignments.exclude(pk=row.pk).exists():
            raise Refused(
                "C'est la seule affectation de ce salarié : corrigez-la.",
                code="DERNIERE_AFFECTATION",
            )
        audit.record("hr_assignment.delete", row, before=audit.snapshot(row))
        row.delete()
        _follow(employee)
