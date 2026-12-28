"""Feuilles de temps : corriger, décider, valider, contester (5.2, 5.6 et 11.3).

Personne ne corrige ni ne valide ses propres heures (RG-PTG-03). Le salarié est prévenu de ce qui
change et peut le contester ; au second désaccord, une personne qui voit tout l'établissement
tranche.
"""

import datetime
import uuid

from django.db import transaction
from django.utils import timezone

from apps.core.context import current
from apps.core.errors_identity import Refused
from apps.core.models import Membership
from apps.core.services import audit, modules, notifications
from apps.core.services.legal_entities import VersionConflict

from ..models import (
    ClockTerminal,
    DeadlineNotice,
    Department,
    Employee,
    ListStatus,
    Shift,
    TimeEntry,
    TimesheetDay,
)
from . import assignments, attendance, common, hours, payroll_locks, planning, scope

CORRECT, VALIDATE = "time_entry.create_manual", "timesheet.validate"
Status, Kind = TimesheetDay.Status, TimeEntry.Kind
DAY = datetime.timedelta(days=1)
NO_SHOW_AFTER = datetime.timedelta(minutes=15)
NO_EXIT_AFTER = datetime.timedelta(hours=2)
SHEETS_HOUR = 8  # Le rappel du lundi n'arrive pas la nuit.
OWN = "Personne ne corrige ni ne valide ses propres heures."


# Droits.


def is_own(rights, employee) -> bool:
    return employee.membership_id is not None and employee.membership_id == rights.membership_id


def departments(rights, code=VALIDATE):
    return scope.departments(rights, code).filter(status=ListStatus.ACTIVE)


def is_wide(rights, department) -> bool:
    places = scope.wide(rights, VALIDATE)
    return places == scope.EVERYWHERE or department.establishment_id in places


def answerers(establishment_id) -> set:
    """Membres qui répondent pour tout l'établissement."""
    everyone = {m.pk for m in notifications.holders(scope.VIEW_ALL, establishment_id)}
    return {m.pk for m in notifications.holders(VALIDATE, establishment_id)} & everyone


def tell_chief(department, employee, kind, **params) -> None:
    """Le chef du service ; à défaut, ou s'il s'agit de lui, ceux qui voient tout."""
    chief = department.manager
    if chief and chief.membership_id and chief.pk != employee.pk:
        told = {chief.membership_id}
    else:
        told = answerers(department.establishment_id) - {employee.membership_id}
    for member in told:
        notifications.notify(member, f"employee.{kind}", **params)


def _tell(employee, kind, day) -> None:
    if employee.membership_id is None:
        return
    active = Membership.objects.filter(pk=employee.membership_id, status=Membership.Status.ACTIVE)
    if active.exists():
        notifications.notify(employee.membership_id, f"employee.{kind}", day=day.isoformat())


# Accès à une journée.


def _sheet(rights, code, *, employee_id, department_id, day, optional=False):
    """Journée verrouillée, dans un service où la personne a ce droit ; jamais la sienne."""
    department = scope.departments(rights, code).filter(pk=department_id).first()
    if department is None:
        raise Department.DoesNotExist
    assignments.writable(rights, department_id, code)
    entity = planning.employer(employee_id, department, day)
    payroll_locks.guard(rights, department.establishment_id, entity, day)
    employee = Employee.objects.select_for_update(no_key=True).get(pk=employee_id)
    sheet = attendance.find(employee_id, department_id, day)
    if sheet is None:
        assigned = scope.live(employee.assignments.filter(department=department), day)
        if not optional or not assigned.filter(starts_on__lte=day).exists():
            raise Employee.DoesNotExist
    if is_own(rights, employee):
        raise Refused(OWN, code="AUTO_VALIDATION_INTERDITE")
    row = sheet and sheet.row
    if row and row.status == Status.DISPUTED and row.dispute_round > 1:
        if not is_wide(rights, department):
            raise Refused(
                "Après un second désaccord, le service RH tranche.", code="SECOND_ACCORD_REQUIS"
            )
    return department, employee, sheet


