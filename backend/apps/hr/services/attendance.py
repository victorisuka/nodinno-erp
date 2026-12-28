"""Des pointages aux heures : rapprochement avec le planning et calcul d'une journée (5.2).

Rien n'est écrit ici. Le prévu et le réel restent séparés (H4) : une heure hors du créneau est
montrée, mais ne compte qu'après l'accord du chef, et aucune heure manquante n'est inventée.
"""

import datetime
from dataclasses import dataclass, field

from django.utils import timezone

from apps.core.services import parameters

from ..models import Assignment, Department, Employee, Shift, TimeEntry, TimesheetDay
from . import planning

Kind, Status = TimeEntry.Kind, TimesheetDay.Status
TOLERANCE = "hr.late_tolerance_minutes"
DAY, MINUTE = datetime.timedelta(days=1), datetime.timedelta(minutes=1)
# Sans départ après ce délai, une arrivée est un oubli : la suivante ouvre une autre présence.
MAX_OPEN = datetime.timedelta(hours=16)
# Une présence se rattache à un créneau qui commence au plus tard dans ce délai.
MAX_EARLY = datetime.timedelta(hours=4)
MAX_DRIFT = 300  # Secondes entre les deux horloges avant de demander une vérification (15.1).

NO_EXIT, NO_ENTRY = "DEPART_MANQUANT", "ARRIVEE_MANQUANTE"
NO_SHOW, NO_SHIFT = "ABSENCE_SANS_DEMANDE", "SANS_CRENEAU"
LATE, LEFT, EXTRA = "RETARD", "DEPART_ANTICIPE", "DEPASSEMENT"
ELSEWHERE, DRIFT = "AUTRE_ETABLISSEMENT", "HORLOGE"
CODES = [NO_EXIT, NO_ENTRY, NO_SHOW, NO_SHIFT, LATE, LEFT, EXTRA, ELSEWHERE, DRIFT]
INCOMPLETE = {NO_EXIT, NO_ENTRY}
FIGURES = ("planned", "worked", "break", "late", "left", "early", "extra")


@dataclass
class Presence:
    """D'une arrivée à un départ ; vide d'un côté : ce pointage manque."""

    start: datetime.datetime | None
    end: datetime.datetime | None = None
    breaks: list = field(default_factory=list)  # [début, fin ou rien]
    entries: list = field(default_factory=list)
    dropped: bool = False  # Une autre arrivée a suivi : le départ a été oublié.

    @property
    def first(self):
        return self.start or self.end

    def last(self, now):
        if self.end:
            return self.end
        # En cours : jusqu'à maintenant. Oubliée : son seul début est sûr.
        return max(self.first, now) if self.running(now) else self.first

    def running(self, now) -> bool:
        return self.end is None and not self.dropped and now - self.start < MAX_OPEN

    @property
    def on_break(self) -> bool:
        return self.end is None and bool(self.breaks) and self.breaks[-1][1] is None


def effective(entries) -> list:
    """Pointages qui comptent : ni remplacés, ni une simple annulation."""
    rows = list(entries)
    replaced = {row.replaces_id for row in rows if row.replaces_id}
    kept = [row for row in rows if row.pk not in replaced and row.kind != Kind.CANCEL]
    return sorted(kept, key=lambda row: (row.at, row.received_at))


def _minute(moment):
    """Ce que l'écran montre est ce qui compte : l'heure et la minute."""
    return moment.replace(second=0, microsecond=0)


def presences(entries) -> list[Presence]:
    found, now = [], None
    for row in effective(entries):
        at = _minute(row.at)
        if now and (row.kind == Kind.ARRIVAL or at - now.first >= MAX_OPEN):
            now.dropped, now = True, None
        if row.kind == Kind.ARRIVAL:
            now = Presence(start=at)
            found.append(now)
        elif now is None:
            # Arrivée oubliée : ce pointage prouve seulement une présence à cette heure.
            now = Presence(start=None, end=at)
            found.append(now)
        elif now.start is None:
            now.end = at
        elif row.kind == Kind.PAUSE and not now.on_break:
            now.breaks.append([at, None])
        elif row.kind != Kind.PAUSE and now.on_break:
            now.breaks[-1][1] = at
        now.entries.append(row)
        if row.kind == Kind.DEPARTURE:
            now.end, now = at, None
    return found


# Intervalles.


