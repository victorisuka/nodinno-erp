"""Rapports des ressources humaines d'un établissement (14.3).

Des nombres et des durées, jamais un salaire. Le détail d'une absence par motif n'apparaît que
pour cinq personnes ou plus.
"""

import datetime
from collections import Counter as Tally
from decimal import Decimal

from apps.core.errors_identity import Refused
from apps.core.models import Establishment

from ..models import (
    Assignment,
    Counter,
    Department,
    LeaveRequest,
    NeedSource,
    Shift,
    StaffingRule,
    TimesheetDay,
)
from . import (
    absences,
    attendance,
    common,
    contracts,
    forecasts,
    hours,
    leave_counters,
    planning,
    social,
    trainings,
)

VIEW = "hr_report.view"
MAX_DAYS = 366
FEW = 5  # En dessous, un motif d'absence désignerait quelqu'un.
LISTED = 100
DAY, ZERO = datetime.timedelta(days=1), Decimal(0)
OVERTIME = (hours.FIRST, hours.NEXT, hours.REST, hours.HOLIDAY)
PLANNED_LEAVE = (Counter.ANNUAL, Counter.RECOVERY)  # Un droit pris n'est pas de l'absentéisme.


def ratio(part, whole) -> Decimal | None:
    return round(Decimal(part) / Decimal(whole), 4) if whole else None


