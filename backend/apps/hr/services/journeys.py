"""Arrivées et départs : tâches types, listes à suivre, qui fait quoi (8.3 à 8.5).

Une tâche revient au service RH, au chef du service ou à une personne désignée. Personne ne
coche une tâche de sa propre arrivée ou de son propre départ.
"""

import datetime

from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from apps.core.context import current
from apps.core.errors_identity import Refused
from apps.core.models import Membership
from apps.core.services import audit, notifications

from ..models import (
    DeadlineNotice,
    Employee,
    Journey,
    JourneyKind,
    JourneyStep,
    JourneyTask,
    ListStatus,
    Position,
    TaskOwner,
)
from . import assignments, common, scope

VIEW, EDIT = "employee.view", "employee.edit"
Status = Journey.Status
OPEN = (Status.ANNOUNCED, Status.RUNNING)
DAY = datetime.timedelta(days=1)
# Étapes citées par les spécifications (8.3, 8.4) : proposées, sans effet tant que personne ne
# les reprend. (tâche, responsable, jours avant ou après)
PROPOSED = {
    JourneyKind.ARRIVAL: [
        ("Contrat signé et documents reçus", TaskOwner.HR, 0),
        ("Déclarations exigées par le pays", TaskOwner.HR, 0),
        ("Code de pointage, et compte si nécessaire", TaskOwner.HR, 0),
        ("Uniforme, badge et clés remis", TaskOwner.CHIEF, 0),
        ("Formations obligatoires avant la prise de poste", TaskOwner.CHIEF, 0),
        ("Entretien avant la fin de l'essai", TaskOwner.CHIEF, 30),
    ],
    JourneyKind.DEPARTURE: [
        ("Matériel et uniformes rendus", TaskOwner.CHIEF, 0),
        ("Solde de congé et derniers éléments transmis à la paie", TaskOwner.HR, 0),
        ("Documents de fin de contrat préparés et remis", TaskOwner.HR, 0),
    ],
}


# Tâches types.


def _assignee(owner, person_id) -> Employee | None:
    """La personne désignée a un compte : elle retrouve la tâche dans « Mon espace »."""
    if owner != TaskOwner.PERSON:
        return None
    row = helpers().filter(pk=person_id).first()
    if row is None:
        raise Refused("Désignez un salarié qui a un compte actif.", code="PERSONNE_SANS_COMPTE")
    return row


def helpers():
    """Salariés à qui confier une tâche."""
    return Employee.objects.filter(
        status=ListStatus.ACTIVE, membership__status=Membership.Status.ACTIVE
    ).order_by("last_name", "first_name")


def _step(values) -> dict:
    position_id, owner = values.get("position_id"), values["owner"]
    if position_id and not Position.objects.filter(pk=position_id).exists():
        raise Refused("Fonction inconnue.", code="ELEMENT_INCONNU")
    return {
        "label": common.needed(values["label"], "Décrivez la tâche."),
        "position_id": position_id,
        "owner": owner,
        "assignee": _assignee(owner, values.get("person_id")),
        "offset_days": values.get("offset_days") or 0,
    }


def add_step(*, kind, **values) -> JourneyStep:
    with transaction.atomic():
        row = JourneyStep.objects.create(kind=kind, **_step(values))
        audit.record("journey_step.create", row, after=audit.snapshot(row))
        common.changed()
    return row


def edit_step(pk, *, expected_version, archived=False, **values) -> JourneyStep:
    """Ne change que les arrivées et les départs à venir."""
    with transaction.atomic():
        row = common.locked(JourneyStep, pk, expected_version)
        status = ListStatus.ARCHIVED if archived else ListStatus.ACTIVE
        if archived and row.status == ListStatus.ACTIVE:
            changes = {"status": status}  # Même si la personne désignée n'a plus de compte.
        else:
            changes = {**_step(values), "status": status}
        common.apply(row, changes, action="journey_step.edit", message="Tâche invalide.")
    return row


def adopt(kind) -> None:
    """Reprend les étapes proposées qui n'existent pas encore."""
    with transaction.atomic():
        known = set(JourneyStep.objects.filter(kind=kind).values_list("label", flat=True))
        for label, owner, offset in PROPOSED[kind]:
            if label not in known:
                add_step(kind=kind, label=label, owner=owner, offset_days=offset)


# Listes.


def visible(rights, code=VIEW):
    """Sans la sienne : un départ s'annonce de vive voix, pas par un écran."""
    rows = Journey.objects.filter(employee__in=scope.employees(rights, code).values("pk"))
    if rights.membership_id:
        rows = rows.exclude(employee__membership=rights.membership_id)
    return rows.select_related("employee", "closed_by")