def _length(spans) -> int:
    return sum(int((end - start) // MINUTE) for start, end in spans)


def _without(spans, holes) -> list:
    for a, b in holes:
        spans = [
            piece
            for start, end in spans
            for piece in ((start, min(end, a)), (max(start, b), end))
            if piece[0] < piece[1]
        ]
    return spans


def _shorten(spans, minutes) -> list:
    """Retire une pause dont personne n'a pointé l'heure : placée au milieu du temps de présence,
    elle n'avantage ni les heures du début ni celles de la fin."""
    left = min(minutes, _length(spans))
    start, holes = (_length(spans) - left) // 2, []
    for a, b in sorted(spans):
        size = _length([(a, b)])
        if left and start < size:
            taken = min(left, size - start)
            holes.append((a + start * MINUTE, a + (start + taken) * MINUTE))
            left, start = left - taken, 0
        else:
            start = max(0, start - size)
    return _without(spans, holes)


def _within(spans, frame) -> list:
    a, b = frame
    return [(max(s, a), min(e, b)) for s, e in spans if max(s, a) < min(e, b)]


def figures(
    shifts,
    rows,
    *,
    now,
    tolerance,
    early_ok=None,
    extra_ok=None,
    rest=None,
    shared=(),
    elsewhere=(),
) -> dict:
    """Minutes d'une journée et ce qui mérite un regard. `shifts` : (début, fin, pause) ;
    `rest` : pause décidée par le chef. `shared` : présences dont une autre journée répond hors
    du créneau ; `elsewhere` : heures déjà comptées dans une autre journée."""
    whole = [p for p in rows if p.start and p.end]
    gross = [(p.start, p.end) for p in whole]
    breaks = [(a, b) for p in whole for a, b in p.breaks]
    codes, inside, taken, late, left = set(), 0, 0, 0, 0
    spans = []  # Ce qui compte, à l'heure réelle : le classement en a besoin (5.3).
    for p in rows:
        if p.start is None:
            codes.add(NO_ENTRY)
        elif p.end is None and not p.running(now):
            codes.add(NO_EXIT)
    for start, end, planned in shifts:
        there = _within(gross, (start, end))
        seen = [p for p in rows if p.first < end and (p.last(now) > start or p.first >= start)]
        if not seen:
            if now >= end and NO_ENTRY not in codes:
                codes.add(NO_SHOW)
            continue
        delay = int((min(p.first for p in seen) - start) // MINUTE)
        if delay > tolerance and not any(p.start is None for p in seen):
            late += delay
        here = _length(there)
        inside += here
        punched = _length(_within(breaks, (start, end)))
        taken += punched or min(planned, here)
        if rest is not None:
            spans += there
        else:
            spans += _without(there, breaks) if punched else _shorten(there, planned)
        if all(p.end for p in seen):
            gap = int((end - max(p.end for p in seen)) // MINUTE)
            left += gap if gap > tolerance else 0
    frames = [(s, e) for s, e, _ in shifts]
    own = _without([(p.start, p.end) for p in whole if p not in shared], elsewhere)
    outside = _without(own if rest is not None and not shifts else _without(own, breaks), frames)
    starts, ends = {s for s, _ in frames}, {e for _, e in frames}
    before = [o for o in outside if o[1] in starts and o[0] not in ends]
    after = [o for o in outside if o not in before]
    early, extra = _length(before), _length(after)
    spans += (before if early_ok else []) + (after if extra_ok else [])
    if rest is not None:
        taken = rest
        spans = _shorten(spans, rest)
    counted = inside + (early if early_ok else 0) + (extra if extra_ok else 0)
    codes |= {LATE} if late else set()
    codes |= {LEFT} if left else set()
    if rows and not shifts:
        codes.add(NO_SHIFT)
    elif extra > tolerance:
        codes.add(EXTRA)
    entries = [e for p in rows for e in p.entries]
    if any(abs(e.drift_seconds) > MAX_DRIFT for e in entries):
        codes.add(DRIFT)
    return {
        "planned": _length(frames) - sum(rest_ for _, _, rest_ in shifts),
        "worked": max(0, counted - taken) if counted else 0,
        "break": taken,
        "late": late,
        "left": left,
        "early": early,
        "extra": extra,
        "codes": [code for code in CODES if code in codes],
        "spans": [[a.isoformat(), b.isoformat()] for a, b in sorted(spans)],
    }


# Lecture.


@dataclass
class Sheet:
    """Une personne, un jour, un service."""

    employee: Employee
    department: Department
    day: datetime.date
    shifts: list
    presences: list
    figures: dict
    row: TimesheetDay | None
    over: bool  # Plus rien n'est attendu ce jour-là.
    away: bool  # Absence accordée.

    @property
    def status(self) -> str:
        return self.row.status if self.row else Status.OPEN

    @property
    def entries(self) -> list:
        return [e for p in self.presences for e in p.entries]

    @property
    def undecided(self) -> bool:
        """Une heure hors du créneau attend une réponse avant la validation."""
        waits = {EXTRA, NO_SHIFT} & set(self.figures["codes"])
        return bool(waits) and (self.row is None or self.row.extra_ok is None)


def _nearest(presence, shifts, now):
    """Créneau auquel appartient une présence : celui qu'elle couvre le plus, sinon le prochain."""
    first, last = presence.first, presence.last(now)

    def overlap(shift):
        return min(last, shift.ends_at) - max(first, shift.starts_at)

    best = max(shifts, key=overlap, default=None)
    if best and (overlap(best) > datetime.timedelta(0) or best.starts_at <= first < best.ends_at):
        return best
    coming = [s for s in shifts if first <= s.starts_at <= first + MAX_EARLY]
    after = [s for s in shifts if first - MAX_EARLY <= s.ends_at <= first]
    return min(coming, key=lambda s: s.starts_at, default=None) or max(
        after, key=lambda s: s.ends_at, default=None
    )


def _home(assignments, day, establishment_id):
    """Service d'une présence sans créneau : là où la personne est affectée ce jour."""

    def rank(row):
        live = row.starts_on <= day and (row.ends_on is None or row.ends_on >= day)
        return (not live, row.establishment_id != establishment_id, not row.is_main, row.starts_on)

    return min(assignments, key=rank).department


def _grouped(rows, key) -> dict:
    found = {}
    for row in rows:
        found.setdefault(key(row), []).append(row)
    return found


def read(employee_ids, first, last, now=None) -> list[Sheet]:
    """Journées de ces personnes entre deux dates, tous services confondus."""
    now, ids = now or timezone.now(), set(employee_ids)
    people = {e.pk: e for e in Employee.objects.filter(pk__in=ids)}
    shifts = _grouped(
        Shift.objects.filter(
            employee__in=ids, in_force=True, work_date__range=(first - DAY, last + DAY)
        )
        .select_related("schedule__department__establishment")
        .order_by("starts_at"),
        lambda s: s.employee_id,
    )
    start = datetime.datetime.combine(first - 2 * DAY, datetime.time.min, datetime.UTC)
    entries = _grouped(
        TimeEntry.objects.filter(
            employee__in=ids, at__gte=start, at__lt=start + (last - first) + 5 * DAY
        ).select_related("establishment", "created_by"),
        lambda e: e.employee_id,
    )
    homes = _grouped(
        Assignment.objects.filter(employee__in=ids).select_related("department__establishment"),
        lambda a: a.employee_id,
    )
    rows = {
        (r.employee_id, r.department_id, r.work_date): r
        for r in TimesheetDay.objects.filter(
            employee__in=ids, work_date__range=(first, last)
        ).select_related("department__establishment", "validated_by", "answered_by")
    }
    staff = planning.People(ids, first, last)
    tolerances, found = {}, []
    for pk, employee in people.items():
        days = _days(shifts.get(pk, []), presences(entries.get(pk, [])), homes.get(pk, []), now)
        for (_, department_id, day), row in rows.items():
            if row.employee_id == pk:
                days.setdefault((department_id, day), Day(row.department))
        for (department_id, day), found_day in sorted(days.items(), key=lambda item: item[0][1]):
            if not first <= day <= last:
                continue
            place = found_day.department.establishment_id
            if place not in tolerances:
                tolerances[place] = parameters.get(TOLERANCE, place)
            found.append(
                _sheet(
                    employee,
                    day,
                    found_day,
                    rows.get((pk, department_id, day)),
                    tolerances[place],
                    any(a <= day <= b for a, b in staff.leaves.get(pk, ())),
                    now,
                )
            )
    return found


@dataclass
class Day:
    """Ce qui revient à un service un jour donné."""

    department: Department
    shifts: list = field(default_factory=list)
    presences: list = field(default_factory=list)
    shared: list = field(default_factory=list)
    elsewhere: list = field(default_factory=list)


def _covers(presence, shift, now) -> bool:
    """Au moins la moitié du créneau, ou de ce qui en est écoulé."""
    frame = (shift.starts_at, min(shift.ends_at, now))
    there = _within([(presence.first, presence.last(now))], frame)
    return bool(there) and 2 * _length(there) >= _length([frame])


def _days(shifts, rows, homes, now) -> dict:
    """{(service, jour) : Day}. Une présence d'une traite sur deux services compte dans chacun."""
    days = {}

    def key(shift):
        return shift.schedule.department_id, shift.work_date

    for shift in shifts:
        days.setdefault(key(shift), Day(shift.schedule.department)).shifts.append(shift)
    for presence in rows:
        shift = _nearest(presence, shifts, now)
        if shift is not None:
            main = days[key(shift)]
            main.presences.append(presence)
            for other in shifts:
                if key(other) == key(shift) or not _covers(presence, other, now):
                    continue
                main.elsewhere.append((other.starts_at, other.ends_at))
                day = days[key(other)]
                if presence not in day.shared:
                    day.shared.append(presence)
                    day.presences.append(presence)
        elif homes:
            place = presence.entries[0].establishment
            day = presence.first.astimezone(planning.zone(place)).date()
            department = _home(homes, day, place.pk)
            days.setdefault((department.pk, day), Day(department)).presences.append(presence)
    return days


def _sheet(employee, day, found, row, tolerance, away, now) -> Sheet:
    department, shifts, rows = found.department, found.shifts, found.presences
    planned = [(s.starts_at, s.ends_at, s.break_minutes) for s in shifts]
    kept = row is not None and row.status != Status.OPEN
    if kept:
        values = row.figures
    else:
        values = figures(
            planned,
            rows,
            now=now,
            tolerance=tolerance,
            early_ok=row and row.early_ok,
            extra_ok=row and row.extra_ok,
            rest=row.break_minutes if row else None,
            shared=found.shared,
            elsewhere=found.elsewhere,
        )
        codes = values["codes"]
        if away and NO_SHOW in codes:
            codes.remove(NO_SHOW)
        if any(e.establishment_id != department.establishment_id for p in rows for e in p.entries):
            codes.append(ELSEWHERE)
    over = all(end <= now for _, end, _ in planned) and not any(
        p.start and p.running(now) for p in rows
    )
    return Sheet(employee, department, day, shifts, rows, values, row, over, away)


def staff_of(departments, first, last) -> set:
    """Ceux qui sont prévus dans ces services, y sont affectés ou y ont déjà une journée."""
    planned = Shift.objects.filter(
        schedule__department__in=departments,
        in_force=True,
        employee__isnull=False,
        work_date__range=(first, last),
    ).values_list("employee", flat=True)
    known = TimesheetDay.objects.filter(
        department__in=departments, work_date__range=(first, last)
    ).values_list("employee", flat=True)
    home = Assignment.objects.filter(department__in=departments)
    return {*planned, *known, *home.values_list("employee", flat=True)}


def of_department(department, first, last, now=None) -> list[Sheet]:
    rows = read(staff_of([department], first, last), first, last, now)
    return [s for s in rows if s.department.pk == department.pk]


def tolerance(establishment_id) -> int:
    return parameters.get(TOLERANCE, establishment_id)


def discarded(sheet, tz) -> list:
    """Pointages écartés par une annulation, montrés le jour où ils ont été faits."""
    start = datetime.datetime.combine(sheet.day, datetime.time.min, tz)
    rows = TimeEntry.objects.filter(
        employee=sheet.employee,
        corrections__kind=Kind.CANCEL,
        establishment=sheet.department.establishment_id,
        at__gte=start,
        at__lt=start + DAY,
    )
    return list(rows.select_related("establishment", "created_by"))


def find(employee_id, department_id, day, now=None) -> Sheet | None:
    rows = read([employee_id], day, day, now)
    return next((s for s in rows if s.department.pk == department_id), None)


def present(department, at=None) -> list[Employee]:
    """Service offert aux autres modules : qui est là, dans ce service, à cette heure (13.2)."""
    at = at or timezone.now()
    found = []
    for sheet in of_department(department, at.date() - DAY, at.date() + DAY, at):
        if any(p.start and p.start <= at < (p.end or p.last(at) + MINUTE) for p in sheet.presences):
            found.append(sheet.employee)
    return found


def state(employee_id, now=None) -> tuple[str, Presence | None]:
    """Dehors, présent ou en pause : ce que la tablette propose en dépend."""
    now = now or timezone.now()
    rows = TimeEntry.objects.filter(employee=employee_id, at__gte=now - 2 * MAX_OPEN)
    last = next(reversed(presences(rows)), None)
    if last is None or last.start is None or not last.running(now):
        return "dehors", None
    return ("pause" if last.on_break else "present"), last
