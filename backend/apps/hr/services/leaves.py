"""Demandes d'absence : demander, répondre, annuler (sections 6.4, 6.5 et 11.1).

Le chef répond dans ses services ; au-delà d'un seuil, une seconde personne qui voit tout
l'établissement donne aussi son accord. Le type d'une absence médicale ou familiale n'est montré
qu'au service RH : ni notification, ni évènement, ni message ne le cite.
"""

import datetime

from django.db import IntegrityError, transaction
from django.db.models import Q
from django.utils import timezone

from apps.core.context import current
from apps.core.errors_identity import Refused
from apps.core.models import Membership
from apps.core.services import audit, domain_events, notifications, parameters

from ..models import (
    AbsenceType,
    Department,
    Employee,
    LeaveRequest,
    ListStatus,
    Schedule,
    Shift,
)
from . import (
    absences,
    assignments,
    common,
    contracts,
    payroll_locks,
    planning,
    publishing,
    scope,
    social,
)
from . import leave_counters as counters

APPROVE, ADJUST = "leave_request.approve", "leave_balance.adjust"
PRIVATE = "employee.view_private"
SECOND, ADVANCE = "hr.leave_second_days", "hr.leave_advance_days"
Status = LeaveRequest.Status
OPEN = (Status.ASKED, Status.OFFERED)
LIVE = (*OPEN, Status.APPROVED)
DAY = datetime.timedelta(days=1)
MAX_SPAN = 366
OVERLAP = "Une autre absence est déjà enregistrée à ces dates."


# Lecture.


def visible(rights):
    """Demandes des services où la personne répond."""
    return LeaveRequest.objects.filter(
        department__in=scope.departments(rights, APPROVE).values("pk")
    ).select_related("employee", "type", "department__establishment", "first_by", "closed_by")


def reads_type(rights, row) -> bool:
    """Une maladie, une maternité ou un deuil ne se lit qu'au service RH (6.1)."""
    return not row.type.discreet or rights.has(PRIVATE, row.department.establishment_id)


def is_wide(rights, row) -> bool:
    places = scope.wide(rights, APPROVE)
    return places == scope.EVERYWHERE or row.department.establishment_id in places


def _own(rights, row) -> bool:
    return row.employee.membership_id is not None and (
        row.employee.membership_id == rights.membership_id
    )


def can_answer(rights, row) -> bool:
    """Cette personne peut accepter cette demande maintenant (RG-CGE-08)."""
    if row.status != Status.ASKED or _own(rights, row):
        return False
    if row.first_by_id is None:
        return True
    return is_wide(rights, row) and row.first_by_id != current().user_id


def can_cancel(rights, row) -> bool:
    """Annuler une absence accordée exige le même niveau d'accord (RG-CGE-06)."""
    if row.status not in LIVE or _own(rights, row):
        return False
    return row.status != Status.APPROVED or not row.needs_second or is_wide(rights, row)


def surroundings(row) -> dict:
    """Ce que le chef regarde avant de répondre : absents, créneaux et besoins (6.4)."""
    same = (
        LeaveRequest.objects.filter(
            department=row.department_id,
            status=Status.APPROVED,
            starts_on__lte=row.ends_on,
            ends_on__gte=row.starts_on,
        )
        .exclude(employee=row.employee_id)
        .select_related("employee")
        .order_by("starts_on")
    )
    shifts = Shift.objects.filter(
        employee=row.employee_id, in_force=True, work_date__range=(row.starts_on, row.ends_on)
    )
    return {"absent": list(same), "shifts": shifts.count(), "uncovered": _uncovered(row)}


def _uncovered(row) -> int:
    """Besoins de ces jours qui manqueront de monde sans cette personne, planning publié."""
    tz, total = planning.zone(row.department.establishment), 0
    schedules = Schedule.objects.filter(
        department=row.department_id,
        status=Schedule.Status.PUBLISHED,
        week__range=(planning.monday(row.starts_on), row.ends_on),
    )
    present = [
        s
        for schedule in schedules.prefetch_related("shifts")
        for s in schedule.shifts.all()
        if s.employee_id != row.employee_id
    ]
    needs = planning.StaffingNeed.objects.filter(
        department=row.department_id, work_date__range=(row.starts_on, row.ends_on)
    )
    for need in needs:
        total += planning.covered(need, present, tz) < need.required
    return total


# Contrôles.


