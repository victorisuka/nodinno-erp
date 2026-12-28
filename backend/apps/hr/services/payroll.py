"""Éléments variables de paie : ce qu'une période contient, ce qui manque, la clôture (section 7).

Le contenu se calcule en comparant ce que disent les feuilles, absences, contrats et montants
accordés à ce qui a déjà été transmis. L'écart d'une période clôturée devient une régularisation
dans la suivante, sans qu'une ligne transmise change (RG-EVP-03).
"""

import datetime
from dataclasses import dataclass, field
from decimal import Decimal

from django.db import transaction
from django.db.models import Q, Sum
from django.utils import timezone

from apps.core.context import current
from apps.core.errors_identity import Refused
from apps.core.models import AuditLog, Establishment
from apps.core.services import audit, domain_events, modules, notifications
from apps.core.services.legal_entities import VersionConflict

from ..models import (
    AbsenceType,
    Assignment,
    Contract,
    Counter,
    DeadlineNotice,
    Department,
    Employee,
    LeaveMovement,
    LeaveRequest,
    ListStatus,
    PayrollCode,
    PayrollEntry,
    PayrollItem,
    PayrollPeriod,
    PayrollWaiver,
    Shift,
    TimeEntry,
    TimesheetDay,
    TipPool,
    TipShare,
)
from . import attendance, common, contracts, hours, leave_counters, payroll_locks, planning

Status, Unit, Source = PayrollPeriod.Status, PayrollItem.Unit, PayrollItem.Source
LIVE = (Status.OPEN, Status.REVIEW)
DAY, ZERO = datetime.timedelta(days=1), Decimal(0)
# Un changement enregistré pendant une clôture se relit la fois suivante ; relire ne coûte rien.
MARGIN = datetime.timedelta(hours=1)
MAX_DAYS = 62
NOTICE_DAYS = 3  # Rappel avant la fin de la période (14.1).

HOURS = {
    hours.NORMAL: ("heures_normales", "Heures normales"),
    hours.FIRST: ("heures_sup_1", "Heures supplémentaires, 1re tranche"),
    hours.NEXT: ("heures_sup_2", "Heures supplémentaires, suite"),
    hours.REST: ("heures_repos", "Heures un jour de repos"),
    hours.HOLIDAY: ("heures_feriees", "Heures un jour férié"),
    hours.NIGHT: ("heures_nuit", "Heures de nuit"),
}
OVERTIME = (hours.FIRST, hours.NEXT)
ENTRY, EXIT, AMENDED, SUSPENDED, RESUMED = (
    "contrat_entree",
    "contrat_depart",
    "contrat_avenant",
    "contrat_suspension",
    "contrat_reprise",
)
EVENTS = {
    ENTRY: "Entrée",
    EXIT: "Départ",
    AMENDED: "Avenant au contrat",
    SUSPENDED: "Suspension du contrat",
    RESUMED: "Reprise du contrat",
}
BALANCES = {
    Counter.ANNUAL.value: ("solde_conge_annuel", "Solde de congé annuel au départ"),
    Counter.RECOVERY.value: ("solde_recuperation", "Solde de repos à récupérer au départ"),
}

TIPS = ("pourboires", "Pourboires")

SHEET, INCOMPLETE, DISPUTED, LEAVE, AMOUNT = MISSING = [
    "FEUILLE_NON_VALIDEE",
    "POINTAGE_INCOMPLET",
    "JOURNEE_CONTESTEE",
    "DEMANDE_EN_ATTENTE",
    "MONTANT_EN_ATTENTE",
]
NO_CONTRACT, NO_PAY, NO_CODE, NEGATIVE, UNEXPLAINED, LATE = ALERTS = [
    "SANS_CONTRAT",
    "PAIE_A_PRECISER",
    "SANS_CODE",
    "SOLDE_NEGATIF",
    "ABSENCE_SANS_DEMANDE",
    "JOURNEES_ANCIENNES",
]