class Report:
    def __init__(self, establishment_id, first, last, department_id=None):
        if last < first or (last - first).days >= MAX_DAYS:
            raise Refused(f"De 1 à {MAX_DAYS} jours par rapport.", code="PERIODE_INVALIDE")
        self.place = Establishment.objects.get(pk=establishment_id)
        self.first, self.last = first, last
        # Rien n'est travaillé demain : prévu et réel se comparent jusqu'à hier.
        self.until = min(last, common.today() - DAY)
        rows = Department.objects.filter(establishment=establishment_id).order_by("name")
        if department_id:
            rows = rows.filter(pk=department_id)
            if not rows:
                raise Department.DoesNotExist
        self.departments = {d.pk: d for d in rows}
        self.posts = {}
        posts = Assignment.objects.filter(
            department__in=self.departments, starts_on__lte=last
        ).exclude(ends_on__lt=first)
        for post in posts.order_by("-is_main", "starts_on"):
            self.posts.setdefault(post.employee_id, []).append(post)
        self.people = planning.People(self.posts, first - DAY, last + DAY)
        self.names = {p.employee_id: str(p.employee) for p in posts.select_related("employee")}

    # Présence.

    def home(self, employee_id, day) -> Assignment | None:
        return next(
            (
                p
                for p in self.posts.get(employee_id, ())
                if p.starts_on <= day and (p.ends_on is None or p.ends_on >= day)
            ),
            None,
        )

    def staff(self, day) -> dict:
        """{salarié : (affectation, contrat ou None)} ce jour-là."""
        found = {}
        for pk in self.posts:
            post = self.home(pk, day)
            if post is None:
                continue
            department = self.departments[post.department_id]
            contract = planning.contract_of(self.people, pk, department, day)
            if contract or pk not in self.people.contracts:
                found[pk] = post, contract
        return found

    def headcount(self) -> dict:
        count = Tally(
            (post.department_id, contract.kind if contract else "")
            for post, contract in self.staff(self.last).values()
        )
        order = {pk: n for n, pk in enumerate(self.departments)}
        return {
            "total": sum(count.values()),
            "rows": [
                {"department": self.departments[pk].name, "kind": kind, "count": number}
                for (pk, kind), number in sorted(
                    count.items(), key=lambda kv: (order[kv[0][0]], kv[0][1])
                )
            ],
        }

    def moves(self) -> dict:
        """Une personne qui enchaîne deux contrats n'est ni entrée ni partie."""
        arrivals, departures = set(), set()
        for pk, rows in self.people.contracts.items():
            for row in rows:
                start, end = row.starts_on, contracts.last_day(row)
                if (
                    self.first <= start <= self.last
                    and self.home(pk, start)
                    and not self.people.covering(pk, start - DAY)
                ):
                    arrivals.add(pk)
                if (
                    end
                    and self.first <= end <= self.last
                    and self.home(pk, end)
                    and not self.people.covering(pk, end + DAY)
                ):
                    departures.add(pk)
        average = Decimal(len(self.staff(self.first)) + len(self.staff(self.last))) / 2
        return {
            "arrivals": len(arrivals),
            "departures": len(departures),
            "average": average,
            "rate": ratio(len(departures), average),
        }

    # Heures.

    def time(self) -> list[dict]:
        """Par service : prévu, travaillé, absences ; et les journées encore sans validation."""
        span = self.first, self.until
        shifts = Shift.objects.filter(
            in_force=True,
            employee__isnull=False,
            schedule__department__in=self.departments,
            work_date__range=span,
        ).select_related("schedule")
        sheets = {
            (r.employee_id, r.department_id, r.work_date): r
            for r in TimesheetDay.objects.filter(
                department__in=self.departments,
                work_date__range=span,
                status=TimesheetDay.Status.VALIDATED,
            )
        }
        rows = {
            pk: {
                "department": d.name,
                "planned": 0,
                "worked": 0,
                "absent": 0,
                "unvalidated": 0,
            }
            for pk, d in self.departments.items()
        }
        open_days = set()
        for shift in shifts:
            pk = shift.schedule.department_id
            rows[pk]["planned"] += planning.minutes(shift)
            key = shift.employee_id, pk, shift.work_date
            if key not in sheets:
                open_days.add(key)
        for _, pk, _ in open_days:
            rows[pk]["unvalidated"] += 1
        for (who, pk, day), sheet in sheets.items():
            rows[pk]["worked"] += sheet.figures.get("worked", 0)
            if attendance.NO_SHOW in sheet.figures.get("codes", ()) and not self.on_leave(who, day):
                rows[pk]["absent"] += sheet.figures.get("planned", 0)
        self.reasons, self.unknown, freed = Tally(), 0, Tally()
        for pk, name, minutes in self.away():
            rows[pk]["absent"] += minutes
            freed[pk] += minutes
            self.reasons[name] += minutes
        for pk, row in rows.items():
            # Une absence accordée a libéré ses créneaux : ses heures étaient prévues aussi.
            row["rate"] = ratio(row["absent"], row["planned"] + freed[pk])
        return [r for r in rows.values() if any(r[k] for k in ("planned", "worked", "absent"))]

    def on_leave(self, employee_id, day) -> bool:
        return any(a <= day <= b for a, b in self.people.leaves.get(employee_id, ()))

    def away(self):
        """(service, motif, minutes) de chaque absence accordée, au rythme du contrat."""
        rows = (
            LeaveRequest.objects.filter(
                department__in=self.departments,
                status=LeaveRequest.Status.APPROVED,
                starts_on__lte=self.until,
                ends_on__gte=self.first,
            )
            .exclude(type__counter__in=PLANNED_LEAVE)
            .select_related("type")
        )
        for row in rows:
            first, last = max(row.starts_on, self.first), min(row.ends_on, self.until)
            week = leave_counters.rule(social.LEAVE_WEEK, row.employee_id, first)
            contract = next(iter(self.people.covering(row.employee_id, first)), None)
            weekly = contracts.terms(contract, first).weekly_hours if contract else None
            if not week or not weekly:
                self.unknown += 1
                continue
            off = absences.holidays(self.place.pk, first, last)
            days = sum(d.weekday() < week and d not in off for d in absences.days(first, last))
            yield row.department_id, row.type.name, int(days * weekly * 60 / week)

    def overtime(self) -> dict:
        """Heures au-delà de la durée normale, avec ce que le chef a noté."""
        sorter = hours.Sorter()
        rows = hours.validated(
            self.posts, planning.monday(self.first), planning.monday(self.last) + hours.WEEK
        )
        totals, detail, unsorted = {}, [], 0
        for lines in sorter.sort(rows).values():
            for line in lines:
                row = line.row
                if (
                    row.department_id not in self.departments
                    or not self.first <= row.work_date <= self.last
                ):
                    continue
                unsorted += line.minutes[hours.UNSORTED]
                extra = {kind: line.minutes[kind] for kind in OVERTIME}
                if not any(extra.values()):
                    continue
                total = totals.setdefault(row.department_id, Tally())
                total.update(extra)
                detail.append(
                    {
                        "employee": str(row.employee),
                        "department": self.departments[row.department_id].name,
                        "day": row.work_date,
                        "minutes": sum(extra.values()),
                        "note": row.note or row.rest_note,
                    }
                )
        detail.sort(key=lambda d: (d["day"], d["employee"]), reverse=True)
        return {
            "rows": [
                {"department": self.departments[pk].name, **{k: totals[pk][k] for k in OVERTIME}}
                for pk in self.departments
                if pk in totals
            ],
            "detail": detail[:LISTED],
            "more": max(0, len(detail) - LISTED),
            "unsorted": unsorted,
        }

    # Productivité.

    def _rules(self, source):
        return list(
            StaffingRule.objects.filter(department__in=self.departments, source=source).order_by(
                "created_at"
            )
        )

    def rooms(self, worked) -> dict | None:
        """Points de ménage faits par heure travaillée des services qui font les chambres."""
        rules = self._rules(NeedSource.ROOMS)
        if not rules or not forecasts.is_open(self.place.pk, "pms"):
            return None
        from apps.pms.services import forecasts as hotel

        done = hotel.cleaned(self.place.pk, self.first, self.until)
        departures, stayovers = done.get("depart", 0), done.get("recouche", 0)
        minutes = sum(worked.get(pk, 0) for pk in {r.department_id for r in rules})
        points = forecasts.points(rules[0], departures, stayovers)
        return {
            "departures": departures,
            "stayovers": stayovers,
            "points": points,
            "minutes": minutes,
            "per_hour": self.per_hour(points, minutes),
        }

    def covers(self, worked) -> list[dict]:
        rules = {}
        for rule in self._rules(NeedSource.COVERS):
            rules.setdefault(rule.department_id, set()).add(rule.outlet_ref)
        if not rules or not forecasts.is_open(self.place.pk, "pos"):
            return []
        from apps.pos.services import staffing

        found = []
        for pk, outlets in rules.items():
            wanted = [None] if None in outlets else outlets
            covers = sum(
                sum(staffing.served(self.place.pk, self.first, self.until, o).values())
                for o in wanted
            )
            minutes = worked.get(pk, 0)
            found.append(
                {
                    "department": self.departments[pk].name,
                    "covers": covers,
                    "minutes": minutes,
                    "per_hour": self.per_hour(covers, minutes),
                }
            )
        return found

    @staticmethod
    def per_hour(count, minutes) -> Decimal | None:
        return round(Decimal(count) * 60 / minutes, 2) if minutes else None

    def worked(self) -> dict:
        found = Tally()
        rows = TimesheetDay.objects.filter(
            department__in=self.departments,
            work_date__range=(self.first, self.until),
            status=TimesheetDay.Status.VALIDATED,
        )
        for pk, figures in rows.values_list("department", "figures"):
            found[pk] += figures.get("worked", 0)
        return found

    # Personnes.

    def leaves(self) -> dict:
        ids = set(self.staff(common.today()))
        balances = leave_counters.balances(ids)
        rows = [
            {"employee": self.names[pk], "days": balances[pk][Counter.ANNUAL]["available"]}
            for pk in ids
        ]
        rows = [r for r in rows if r["days"]]
        return {
            "total": sum((r["days"] for r in rows), ZERO),
            "rows": sorted(rows, key=lambda r: (-r["days"], r["employee"])),
        }


