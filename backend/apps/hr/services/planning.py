"""Planning d'un service : horaires types, besoins, brouillon de la semaine, renforts (4.1, 4.2).

On n'écrit que dans un brouillon. Un planning publié se corrige en préparant une nouvelle version,
qui part de lui (RG-PLN-03).
"""

import datetime
import itertools
from zoneinfo import ZoneInfo

from django.db import transaction
from django.db.models import Max, Q

from apps.core.context import current
from apps.core.errors_identity import Refused
from apps.core.models import Establishment, Organisation
from apps.core.services import audit, modules, notifications

from ..models import (
    Assignment,
    Employee,
    LeaveRequest,
    ListStatus,
    Position,
    Schedule,
    Shift,
    ShiftPattern,
    StaffingNeed,
)
from . import assignments, common, contracts, scope

VIEW, PLAN, PUBLISH, OVERRIDE = (
    f"shift.{action}" for action in ("view", "plan", "publish", "override")
)
Status = Schedule.Status
DAY, WEEK = datetime.timedelta(days=1), datetime.timedelta(days=7)
MAX_WEEKS = 8


def monday(day) -> datetime.date:
    return day - datetime.timedelta(days=day.weekday())


def zone(place) -> ZoneInfo:
    name = place.timezone or Organisation.objects.values_list("timezone", flat=True).get(
        pk=current().organisation_id
    )
    return ZoneInfo(name)


def span(day, starts, ends, tz) -> tuple:
    """Début et fin en temps universel : une nuit peut durer 7 ou 9 heures (15.1)."""
    if starts == ends:
        raise Refused("Le début et la fin sont identiques.", code="HORAIRE_INVALIDE")
    last = day + DAY if ends < starts else day
    return tuple(
        datetime.datetime.combine(d, t, tz).astimezone(datetime.UTC)
        for d, t in ((day, starts), (last, ends))
    )