@dataclass
class Fact:
    """Ce qui est dû à la paie pour un fait et une période."""

    employee_id: object
    contract_id: object
    element: str
    label: str
    unit: str
    value: Decimal
    source: str
    source_ref: object
    fact_period: PayrollPeriod
    day: datetime.date
    currency: str = ""
    pay: str = ""

    @property
    def key(self):
        return _key(self, self.fact_period.pk)


def _key(row, period_id):
    """Un fait daté qui change de date est un autre fait ; une durée ou un montant s'ajuste."""
    day = row.day if row.unit == Unit.FACT else None
    return row.source_ref, row.element, row.currency, period_id, day


@dataclass
class Content:
    items: list = field(default_factory=list)
    missing: list = field(default_factory=list)  # {employee, code, day, department}
    alerts: list = field(default_factory=list)  # {code, employee, detail}
    rules: list = field(default_factory=list)  # Règles sociales à valider avant la clôture.
    balances: list = field(default_factory=list)  # (salarié, compteur, jours)


# Périodes.


def periods(entity_id):
    return PayrollPeriod.objects.filter(legal_entity=entity_id).order_by("-number")


def start(entity_id, *, ends_on, starts_on=None) -> PayrollPeriod:
    """La première commence au jour choisi ; les autres suivent la précédente (RG-EVP-04)."""
    with transaction.atomic():
        last = periods(entity_id).select_for_update().first()
        if last and last.status in LIVE:
            raise Refused("Clôturez d'abord la période en cours.", code="PERIODE_EN_COURS")
        if last:
            follows = last.ends_on + DAY
            if starts_on not in (None, follows):
                raise Refused(
                    f"La période suivante commence le {follows:%d/%m/%Y}.", code="PERIODE_INVALIDE"
                )
            starts_on = follows
        if starts_on is None:
            raise Refused("Indiquez le premier jour de paie.", code="PERIODE_INVALIDE")
        if not 0 <= (ends_on - starts_on).days < MAX_DAYS:
            raise Refused(f"Une période dure de 1 à {MAX_DAYS} jours.", code="PERIODE_INVALIDE")
        row = PayrollPeriod(
            legal_entity_id=entity_id,
            number=last.number + 1 if last else 1,
            starts_on=starts_on,
            ends_on=ends_on,
        )
        common.save(row, "Une période existe déjà à ces dates.", "PERIODE_INVALIDE")
        audit.record("payroll_period.open", row, after=audit.snapshot(row))
        common.changed()
    return row


def _live(entity_id, pk, expected_version) -> PayrollPeriod:
    periods(entity_id).get(pk=pk)
    row = common.locked(PayrollPeriod, pk, expected_version)
    if row.status not in LIVE:
        raise Refused("Cette période est clôturée.", code="PERIODE_CLOTUREE")
    return row


def _move(row, action, **changes) -> None:
    common.apply(row, changes, action=f"payroll_period.{action}", message="Période modifiée.")


def review(entity_id, pk, *, expected_version) -> PayrollPeriod:
    """Ferme la saisie des chefs ; le responsable RH contrôle."""
    with transaction.atomic():
        row = _live(entity_id, pk, expected_version)
        if row.status != Status.OPEN:
            raise Refused("Cette période est déjà en contrôle.", code="PERIODE_EN_CONTROLE")
        if common.today() <= row.ends_on:
            raise Refused("Cette période n'est pas terminée.", code="PERIODE_EN_COURS")
        _move(row, "review", status=Status.REVIEW)
    return row


def reopen(entity_id, pk, *, expected_version) -> PayrollPeriod:
    """Rend la main aux chefs, avant la clôture seulement."""
    with transaction.atomic():
        row = _live(entity_id, pk, expected_version)
        if row.status != Status.REVIEW:
            raise Refused("Cette période est ouverte.", code="PERIODE_EN_COURS")
        _move(row, "reopen", status=Status.OPEN)
    return row


