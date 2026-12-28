"""Publication d'un planning : versions, personnes prévenues, changements tardifs (4.4)."""

import datetime

from django.db import IntegrityError, transaction
from django.db.models import Max, Q
from django.utils import timezone

from apps.core.context import current
from apps.core.errors_identity import Refused
from apps.core.models import Membership
from apps.core.services import audit, domain_events, notifications, parameters

from ..models import Department, Employee, Schedule, ScheduleNotice, Shift
from . import common, planning
from .planning_checks import ALERT, BLOCK, review

Status = Schedule.Status
LATE = "hr.late_change_hours"
OVERLAP = "Un créneau chevauche celui d'un autre planning, publié entre-temps."


def _by_person(schedule) -> dict:
    """Ce qui compte pour chacun : jour, heures, pause et fonction. Rien : à pourvoir."""
    found = {}
    for s in schedule.shifts.all() if schedule else ():
        key = (s.starts_at, s.ends_at, s.break_minutes, s.position_id)
        found.setdefault(s.employee_id, []).append(key)
    return {who: sorted(rows, key=str) for who, rows in found.items()}


def _late(before, after, now, limit) -> bool:
    """Un créneau ajouté, retiré ou déplacé commence avant le délai, et n'est pas déjà passé."""
    moved = set(before) ^ set(after)
    return any(ends > now and starts < limit for starts, ends, *_ in moved)


def publish(rights, pk, *, expected_version, override_reason="") -> Schedule:
    """Remplace la version en vigueur. Une alerte passée outre garde son auteur et son motif."""
    with transaction.atomic():
        # Service, planning, puis salariés : toujours dans cet ordre, aussi pour une absence.
        list(
            Department.objects.select_for_update()
            .filter(pk__in=Schedule.objects.filter(pk=pk).values("department_id"))
            .values_list("pk")
        )
        row = planning._draft(rights, pk, planning.PUBLISH)
        if row.version != expected_version:
            raise common.VersionConflict
        old = (
            Schedule.objects.select_for_update()
            .filter(department=row.department, week=row.week, status=Status.PUBLISHED)
            .first()
        )
        before, after = _by_person(old), _by_person(row)
        if before == after:
            raise Refused(
                "Rien n'a changé depuis la version publiée." if old else "Ce planning est vide.",
                code="PLANNING_INCHANGE",
            )
        # Toujours dans le même ordre : deux publications s'attendent, sans se bloquer. Les
        # contrôles lisent ensuite ce que l'autre vient de publier.
        people = Employee.objects.filter(pk__in={*before, *after} - {None}).order_by("pk")
        list(people.select_for_update(no_key=True).values_list("pk"))
        issues = review(row)
        blocking = next((i for i in issues if i["level"] == BLOCK), None)
        if blocking:
            raise Refused(blocking["message"], code=blocking["code"])
        alerts, reason = [i for i in issues if i["level"] == ALERT], common.text(override_reason)
        if alerts:
            place = row.department.establishment_id
            if not rights.has(planning.OVERRIDE, place):
                raise Refused(
                    "Ces alertes demandent une personne qui peut passer outre.",
                    code="ALERTE_SANS_DROIT",
                )
            if not reason:
                raise Refused(alerts[0]["message"], code=alerts[0]["code"])
        codes = sorted({i["code"] for i in alerts})
        _enforce(row, old, codes, reason if codes else "")
        _tell(row, before, after, first=old is None)
        common.changed()
    return row


def _enforce(row, old, codes, reason) -> None:
    """La version entre en vigueur ; la précédente reste lisible."""
    if old:
        old.shifts.update(in_force=False)
        old.status = Status.REPLACED
        old.save()
    try:
        with transaction.atomic():
            row.shifts.update(in_force=True)
    except IntegrityError:
        raise Refused(OVERLAP, code="CRENEAU_CHEVAUCHANT") from None
    row.status, row.published_at = Status.PUBLISHED, timezone.now()
    row.published_by_id = current().user_id
    row.override_codes, row.override_reason = codes, reason
    row.version += 1
    row.save()
    audit.record(
        "schedule.publish",
        row,
        after={
            "week": str(row.week),
            "number": row.number,
            "override_codes": codes,
            "override_reason": reason,
        },
    )
    domain_events.publish(
        "hr.schedule_published",
        {
            "department_id": str(row.department_id),
            "establishment_id": str(row.department.establishment_id),
            "week": row.week.isoformat(),
            "number": row.number,
        },
        producer="hr",
    )


# Absence approuvée : les créneaux deviennent « à pourvoir » (RG-PLN-07).


def _held(employee_id, first, last):
    """Créneaux d'une personne pendant son absence, dans un brouillon ou une version en vigueur."""
    return Shift.objects.filter(
        employee=employee_id, work_date__range=(max(first, common.today()), last)
    ).exclude(schedule__status=Status.REPLACED)