def post(employee, day):
    """Affectation du premier ou du dernier jour."""
    rows = employee.assignments.select_related("department__manager", "establishment", "position")
    return assignments.pick(rows, day)


def chief(journey) -> Employee | None:
    """Le chef du service ; si la personne le dirige elle-même, le service RH s'en charge."""
    row = post(journey.employee, journey.day)
    manager = row and row.department.manager
    return manager if manager and manager.pk != journey.employee_id else None


def open_for(employee, kind, day, *, contract=None, **values) -> Journey:
    """Crée la liste avec les tâches types de la fonction occupée ce jour-là."""
    journey = Journey(employee=employee, kind=kind, day=day, contract=contract, **values)
    journey.save()
    held = post(employee, day)
    steps = JourneyStep.objects.filter(kind=kind, status=ListStatus.ACTIVE).filter(
        Q(position=None) | Q(position=held and held.position_id)
    )
    for step in steps.order_by("offset_days", "created_at"):
        JourneyTask.objects.create(
            journey=journey,
            label=step.label,
            owner=step.owner,
            assignee_id=step.assignee_id,
            offset_days=step.offset_days,
            due_on=day + step.offset_days * DAY,
        )
    return journey


def _reach(journey, tasks) -> dict:
    """{adhésion : nombre de tâches}, hors service RH."""
    found, leader = {}, chief(journey)
    for task in tasks:
        person = {TaskOwner.CHIEF: leader, TaskOwner.PERSON: task.assignee}.get(task.owner)
        if person and person.membership_id and person.pk != journey.employee_id:
            found[person.membership_id] = found.get(person.membership_id, 0) + 1
    return found


def tell(journey) -> None:
    """Un message par personne, quel que soit le nombre de tâches."""
    tasks = journey.tasks.filter(closed_at=None).select_related("assignee")
    for membership_id, count in _reach(journey, tasks).items():
        notifications.notify(
            membership_id,
            f"employee.tasks_{journey.kind}",
            name=str(journey.employee),
            count=count,
            day=journey.day.isoformat(),
        )


def arrive(employee_id, day, *, contract=None) -> Journey:
    with transaction.atomic():
        employee = common.open_file(employee_id)
        if employee.journeys.filter(status__in=OPEN).exists():
            raise Refused(
                "Une arrivée ou un départ est déjà en cours pour cette personne.",
                code="PARCOURS_EN_COURS",
            )
        row = open_for(employee, JourneyKind.ARRIVAL, day, contract=contract, status=Status.RUNNING)
        audit.record("journey.arrive", row, after={"day": str(day), "tasks": row.tasks.count()})
        tell(row)
        common.changed()
    return row


def on_signed(contract) -> None:
    """Premier contrat signé : l'arrivée s'ouvre seule, si l'organisation a des tâches types."""
    employee = contract.employee
    others = employee.contracts.filter(signed_on__isnull=False).exclude(pk=contract.pk)
    if others.exclude(status__in=("termine", "abandonne")).exists():
        return
    steps = JourneyStep.objects.filter(kind=JourneyKind.ARRIVAL, status=ListStatus.ACTIVE)
    if steps.exists() and not employee.journeys.filter(status__in=OPEN).exists():
        arrive(employee.pk, contract.starts_on, contract=contract)


def on_abandoned(contract) -> None:
    for row in Journey.objects.select_for_update().filter(
        contract=contract, kind=JourneyKind.ARRIVAL, status__in=OPEN
    ):
        drop(row)


def stop(rights, pk, *, expected_version) -> Journey:
    """Arrivée ouverte par erreur ou sans suite."""
    with transaction.atomic():
        row = common.locked(Journey, visible(rights, EDIT).get(pk=pk).pk, expected_version)
        _running(row)
        _may_run(rights, row)
        drop(row)
    return row


def drop(journey, action="journey.cancel") -> None:
    """Arrivée sans suite : contrat abandonné, ou départ annoncé avant sa fin."""
    _close(journey, Status.CANCELLED, action)


def _close(journey, status, action) -> None:
    changes = {
        "status": status,
        "closed_at": timezone.now(),
        "closed_by_id": current().user_id,
    }
    common.apply(journey, changes, action=action, message="Liste déjà close.")


# Tâches.


def can_do(rights, task) -> bool:
    journey = task.journey
    me = rights.membership_id
    if me is None or journey.employee.membership_id == me:
        return False
    if task.owner == TaskOwner.PERSON and task.assignee.membership_id == me:
        return True
    if task.owner == TaskOwner.CHIEF:
        leader = chief(journey)
        if leader and leader.membership_id == me:
            return True
    return can_run(rights, journey)