def _dates(starts_on, ends_on) -> None:
    if ends_on < starts_on:
        raise Refused("La fin précède le début.", code="PERIODE_INVALIDE")
    if (ends_on - starts_on).days >= MAX_SPAN:
        raise Refused("Une absence dure un an au plus.", code="PERIODE_INVALIDE")


def _place(employee, day) -> Department:
    """Service de la personne à son premier jour d'absence."""
    row = assignments.pick(employee.assignments.select_related("department"), day)
    if row is None or row.starts_on > day or (row.ends_on and row.ends_on < day):
        raise Refused("Aucun service n'est enregistré à cette date.", code="SANS_AFFECTATION")
    return row.department


def _check_contract(employee_id, first, last) -> None:
    """Pas d'absence hors du contrat ; sans contrat signé, le planning le signale déjà."""
    people = planning.People([employee_id], first, last)
    if employee_id in people.contracts and not all(
        people.covering(employee_id, day) for day in (first, last)
    ):
        raise Refused("Le contrat de travail ne couvre pas toutes ces dates.", code="HORS_CONTRAT")


def _suspends(type_, employee_id, day) -> bool:
    """Une maladie interrompt un congé, si le profil social le prévoit (RG-CGE-05)."""
    return type_.code == absences.SICKNESS and bool(
        counters.rule(social.SICK_IN_LEAVE, employee_id, day)
    )


def _crossed(employee_id, first, last, own=None):
    rows = LeaveRequest.objects.filter(
        employee=employee_id, starts_on__lte=last, ends_on__gte=first
    )
    return rows.exclude(pk=own).select_related("type")


def _check_overlap(employee_id, type_, first, last, own=None, states=LIVE) -> None:
    rows = _crossed(employee_id, first, last, own).filter(status__in=states)
    if _suspends(type_, employee_id, first):
        rows = rows.exclude(status=Status.APPROVED, type__counter__gt="")
    if rows.exists():
        raise Refused(OVERLAP, code="ABSENCE_CHEVAUCHANTE")


def _check_service(employee_id, type_, first) -> None:
    """Droit au congé annuel après une durée de service, si une règle le dit."""
    if type_.code != absences.ANNUAL:
        return
    months = counters.rule(social.LEAVE_SERVICE, employee_id, first)
    start = counters.hired_on(employee_id, first)
    if months and start and first < contracts.add_months(start, months):
        raise Refused(
            f"Le congé annuel s'ouvre après {months} mois de service.", code="DROIT_NON_OUVERT"
        )


def _check_closed(department, type_, employee_id, first, last) -> None:
    """Forte saison ; jamais opposée à une maladie ni à un événement familial."""
    if not type_.limited:
        return
    for period in absences.closed(department, first, last):
        start, end = max(first, period.starts_on), min(last, period.ends_on or last)
        if not period.max_absent:
            raise Refused(f"Congés fermés à ces dates : {period.reason}.", code="PERIODE_FERMEE")
        away = list(
            LeaveRequest.objects.filter(
                department=department,
                status=Status.APPROVED,
                starts_on__lte=end,
                ends_on__gte=start,
            )
            .exclude(employee=employee_id)
            .values_list("employee", "starts_on", "ends_on")
        )
        for day in absences.days(start, end):
            if len({who for who, a, b in away if a <= day <= b}) >= period.max_absent:
                raise Refused(
                    f"Trop de personnes déjà absentes un de ces jours : {period.reason}.",
                    code="ABSENTS_TROP_NOMBREUX",
                )


def _check_balance(employee_id, type_, days, place, held=False) -> None:
    """`held` : la demande est déjà comptée « en attente »."""
    if not type_.counter:
        return
    left = counters.balance(employee_id, type_.counter)["available"] - (0 if held else days)
    if left < -parameters.get(ADVANCE, place):
        raise Refused("Le solde disponible ne suffit pas.", code="SOLDE_INSUFFISANT")


def _measure(employee, type_, starts_on, ends_on, own=None) -> tuple:
    """Service et jours décomptés, après tous les contrôles d'une demande."""
    _dates(starts_on, ends_on)
    department = _place(employee, starts_on)
    _check_contract(employee.pk, starts_on, ends_on)
    _check_overlap(employee.pk, type_, starts_on, ends_on, own)
    days = counters.count(employee.pk, type_, department.establishment_id, starts_on, ends_on)
    if type_.max_days and days > type_.max_days:
        raise Refused(
            f"Ce type d'absence donne {type_.max_days} jour(s) par événement.",
            code="QUOTA_DEPASSE",
        )
    _check_service(employee.pk, type_, starts_on)
    _check_closed(department, type_, employee.pk, starts_on, ends_on)
    return department, days