def waive(rights, entity_id, pk, *, employee_id, reason) -> None:
    """Clôturer sans attendre une personne ; vide, l'exception est retirée."""
    reason = common.text(reason)
    with transaction.atomic():
        row = _live(entity_id, pk, None)
        employee = Employee.objects.get(pk=employee_id)
        if employee.membership_id and employee.membership_id == rights.membership_id:
            raise Refused(
                "Une autre personne décide pour vos propres heures.",
                code="AUTO_VALIDATION_INTERDITE",
            )
        known = row.waivers.filter(employee=employee).first()
        if known:
            audit.record("payroll_period.unwaive", known, before={"reason": known.reason})
            known.delete()
        if reason:
            made = PayrollWaiver.objects.create(
                period=row, employee=employee, reason=reason, created_by_id=current().user_id
            )
            after = {"employee": str(employee.pk), "reason": reason}
            audit.record("payroll_period.waive", made, after=after)
        common.changed()


# Calcul.


class Book:
    """Périodes d'une société jusqu'à celle qu'on prépare, et à qui appartient chaque fait."""

    def __init__(self, period):
        self.period, self.entity = period, period.legal_entity_id
        rows = periods(self.entity).filter(number__lte=period.number).order_by("number")
        self.history = list(rows)
        self.history[-1] = period
        self.first = self.history[0].starts_on
        before = self.history[-2] if len(self.history) > 1 else None
        self.since = before and before.closed_at - MARGIN
        self.owners = {}

    def holder(self, day):
        return next((p for p in self.history if p.starts_on <= day <= p.ends_on), None)

    def owner(self, people, employee_id, department, day):
        """(contrat, société) dont relève un fait de ce service ce jour-là."""
        contract = planning.contract_of(people, employee_id, department, day)
        place = department.establishment
        return contract, contract.legal_entity_id if contract else place.legal_entity_id


def _rules_moved(book) -> bool:
    """Une règle ou un jour férié a changé depuis la dernière clôture : tout se relit."""
    return (
        AuditLog.objects.filter(created_at__gte=book.since)
        .filter(Q(action__startswith="social_rule.") | Q(action__startswith="holiday."))
        .exists()
    )


def _sheets(book) -> list[TimesheetDay]:
    """Journées des semaines de la période, et des semaines passées où quelque chose a changé."""
    period = book.period
    start_ = planning.monday(period.starts_on)
    rows = TimesheetDay.objects.filter(work_date__lte=period.ends_on).select_related(
        "contract", "department__establishment", "employee"
    )
    found = list(rows.filter(work_date__gte=start_))
    if book.since is None:
        return found
    past = rows.filter(work_date__lt=start_, work_date__gte=planning.monday(book.first))
    if _rules_moved(book):
        return found + list(past)
    touched = {
        (pk, planning.monday(day))
        for pk, day in past.filter(updated_at__gte=book.since).values_list("employee", "work_date")
    }
    if touched:
        rows = past.filter(
            employee__in={pk for pk, _ in touched}, work_date__gte=min(day for _, day in touched)
        )
        found += [r for r in rows if (r.employee_id, planning.monday(r.work_date)) in touched]
    return found


