"""Contrôles d'un planning avant sa publication (4.3).

Trois niveaux : « blocage », rien ne permet de publier ; « alerte », un motif est exigé ;
« avertissement », l'écran le dit et c'est tout. Une règle sociale absente n'est jamais supposée :
l'écran dit que rien n'a été contrôlé.
"""

import datetime

from django.utils import timezone

from ..models import ContractKind, Shift, TrainingRequirement
from . import contracts, planning, social, trainings

BLOCK, ALERT, WARN = LEVELS = ("blocage", "alerte", "avertissement")
DAY = planning.DAY
# Avant ce nombre de jours restants, le seuil des journaliers s'annonce (3.5).
DAILY_NOTICE = 5


def _hours(count) -> str:
    whole, rest = divmod(count, 60)
    return f"{whole} h {rest:02d}" if rest else f"{whole} h"


def _issue(code, level, message, employee=None, day=None) -> dict:
    return {
        "code": code,
        "level": level,
        "message": message,
        "employee_id": employee and employee.pk,
        "day": day,
    }


class _Review:
    def __init__(self, schedule):
        self.schedule, self.issues = schedule, []
        self.department = schedule.department
        self.place = self.department.establishment
        self.tz = planning.zone(self.place)
        self.first, self.last = schedule.week, schedule.week + 6 * DAY
        self.shifts = list(
            schedule.shifts.select_related("employee", "position").order_by("starts_at")
        )
        self.staff = {s.employee_id: s.employee for s in self.shifts if s.employee_id}
        self.people = planning.People(self.staff, self.first, self.last)
        self.around = self._around()

    def _around(self) -> dict:
        """Créneaux en vigueur ailleurs ou les semaines voisines, par personne."""
        rows = (
            Shift.objects.filter(
                in_force=True,
                employee__in=self.staff,
                work_date__range=(self.first - 14 * DAY, self.last + 14 * DAY),
            )
            # La version publiée de cette semaine sera remplacée par celle-ci.
            .exclude(schedule__department=self.department, schedule__week=self.first)
        )
        found = {}
        for row in rows:
            found.setdefault(row.employee_id, []).append(row)
        return found

    def rule(self, code, what):
        value = social.value(
            code,
            country=self.country,
            legal_entity_id=self.place.legal_entity_id,
            day=self.first,
        )
        if value is None:
            self.add(
                "PROFIL_SOCIAL_MANQUANT",
                WARN,
                f"Aucune règle validée ne fixe {what} : rien n'a été contrôlé.",
            )
        return value

    def add(self, *args) -> None:
        self.issues.append(_issue(*args))

    def run(self) -> list[dict]:
        self.country = social.country()
        rest = self.rule(social.REST, "le repos entre deux jours de travail")
        week = self.rule(social.WEEK, "la durée normale d'une semaine")
        for employee in self.staff.values():
            mine = [s for s in self.shifts if s.employee_id == employee.pk]
            self.presence(employee, mine)
            every = sorted([*mine, *self.around.get(employee.pk, ())], key=lambda s: s.starts_at)
            self.overlaps(employee, every, mine)
            if rest:
                self.rests(employee, every, mine, rest)
            self.weekly_rest(employee, every)
            if week:
                self.week_length(employee, every, week)
        self.certificates()
        self.daily_workers()
        self.coverage()
        order = {level: rank for rank, level in enumerate(LEVELS)}
        return sorted(self.issues, key=lambda i: (order[i["level"]], i["day"] or self.first))

    def presence(self, employee, mine) -> None:
        """Contrat, affectation, suspension et accord du chef habituel."""
        nobody = False
        for day in sorted({s.work_date for s in mine}):
            pk = employee.pk
            if not self.people.assigned(pk, day):
                text = f"{employee} n'a aucune affectation le {day}."
                self.add("AFFECTATION_ABSENTE", BLOCK, text, employee, day)
            elif pk not in self.people.contracts:
                nobody = True
            elif not self.people.covering(pk, day):
                text = f"{employee} n'a pas de contrat en cours le {day}."
                self.add("CONTRAT_INACTIF", BLOCK, text, employee, day)
            elif self.people.suspended(pk, day):
                text = f"{employee} est absent le {day}."
                self.add("SALARIE_ABSENT", BLOCK, text, employee, day)
        if nobody:
            text = f"{employee} n'a aucun contrat signé."
            self.add("CONTRAT_ABSENT", ALERT, text, employee)
        waiting = [s.work_date for s in mine if s.borrowed and s.agreed_by_id is None]
        if waiting:
            text = f"{employee} vient d'un autre service : l'accord de son chef est attendu."
            self.add("RENFORT_SANS_ACCORD", BLOCK, text, employee, min(waiting))

    def overlaps(self, employee, every, mine) -> None:
        own = {s.pk for s in mine}
        for before, after in zip(every, every[1:], strict=False):
            if after.starts_at < before.ends_at and own & {before.pk, after.pk}:
                here = before.pk in own and after.pk in own
                text = f"{employee} a deux créneaux au même moment le {after.work_date}"
                text += "." if here else ", dont un dans un autre planning."
                self.add("CRENEAU_CHEVAUCHANT", BLOCK, text, employee, after.work_date)

    def rests(self, employee, every, mine, hours) -> None:
        own = {s.pk for s in mine}
        for before, after in zip(every, every[1:], strict=False):
            # Une coupure n'est pas un repos entre deux jours.
            if before.work_date == after.work_date or not own & {before.pk, after.pk}:
                continue
            gap = int((after.starts_at - before.ends_at).total_seconds() // 60)
            if 0 <= gap < hours * 60:
                earliest = (before.ends_at + datetime.timedelta(hours=hours)).astimezone(self.tz)
                self.add(
                    "REPOS_INSUFFISANT",
                    ALERT,
                    f"{employee} : {_hours(gap)} de repos au lieu de {hours} h avant le "
                    f"{after.work_date}. Commencer au plus tôt à {earliest:%H:%M}.",
                    employee,
                    after.work_date,
                )

    def weekly_rest(self, employee, every) -> None:
        """Sept jours travaillés de suite, même à cheval sur deux semaines."""
        days = {s.work_date for s in every}
        mine = {s.work_date for s in self.shifts if s.employee_id == employee.pk}
        for start in sorted(d for d in days if d - DAY not in days):
            end = start
            while end + DAY in days:
                end += DAY
            inside = sorted(d for d in mine if start <= d <= end)
            if inside and (end - start).days + 1 >= 7:
                text = f"{employee} : aucun jour de repos du {start} au {end}."
                self.add("REPOS_HEBDOMADAIRE_ABSENT", ALERT, text, employee, inside[-1])

    def week_length(self, employee, every, hours) -> None:
        planned = sum(planning.minutes(s) for s in every if self.first <= s.work_date <= self.last)
        extra = planned - hours * 60
        if extra > 0:
            text = f"{employee} : {_hours(planned)} prévues, dont {_hours(extra)} au-delà de "
            self.add("SEMAINE_LONGUE", WARN, f"{text}{hours} h.", employee)

    def certificates(self) -> None:
        """Certifications exigées par la fonction ou le service (RG-FOR-01) : un créneau déjà
        commencé n'est pas concerné ; un créneau déjà publié tel quel ne bloque pas les autres."""
        needs = trainings.Needs()
        if not needs.rows:
            return
        now, held, found = timezone.now(), trainings.Held(self.staff), {}
        known = set(
            Shift.objects.filter(
                in_force=True, schedule__department=self.department, schedule__week=self.first
            ).values_list("employee_id", "position_id", "starts_at", "ends_at")
        )
        for shift in self.shifts:
            if shift.employee_id is None or shift.starts_at <= now:
                continue
            asked = needs.of(shift.position_id, self.department.pk)
            for training, effect in asked.items():
                if held.on(shift.employee_id, training.pk, shift.work_date):
                    continue
                same = (shift.employee_id, shift.position_id, shift.starts_at, shift.ends_at)
                block = effect == TrainingRequirement.Effect.BLOCK and same not in known
                key = (shift.employee_id, training)
                found[key] = (*found.get(key, ()), (shift.work_date, block))
        for (employee_id, training), days in found.items():
            employee = self.staff[employee_id]
            day = min(day for day, _ in days)
            level = BLOCK if any(block for _, block in days) else ALERT
            text = f"{employee} n'a pas la certification « {training} » le {day}."
            self.add("CERTIFICATION_MANQUANTE", level, text, employee, day)

    def daily_workers(self) -> None:
        """Journaliers : jours prévus sur deux mois (3.5)."""
        daily = [
            employee
            for employee in self.staff.values()
            if any(
                c.kind == ContractKind.DAILY
                for c in self.people.contracts.get(employee.pk, ())
                if c.starts_on <= self.last and (contracts.last_day(c) or self.last) >= self.first
            )
        ]
        if not daily:
            return
        limit = self.rule(social.DAILY, "le nombre de jours d'un journalier")
        if limit is None:
            return
        for employee in daily:
            mine = {s.work_date for s in self.shifts if s.employee_id == employee.pk}
            since = contracts.add_months(max(mine), -2) + DAY
            known = (
                Shift.objects.filter(
                    in_force=True, employee=employee, work_date__range=(since, max(mine))
                )
                .exclude(schedule__department=self.department, schedule__week=self.first)
                .values_list("work_date", flat=True)
            )
            count = len({*mine, *known})
            if count >= max(1, limit - DAILY_NOTICE):
                text = (
                    f"{employee}, journalier : {count} jours prévus en deux mois, pour un seuil "
                    f"de {limit}."
                )
                level = ALERT if count >= limit else WARN
                self.add("SEUIL_JOURNALIER", level, text, employee, max(mine))

    def coverage(self) -> None:
        empty = {}
        for shift in self.shifts:
            if shift.employee_id is None:
                empty[shift.work_date] = empty.get(shift.work_date, 0) + 1
        for day, count in sorted(empty.items()):
            text = f"{count} créneau{'x' * (count > 1)} à pourvoir le {day}."
            self.add("CRENEAU_A_POURVOIR", WARN, text, None, day)
        for need in planning.needs(self.department, self.first, self.shifts):
            missing = need["required"] - need["covered"]
            if missing > 0:
                who = need["position"] or f"personne{'s' * (missing > 1)}"
                text = (
                    f"Il manque {missing} {who} le {need['day']}, de {need['starts']:%H:%M} à "
                    f"{need['ends']:%H:%M}."
                )
                self.add("BESOIN_NON_COUVERT", WARN, text, None, need["day"])


def review(schedule) -> list[dict]:
    return _Review(schedule).run()