def can_run(rights, journey) -> bool:
    """Le service RH conduit la liste : il coche tout, ajoute et passe outre."""
    if journey.employee.membership_id and journey.employee.membership_id == rights.membership_id:
        return False
    return scope.whole(rights, EDIT).filter(pk=journey.employee_id).exists()


def _running(journey) -> None:
    if journey.status not in OPEN:
        raise Refused("Cette liste est close.", code="PARCOURS_CLOS")


def add_task(rights, pk, *, label, owner, due_on, person_id=None) -> JourneyTask:
    with transaction.atomic():
        journey = common.locked(Journey, visible(rights, EDIT).get(pk=pk).pk)
        _running(journey)
        _may_run(rights, journey)
        row = JourneyTask.objects.create(
            journey=journey,
            label=common.needed(label, "Décrivez la tâche."),
            owner=owner,
            assignee=_assignee(owner, person_id),
            due_on=due_on,
        )
        audit.record("journey.add_task", journey, after={"label": row.label})
        for membership_id in _reach(journey, [row]):
            notifications.notify(
                membership_id,
                f"employee.tasks_{journey.kind}",
                name=str(journey.employee),
                count=1,
                day=journey.day.isoformat(),
            )
        common.changed()
    return row


def _may_run(rights, journey) -> None:
    if not can_run(rights, journey):
        raise Refused(
            "Une autre personne du service RH suit cette liste.", code="APPROBATION_PROPRE"
        )


def settle(rights, pk, *, expected_version, done, waived_reason="") -> JourneyTask:
    """Fait ; pas fait, avec un motif ; ou rouvert. Appelé pour une tâche déjà visible."""
    reason = common.text(waived_reason)
    with transaction.atomic():
        journey = common.locked(Journey, JourneyTask.objects.get(pk=pk).journey_id)
        _running(journey)
        row = common.locked(JourneyTask, pk, expected_version)
        if not can_do(rights, row):
            raise Refused("Cette tâche revient à une autre personne.", code="TACHE_AUTRE_PERSONNE")
        if reason:
            _may_run(rights, journey)
        closing = done or bool(reason)
        if closing == (row.closed_at is not None):
            raise Refused("Cette tâche est déjà dans cet état.", code="TACHE_DEJA_TRAITEE")
        changes = {
            "closed_at": timezone.now() if closing else None,
            "closed_by_id": current().user_id if closing else None,
            "waived_reason": "" if done else reason,
        }
        common.apply(row, changes, action="journey.settle_task", message="Tâche invalide.")
        # Une arrivée finit d'elle-même ; un départ se termine d'un geste, car il archive.
        if journey.kind == JourneyKind.ARRIVAL and not left(journey):
            _close(journey, Status.DONE, "journey.complete")
    return row


def left(journey) -> int:
    return journey.tasks.filter(closed_at=None).count()


def of_member(membership_id) -> list[JourneyTask]:
    """Tâches confiées à cette personne, hors service RH, les plus proches d'abord."""
    rows = JourneyTask.objects.filter(closed_at=None, journey__status__in=OPEN).filter(
        Q(owner=TaskOwner.PERSON, assignee__membership=membership_id)
        | Q(
            owner=TaskOwner.CHIEF,
            journey__employee__assignments__department__manager__membership=membership_id,
        )
    )
    rows = rows.exclude(journey__employee__membership=membership_id).distinct()
    found = []
    for task in rows.select_related("journey__employee", "assignee").order_by("due_on", "pk"):
        leader = chief(task.journey) if task.owner == TaskOwner.CHIEF else task.assignee
        if leader and leader.membership_id == membership_id:
            found.append(task)
    return found


def remind() -> int:
    """Une fois, le jour où une tâche est due."""
    today, count = common.today(), 0
    rows = JourneyTask.objects.filter(
        closed_at=None, journey__status__in=OPEN, due_on__lte=today
    ).select_related("journey__employee", "assignee")
    told = DeadlineNotice.objects.filter(kind=DeadlineNotice.Kind.TASK).values("object_id")
    for task in rows.exclude(pk__in=told):
        journey = task.journey
        with transaction.atomic():
            _, new = DeadlineNotice.objects.get_or_create(
                kind=DeadlineNotice.Kind.TASK, object_id=task.pk, due_on=task.due_on, days=0
            )
            if not new:
                continue
            values = {"name": str(journey.employee), "label": task.label}
            reach = _reach(journey, [task])
            for membership_id in reach:
                notifications.notify(membership_id, "employee.task_due", **values)
            held = post(journey.employee, journey.day)
            if not reach and held:
                notifications.notify_holders(
                    EDIT, held.establishment_id, "employee.task_due", **values
                )
            count += 1
    return count