def _time(book, content) -> tuple[list, set, set]:
    """(faits, origines relues, (origine, période) laissées comme transmises)."""
    weeks, sorter = {}, hours.Sorter()
    for row in _sheets(book):
        weeks.setdefault((row.employee_id, planning.monday(row.work_date)), []).append(row)
    facts, refs, kept, rules = [], set(), set(), set()
    late = [
        row.pk
        for rows in weeks.values()
        for row in rows
        if row.status != TimesheetDay.Status.VALIDATED and row.work_date < book.period.starts_on
    ]
    # Transmises puis rouvertes : leur semaine garde ses lignes jusqu'à la nouvelle validation.
    reopened = set(
        PayrollItem.objects.filter(source_ref__in=late).values_list("source_ref", flat=True)
    )
    for (_, monday), rows in weeks.items():
        refs |= {r.pk for r in rows}
        done = [r for r in rows if r.status == TimesheetDay.Status.VALIDATED]
        unsettled = any(r.pk in reopened for r in rows)
        if unsettled:
            for past in book.history[:-1]:
                kept |= {(r.pk, past.pk) for r in rows}
        sunday = monday + hours.WEEK
        for line in sorter.week(done):
            row = line.row
            if hours.entity_of(row) != book.entity or row.work_date < book.first:
                continue
            if line.minutes[hours.UNSORTED] and row.work_date >= book.period.starts_on:
                rules |= line.missing or {"_"}
            for kind, minutes in line.minutes.items():
                if not minutes or kind == hours.UNSORTED:
                    continue
                # 15.1 : les heures supplémentaires vont dans la période où la semaine finit.
                holder = book.holder(sunday if kind in OVERTIME else row.work_date)
                if holder is None or (unsettled and holder.pk != book.period.pk):
                    continue
                element, label = HOURS[kind]
                facts.append(
                    Fact(
                        row.employee_id, row.contract_id, element, label, Unit.MINUTES,
                        Decimal(minutes), Source.SHEET, row.pk, holder, row.work_date,
                    )
                )  # fmt: skip
        _unexplained(book, done, content)
    content.rules = sorted(rules)
    return facts, refs, kept


def _unexplained(book, rows, content) -> None:
    """Journée validée comme absence, sans absence accordée."""
    for row in rows:
        if (
            row.work_date >= book.period.starts_on
            and attendance.NO_SHOW in row.figures["codes"]
            and hours.entity_of(row) == book.entity
            and not LeaveRequest.objects.filter(
                employee=row.employee_id,
                status=LeaveRequest.Status.APPROVED,
                starts_on__lte=row.work_date,
                ends_on__gte=row.work_date,
            ).exists()
        ):
            content.alerts.append(
                {"code": UNEXPLAINED, "employee": row.employee, "detail": str(row.work_date)}
            )


def _shares(book, row) -> list:
    """Jours d'une absence dans chaque période ; leur somme est exactement son décompte."""
    marks = [p for p in book.history if p.starts_on <= row.ends_on and p.ends_on >= row.starts_on]
    if not marks:
        return []
    if row.starts_on >= marks[0].starts_on and row.ends_on <= marks[0].ends_on:
        return [(marks[0], row.days)]

    def until(day):
        """Jours comptés jusqu'à cette date."""
        if day < row.starts_on:
            return ZERO
        if day >= row.ends_on:
            return row.days
        place = row.department.establishment_id
        return leave_counters.tally(row.employee_id, row.type, place, row.starts_on, day)

    try:
        shares = [(p, until(p.ends_on) - until(p.starts_on - DAY)) for p in marks]
    except Refused:  # La règle de décompte a été retirée depuis : tout part avec le premier jour.
        shares = [(marks[0], row.days)] if row.starts_on >= marks[0].starts_on else []
    return [(p, days) for p, days in shares if days]


def element_of(type_) -> str:
    return f"absence_{type_.code or type_.pk}"


def _leaves(book, content) -> tuple[list, set]:
    period = book.period
    due = Q(ends_on__gte=period.starts_on, status=LeaveRequest.Status.APPROVED)
    if book.since:
        due |= Q(updated_at__gte=book.since)
    rows = list(
        LeaveRequest.objects.filter(due, starts_on__lte=period.ends_on, ends_on__gte=book.first)
        .select_related("type", "department__establishment", "employee")
        .order_by("starts_on")
    )
    if not rows:
        return [], set()
    people = planning.People({r.employee_id for r in rows}, book.first, period.ends_on)
    facts, vague = [], set()
    for row in rows:
        contract, entity = book.owner(people, row.employee_id, row.department, row.starts_on)
        if entity != book.entity or row.status != LeaveRequest.Status.APPROVED:
            continue
        for holder, days in _shares(book, row):
            first = max(row.starts_on, holder.starts_on)
            facts.append(
                Fact(
                    row.employee_id, contract and contract.pk, element_of(row.type),
                    row.type.name, Unit.DAYS, days, Source.LEAVE, row.pk, holder, first,
                    pay=row.type.pay,
                )
            )  # fmt: skip
            if row.type.pay == AbsenceType.Pay.UNKNOWN and holder is period:
                vague.add(row.type.name)
    content.alerts += [{"code": NO_PAY, "employee": None, "detail": n} for n in sorted(vague)]
    return facts, {r.pk for r in rows}