def _row(sheet) -> TimesheetDay:
    if sheet.row:
        return common.locked(TimesheetDay, sheet.row.pk)
    row, _ = TimesheetDay.objects.get_or_create(
        employee=sheet.employee, department=sheet.department, work_date=sheet.day
    )
    return row


def _reopen(row) -> None:
    row.status, row.figures = Status.OPEN, {}
    row.validated_by, row.validated_at = None, None


def follow(entry, corrected=None) -> None:
    """Un pointage arrivé après coup rouvre la journée validée qu'il touche. `corrected` : la
    journée (service, jour) que le chef corrige, même s'il en écarte un pointage."""
    day = entry.at.date()
    rows = TimesheetDay.objects.filter(
        employee=entry.employee_id, work_date__range=(day - DAY, day + DAY)
    ).exclude(status=Status.OPEN)
    if not rows.exists():
        return
    touched = {
        (s.department.pk, s.day)
        for s in attendance.read([entry.employee_id], day - DAY, day + DAY)
        if any(e.pk == entry.pk for e in s.entries)
    } | {corrected}
    for row in rows.select_related("department__manager", "employee"):
        if (row.department_id, row.work_date) not in touched:
            continue
        _reopen(row)
        row.version += 1
        row.save()
        audit.record("timesheet.reopen", row, after={"entry": str(entry.pk)})
        if corrected is None:
            tell_chief(
                row.department,
                row.employee,
                "day_reopened",
                name=str(row.employee),
                day=row.work_date.isoformat(),
            )
        hours.settle(row.employee_id, row.work_date)


# Corriger.


def correct(rights, *, employee_id, department_id, day, kind, reason, at=None, replaces_id=None):
    """Ajoute un pointage oublié, en remplace un ou l'écarte ; l'original reste affiché."""
    reason = common.needed(reason, "Dites pourquoi en quelques mots.", "MOTIF_REQUIS")
    with transaction.atomic():
        department, employee, sheet = _sheet(
            rights,
            CORRECT,
            employee_id=employee_id,
            department_id=department_id,
            day=day,
            optional=True,
        )
        old = None
        if replaces_id:
            old = next((e for e in sheet.entries if e.pk == replaces_id), None) if sheet else None
            if old is None:
                raise TimeEntry.DoesNotExist
        if kind == Kind.CANCEL:
            if old is None:
                raise Refused("Choisissez le pointage à écarter.", code="POINTAGE_INCONNU")
            at = old.at
        entry = _manual(employee, department, day, kind=kind, at=at, reason=reason, replaces=old)
        audit.record(
            "time_entry.correct",
            entry,
            before=old and {"kind": old.kind, "at": old.at.isoformat()},
            after={"kind": kind, "at": entry.at.isoformat(), "reason": reason},
        )
        # Le motif d'une décision valait pour les anciennes heures : le chef décide de nouveau.
        _forget(employee, department, day)
        _tell(employee, "hours_corrected", day)
        common.changed()
    return entry


def _manual(employee, department, day, *, kind, at, reason, replaces=None) -> TimeEntry:
    if at is None:
        raise Refused("Indiquez l'heure.", code="HEURE_REQUISE")
    now = timezone.now()
    if at > now:
        raise Refused("Cette heure n'est pas encore passée.", code="DATE_INVALIDE")
    local = at.astimezone(planning.zone(department.establishment)).date()
    if not day <= local <= day + DAY:
        raise Refused("Cette heure n'appartient pas à cette journée.", code="DATE_INVALIDE")
    entry = TimeEntry.objects.create(
        employee=employee,
        establishment_id=department.establishment_id,
        kind=kind,
        method=TimeEntry.Method.MANUAL,
        at=at,
        received_at=now,
        replaces=replaces,
        reason=reason,
        created_by_id=current().user_id,
        idempotency_key=uuid.uuid4(),
    )
    follow(entry, (department.pk, day))
    return entry


def _forget(employee, department, day) -> None:
    row = (
        TimesheetDay.objects.select_for_update()
        .filter(employee=employee, department=department, work_date=day)
        .first()
    )
    if row and (row.early_ok, row.extra_ok) != (None, None):
        row.early_ok = row.extra_ok = None
        row.note = row.note if row.break_minutes is not None else ""
        row.version += 1
        row.save()