def minutes(shift) -> int:
    """Travail prévu, pause déduite."""
    return int((shift.ends_at - shift.starts_at).total_seconds() // 60) - shift.break_minutes


# Lecture.


def departments(rights, code=VIEW):
    return scope.departments(rights, code).filter(status=ListStatus.ACTIVE)


def drafts_open(rights, department_id) -> bool:
    """Un brouillon n'est lu que par ceux qui le préparent ou le publient (4.4)."""
    return any(
        departments(rights, code).filter(pk=department_id).exists() for code in (PLAN, PUBLISH)
    )


def visible(rights):
    """Plannings lisibles : publiés ou remplacés, et les brouillons de ses services."""
    drafts = Q(department__in=departments(rights, PLAN).values("pk")) | Q(
        department__in=departments(rights, PUBLISH).values("pk")
    )
    return (
        Schedule.objects.filter(department__in=departments(rights).values("pk"))
        .filter(~Q(status=Status.DRAFT) | drafts)
        .select_related("department__establishment", "published_by")
    )


def staff(department, first, last):
    """Affectations de l'établissement pendant ces jours, celles du service d'abord."""
    rows = Assignment.objects.filter(
        establishment_id=department.establishment_id,
        starts_on__lte=last,
        employee__status=ListStatus.ACTIVE,
    ).filter(Q(ends_on__isnull=True) | Q(ends_on__gte=first))
    return rows.select_related("employee", "department", "position").order_by(
        "employee__last_name", "employee__first_name", "-is_main"
    )


class People:
    """Contrats et affectations de plusieurs personnes, lus une fois."""

    def __init__(self, employee_ids, first, last):
        employee_ids = set(employee_ids)
        self.contracts, self.assignments, self.leaves = {}, {}, {}
        rows = (
            contracts.Contract.objects.filter(employee__in=employee_ids, signed_on__isnull=False)
            .exclude(status=contracts.Status.ABANDONED)
            .prefetch_related("suspensions")
        )
        for row in rows:
            self.contracts.setdefault(row.employee_id, []).append(row)
        rows = Assignment.objects.filter(employee__in=employee_ids, starts_on__lte=last)
        for row in rows.filter(Q(ends_on__isnull=True) | Q(ends_on__gte=first)):
            self.assignments.setdefault(row.employee_id, []).append(row)
        rows = LeaveRequest.objects.filter(
            employee__in=employee_ids,
            status=LeaveRequest.Status.APPROVED,
            starts_on__lte=last,
            ends_on__gte=first,
        )
        for row in rows:
            self.leaves.setdefault(row.employee_id, []).append((row.starts_on, row.ends_on))

    def assigned(self, employee_id, day, department_id=None) -> bool:
        return any(
            row.starts_on <= day
            and (row.ends_on is None or row.ends_on >= day)
            and department_id in (None, row.department_id)
            for row in self.assignments.get(employee_id, ())
        )

    def covering(self, employee_id, day) -> list:
        """Contrats signés qui couvrent ce jour."""
        return [
            row
            for row in self.contracts.get(employee_id, ())
            if row.starts_on <= day
            and (contracts.last_day(row) is None or contracts.last_day(row) >= day)
        ]

    def suspended(self, employee_id, day) -> bool:
        rows = self.covering(employee_id, day)
        return bool(rows) and all(
            any(
                s.starts_on <= day and (s.resumed_on is None or day < s.resumed_on)
                for s in row.suspensions.all()
            )
            for row in rows
        )

    def away(self, employee_id, day) -> bool:
        """Impossible à planifier ce jour ; l'écran dit seulement « absent »."""
        return (
            not self.assigned(employee_id, day)
            or (employee_id in self.contracts and not self.covering(employee_id, day))
            or self.suspended(employee_id, day)
            or any(start <= day <= end for start, end in self.leaves.get(employee_id, ()))
        )


def contract_of(people, employee_id, department, day):
    """Contrat avec la société de cet établissement ; à défaut, celui de la personne mise à
    disposition (15.1)."""
    entity = department.establishment.legal_entity_id
    return min(
        people.covering(employee_id, day),
        key=lambda c: (c.legal_entity_id != entity, c.starts_on),
        default=None,
    )


def employer(employee_id, department, day):
    """Société dont relève ce service pour cette personne ce jour-là."""
    contract = contract_of(People([employee_id], day, day), employee_id, department, day)
    return contract.legal_entity_id if contract else department.establishment.legal_entity_id


def covered(need, shifts, tz) -> int:
    """Personnes présentes pendant tout ce créneau : le moment le moins pourvu compte."""
    start, end = span(need.work_date, need.starts_at, need.ends_at, tz)
    rows = [
        s
        for s in shifts
        if s.employee_id
        and need.position_id in (None, s.position_id)
        and s.starts_at < end
        and s.ends_at > start
    ]
    marks = {start, *(m for s in rows for m in (s.starts_at, s.ends_at) if start < m < end)}
    return min(len({s.employee_id for s in rows if s.starts_at <= m < s.ends_at}) for m in marks)


def needs(schedule_department, week, shifts) -> list[dict]:
    tz = zone(schedule_department.establishment)
    # Une nuit commencée le dimanche précédent couvre encore le lundi matin.
    before = Shift.objects.filter(
        schedule__department=schedule_department, in_force=True, work_date=week - DAY
    )
    present = [*shifts, *before]
    rows = StaffingNeed.objects.filter(
        department=schedule_department, work_date__range=(week, week + 6 * DAY)
    )
    return [
        {
            "id": row.pk,
            "day": row.work_date,
            "starts": row.starts_at,
            "ends": row.ends_at,
            "position_id": row.position_id,
            "position": row.position.name if row.position else "",
            "required": row.required,
            "covered": covered(row, present, tz),
            "source": row.source,
            "suggested": row.suggested,
        }
        for row in rows.select_related("position").order_by("work_date", "starts_at")
    ]


# Horaires types et besoins.


def _segments(rows) -> list[dict]:
    if not 1 <= len(rows) <= 2:
        raise Refused("Un horaire a une ou deux parties.", code="HORAIRE_INVALIDE")
    any_day, clean, last = datetime.date(2026, 1, 5), [], None
    for row in rows:
        start, end = span(any_day, row["starts"], row["ends"], datetime.UTC)
        pause = row.get("break_minutes") or 0
        if pause * 60 >= (end - start).total_seconds():
            raise Refused("La pause dépasse la durée du créneau.", code="HORAIRE_INVALIDE")
        if last and start < last:
            raise Refused("La seconde partie commence après la première.", code="HORAIRE_INVALIDE")
        last = end
        clean.append(
            {
                "starts": row["starts"].strftime("%H:%M"),
                "ends": row["ends"].strftime("%H:%M"),
                "break_minutes": pause,
            }
        )
    return clean


NAME_TAKEN = "Un horaire porte déjà ce nom."


def create_pattern(establishment_id, *, name, letter, segments) -> ShiftPattern:
    row = ShiftPattern(
        establishment_id=establishment_id,
        name=common.needed(name, "Nommez cet horaire."),
        letter=common.needed(letter, "Donnez une lettre à cet horaire.").upper(),
        segments=_segments(segments),
    )
    with transaction.atomic():
        common.save(row, NAME_TAKEN)
        audit.record("shift_pattern.create", row, after=audit.snapshot(row))
        common.changed()
    return row


def update_pattern(row, *, expected_version, name, letter, segments, archived=False):
    """Les créneaux déjà placés gardent leurs heures."""
    with transaction.atomic():
        row = common.locked(ShiftPattern, row.pk, expected_version)
        common.apply(
            row,
            {
                "name": common.needed(name, "Nommez cet horaire."),
                "letter": common.needed(letter, "Donnez une lettre à cet horaire.").upper(),
                "segments": _segments(segments),
                "status": ListStatus.ARCHIVED if archived else ListStatus.ACTIVE,
            },
            action="shift_pattern.edit",
            message=NAME_TAKEN,
        )
    return row


def _position(position_id):
    row = Position.objects.filter(pk=position_id, status=ListStatus.ACTIVE).first()
    if row is None:
        raise Refused("Fonction inconnue ou archivée.", code="ELEMENT_INCONNU")
    return row


def _slot(need) -> tuple:
    return need.work_date, need.starts_at, need.ends_at, need.position_id


def set_needs(rights, department_id, days, rows) -> None:
    """Remplace le besoin de chacun de ces jours ; vide : plus aucun."""
    with transaction.atomic():
        department = assignments.writable(rights, department_id, PLAN)
        tz = zone(department.establishment)
        fresh = []
        for day, row in itertools.product(sorted(set(days)), rows):
            span(day, row["starts"], row["ends"], tz)
            if row.get("position_id"):
                _position(row["position_id"])
            fresh.append(
                StaffingNeed(
                    department=department,
                    work_date=day,
                    starts_at=row["starts"],
                    ends_at=row["ends"],
                    position_id=row.get("position_id"),
                    required=row["required"],
                )
            )
        old = StaffingNeed.objects.filter(department=department, work_date__in=days)
        known = {_slot(row): row for row in old if row.source}
        old.delete()
        for row in fresh:
            if _slot(row) in known:  # Le nombre calculé reste à côté de celui du chef.
                row.source, row.suggested = known[_slot(row)].source, known[_slot(row)].suggested
            row.save()
        after = {"days": sorted({str(day) for day in days}), "needs": len(rows)}
        audit.record("staffing_need.set", department, after=after)
        common.changed()


# Brouillon.


def _latest(department, week):
    """Version à copier : la publiée, sinon le brouillon."""
    rows = Schedule.objects.filter(department=department, week=week)
    return rows.filter(status=Status.PUBLISHED).first() or rows.filter(status=Status.DRAFT).first()


def _open(department, week) -> Schedule:
    """Brouillon de cette semaine ; sinon il se crée, à partir de la version publiée."""
    # Le service sert de verrou : deux écrans n'ouvrent pas deux brouillons.
    common.locked(type(department), department.pk)
    rows = Schedule.objects.filter(department=department, week=week)
    row = rows.select_for_update().filter(status=Status.DRAFT).first()
    if row:
        return row
    source = rows.filter(status=Status.PUBLISHED).first()
    last = rows.aggregate(last=Max("number"))["last"] or 0
    row = Schedule.objects.create(department=department, week=week, number=last + 1)
    for shift in source.shifts.all() if source else ():
        shift.pk = None
        shift._state.adding = True
        shift.schedule, shift.in_force = row, False
        shift.save()
    audit.record("schedule.prepare", row, after={"week": str(week), "number": row.number})
    return row


def prepare(rights, *, department_id, week, copy_from=None) -> Schedule:
    """Nouveau brouillon : vide, copie de la version publiée, ou d'une autre semaine."""
    if week.weekday() or (copy_from and copy_from.weekday()):
        raise Refused("Une semaine commence le lundi.", code="SEMAINE_INVALIDE")
    with transaction.atomic():
        department = assignments.writable(rights, department_id, PLAN)
        if copy_from is None:
            row = _open(department, week)
        else:
            row = _copy(rights, department, week, copy_from)
        common.changed()
    return row


def _copy(rights, department, week, copy_from) -> Schedule:
    source = _latest(department, copy_from)
    if source is None or copy_from == week:
        raise Refused("Cette semaine n'a pas de planning à copier.", code="PLANNING_ABSENT")
    if _latest(department, week):
        raise Refused("Cette semaine a déjà un planning.", code="PLANNING_EXISTANT")
    row, gap = _open(department, week), week - copy_from
    tz = zone(department.establishment)
    shifts = list(source.shifts.select_related("employee"))
    people = People({s.employee_id for s in shifts} - {None}, week, week + 6 * DAY)
    for shift in shifts:
        day = shift.work_date + gap
        employee = shift.employee
        if employee and (employee.status != ListStatus.ACTIVE or people.away(employee.pk, day)):
            employee = None  # Le créneau reste, à pourvoir.
        starts, ends = (
            m.astimezone(tz).time().replace(tzinfo=None) for m in (shift.starts_at, shift.ends_at)
        )
        _place(
            rights,
            row,
            employee,
            position_id=shift.position_id,
            day=day,
            starts=starts,
            ends=ends,
            break_minutes=shift.break_minutes,
            letter=shift.letter,
            people=people,
        )
    known = StaffingNeed.objects.filter(department=department)
    if not known.filter(work_date__range=(week, week + 6 * DAY)).exists():
        for need in known.filter(work_date__range=(copy_from, copy_from + 6 * DAY)):
            need.pk = None
            need._state.adding = True
            need.work_date += gap
            need.save()
    return row


def discard(rights, pk, *, expected_version) -> None:
    """Abandonne le brouillon ; la version publiée reste."""
    with transaction.atomic():
        row = _draft(rights, pk)
        if row.version != expected_version:
            raise common.VersionConflict
        audit.record("schedule.discard", row, before={"week": str(row.week)})
        row.shifts.all().delete()
        row.delete()
        common.changed()


def _draft(rights, pk, code=PLAN) -> Schedule:
    """Brouillon verrouillé, dans un service où la personne a ce droit."""
    row = Schedule.objects.select_for_update().get(
        pk=pk, department__in=departments(rights, code).values("pk")
    )
    assignments.writable(rights, row.department_id, code)
    if row.status != Status.DRAFT:
        raise Refused(
            "Ce planning est publié : préparez une nouvelle version.", code="PLANNING_FIGE"
        )
    return row


def touch(schedule) -> None:
    schedule.version += 1
    schedule.save(update_fields=["version", "updated_at"])
    common.changed()


# Créneaux.


def _candidate(department, employee_id, week) -> Employee | None:
    """Personne affectée à cet établissement pendant la semaine."""
    if employee_id is None:
        return None
    row = staff(department, week, week + 6 * DAY).filter(employee_id=employee_id).first()
    if row is None:
        raise Refused(
            "Cette personne ne travaille pas dans cet établissement cette semaine.",
            code="ELEMENT_INCONNU",
        )
    return row.employee


def lends(rights, employee_id, day) -> bool:
    """La personne qui prépare a aussi ce droit sur un service habituel du salarié."""
    return (
        scope.live(Assignment.objects.filter(employee_id=employee_id), day)
        .filter(starts_on__lte=day, department__in=departments(rights, PLAN).values("pk"))
        .exists()
    )


def _place(
    rights, schedule, employee, *, position_id, day, starts, ends, break_minutes, letter,
    people=None, shift=None,
) -> Shift:  # fmt: skip
    """Pose ou déplace un créneau du brouillon ; un renfort attend l'accord de son chef."""
    if not schedule.week <= day <= schedule.week + 6 * DAY:
        raise Refused("Ce jour n'est pas dans la semaine.", code="DATE_INVALIDE")
    department = schedule.department
    starts_at, ends_at = span(day, starts, ends, zone(department.establishment))
    if break_minutes * 60 >= (ends_at - starts_at).total_seconds():
        raise Refused("La pause dépasse la durée du créneau.", code="HORAIRE_INVALIDE")
    known = shift is not None
    shift = shift or Shift(schedule=schedule)
    before = (shift.employee_id, shift.starts_at, shift.ends_at) if known else None
    shift.employee, shift.position_id = employee, position_id
    shift.work_date, shift.starts_at, shift.ends_at = day, starts_at, ends_at
    shift.break_minutes, shift.letter = break_minutes, letter
    if employee is None:
        shift.borrowed, shift.agreed_by = False, None
    elif before != (employee.pk, starts_at, ends_at):
        people = people or People([employee.pk], day, day)
        shift.borrowed = people.assigned(employee.pk, day) and not people.assigned(
            employee.pk, day, department.pk
        )
        agreed = shift.borrowed and lends(rights, employee.pk, day)
        shift.agreed_by_id = current().user_id if agreed else None
        if shift.borrowed and not agreed:
            _ask(schedule, employee, day)
    shift.save()
    return shift


def _ask(schedule, employee, day) -> None:
    """Prévient le chef habituel, une fois par semaine et par personne."""
    if schedule.shifts.filter(employee=employee, borrowed=True, agreed_by=None).exists():
        return
    rows = scope.live(employee.assignments.all(), day).filter(starts_on__lte=day)
    chiefs = {
        row.department.manager.membership_id
        for row in rows.select_related("department__manager")
        if row.department.manager and row.department.manager.membership_id
    }
    for membership_id in chiefs:
        notifications.notify(
            membership_id,
            "employee.loan_asked",
            name=str(employee),
            department=schedule.department.name,
            week=schedule.week.isoformat(),
        )


def _pattern(department, pattern_id) -> ShiftPattern:
    row = ShiftPattern.objects.filter(
        pk=pattern_id, establishment_id=department.establishment_id, status=ListStatus.ACTIVE
    ).first()
    if row is None:
        raise Refused("Horaire inconnu ou archivé.", code="ELEMENT_INCONNU")
    return row


def _parts(pattern) -> list[dict]:
    clock = datetime.time.fromisoformat
    return [
        {
            "starts": clock(part["starts"]),
            "ends": clock(part["ends"]),
            "break_minutes": part["break_minutes"],
            "letter": pattern.letter,
        }
        for part in pattern.segments
    ]


def add(rights, schedule_id, *, day, position_id, employee_id=None, pattern_id=None, **hours):
    """Un horaire type, ou des heures saisies ; une coupure pose deux créneaux."""
    with transaction.atomic():
        schedule = _draft(rights, schedule_id)
        employee = _candidate(schedule.department, employee_id, schedule.week)
        _position(position_id)
        parts = _parts(_pattern(schedule.department, pattern_id)) if pattern_id else [_hours(hours)]
        rows = [
            _place(rights, schedule, employee, position_id=position_id, day=day, **part)
            for part in parts
        ]
        touch(schedule)
    return rows


def _hours(values) -> dict:
    if not values.get("starts") or not values.get("ends"):
        raise Refused("Indiquez l'horaire du créneau.", code="HORAIRE_INVALIDE")
    return {
        "starts": values["starts"],
        "ends": values["ends"],
        "break_minutes": values.get("break_minutes") or 0,
        "letter": common.text(values.get("letter")).upper(),
    }


def readable_shift(rights, pk) -> Shift:
    """Créneau d'un service que la personne planifie ; sinon, il n'existe pas pour elle."""
    return Shift.objects.get(pk=pk, schedule__department__in=departments(rights, PLAN).values("pk"))


def _shift(rights, pk) -> tuple:
    row = readable_shift(rights, pk)
    schedule = _draft(rights, row.schedule_id)
    # Relu après le verrou : le créneau a pu disparaître entre-temps.
    return Shift.objects.select_related("employee").get(pk=pk), schedule


def edit(rights, pk, *, day, position_id, employee_id=None, **hours) -> Shift:
    with transaction.atomic():
        row, schedule = _shift(rights, pk)
        employee = _candidate(schedule.department, employee_id, schedule.week)
        if position_id != row.position_id:
            _position(position_id)
        _place(
            rights,
            schedule,
            employee,
            position_id=position_id,
            day=day,
            shift=row,
            **_hours(hours),
        )
        touch(schedule)
    return row


def remove(rights, pk) -> None:
    with transaction.atomic():
        row, schedule = _shift(rights, pk)
        row.delete()
        touch(schedule)


def fill(
    rights, *, department_id, employee_id, pattern_id, position_id, first_day, until,
    work_days, rest_days,
) -> dict:  # fmt: skip
    """Répète un horaire selon un cycle, comme « six jours, un repos ». Un jour déjà occupé ou
    impossible est laissé tel quel, et compté."""
    if until < first_day or (monday(until) - monday(first_day)).days >= 7 * MAX_WEEKS:
        raise Refused(f"La période va jusqu'à {MAX_WEEKS} semaines.", code="PERIODE_INVALIDE")
    placed = skipped = 0
    with transaction.atomic():
        department = assignments.writable(rights, department_id, PLAN)
        parts = _parts(_pattern(department, pattern_id))
        _position(position_id)
        people = People([employee_id], first_day, until)
        week = monday(first_day)
        while week <= until:
            schedule = _open(department, week)
            employee = _candidate(department, employee_id, week)
            taken = set(
                schedule.shifts.filter(employee=employee).values_list("work_date", flat=True)
            )
            for step in range(7):
                day = week + step * DAY
                rank = (day - first_day).days
                if not 0 <= rank <= (until - first_day).days:
                    continue
                if rank % (work_days + rest_days) >= work_days:
                    continue
                if day in taken or people.away(employee_id, day):
                    skipped += 1
                    continue
                for part in parts:
                    _place(
                        rights, schedule, employee, position_id=position_id, day=day,
                        people=people, **part,
                    )  # fmt: skip
                placed += 1
            touch(schedule)
            week += WEEK
    return {"placed": placed, "skipped": skipped}


# Renforts.


def loans(rights):
    """Renforts demandés à un service de la personne, pour des jours à venir."""
    mine = Assignment.objects.filter(department__in=departments(rights, PLAN).values("pk"))
    rows = Shift.objects.filter(
        schedule__status=Status.DRAFT,
        borrowed=True,
        agreed_by=None,
        work_date__gte=common.today(),
        employee__in=scope.live(mine, common.today()).values("employee_id"),
    )
    return rows.select_related(
        "employee", "position", "schedule__department__establishment"
    ).order_by("work_date", "starts_at")


def answer(rights, pk, *, accepted) -> None:
    """Le chef habituel accorde ou refuse ; refusé, le créneau redevient à pourvoir."""
    with transaction.atomic():
        found = loans(rights).get(pk=pk)
        schedule = Schedule.objects.select_for_update().get(pk=found.schedule_id)
        row = Shift.objects.get(pk=pk)
        if schedule.status != Status.DRAFT or not row.borrowed or row.agreed_by_id:
            raise Shift.DoesNotExist
        if not lends(rights, row.employee_id, row.work_date):
            raise Shift.DoesNotExist
        employee = row.employee
        if accepted:
            row.agreed_by_id = current().user_id
        else:
            row.employee, row.borrowed = None, False
            manager = schedule.department.manager
            if manager and manager.membership_id:
                notifications.notify(
                    manager.membership_id,
                    "employee.loan_refused",
                    name=str(employee),
                    day=row.work_date.isoformat(),
                )
        row.save()
        audit.record(
            "shift.lend" if accepted else "shift.refuse_loan",
            employee,
            after={"day": str(row.work_date), "department": schedule.department.name},
        )
        touch(schedule)


def patterns(establishment_ids):
    return ShiftPattern.objects.filter(establishment_id__in=establishment_ids).order_by("name")


def active_places(rights, code=VIEW):
    """Établissements des services lisibles, où le module est actif."""
    situation = modules.situation()
    ids = departments(rights, code).values("establishment_id")
    return [
        place
        for place in Establishment.objects.filter(pk__in=ids).order_by("name")
        if situation.state(place.pk, "hr") in modules.LIVE
    ]