def _contracts(book, content) -> tuple[list, set]:
    rows = list(
        Contract.objects.filter(legal_entity=book.entity, signed_on__isnull=False)
        .exclude(status=Contract.Status.ABANDONED)
        .filter(starts_on__lte=book.period.ends_on)
        .select_related("employee")
        .prefetch_related("versions", "suspensions")
    )
    facts, refs, gone = [], set(), []
    for row in rows:
        end = contracts.last_day(row)
        events = [(ENTRY, row.pk, row.starts_on), (EXIT, row.pk, end)]
        events += [
            (AMENDED, v.pk, v.effective_on)
            for v in row.versions.all()
            if v.number > 1 and v.signed_on
        ]
        for pause in row.suspensions.all():
            events += [
                (SUSPENDED, pause.pk, pause.starts_on),
                (RESUMED, pause.pk, pause.resumed_on),
            ]
        for element, ref, day in events:
            refs.add(ref)
            holder = day and book.holder(day)
            if holder:
                label = f"{EVENTS[element]} le {day:%d/%m/%Y}"
                facts.append(
                    Fact(
                        row.employee_id, row.pk, element, label, Unit.FACT, Decimal(1),
                        Source.CONTRACT, ref, holder, day,
                    )
                )  # fmt: skip
        if end and book.first <= end <= book.period.ends_on:
            gone.append((row, end))
    content.items += _settlements(book, gone, content)
    return facts, refs


def _settlements(book, gone, content) -> list[Fact]:
    """RG-CGE-10 : au départ, le solde de congé passe en paie. Négatif, il est seulement signalé."""
    if not gone:
        return []
    ids = {row.employee_id for row, _ in gone}
    staying = {
        c.employee_id
        for c in Contract.objects.filter(employee__in=ids, signed_on__isnull=False).exclude(
            status=Contract.Status.ABANDONED
        )
        if (contracts.last_day(c) or datetime.date.max) > book.period.ends_on
    }
    found, seen = [], set()
    balances = leave_counters.balances(ids - staying)
    for row, end in sorted(gone, key=lambda pair: pair[1], reverse=True):
        pk = row.employee_id
        if pk in staying or pk in seen:
            continue
        seen.add(pk)
        for counter, (element, label) in BALANCES.items():
            left = balances[pk][counter]["available"]
            if left < 0 and end < book.period.starts_on:
                continue
            if left < 0:
                content.alerts.append(
                    {"code": NEGATIVE, "employee": row.employee, "detail": str(left)}
                )
            elif left:
                content.balances.append((pk, counter, left))
                found.append(
                    Fact(
                        pk, row.pk, element, label, Unit.DAYS, left, Source.CONTRACT, row.pk,
                        book.holder(end), end,
                    )
                )  # fmt: skip
    return found


def _amounts(book) -> tuple[list, set]:
    rows = PayrollEntry.objects.filter(legal_entity=book.entity).select_related("rubric")
    facts, refs = [], set()
    for row in rows:
        refs.add(row.pk)
        if row.status != PayrollEntry.Status.APPROVED:
            continue
        for holder in _spread(book, row):
            facts.append(
                Fact(
                    row.employee_id, row.contract_id, f"rubrique_{row.rubric_id}",
                    row.rubric.name, Unit.AMOUNT, row.amount, Source.ENTRY, row.pk, holder,
                    max(row.starts_on, holder.starts_on), currency=row.currency,
                )
            )  # fmt: skip
    return facts, refs


