"""Classer les heures validées : normales, supplémentaires, repos, fériés, nuit (5.3 à 5.5).

Rien n'est multiplié par un salaire, et rien n'est supposé : sans règle validée, les heures
restent « à classer ». Le classement se relit depuis les journées validées et les règles en vigueur
à la date travaillée (RG-PTG-08) ; la clôture de la période le figera (lot HR-L7).
"""

import datetime
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal

from django.db import transaction

from ..models import Counter, Employee, LeaveMovement, TimesheetDay
from . import absences, attendance, common, planning, social

Status = TimesheetDay.Status
DAY, HOUR = datetime.timedelta(days=1), 60
WEEK = 6 * DAY
# Chaque minute est dans une seule de ces catégories ; la nuit s'y ajoute sans les remplacer.
NORMAL, FIRST, NEXT, REST, HOLIDAY, UNSORTED = CATEGORIES = [
    "normal",
    "first",
    "second",
    "rest",
    "holiday",
    "unsorted",
]
NIGHT = "night"
RATES = {
    FIRST: social.FIRST_RATE,
    NEXT: social.NEXT_RATE,
    REST: social.REST_RATE,
    HOLIDAY: social.HOLIDAY_RATE,
    NIGHT: social.NIGHT_RATE,
}


@dataclass
class Line:
    """Une journée validée dans un service, classée."""

    row: TimesheetDay
    rest: bool
    holiday: str = ""
    minutes: dict = field(default_factory=lambda: dict.fromkeys([*CATEGORIES, NIGHT], 0))
    # Au-delà de la durée normale, repos et fériés compris : ce que comptent les plafonds.
    beyond: int = 0
    missing: set = field(default_factory=set)  # Règles à valider pour finir de classer.

    @property
    def outdated(self) -> bool:
        """Ses heures réelles sont inconnues : à valider de nouveau."""
        return "spans" not in self.row.figures

    @property
    def refused(self) -> int:
        """Faites mais non accordées : elles restent visibles (RG-PTG-06)."""
        figures = self.row.figures
        return figures.get("extra", 0) if self.row.extra_ok is False else 0


def entity_of(row):
    """Employeur : celui du contrat retenu, sinon la société de l'établissement."""
    contract = row.contract
    return contract.legal_entity_id if contract else row.department.establishment.legal_entity_id


def _rebuilt(row) -> list:
    """Heures réelles d'une journée validée avant le lot HR-L6, relues dans les pointages ; rien si
    elles ne donnent pas la durée validée."""
    sheet = attendance.find(row.employee_id, row.department_id, row.work_date)
    if sheet is None:
        return []
    values = attendance.figures(
        [(s.starts_at, s.ends_at, s.break_minutes) for s in sheet.shifts],
        sheet.presences,
        now=row.validated_at,
        tolerance=0,
        early_ok=row.early_ok,
        extra_ok=row.extra_ok,
        rest=row.break_minutes,
    )
    return values["spans"] if values["worked"] == row.figures["worked"] else []


def rest_days(rows) -> set:
    """Jours de repos travaillés d'une personne dans une semaine.

    La réponse d'un responsable l'emporte. Sinon, qui a travaillé les sept jours n'a pas eu son
    repos : c'est le dernier jour travaillé sans créneau prévu ou, à défaut, le septième."""
    said = {r.work_date: r.rest_day for r in rows if r.rest_day is not None}
    marked = {day for day, value in said.items() if value}
    worked = {r.work_date for r in rows if r.figures.get("worked")}
    if marked or len(worked) < 7:
        return marked
    planned = {r.work_date for r in rows if attendance.NO_SHIFT not in r.figures["codes"]}
    free = [d for d in worked - planned if said.get(d) is None]
    last = [d for d in worked if said.get(d) is None]
    return {max(free or last)} if last else set()


