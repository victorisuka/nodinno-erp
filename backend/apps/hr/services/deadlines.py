"""Échéances : fins d'essai, termes, permis et pièces qui expirent, contrats à compléter (14.1)."""

import datetime

from django.db import transaction

from apps.core.services import domain_events, modules, notifications, parameters

from ..models import (
    Certificate,
    Contract,
    DeadlineNotice,
    Employee,
    EmployeeDocument,
    ListStatus,
)
from . import assignments, common, contracts, scope, trainings

Kind = DeadlineNotice.Kind
SETTINGS = ("hr.alert_first_days", "hr.alert_second_days", "hr.alert_last_days")
UNSIGNED, NONE = "version_signee", "sans_contrat"
KINDS = [
    Kind.TRIAL.value,
    Kind.TERM.value,
    Kind.DOCUMENT.value,
    Kind.CERTIFICATE.value,
    UNSIGNED,
    NONE,
]


def steps(establishment_id) -> list[int]:
    """Jours d'avance, du plus proche au plus lointain."""
    return sorted({parameters.get(key, establishment_id) for key in SETTINGS})


def _item(kind, row, employee, due_on, today, **more) -> dict:
    return {
        "kind": kind,
        "object_id": row.pk,
        "employee_id": employee.pk,
        "employee": str(employee),
        "contract_id": None,
        "category": "",
        "label": "",
        "due_on": due_on,
        "days": (due_on - today).days if due_on else None,
        **more,
    }


def dated(rows, employees, today, horizon) -> list[dict]:
    """Ce qui arrive à échéance d'ici là ; une pièce déjà expirée reste tant qu'elle compte."""
    end, found = today + datetime.timedelta(days=horizon), []
    signed = rows.filter(signed_on__isnull=False).exclude(
        status__in=(Contract.Status.ENDED, Contract.Status.ABANDONED)
    )
    for row in signed.select_related("employee"):
        last = contracts.last_day(row)
        more = {"contract_id": row.pk}
        if row.trial_ends_on and today <= row.trial_ends_on <= end:
            found.append(_item(Kind.TRIAL, row, row.employee, row.trial_ends_on, today, **more))
        if last and last <= end:
            found.append(_item(Kind.TERM, row, row.employee, last, today, **more))
    papers = EmployeeDocument.objects.filter(
        employee__in=employees.filter(status=ListStatus.ACTIVE).values("pk"),
    )
    newest = {}
    for row in papers.select_related("employee").order_by("created_at"):
        if row.category == EmployeeDocument.Category.OTHER:
            key = row.pk
        else:
            key = (row.employee_id, row.category)
        known = newest.get(key)
        # Une pièce renouvelée remplace l'ancienne, qui reste au dossier sans alerter.
        if known is None or row.expires_on is None or _later(row, known):
            newest[key] = row
    for row in newest.values():
        if row.expires_on and row.expires_on <= end:
            found.append(
                _item(
                    Kind.DOCUMENT, row, row.employee, row.expires_on, today, category=row.category
                )
            )
    return found + _certificates(employees, today, end)


def _certificates(employees, today, end) -> list[dict]:
    """Le certificat le plus récent de chaque formation. Expiré, il ne reste signalé que si le
    poste du moment l'exige encore."""
    held = Certificate.objects.filter(
        employee__in=employees.filter(status=ListStatus.ACTIVE).values("pk"),
        training__status=ListStatus.ACTIVE,
        withdrawn_reason="",
    ).select_related("employee", "training")
    found, needs = [], trainings.Needs()
    for row in trainings.newest(held):
        if row.expires_on is None or row.expires_on > end:
            continue
        if row.expires_on < today:
            post = assignments.current(row.employee, today)
            if post is None or row.training not in needs.of(post.position_id, post.department_id):
                continue
        label = row.training.name
        found.append(_item(Kind.CERTIFICATE, row, row.employee, row.expires_on, today, label=label))
    return found