def _tips(book) -> tuple[list, set]:
    """Parts de pourboires réparties : l'argent est en compte de tiers, la paie reprend la part."""
    rows = TipShare.objects.filter(
        legal_entity=book.entity,
        amount__gt=0,
        pool__status=TipPool.Status.DISTRIBUTED,
        pool__ends_on__lte=book.period.ends_on,
    ).select_related("pool")
    facts = [
        Fact(
            row.employee_id, row.contract_id, *TIPS, Unit.AMOUNT, row.amount, Source.TIPS, row.pk,
            book.holder(row.pool.ends_on) or book.history[0], row.pool.ends_on,
            currency=row.pool.currency,
        )
        for row in rows
    ]  # fmt: skip
    return facts, {row.pk for row in rows}


def _spread(book, row) -> list:
    """Périodes d'un montant : une fois, ou chaque période qu'il touche."""
    if row.repeats:
        end = row.ends_on or datetime.date.max
        return [p for p in book.history if p.starts_on <= end and p.ends_on >= row.starts_on]
    if row.starts_on > book.period.ends_on:
        return []
    # Daté d'avant la première période, il part avec elle.
    return [book.holder(row.starts_on) or book.history[0]]


def _unvalidated(book, people, ids, first, last):
    """Journées finies de la société qui attendent encore une validation."""
    for sheet in attendance.read(ids, first, last):
        if sheet.status == TimesheetDay.Status.VALIDATED or not sheet.over:
            continue
        if sheet.away and not sheet.entries:
            continue
        if book.owner(people, sheet.employee.pk, sheet.department, sheet.day)[1] == book.entity:
            yield sheet


def _left_behind(book) -> int:
    """Journées de périodes closes encore sans validation, ouvertes par un chef ou non.

    Une journée que personne n'a regardée n'a pas de ligne : on la retrouve chez les personnes
    pour qui la clôture n'a pas attendu, et dans les pointages reçus après elle.
    """
    total = 0
    for past in book.history[:-1]:
        days = (past.starts_on, past.ends_on)
        late = TimeEntry.objects.filter(
            received_at__gte=past.closed_at - MARGIN, at__date__range=(days[0], days[1] + DAY)
        )
        ids = {
            *past.waivers.values_list("employee", flat=True),
            *late.values_list("employee", flat=True),
            *TimesheetDay.objects.filter(work_date__range=days)
            .exclude(status=TimesheetDay.Status.VALIDATED)
            .values_list("employee", flat=True),
        }
        if ids:
            people = planning.People(ids, *days)
            total += sum(1 for _ in _unvalidated(book, people, ids, *days))
    return total


def _missing(book) -> list[dict]:
    period, found = book.period, []
    first, last = period.starts_on, min(period.ends_on, common.today())
    window = {"starts_on__lte": last}
    ids = set(
        Assignment.objects.filter(**window)
        .filter(Q(ends_on__isnull=True) | Q(ends_on__gte=first))
        .values_list("employee", flat=True)
    )
    ids |= set(
        Shift.objects.filter(
            in_force=True, employee__isnull=False, work_date__range=(first, last)
        ).values_list("employee", flat=True)
    )
    ids |= set(
        TimesheetDay.objects.filter(work_date__range=(first, last)).values_list(
            "employee", flat=True
        )
    )
    people = planning.People(ids, first, last)

    def add(employee, code, day, department=None):
        found.append({"employee": employee, "code": code, "day": day, "department": department})

    def ours(employee_id, department, day) -> bool:
        return book.owner(people, employee_id, department, day)[1] == book.entity

    for sheet in _unvalidated(book, people, ids, first, last):
        if sheet.status == TimesheetDay.Status.DISPUTED:
            code = DISPUTED
        elif attendance.INCOMPLETE & set(sheet.figures["codes"]):
            code = INCOMPLETE
        else:
            code = SHEET
        add(sheet.employee, code, sheet.day, sheet.department)
    open_ = Q(status__in=(LeaveRequest.Status.ASKED, LeaveRequest.Status.OFFERED))
    asked = LeaveRequest.objects.filter(
        open_ | Q(status=LeaveRequest.Status.APPROVED, cancel_asked=True),
        starts_on__lte=period.ends_on,
        ends_on__gte=first,
    ).select_related("employee", "department__establishment")
    for row in asked:
        if ours(row.employee_id, row.department, row.starts_on):
            add(row.employee, LEAVE, row.starts_on, row.department)
    amounts = PayrollEntry.objects.filter(
        legal_entity=book.entity,
        status=PayrollEntry.Status.PROPOSED,
        starts_on__lte=period.ends_on,
    ).select_related("employee")
    for row in amounts:
        add(row.employee, AMOUNT, row.starts_on)
    return sorted(found, key=lambda m: (str(m["employee"]), m["day"]))