def as_planned(rights, *, employee_id, department_id, day, reason) -> None:
    """Liste de présence : la personne était là aux heures prévues, sans avoir pointé."""
    reason = common.needed(reason, "Dites pourquoi en quelques mots.", "MOTIF_REQUIS")
    with transaction.atomic():
        department, employee, sheet = _sheet(
            rights, CORRECT, employee_id=employee_id, department_id=department_id, day=day
        )
        if sheet.entries or not sheet.shifts:
            raise Refused(
                "Cette personne a déjà pointé, ou n'était pas prévue : corrigez ligne par ligne.",
                code="POINTAGE_EXISTANT",
            )
        if any(s.ends_at > timezone.now() for s in sheet.shifts):
            raise Refused("Ce créneau n'est pas terminé.", code="JOURNEE_EN_COURS")
        for shift in sheet.shifts:
            for kind, at in ((Kind.ARRIVAL, shift.starts_at), (Kind.DEPARTURE, shift.ends_at)):
                entry = _manual(employee, department, day, kind=kind, at=at, reason=reason)
                audit.record(
                    "time_entry.correct",
                    entry,
                    after={"kind": kind, "at": at.isoformat(), "reason": reason},
                )
        _tell(employee, "hours_corrected", day)
        common.changed()


# Décider et valider.


def decide(
    rights,
    *,
    employee_id,
    department_id,
    day,
    early_ok=None,
    extra_ok=None,
    break_minutes=None,
    note="",
) -> TimesheetDay:
    """Compter ou non les heures hors du créneau, et la pause réelle. La réponse reste visible."""
    note = common.text(note)
    if not note and (extra_ok is False or break_minutes is not None):
        raise Refused("Dites pourquoi en quelques mots.", code="MOTIF_REQUIS")
    with transaction.atomic():
        _, employee, sheet = _sheet(
            rights, VALIDATE, employee_id=employee_id, department_id=department_id, day=day
        )
        row = _row(sheet)
        before = _trace(row)
        _reopen(row)
        row.early_ok, row.extra_ok = early_ok, extra_ok
        row.break_minutes, row.note = break_minutes, note
        row.version += 1
        row.save()
        audit.record("timesheet.decide", row, before=before, after=_trace(row))
        hours.settle(employee.pk, day)
        if (extra_ok is False or break_minutes is not None) and before != _trace(row):
            _tell(employee, "hours_corrected", day)
        common.changed()
    return row


def _trace(row) -> dict:
    fields = ("status", "early_ok", "extra_ok", "break_minutes", "note")
    return {field: getattr(row, field) for field in fields}


def _ready(sheet) -> None:
    who = f"{sheet.employee}, {sheet.day:%d/%m/%Y}"
    if sheet.status == Status.VALIDATED:
        raise Refused(f"{who} : journée déjà validée.", code="JOURNEE_VALIDEE")
    if not sheet.over:
        raise Refused(f"{who} : la journée n'est pas terminée.", code="JOURNEE_EN_COURS")
    if attendance.INCOMPLETE & set(sheet.figures["codes"]):
        raise Refused(
            f"{who} : un pointage manque. Ajoutez-le ; aucune heure n'est inventée.",
            code="POINTAGE_INCOMPLET",
        )
    if sheet.undecided:
        raise Refused(
            f"{who} : dites si les heures hors du créneau comptent.", code="DECISION_ATTENDUE"
        )