def _second(type_, days, place) -> bool:
    return type_.limited and days > parameters.get(SECOND, place)


def askable():
    """Types qu'un salarié demande ; une absence non justifiée se constate."""
    return (
        absences.types().filter(status=ListStatus.ACTIVE).exclude(proof=AbsenceType.Proof.FINDING)
    )


def preview(employee, *, type_id, starts_on, ends_on) -> dict:
    """Jours décomptés et solde restant, avant d'envoyer."""
    type_ = askable().get(pk=type_id)
    before = counters.balance(employee.pk, type_.counter)["available"] if type_.counter else None
    found = {"days": None, "available": before, "left": None, "code": "", "message": ""}
    try:
        department, found["days"] = _measure(employee, type_, starts_on, ends_on)
        if type_.counter:
            found["left"] = before - found["days"]
        _not_past(type_, starts_on)
        _check_balance(employee.pk, type_, found["days"], department.establishment_id)
    except Refused as refusal:
        found["code"], found["message"] = refusal.detail.code, str(refusal.detail)
    return found


def _not_past(type_, starts_on) -> None:
    if type_.limited and starts_on < common.today():
        raise Refused("Cette date est déjà passée.", code="DATE_PASSEE")


# Personnes à prévenir.


def _tell(membership_id, kind, row, **more) -> None:
    if membership_id is None:
        return
    if Membership.objects.filter(pk=membership_id, status=Membership.Status.ACTIVE).exists():
        notifications.notify(
            membership_id,
            f"employee.leave_{kind}",
            start=row.starts_on.isoformat(),
            end=row.ends_on.isoformat(),
            **more,
        )


def _tell_wide(kind, row) -> None:
    """Ceux qui répondent pour tout l'établissement, sauf la personne et le premier accord."""
    place = row.department.establishment_id
    everyone = {m.pk for m in notifications.holders(scope.VIEW_ALL, place)}
    for member in notifications.holders(APPROVE, place):
        mine = member.pk == row.employee.membership_id or member.user_id == row.first_by_id
        if member.pk in everyone and not mine:
            _tell(member.pk, kind, row, name=str(row.employee))


def _tell_chief(kind, row) -> None:
    manager = row.department.manager
    if manager and manager.membership_id and manager.pk != row.employee_id:
        _tell(manager.membership_id, kind, row, name=str(row.employee))
    else:
        _tell_wide(kind, row)


# Demander.


def _create(employee_id, type_, starts_on, ends_on) -> LeaveRequest:
    employee = common.open_file(employee_id)
    department, days = _measure(employee, type_, starts_on, ends_on)
    place = department.establishment_id
    _check_balance(employee.pk, type_, days, place)
    row = LeaveRequest.objects.create(
        employee=employee,
        type=type_,
        department=department,
        starts_on=starts_on,
        ends_on=ends_on,
        days=days,
        requested_by_id=current().user_id,
        needs_second=_second(type_, days, place),
    )
    audit.record("leave_request.create", row, after=_trace(row))
    common.changed()
    return row


def _trace(row) -> dict:
    """Le journal garde les dates et les jours, jamais le type."""
    return {
        "employee": str(row.employee_id),
        "starts_on": str(row.starts_on),
        "ends_on": str(row.ends_on),
        "days": str(row.days),
        "status": row.status,
    }


def ask(employee, *, type_id, starts_on, ends_on) -> LeaveRequest:
    """Par le salarié lui-même."""
    with transaction.atomic():
        type_ = askable().get(pk=type_id)
        _not_past(type_, starts_on)
        row = _create(employee.pk, type_, starts_on, ends_on)
        _tell_chief("asked", row)
    return row


def enter(rights, *, employee_id, type_id, starts_on, ends_on) -> LeaveRequest:
    """Par le chef, pour une personne sans compte, ou pour constater une absence."""
    with transaction.atomic():
        employee = scope.employees(rights, APPROVE).get(pk=employee_id)
        type_ = absences.types().filter(status=ListStatus.ACTIVE).get(pk=type_id)
        finding = type_.proof == AbsenceType.Proof.FINDING
        if employee.membership_id and employee.membership_id == rights.membership_id:
            raise Refused(
                "Faites votre propre demande depuis « Mon espace ».", code="APPROBATION_PROPRE"
            )
        if finding and starts_on > common.today():
            raise Refused("Une absence se constate le jour même ou après.", code="DATE_INVALIDE")
        if finding:
            publishing.lock_departments(employee.pk, starts_on, ends_on)
        row = _create(employee.pk, type_, starts_on, ends_on)
        assignments.writable(rights, row.department_id, APPROVE)
        _guard(rights, row, starts_on)
        if finding:
            _grant(row)
    return row