def lock_departments(employee_id, first, last, *more) -> None:
    """À appeler avant de verrouiller le salarié : même ordre qu'une publication."""
    rows = _held(employee_id, first, last).values("schedule__department_id")
    list(
        Department.objects.select_for_update()
        .filter(Q(pk__in=rows) | Q(pk__in=more))
        .order_by("pk")
        .values_list("pk")
    )


def _copy(shifts, schedule, change) -> None:
    for shift in shifts:
        change(shift)
        shift.pk, shift._state.adding = None, True
        shift.schedule, shift.in_force = schedule, False
        shift.save()


def revise(old, change, check=None) -> Schedule:
    """Nouvelle version d'un planning publié, publiée aussitôt, où `change` a corrigé des créneaux.
    Un brouillon en cours est gardé, avec le même changement. `check(nouvelle, ancienne)` passe
    avant l'entrée en vigueur ; elle peut rendre les alertes passées outre et leur motif."""
    rows = Schedule.objects.filter(department=old.department_id, week=old.week)
    rows = rows.select_for_update(of=("self",))
    old = rows.select_related("department__establishment").get(pk=old.pk)
    draft = rows.filter(status=Status.DRAFT).first()
    kept = list(draft.shifts.all()) if draft else []
    known = Schedule.objects.filter(department=old.department_id, week=old.week)
    number = known.aggregate(last=Max("number"))["last"] + 1
    if draft:
        # Un seul brouillon par semaine : il laisse sa place, puis revient après.
        row = draft
        row.department = old.department  # Déjà lu, avec son établissement.
        row.shifts.all().delete()
    else:
        row = Schedule.objects.create(department=old.department, week=old.week, number=number)
    _copy(old.shifts.all(), row, change)
    overridden = check(row, old) if check else None
    _enforce(row, old, *(overridden or (old.override_codes, old.override_reason)))
    if draft:
        again = Schedule.objects.create(department=old.department, week=old.week, number=number)
        _copy(kept, again, change)
    return row


def release(employee_id, first, last) -> int:
    """Libère les créneaux. Un planning publié reçoit une nouvelle version, publiée aussitôt : elle
    retire seulement une personne, donc rien n'est à contrôler. Un brouillon en cours est gardé."""
    freed = set(_held(employee_id, first, last).values_list("pk", flat=True))
    pairs = set(
        Schedule.objects.filter(shifts__in=freed).values_list("department_id", "week").distinct()
    )

    def free(shift):
        if shift.pk in freed:
            shift.employee, shift.borrowed, shift.agreed_by = None, False, None

    for department_id, week in sorted(pairs, key=str):
        rows = Schedule.objects.select_for_update().filter(department=department_id, week=week)
        draft = rows.filter(status=Status.DRAFT).first()
        old = rows.filter(status=Status.PUBLISHED).select_related("department").first()
        count = old.shifts.filter(pk__in=freed).count() if old else 0
        if count:
            revise(old, free)
        elif draft:
            count = draft.shifts.filter(pk__in=freed).update(
                employee=None, borrowed=False, agreed_by=None
            )
            planning.touch(draft)
        manager = (old or draft).department.manager
        if count and manager and manager.membership_id and manager.pk != employee_id:
            notifications.notify(
                manager.membership_id,
                "employee.shifts_freed",
                count=count,
                department=(old or draft).department.name,
                week=week.isoformat(),
            )
    if freed:
        common.changed()
    return len(freed)


def _tell(row, before, after, *, first) -> None:
    """Prévient ceux dont le planning change ; tardif, ils devront confirmer."""
    now = timezone.now()
    hours = parameters.get(LATE, row.department.establishment_id)
    limit = now + datetime.timedelta(hours=hours)
    touched = {
        who for who in {*before, *after} - {None} if before.get(who, []) != after.get(who, [])
    }
    people = Employee.objects.filter(pk__in=touched)
    active = set(
        Membership.objects.filter(
            pk__in=people.values("membership_id"), status=Membership.Status.ACTIVE
        ).values_list("pk", flat=True)
    )
    for person in people:
        late = _late(before.get(person.pk, []), after.get(person.pk, []), now, limit)
        ScheduleNotice.objects.create(schedule=row, employee=person, late=late)
        if person.membership_id in active:
            kind = "late" if late else "published" if first else "changed"
            notifications.notify(
                person.membership_id,
                f"employee.schedule_{kind}",
                department=row.department.name,
                week=row.week.isoformat(),
            )


def unseen(department, week):
    """Changements tardifs non confirmés : une ligne par personne, même après deux versions."""
    rows = ScheduleNotice.objects.filter(
        schedule__department=department, schedule__week=week, late=True, seen_at=None
    )
    latest = rows.order_by("employee", "-schedule__number").distinct("employee")
    return latest.select_related("employee")