def validate(rights, rows) -> int:
    """Une ou plusieurs journées, toutes ou aucune. `worked` : les minutes que l'écran montrait."""
    with transaction.atomic():
        for key in sorted(rows, key=lambda r: (str(r["employee_id"]), r["day"])):
            department, employee, sheet = _sheet(
                rights,
                VALIDATE,
                employee_id=key["employee_id"],
                department_id=key["department_id"],
                day=key["day"],
            )
            if sheet.status == Status.DISPUTED:
                raise Refused(
                    "Cette journée est contestée : répondez d'abord.", code="JOURNEE_CONTESTEE"
                )
            _ready(sheet)
            if sheet.figures["worked"] != key["worked"]:
                raise VersionConflict
            row = _row(sheet)
            row.status, row.figures = Status.VALIDATED, sheet.figures
            row.contract = planning.contract_of(
                planning.People([employee.pk], key["day"], key["day"]),
                employee.pk,
                department,
                key["day"],
            )
            row.validated_by_id, row.validated_at = current().user_id, timezone.now()
            if row.dispute_note and not row.answer:
                row.answered_by_id = current().user_id
                _tell(employee, "dispute_corrected", key["day"])
            row.version += 1
            row.save()
            audit.record(
                "timesheet.validate",
                row,
                after={"worked": sheet.figures["worked"], "codes": sheet.figures["codes"]},
            )
            hours.settle(employee.pk, key["day"])
        common.changed()
    return len(rows)


def mark_rest(rights, *, employee_id, department_id, day, value, note="") -> None:
    """Dire si une journée validée était le jour de repos ; vide : l'ERP le déduit de nouveau."""
    note = common.text(note)
    if value is not None and not note:
        raise Refused("Dites pourquoi en quelques mots.", code="MOTIF_REQUIS")
    with transaction.atomic():
        _, employee, sheet = _sheet(
            rights, VALIDATE, employee_id=employee_id, department_id=department_id, day=day
        )
        if sheet.status != Status.VALIDATED:
            raise Refused("Validez d'abord cette journée.", code="JOURNEE_NON_VALIDEE")
        row = _row(sheet)
        before = {"rest_day": row.rest_day, "note": row.rest_note}
        row.rest_day, row.rest_note = value, note if value is not None else ""
        row.version += 1
        row.save()
        after = {"rest_day": row.rest_day, "note": row.rest_note}
        audit.record("timesheet.mark_rest", row, before=before, after=after)
        hours.settle(employee.pk, day)
        if before != after:
            _tell(employee, "rest_changed", day)
        common.changed()


# Contester.


def dispute(employee, *, department_id, day, note) -> TimesheetDay:
    """Par le salarié, sur une journée validée ; deux fois au plus."""
    note = common.needed(note, "Dites ce qui ne va pas.", "MOTIF_REQUIS")
    with transaction.atomic():
        row = TimesheetDay.objects.select_for_update().get(
            employee=employee, department_id=department_id, work_date=day
        )
        if payroll_locks.closed(hours.entity_of(row), day):
            raise Refused(
                "Cette période de paie est clôturée : adressez-vous au service RH.",
                code="PERIODE_CLOTUREE",
            )
        if row.status != Status.VALIDATED:
            raise Refused("Seule une journée validée se conteste.", code="JOURNEE_NON_VALIDEE")
        if row.dispute_round >= 2:
            raise Refused(
                "Le service RH a déjà tranché : adressez-vous à lui.", code="DECISION_FINALE"
            )
        row.status, row.dispute_note = Status.DISPUTED, note
        row.dispute_round += 1
        row.answer, row.answered_by = "", None
        row.version += 1
        row.save()
        audit.record("timesheet.dispute", row, after={"round": row.dispute_round, "note": note})
        params = {"name": str(employee), "day": day.isoformat()}
        if row.dispute_round > 1:
            for member in answerers(row.department.establishment_id) - {employee.membership_id}:
                notifications.notify(member, "employee.dispute_second", **params)
        else:
            tell_chief(row.department, employee, "dispute", **params)
        common.changed()
    return row


def maintain(rights, *, employee_id, department_id, day, answer) -> TimesheetDay:
    """Les heures restent celles qui étaient validées. Corriger se fait par une décision ou un
    pointage, puis une nouvelle validation."""
    answer = common.needed(answer, "Répondez en quelques mots.", "MOTIF_REQUIS")
    with transaction.atomic():
        _, employee, sheet = _sheet(
            rights, VALIDATE, employee_id=employee_id, department_id=department_id, day=day
        )
        if sheet.status != Status.DISPUTED:
            raise Refused("Cette journée n'est pas contestée.", code="JOURNEE_NON_CONTESTEE")
        row = _row(sheet)
        row.status, row.answer = Status.VALIDATED, answer
        row.answered_by_id = current().user_id
        row.version += 1
        row.save()
        audit.record("timesheet.maintain", row, after={"answer": answer})
        _tell(employee, "dispute_kept", day)
        common.changed()
    return row