# Répondre.


def _found(rights, pk, expected_version, lock=False) -> LeaveRequest:
    """Demande verrouillée. Services, puis salarié, puis demande : même ordre qu'une publication."""
    seen = visible(rights).get(pk=pk)
    assignments.writable(rights, seen.department_id, APPROVE)
    if lock:
        publishing.lock_departments(
            seen.employee_id, seen.starts_on, seen.ends_on, seen.department_id
        )
    return _locked(pk, seen.employee_id, expected_version)


def _locked(pk, employee_id, expected_version) -> LeaveRequest:
    common.locked(Employee, employee_id)
    common.locked(LeaveRequest, pk, expected_version)
    return LeaveRequest.objects.select_related(
        "employee", "type", "department__establishment", "department__manager"
    ).get(pk=pk)


def _guard(rights, row, first) -> None:
    """Après la clôture de la paie, seul le service RH change une absence (RG-CGE-07)."""
    entity = planning.employer(row.employee_id, row.department, row.starts_on)
    payroll_locks.guard(rights, row.department.establishment_id, entity, first, row.ends_on)


def _answerable(rights, row) -> None:
    if row.status not in OPEN:
        raise Refused("Cette demande a déjà reçu sa réponse.", code="DEMANDE_CLOSE")
    if _own(rights, row):
        raise Refused("Personne ne répond à sa propre demande.", code="APPROBATION_PROPRE")
    if row.first_by_id:
        if not is_wide(rights, row):
            raise Refused(
                "Cette demande attend l'accord d'une personne qui voit tout l'établissement.",
                code="SECOND_ACCORD_REQUIS",
            )
        if row.first_by_id == current().user_id:
            raise Refused("Une autre personne donne le second accord.", code="APPROBATION_PROPRE")


def _touch(row, action, **changes) -> None:
    before = _trace(row)
    for field, value in changes.items():
        setattr(row, field, value)
    row.version += 1
    row.save()
    extra = {"reason": row.answer} if changes.get("answer") else {}
    audit.record(f"leave_request.{action}", row, before=before, after=_trace(row) | extra)
    common.changed()


def approve(rights, pk, *, expected_version) -> LeaveRequest:
    with transaction.atomic():
        row = _found(rights, pk, expected_version, lock=True)
        _answerable(rights, row)
        if row.first_by_id is None:  # Le second accord complète celui du service RH.
            _guard(rights, row, row.starts_on)
        if row.status == Status.OFFERED:
            raise Refused(
                "La personne n'a pas encore répondu aux dates proposées.", code="REPONSE_ATTENDUE"
            )
        _recheck(row)
        if row.needs_second and row.first_by_id is None:
            _touch(row, "first", first_by_id=current().user_id, first_at=timezone.now())
            _tell_wide("second", row)
        else:
            _grant(row)
            _tell(row.employee.membership_id, "approved", row)
    return row


def _recheck(row) -> None:
    """Rien n'a changé depuis la demande : solde, autre absence, nombre d'absents."""
    place = row.department.establishment_id
    _check_overlap(
        row.employee_id, row.type, row.starts_on, row.ends_on, row.pk, (Status.APPROVED,)
    )
    _check_closed(row.department, row.type, row.employee_id, row.starts_on, row.ends_on)
    _check_balance(row.employee_id, row.type, row.days, place, held=True)


def _grant(row) -> None:
    """Accord final : l'absence entre au planning et libère les créneaux (RG-PLN-07)."""
    if _suspends(row.type, row.employee_id, row.starts_on):
        for leave in _crossed(row.employee_id, row.starts_on, row.ends_on, row.pk).filter(
            status=Status.APPROVED, type__counter__gt=""
        ):
            _interrupt(leave, row)
    try:
        with transaction.atomic():
            _touch(
                row,
                "approve",
                status=Status.APPROVED,
                closed_by_id=current().user_id,
                closed_at=timezone.now(),
            )
    except IntegrityError:
        raise Refused(OVERLAP, code="ABSENCE_CHEVAUCHANTE") from None
    counters.take(row)
    publishing.release(row.employee_id, row.starts_on, row.ends_on)
    _publish("hr.absence_approved", row, row.starts_on, row.ends_on)