def _changes(book, facts, refs, kept=()) -> list[Fact]:
    """Ce qui reste à transmettre : le dû moins ce qui est déjà parti."""
    due = {}
    for fact in facts:
        if fact.key in due:
            due[fact.key].value += fact.value
        else:
            due[fact.key] = fact
    if len(book.history) == 1 or not refs:
        return list(due.values())
    by_id = {p.pk: p for p in book.history}
    sent = {}
    rows = PayrollItem.objects.filter(
        source_ref__in=refs, fact_period__legal_entity=book.entity
    ).exclude(element__in=[element for element, _ in BALANCES.values()])
    for item in rows.order_by("created_at"):
        if (item.source_ref, item.fact_period_id) in kept:
            continue
        key = _key(item, item.fact_period_id)
        total = sent[key][1] if key in sent else ZERO
        sent[key] = item, total + item.value
    for key, (item, total) in sent.items():
        if key in due:
            due[key].value -= total
        elif total:
            due[key] = Fact(
                item.employee_id, item.contract_id, item.element, item.label, item.unit, -total,
                item.source, item.source_ref, by_id[item.fact_period_id], item.day,
                item.currency, item.pay,
            )  # fmt: skip
    return [fact for fact in due.values() if fact.value]


def content(period) -> Content:
    """Période close : ses lignes. Sinon, ce qu'elle contiendrait maintenant."""
    if period.status not in LIVE:
        rows = period.items.select_related("fact_period")
        return Content(items=list(rows))
    book, found = Book(period), Content()
    facts, refs, kept = _time(book, found)
    found.items += _changes(book, facts, refs, kept)
    for part in (_leaves(book, found), _contracts(book, found), _amounts(book), _tips(book)):
        found.items += _changes(book, *part)
    found.missing = _missing(book)
    _more_alerts(book, found)
    return found


def _more_alerts(book, found) -> None:
    ids = {i.employee_id for i in found.items if i.contract_id is None}
    names = Employee.objects.filter(pk__in=ids).order_by("last_name", "first_name")
    found.alerts += [{"code": NO_CONTRACT, "employee": e, "detail": ""} for e in names]
    known = set(
        PayrollCode.objects.filter(legal_entity=book.entity).values_list("element", flat=True)
    )
    if known:
        labels = {i.element: _short(i) for i in found.items if i.element not in known}
        found.alerts += [
            {"code": NO_CODE, "employee": None, "detail": name} for name in sorted(labels.values())
        ]
    late = _left_behind(book)
    if late:
        found.alerts.append({"code": LATE, "employee": None, "detail": str(late)})


def _short(item) -> str:
    return EVENTS.get(item.element, item.label)


# Clôture.