# Rappels (14.1) : toutes les cinq minutes, chacun une seule fois.


def _once(kind, object_id, day, mark=0) -> bool:
    return DeadlineNotice.objects.get_or_create(
        kind=kind, object_id=object_id, due_on=day, days=mark
    )[1]


def warn(now=None) -> int:
    """Seulement là où une tablette est en service : ailleurs, personne ne pointe."""
    now, count = now or timezone.now(), 0
    situation = modules.situation(fresh=True)
    active = ClockTerminal.objects.filter(status=ClockTerminal.Status.ACTIVE)
    places = {
        pk
        for pk in active.values_list("establishment_id", flat=True).distinct()
        if situation.state(pk, "hr") == modules.State.ACTIVE
    }
    if not places:
        return 0
    shifts = Shift.objects.filter(
        in_force=True,
        employee__isnull=False,
        schedule__department__establishment__in=places,
        starts_at__gt=now - 2 * DAY,
        starts_at__lte=now - NO_SHOW_AFTER,
    ).select_related(
        "employee", "schedule__department__establishment", "schedule__department__manager"
    )
    rows = list(shifts)
    if rows:
        days = [s.work_date for s in rows]
        sheets = attendance.read({s.employee_id for s in rows}, min(days), max(days), now)
        found = {(s.employee.pk, s.department.pk, s.day): s for s in sheets}
        for shift in rows:
            department = shift.schedule.department
            sheet = found.get((shift.employee_id, department.pk, shift.work_date))
            if sheet is None or sheet.away:
                continue
            with transaction.atomic():
                count += _warn_one(shift, department, sheet, now)
    return count + _warn_sheets(places, now)


def _warn_one(shift, department, sheet, now) -> int:
    start = shift.starts_at.astimezone(planning.zone(department.establishment))
    mark = start.hour * 60 + start.minute
    params = {"name": str(shift.employee), "day": shift.work_date.isoformat()}
    kinds = DeadlineNotice.Kind
    there = [
        p for p in sheet.presences if p.first < shift.ends_at and (p.last(now) >= shift.starts_at)
    ]
    if not there:
        if now < shift.ends_at and _once(kinds.NO_SHOW, shift.employee_id, shift.work_date, mark):
            tell_chief(
                department,
                shift.employee,
                "clock_missing",
                name=params["name"],
                time=f"{start:%H:%M}",
            )
            return 1
        return 0
    forgotten = any(p.start and p.end is None for p in there)
    if not forgotten or now < shift.ends_at + NO_EXIT_AFTER:
        return 0
    if not _once(kinds.NO_EXIT, shift.employee_id, shift.work_date, mark):
        return 0
    tell_chief(department, shift.employee, "exit_missing", **params)
    _tell(shift.employee, "exit_missing_own", shift.work_date)
    return 1


def _warn_sheets(places, now) -> int:
    """Le lundi, à chaque chef : la semaine passée attend encore sa validation."""
    count = 0
    rows = Department.objects.filter(establishment__in=places, status=ListStatus.ACTIVE)
    for department in rows.select_related("establishment", "manager__membership"):
        local = now.astimezone(planning.zone(department.establishment))
        chief = department.manager
        if local.weekday() or local.hour < SHEETS_HOUR or not (chief and chief.membership_id):
            continue
        week = local.date() - 7 * DAY
        known = DeadlineNotice.objects.filter(
            kind=DeadlineNotice.Kind.SHEETS, object_id=department.pk, due_on=week
        )
        if known.exists():
            continue
        sheets = attendance.of_department(department, week, week + 6 * DAY, now)
        left = sum(s.status != Status.VALIDATED for s in sheets)
        with transaction.atomic():
            if left and _once(DeadlineNotice.Kind.SHEETS, department.pk, week):
                notifications.notify(
                    chief.membership_id,
                    "employee.sheets_waiting",
                    count=left,
                    department=department.name,
                    week=week.isoformat(),
                )
                count += 1
    return count