class Sorter:
    """Classe des semaines entières ; chaque journée suit les règles de sa date."""

    def __init__(self):
        self.book = social.Book()
        self.zones, self.off = {}, {}

    def zone(self, place):
        if place.pk not in self.zones:
            self.zones[place.pk] = planning.zone(place)
        return self.zones[place.pk]

    def holidays(self, place, day) -> str:
        """Nom du jour férié, ou rien ; une année lue à la fois."""
        key = place.pk, day.year
        if key not in self.off:
            year = datetime.date(day.year, 1, 1), datetime.date(day.year, 12, 31)
            self.off[key] = absences.holidays(place.pk, *year)
        return self.off[key].get(day, "")

    def pieces(self, line, entity):
        """Morceaux d'une journée sans minuit ni changement jour-nuit : (minutes, férié, nuit)."""
        row, place = line.row, line.row.department.establishment
        tz = self.zone(place)
        start = self.book.get(social.NIGHT_START, entity, row.work_date)
        end = self.book.get(social.NIGHT_END, entity, row.work_date)
        if start is None or end is None:
            line.missing |= {social.NIGHT_START, social.NIGHT_END}
            start = end = 0
        for a, b in row.figures.get("spans", ()):
            a, b = (datetime.datetime.fromisoformat(m).astimezone(datetime.UTC) for m in (a, b))
            marks, day = {a, b}, a.astimezone(tz).date()
            while day <= b.astimezone(tz).date():
                for hour in {0, start, end}:
                    mark = datetime.datetime.combine(day, datetime.time(hour), tz)
                    marks.add(mark.astimezone(datetime.UTC))
                day += DAY
            cuts = sorted(m for m in marks if a <= m <= b)
            for one, two in zip(cuts, cuts[1:], strict=False):
                local = one.astimezone(tz)
                night = (
                    start <= local.hour < end
                    if start <= end
                    else local.hour >= start or local.hour < end
                )
                minutes = int((two - one) // attendance.MINUTE)
                yield minutes, self.holidays(place, local.date()), night

    def week(self, rows) -> list[Line]:
        """Une personne, une semaine ; un compte par employeur (15.1)."""
        rest, totals, found = rest_days(rows), {}, []
        for row in rows:
            if "spans" not in row.figures and (spans := _rebuilt(row)):
                row.figures["spans"] = spans
        order = sorted(rows, key=lambda r: (r.work_date, r.figures.get("spans") or [], str(r.pk)))
        for row in order:
            entity = entity_of(row)
            total = totals.setdefault(entity, {"normal": 0, "over": 0, "days": {}})
            line = Line(row, row.work_date in rest)
            found.append(line)
            if line.outdated:
                line.minutes[UNSORTED] = row.figures.get("worked", 0)
            for minutes, holiday, night in self.pieces(line, entity):
                line.holiday = line.holiday or holiday
                if night:
                    line.minutes[NIGHT] += minutes
                if line.rest or holiday:
                    kind = self.apart(line, entity, holiday)
                    line.minutes[kind] += minutes
                    line.beyond += minutes
                else:
                    self.share(line, entity, minutes, total)
            for kind, code in RATES.items():
                if line.minutes[kind] and self.book.get(code, entity, row.work_date) is None:
                    line.missing.add(code)
        return found

    def apart(self, line, entity, holiday) -> str:
        """Repos ou férié. Un férié qui tombe le jour de repos suit la règle la plus favorable."""
        if not (line.rest and holiday):
            return REST if line.rest else HOLIDAY
        rest, off = (
            self.book.get(code, entity, line.row.work_date) or 0
            for code in (social.REST_RATE, social.HOLIDAY_RATE)
        )
        return HOLIDAY if off > rest else REST

    def share(self, line, entity, minutes, total) -> None:
        """Normales jusqu'au seuil du jour et de la semaine, puis tranches supplémentaires."""
        day = line.row.work_date
        daily = self.book.get(social.DAY_HOURS, entity, day)
        weekly = self.book.get(social.WEEK, entity, day)
        if daily is None and weekly is None:
            line.minutes[UNSORTED] += minutes
            line.missing.add(social.WEEK)
            return
        used = total["days"].get(day, 0)
        rooms = [minutes]
        if daily is not None:
            rooms.append(daily * HOUR - used)
        if weekly is not None:
            rooms.append(weekly * HOUR - total["normal"])
        normal = max(0, min(rooms))
        line.minutes[NORMAL] += normal
        total["normal"] += normal
        total["days"][day] = used + normal
        over = minutes - normal
        if not over:
            return
        line.beyond += over
        tier = self.book.get(social.FIRST_HOURS, entity, day)
        if tier is None:
            line.minutes[UNSORTED] += over
            line.missing.add(social.FIRST_HOURS)
            return
        first = max(0, min(over, tier * HOUR - total["over"]))
        line.minutes[FIRST] += first
        line.minutes[NEXT] += over - first
        total["over"] += over

    def sort(self, rows) -> dict:
        """{salarié : [journées classées]}, semaine par semaine."""
        weeks, found = {}, {}
        for row in rows:
            weeks.setdefault((row.employee_id, planning.monday(row.work_date)), []).append(row)
        for (pk, _), group in sorted(weeks.items(), key=lambda item: item[0][1]):
            found.setdefault(pk, []).extend(self.week(group))
        return found


def validated(employee_ids, first, last, statuses=(Status.VALIDATED,)):
    return TimesheetDay.objects.filter(
        employee__in=employee_ids, work_date__range=(first, last), status__in=statuses
    ).select_related("contract", "department__establishment", "employee")


def totals(lines) -> dict:
    return {kind: sum(line.minutes[kind] for line in lines) for kind in [*CATEGORIES, NIGHT]}


def of_week(employee_ids, week, departments=None) -> list[dict]:
    """Heures d'une semaine par personne. `departments` : ne montre que leur part ; les seuils
    comptent pourtant toute la semaine de la personne."""
    sorter, last, found = Sorter(), week + WEEK, []
    mine = {d.pk for d in departments} if departments is not None else None
    sheets, waiting = attendance.read(employee_ids, week, last), {}
    for sheet in sheets:
        if sheet.status != Status.VALIDATED and (mine is None or sheet.department.pk in mine):
            waiting.setdefault(sheet.employee.pk, []).append(sheet)
    lines = sorter.sort(validated(employee_ids, week, last))
    people = {s.employee.pk: s.employee for s in sheets}
    year = _year(sorter, lines, week)
    for pk, employee in people.items():
        every = lines.get(pk, [])
        shown = [x for x in every if mine is None or x.row.department_id in mine]
        if not shown and pk not in waiting:
            continue
        found.append(
            {
                "employee": employee,
                "lines": shown,
                "totals": totals(shown),
                "refused": sum(x.refused for x in shown),
                "waiting": len(waiting.get(pk, ())),
                "outdated": sum(x.outdated for x in shown),
                "missing": sorted(set().union(*(x.missing for x in shown))),
                "over_week": _over(sorter, every, social.WEEK_CAP, sum(x.beyond for x in every)),
                "over_year": _over(sorter, every, social.YEAR_CAP, year.get(pk, 0)),
            }
        )
    return sorted(found, key=lambda x: str(x["employee"]))


def _over(sorter, lines, code, minutes) -> bool:
    """Plafond atteint : l'exemple de 5.4 alerte à douze heures exactement."""
    if not lines or not minutes:
        return False
    last = lines[-1].row
    cap = sorter.book.get(code, entity_of(last), last.work_date)
    return cap is not None and minutes >= cap * HOUR


def _year(sorter, lines, week) -> dict:
    """Dépassements depuis janvier, seulement si un plafond annuel est validé."""
    if social.YEAR_CAP not in sorter.book.rows or not lines:
        return {}
    year = (week + WEEK).year
    start = datetime.date(year, 1, 1)
    rows = validated(lines, planning.monday(start), week + WEEK)
    return {
        pk: sum(x.beyond for x in every if x.row.work_date.year == year)
        for pk, every in sorter.sort(rows).items()
    }


NO_RATES = dict.fromkeys(RATES)


def rates(legal_entity_id, day) -> dict:
    """Majorations validées, en pour cent ; vide quand personne ne les a validées."""
    book = social.Book()
    return {kind: book.get(code, legal_entity_id, day) for kind, code in RATES.items()}


def rates_of(person) -> dict:
    """Celles de l'employeur de cette personne, à sa dernière journée de la semaine."""
    if not person or not person["lines"]:
        return NO_RATES
    last = person["lines"][-1].row
    return rates(entity_of(last), last.work_date)


# Repos à récupérer (RG-PTG-07). Une journée contestée garde ses heures jusqu'à la réponse.
KEPT = (Status.VALIDATED, Status.DISPUTED)


def adopt(**values):
    """Valide une règle ; celle du repos à récupérer vaut aussi pour les journées déjà validées."""
    with transaction.atomic():
        row = social.add(**values)
        _resettle(row)
    return row


def withdraw(pk):
    with transaction.atomic():
        row = social.withdraw(pk)
        _resettle(row)
    return row


def _resettle(rule) -> None:
    if rule.code != social.RECOVERY_HOURS:
        return
    rows = TimesheetDay.objects.filter(
        work_date__gte=planning.monday(rule.valid_from), status__in=KEPT
    )
    weeks = {}
    for row in rows.only("employee", "work_date", "rest_day", "figures"):
        weeks.setdefault((row.employee_id, planning.monday(row.work_date)), []).append(row)
    for (pk, week), group in sorted(weeks.items(), key=lambda item: (str(item[0][0]), item[0][1])):
        if rest_days(group):
            common.locked(Employee, pk)
            settle(pk, week)


def settle(employee_id, day) -> None:
    """Met le compteur d'accord avec les journées validées de la semaine. Chaque écart est une ligne
    de plus ; le salarié est déjà verrouillé."""
    week = planning.monday(day)
    period = {"employee": employee_id, "timesheet__work_date__range": (week, week + WEEK)}
    given = {}
    for pk, days in LeaveMovement.objects.filter(**period).values_list("timesheet", "days"):
        given[pk] = given.get(pk, 0) + days
    book = social.Book()
    if not given and social.RECOVERY_HOURS not in book.rows:
        return
    rows = list(validated([employee_id], week, week + WEEK, KEPT))
    rest, wanted, dates = rest_days(rows), {}, {r.pk: r.work_date for r in rows}
    for row in rows:
        size = book.get(social.RECOVERY_HOURS, entity_of(row), row.work_date)
        if row.work_date in rest and size:
            days = Decimal(row.figures.get("worked", 0)) / (size * HOUR)
            wanted[row.pk] = days.quantize(Decimal("0.01"), ROUND_HALF_UP)
    for pk in {*given, *wanted}:
        change = wanted.get(pk, 0) - given.get(pk, 0)
        if change:
            LeaveMovement.objects.create(
                employee_id=employee_id,
                counter=Counter.RECOVERY,
                kind=LeaveMovement.Kind.REST_WORKED,
                days=change,
                effective_on=dates.get(pk, day),
                timesheet_id=pk,
            )