def close(entity_id, pk, *, expected_version) -> PayrollPeriod:
    with transaction.atomic():
        row = _live(entity_id, pk, expected_version)
        if row.status != Status.REVIEW:
            raise Refused("Passez d'abord cette période en contrôle.", code="PERIODE_EN_COURS")
        now, found = timezone.now(), content(row)
        excused = set(row.waivers.values_list("employee", flat=True))
        left = {str(m["employee"]) for m in found.missing if m["employee"].pk not in excused}
        if left:
            raise Refused(
                f"Il manque des validations pour : {', '.join(sorted(left)[:5])}"
                f"{'…' if len(left) > 5 else ''}.",
                code="PERIODE_INCOMPLETE",
            )
        if found.rules:
            raise Refused(
                "Des heures ne sont pas classées : validez d'abord les règles du profil social.",
                code="PROFIL_SOCIAL_MANQUANT",
            )
        PayrollItem.objects.bulk_create(
            [
                PayrollItem(
                    organisation_id=current().organisation_id,
                    created_by_id=current().user_id,
                    period=row,
                    fact_period=i.fact_period,
                    employee_id=i.employee_id,
                    contract_id=i.contract_id,
                    element=i.element,
                    label=i.label[:160],
                    unit=i.unit,
                    value=i.value,
                    currency=i.currency,
                    pay=i.pay,
                    source=i.source,
                    source_ref=i.source_ref,
                    day=i.day,
                )
                for i in found.items
            ],
            batch_size=2000,
        )
        for employee_id, counter, days in found.balances:
            common.locked(Employee, employee_id)
            if leave_counters.balance(employee_id, counter)["available"] != days:
                raise VersionConflict
            LeaveMovement.objects.create(
                employee_id=employee_id,
                counter=counter,
                kind=LeaveMovement.Kind.SETTLED,
                days=-days,
                effective_on=row.ends_on,
                created_by_id=current().user_id,
            )
        _move(row, "close", status=Status.CLOSED, closed_at=now, closed_by_id=current().user_id)
        domain_events.publish(
            "hr.payroll_period_closed",
            {
                "period_id": str(row.pk),
                "legal_entity_id": str(entity_id),
                "starts_on": row.starts_on.isoformat(),
                "ends_on": row.ends_on.isoformat(),
            },
            producer="hr",
        )
    return row


# Synthèse.


def previous(period):
    return periods(period.legal_entity_id).filter(number=period.number - 1).first()


def sums(period) -> dict:
    """{(salarié, élément, devise) : total} d'une période close, régularisations comprises."""
    if period is None:
        return {}
    rows = period.items.values_list("employee", "element", "currency")
    return {tuple(row[:3]): row[3] for row in rows.annotate(total=Sum("value")).order_by()}


def pending(establishment_id) -> list[str]:
    """Le module ne se désactive pas pendant un contrôle (9.3)."""
    rows = PayrollPeriod.objects.filter(
        status=Status.REVIEW,
        legal_entity__in=Establishment.objects.filter(pk=establishment_id).values("legal_entity"),
    )
    return [f"période de paie du {p.starts_on:%d/%m/%Y} en contrôle" for p in rows]


def warn() -> int:
    """Trois jours avant la fin d'une période : au service RH et aux chefs, une seule fois."""
    today, count = common.today(), 0
    situation = modules.situation(fresh=True)
    rows = PayrollPeriod.objects.filter(
        status=Status.OPEN, ends_on__gte=today, ends_on__lte=today + NOTICE_DAYS * DAY
    )
    for row in rows:
        places = {
            pk
            for pk in Establishment.objects.filter(legal_entity=row.legal_entity_id).values_list(
                "pk", flat=True
            )
            if situation.state(pk, "hr") == modules.State.ACTIVE
        }
        if not places:
            continue
        with transaction.atomic():
            _, new = DeadlineNotice.objects.get_or_create(
                kind=DeadlineNotice.Kind.PAYROLL,
                object_id=row.pk,
                due_on=row.ends_on,
                days=NOTICE_DAYS,
            )
            if not new:
                continue
            told = {
                member.pk
                for place in places
                for member in notifications.holders(payroll_locks.CLOSE, place)
            }
            chiefs = Department.objects.filter(
                establishment__in=places,
                status=ListStatus.ACTIVE,
                manager__status=ListStatus.ACTIVE,
                manager__membership__status=notifications.Membership.Status.ACTIVE,
            )
            told |= set(chiefs.values_list("manager__membership", flat=True))
            for member in told:
                notifications.notify(member, "employee.payroll_ending", day=row.ends_on.isoformat())
            count += 1
    return count