def certificates(rights, establishment_id, horizon, department_id=None) -> list[dict]:
    """Certifications exigées aujourd'hui, par fonction : combien de personnes les ont."""
    shown = trainings.matrix(
        rights,
        establishment_id,
        day=common.today(),
        horizon=horizon,
        department_id=department_id,
    )
    names = {t.pk: t.name for t in shown["trainings"]}
    count = {}
    for person in shown["people"]:
        for cell in person["cells"]:
            if cell["required"]:
                key = person["position"], names[cell["training_id"]]
                count.setdefault(key, Tally())[cell["state"]] += 1
    return [
        {
            "position": position,
            "training": training,
            **{state: tally[state] for state in trainings.STATES},
        }
        for (position, training), tally in sorted(count.items())
    ]


def build(rights, establishment_id, *, first, last, horizon, department_id=None) -> dict:
    report = Report(establishment_id, first, last, department_id)
    headcount, time, worked = report.headcount(), report.time(), report.worked()
    few = headcount["total"] < FEW
    return {
        "first": first,
        "last": last,
        "until": report.until,
        "headcount": headcount,
        "moves": report.moves(),
        "time": time,
        "absences": {
            "few": few,
            "unknown": report.unknown,
            "reasons": []
            if few
            else [{"name": n, "minutes": m} for n, m in report.reasons.most_common()],
        },
        "overtime": report.overtime(),
        "rooms": report.rooms(worked),
        "covers": report.covers(worked),
        "leaves": report.leaves(),
        "certificates": certificates(rights, establishment_id, horizon, department_id),
    }