def _later(row, known) -> bool:
    return known.expires_on is not None and row.expires_on > known.expires_on


def _incomplete(rows, employees, today) -> list[dict]:
    """Contrat signé sans son fichier ; personne qui travaille sans contrat en cours."""
    found = []
    running = rows.filter(signed_on__isnull=False).exclude(status=Contract.Status.ABANDONED)
    for row in running.exclude(status=Contract.Status.ENDED).select_related("employee"):
        if row.versions.filter(signed_on__isnull=False, file=None).exists():
            found.append(_item(UNSIGNED, row, row.employee, None, today, contract_id=row.pk))
    working = scope.live(assignments.Assignment.objects.all(), today).filter(starts_on__lte=today)
    covered = Contract.objects.filter(status__in=contracts.RUNNING).values("employee_id")
    people = employees.filter(status=ListStatus.ACTIVE, pk__in=working.values("employee_id"))
    for employee in people.exclude(pk__in=covered):
        found.append(_item(NONE, employee, employee, None, today))
    return found


def listing(rights, establishment_id) -> list[dict]:
    """Écran E219 : les échéances datées d'abord, puis ce qui manque."""
    today = common.today()
    rows = contracts.visible(rights)
    people = scope.employees(rights, contracts.VIEW)
    found = dated(rows, people, today, steps(establishment_id)[-1])
    found.sort(key=lambda item: (item["due_on"], item["employee"]))
    return found + sorted(_incomplete(rows, people, today), key=lambda item: item["employee"])


def _place(employee, today):
    row = assignments.pick(employee.assignments.all(), today)
    return row.establishment_id if row else None


def warn() -> int:
    """Une alerte par palier franchi, une fois, aux responsables RH du lieu de travail."""
    today, count = common.today(), 0
    situation = modules.situation(fresh=True)
    levels = {
        pk: steps(pk)
        for pk in modules.Establishment.objects.values_list("pk", flat=True)
        if situation.state(pk, "hr") == modules.State.ACTIVE
    }
    if not levels:
        return 0
    horizon = max(days[-1] for days in levels.values())
    everyone = Employee.objects.all()
    places = {}
    for item in dated(Contract.objects.all(), everyone, today, horizon):
        pk = item["employee_id"]
        if pk not in places:
            places[pk] = _place(everyone.get(pk=pk), today)
        place, left = places[pk], item["days"]
        level = next((d for d in levels.get(place, ()) if 0 <= left <= d), None)
        if level is None:
            continue
        with transaction.atomic():
            _, new = DeadlineNotice.objects.get_or_create(
                kind=item["kind"], object_id=item["object_id"], due_on=item["due_on"], days=level
            )
            if new and item["kind"] == Kind.CERTIFICATE:
                _tell_certificate(item, everyone.get(pk=pk), place, today)
            elif new:
                notifications.notify_holders(
                    contracts.VIEW,
                    place,
                    f"employee.deadline_{item['kind']}",
                    name=item["employee"],
                    day=item["due_on"].isoformat(),
                )
            count += new
    return count


def _tell_certificate(item, employee, place, today) -> None:
    """Au salarié, à son chef et au responsable RH (8.1), une fois chacun."""
    post = assignments.pick(employee.assignments.select_related("department__manager"), today)
    chief = post and post.department.manager
    people = {m.pk for m in notifications.holders(trainings.MANAGE, place)}
    people |= {employee.membership_id, chief and chief.membership_id} - {None}
    for membership_id in people:
        notifications.notify(
            membership_id,
            "employee.deadline_certification",
            name=item["employee"],
            label=item["label"],
            day=item["due_on"].isoformat(),
        )
    domain_events.publish(
        "hr.certificate_expiring",
        {
            "employee_id": str(employee.pk),
            "certificate_id": str(item["object_id"]),
            "training": item["label"],
            "expires_on": item["due_on"].isoformat(),
        },
        producer="hr",
    )