def _publish(event, row, first, last) -> None:
    """La personne et les dates, jamais le type ni le motif."""
    domain_events.publish(
        event,
        {
            "request_id": str(row.pk),
            "employee_id": str(row.employee_id),
            "starts_on": first.isoformat(),
            "ends_on": last.isoformat(),
        },
        producer="hr",
    )


def refuse(rights, pk, *, expected_version, reason) -> LeaveRequest:
    reason = common.needed(reason, "Dites pourquoi en quelques mots.", "MOTIF_REQUIS")
    with transaction.atomic():
        row = _found(rights, pk, expected_version)
        _answerable(rights, row)
        _touch(
            row,
            "refuse",
            status=Status.REFUSED,
            answer=reason,
            closed_by_id=current().user_id,
            closed_at=timezone.now(),
        )
        _tell(row.employee.membership_id, "refused", row)
    return row


def offer(rights, pk, *, expected_version, starts_on, ends_on, reason="") -> LeaveRequest:
    """D'autres dates ; la personne accepte ou retire sa demande."""
    with transaction.atomic():
        row = _found(rights, pk, expected_version)
        _answerable(rights, row)
        member = row.employee.membership
        if member is None or member.status != Membership.Status.ACTIVE:
            raise Refused(
                "Cette personne n'a pas de compte pour répondre : convenez des dates avec elle, "
                "puis saisissez une nouvelle demande.",
                code="SANS_COMPTE",
            )
        if (starts_on, ends_on) == (row.starts_on, row.ends_on):
            raise Refused("Ce sont les dates demandées.", code="PERIODE_INVALIDE")
        _measure(row.employee, row.type, starts_on, ends_on, row.pk)
        _touch(
            row,
            "offer",
            status=Status.OFFERED,
            offered_starts_on=starts_on,
            offered_ends_on=ends_on,
            answer=common.text(reason),
        )
        _tell(member.pk, "offered", row)
    return row


def accept(employee, pk, *, expected_version) -> LeaveRequest:
    """La personne prend les dates proposées ; le chef confirme ensuite."""
    with transaction.atomic():
        LeaveRequest.objects.get(pk=pk, employee=employee)
        row = _locked(pk, employee.pk, expected_version)
        if row.status != Status.OFFERED:
            raise Refused("Aucune date n'est proposée.", code="DEMANDE_CLOSE")
        first, last = row.offered_starts_on, row.offered_ends_on
        department, days = _measure(row.employee, row.type, first, last, row.pk)
        place = department.establishment_id
        _touch(
            row,
            "accept",
            status=Status.ASKED,
            department=department,
            starts_on=first,
            ends_on=last,
            days=days,
            needs_second=_second(row.type, days, place),
            first_by=None,
            first_at=None,
            offered_starts_on=None,
            offered_ends_on=None,
            answer="",
        )
        _check_balance(row.employee_id, row.type, days, place, held=True)
        _tell_chief("asked", row)
    return row


def receive(rights, pk, *, expected_version, received_on) -> LeaveRequest:
    """Justificatif, certificat ou accord écrit : « reçu », et quand (R6). Jamais son contenu."""
    with transaction.atomic():
        row = _found(rights, pk, expected_version)
        if not reads_type(rights, row) or row.type.proof in (
            AbsenceType.Proof.NONE,
            AbsenceType.Proof.FINDING,
        ):
            raise Refused("Aucun justificatif n'est attendu ici.", code="SANS_JUSTIFICATIF")
        if received_on > common.today():
            raise Refused("La date n'est pas dans l'avenir.", code="DATE_INVALIDE")
        _touch(row, "proof", proof_on=received_on)
    return row


# Annuler.


def _shorten(row, last) -> None:
    """Garde l'absence jusqu'à ce jour, ou rien ; les jours reviennent au compteur."""
    kept = 0
    if last and last >= row.starts_on:
        kept = counters.tally(
            row.employee_id, row.type, row.department.establishment_id, row.starts_on, last
        )
    back = row.days - kept
    if row.type.counter:
        counters.give_back(row, back)
    if kept:
        _touch(row, "shorten", ends_on=last, days=kept, cancel_asked=False)
    else:
        _touch(
            row,
            "cancel",
            status=Status.CANCELLED,
            cancel_asked=False,
            closed_by_id=current().user_id,
            closed_at=timezone.now(),
        )


def _interrupt(leave, sick) -> None:
    """La maladie coupe le congé : avant, il reste pris ; après, il reprend."""
    first, last = leave.starts_on, leave.ends_on
    _shorten(leave, sick.starts_on - DAY)
    after = max(first, sick.ends_on + DAY)
    if after > last:
        return
    place = leave.department.establishment_id
    days = counters.tally(leave.employee_id, leave.type, place, after, last)
    if days:
        rest = LeaveRequest.objects.create(
            employee_id=leave.employee_id,
            type=leave.type,
            department=leave.department,
            starts_on=after,
            ends_on=last,
            days=days,
            status=Status.APPROVED,
            requested_by_id=leave.requested_by_id,
            needs_second=leave.needs_second,
            first_by_id=leave.first_by_id,
            first_at=leave.first_at,
            closed_by_id=leave.closed_by_id,
            closed_at=leave.closed_at,
        )
        audit.record("leave_request.resume", rest, after=_trace(rest))
        counters.take(rest)


def cancel(rights, pk, *, expected_version, back_on=None) -> LeaveRequest:
    """Annule, ou enregistre un retour anticipé. Les créneaux libérés restent à pourvoir."""
    with transaction.atomic():
        row = _found(rights, pk, expected_version)
        if row.status not in LIVE:
            raise Refused("Cette demande est déjà fermée.", code="DEMANDE_CLOSE")
        if _own(rights, row):
            raise Refused("Personne ne répond à sa propre demande.", code="APPROBATION_PROPRE")
        if not can_cancel(rights, row):
            raise Refused(
                "L'annulation demande le même niveau d'accord que l'absence.",
                code="SECOND_ACCORD_REQUIS",
            )
        granted = row.status == Status.APPROVED
        if back_on and not (granted and row.starts_on < back_on <= row.ends_on):
            raise Refused("Le retour se situe pendant l'absence.", code="DATE_INVALIDE")
        last = row.ends_on
        if granted:
            _guard(rights, row, back_on or row.starts_on)
        _shorten(row, back_on - DAY if back_on else None)
        if granted:
            freed = row.starts_on if row.status == Status.CANCELLED else back_on
            _publish("hr.absence_cancelled", row, freed, last)
        _tell(row.employee.membership_id, "cancelled", row)
    return row


def end_with(rights, employee, day) -> None:
    """Départ : ce qui dépasse le dernier jour s'annule, ou s'arrête ce jour-là."""
    rows = LeaveRequest.objects.filter(employee=employee, status__in=LIVE, ends_on__gt=day)
    for pk in rows.values_list("pk", flat=True):
        row = _locked(pk, employee.pk, None)
        granted, last, kept = row.status == Status.APPROVED, row.ends_on, row.starts_on <= day
        freed = day + DAY if kept else row.starts_on
        if granted:
            _guard(rights, row, freed)
        _shorten(row, day if kept else None)
        if granted:
            _publish("hr.absence_cancelled", row, freed, last)


def withdraw(employee, pk, *, expected_version) -> LeaveRequest:
    """Par la personne : tout de suite avant l'accord ; après, elle le demande à son chef."""
    with transaction.atomic():
        LeaveRequest.objects.get(pk=pk, employee=employee)
        row = _locked(pk, employee.pk, expected_version)
        if row.status in OPEN:
            _touch(
                row,
                "cancel",
                status=Status.CANCELLED,
                closed_by_id=current().user_id,
                closed_at=timezone.now(),
            )
        elif row.status == Status.APPROVED and not row.cancel_asked:
            _touch(row, "cancel_asked", cancel_asked=True)
            (_tell_wide if row.needs_second else _tell_chief)("cancel_asked", row)
        else:
            raise Refused("Cette demande est déjà fermée.", code="DEMANDE_CLOSE")
    return row


def waiting(rights):
    """Ce qui attend une réponse : demandes et annulations demandées."""
    return visible(rights).filter(Q(status__in=OPEN) | Q(status=Status.APPROVED, cancel_asked=True))


def employed(rights):
    """Personnes pour qui saisir une absence."""
    return scope.employees(rights, APPROVE).filter(
        status=ListStatus.ACTIVE,
        assignments__in=scope.live(assignments.Assignment.objects.all(), common.today()),
    )
