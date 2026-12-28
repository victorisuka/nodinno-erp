"""Départ d'une personne : annoncer, déplacer, annuler, terminer (8.4).

Le départ fixe une seule date et la porte partout : contrats, affectations, créneaux, absences et
accès au logiciel. Il se termine après sa date, quand chaque tâche est faite ou écartée avec un
motif ; le dossier s'archive alors.
"""

import datetime
from zoneinfo import ZoneInfo

from django.db import transaction
from django.db.models import F, Q
from django.utils import timezone

from apps.core.context import current
from apps.core.errors_identity import Refused
from apps.core.models import Organisation
from apps.core.services import audit, domain_events
from apps.core.services import users as core_users

from ..models import (
    Assignment,
    Contract,
    ContractKind,
    Department,
    Employee,
    Journey,
    JourneyKind,
    LeaveRequest,
    ListStatus,
    Shift,
)
from . import (
    common,
    contracts,
    items,
    journeys,
    leave_counters,
    leaves,
    leaving,
    publishing,
    scope,
    social,
)

TERMINATE = contracts.TERMINATE
Status, Access, Reason = Journey.Status, Journey.Access, Contract.EndReason
DAY, FAR = datetime.timedelta(days=1), datetime.date(9000, 1, 1)
# Motifs pour lesquels le profil social peut fixer un préavis : base, et par année de service.
NOTICE = {
    Reason.DISMISSAL: (social.NOTICE_DISMISSAL, social.NOTICE_DISMISSAL_YEAR),
    Reason.RESIGNATION: (social.NOTICE_RESIGNATION, social.NOTICE_RESIGNATION_YEAR),
}


# Avant d'annoncer.


def _signed(employee):
    return employee.contracts.filter(signed_on__isnull=False).exclude(
        status__in=(Contract.Status.ENDED, Contract.Status.ABANDONED)
    )


def notice(employee, reason, announced_on) -> dict:
    """Préavis d'un contrat sans terme, selon le profil social ; `days` est vide si aucune règle
    validée ne le fixe. Une indication : elle ne refuse aucune date."""
    codes = NOTICE.get(reason)
    rows = _signed(employee).filter(kind=ContractKind.PERMANENT)
    contract = rows.order_by("starts_on").first()
    if codes is None or contract is None:
        return {"applies": False, "days": None, "earliest": None}

    def rule(name):
        return social.value(
            name,
            country=contract.country,
            legal_entity_id=contract.legal_entity_id,
            day=announced_on,
        )

    days = rule(codes[0])
    if days is None:
        return {"applies": True, "days": None, "earliest": None}
    hired = leave_counters.hired_on(employee.pk, announced_on) or contract.starts_on
    years = max(0, contracts._age(hired, announced_on))
    days += (rule(codes[1]) or 0) * years
    return {"applies": True, "days": days, "earliest": announced_on + days * DAY}


def preview(employee, *, day, reason, announced_on) -> dict:
    """Ce que le départ changera, et ce qui l'empêche ou l'attend."""
    shifts = Shift.objects.filter(employee=employee, in_force=True, work_date__gt=day)
    requests = LeaveRequest.objects.filter(
        employee=employee, status__in=leaves.LIVE, ends_on__gt=day
    )
    return {
        "notice": notice(employee, reason, announced_on),
        "contracts": [row.legal_entity.legal_name for row in _signed(employee)],
        "shifts": shifts.filter(work_date__gte=common.today()).count(),
        "leaves": requests.count(),
        "items": items.listing(employee).filter(status=items.Status.HELD),
        "uniforms": items.uniforms(employee) or [],
        "has_account": employee.membership_id is not None,
        "last_admin": bool(
            employee.membership_id and core_users.is_last_admin(employee.membership_id)
        ),
        "leads": list(
            Department.objects.filter(manager=employee, status=ListStatus.ACTIVE).values_list(
                "name", flat=True
            )
        ),
        "balances": leave_counters.balances([employee.pk]).get(employee.pk, {}),
    }


# Porter la date partout.


def _allowed(rights, employee) -> None:
    if employee.membership_id and employee.membership_id == rights.membership_id:
        raise Refused(
            "Une autre personne enregistre votre propre départ.", code="APPROBATION_PROPRE"
        )
    # Le départ touche toute la personne : il faut le droit sur tout son dossier.
    if not scope.whole(rights, TERMINATE).filter(pk=employee.pk).exists():
        raise Employee.DoesNotExist
    mine = contracts.entities(rights, TERMINATE).values("pk")
    if _signed(employee).exclude(legal_entity__in=mine).exists():
        raise Refused(
            "Cette personne a aussi un contrat avec une société que vous ne suivez pas.",
            code="CONTRAT_AUTRE_SOCIETE",
        )


def _end_contracts(employee, day, reason) -> dict:
    signed = employee.contracts.filter(signed_on__isnull=False).exclude(
        status=Contract.Status.ABANDONED
    )
    ends = [contracts.last_day(row) for row in signed]
    if ends and None not in ends and max(ends) < day:
        raise Refused(
            f"Le dernier contrat finit le {max(ends):%d/%m/%Y} : le départ ne le dépasse pas.",
            code="DATE_INVALIDE",
        )
    before = {}
    for row in _signed(employee).order_by("starts_on"):
        if row.status == Contract.Status.DRAFT:
            raise Refused(
                "Un contrat signé n'a pas encore commencé : abandonnez-le d'abord.",
                code="CONTRAT_A_VENIR",
            )
        end = contracts.last_day(row)
        if row.ended_on is None and end and end <= day:
            continue  # Le terme prévu suffit.
        if row.ended_on and row.ended_on <= day:
            continue
        before[str(row.pk)] = [row.ended_on and row.ended_on.isoformat(), row.end_reason]
        contracts.terminate(
            row.pk,
            expected_version=row.version,
            ended_on=day,
            end_reason=reason,
            by_departure=True,
        )
    return before


def _end_assignments(employee, day) -> dict:
    before = {}
    for row in scope.live(employee.assignments.all(), day + DAY):
        if row.starts_on > day:
            raise Refused(
                "Une affectation commence après cette date : retirez-la d'abord.",
                code="AFFECTATION_A_VENIR",
            )
        before[str(row.pk)] = row.ends_on and row.ends_on.isoformat()
        _date_assignment(row, day)
    return before


def _date_assignment(row, ends_on) -> None:
    common.apply(
        row,
        {"ends_on": ends_on},
        action="hr_assignment.edit",
        message="Une autre affectation occupe déjà cette période.",
        code="AFFECTATION_CHEVAUCHANTE",
    )


def _access_end(day, access):
    """Minuit du dernier jour, à l'heure du siège ; ou maintenant, sur décision."""
    if access == Access.NOW:
        return timezone.now()
    name = Organisation.objects.values_list("timezone", flat=True).get(pk=current().organisation_id)
    return datetime.datetime.combine(day + DAY, datetime.time.min, ZoneInfo(name))


def _carry(rights, journey) -> None:
    """Applique la date du départ, et note ce qu'une annulation devra remettre."""
    employee, day = journey.employee, journey.day
    kept = {
        "contracts": _end_contracts(employee, day, journey.reason),
        "assignments": _end_assignments(employee, day),
    }
    leaves.end_with(rights, employee, day)
    publishing.release(employee.pk, day + DAY, FAR)
    if employee.membership_id:
        kept["access"] = core_users.end_access(
            employee.membership_id, _access_end(day, journey.access)
        )
        kept["access"] = kept["access"] and kept["access"].isoformat()
        kept["membership"] = str(employee.membership_id)
    journey.restore = {**journey.restore, **kept}


def _undo(journey) -> None:
    """Remet contrats, affectations et accès. Créneaux libérés et absences annulées se refont."""
    kept, employee = journey.restore, journey.employee
    for pk, (ended_on, end_reason) in kept.get("contracts", {}).items():
        row = Contract.objects.get(pk=pk)
        contracts.terminate(
            row.pk,
            expected_version=row.version,
            ended_on=ended_on and datetime.date.fromisoformat(ended_on),
            end_reason=end_reason,
            by_departure=True,
        )
    for pk, ends_on in kept.get("assignments", {}).items():
        row = employee.assignments.filter(pk=pk).first()
        if row:
            _date_assignment(row, ends_on and datetime.date.fromisoformat(ends_on))
    if "membership" in kept:
        access = kept["access"]
        core_users.restore_access(
            kept["membership"], access and datetime.datetime.fromisoformat(access)
        )


# Gestes.


def _lock(employee_id, day) -> Employee:
    """Même ordre qu'une publication, une signature ou une affectation : le salarié en dernier."""
    publishing.lock_departments(employee_id, day + DAY, FAR)
    for model in (Contract, Assignment):
        rows = model.objects.select_for_update().filter(employee=employee_id)
        list(rows.order_by("pk").values_list("pk"))
    return common.open_file(employee_id)


def announce(rights, employee_id, *, day, reason, announced_on, access) -> Journey:
    with transaction.atomic():
        employee = _lock(employee_id, day)
        _allowed(rights, employee)
        leaving.refuse(employee_id)
        if announced_on > min(day, common.today()):
            raise Refused(
                "L'annonce précède le dernier jour, au plus tard aujourd'hui.",
                code="DATE_INVALIDE",
            )
        arrival = employee.journeys.filter(status__in=journeys.OPEN).first()
        if arrival:
            arrival = common.locked(Journey, arrival.pk)
            journeys.drop(arrival)
        journey = journeys.open_for(
            employee,
            JourneyKind.DEPARTURE,
            day,
            status=Status.ANNOUNCED,
            reason=reason,
            announced_on=announced_on,
            access=access,
        )
        if arrival:
            journey.restore = {"arrival": str(arrival.pk)}
        _carry(rights, journey)
        journey.save()
        audit.record("journey.announce", journey, after=_trace(journey))
        journeys.tell(journey)
        _pass(journey)
        common.changed()
    return journey


def _trace(journey) -> dict:
    return {"day": str(journey.day), "reason": journey.reason, "access": journey.access}


def _announced(rights, pk, expected_version, day=None) -> Journey:
    row = journeys.visible(rights, TERMINATE).get(pk=pk, kind=JourneyKind.DEPARTURE)
    employee = _lock(row.employee_id, min(row.day, day or row.day))
    journey = common.locked(Journey, pk, expected_version)
    journey.employee = employee
    _allowed(rights, employee)
    if journey.status != Status.ANNOUNCED or journey.day < common.today():
        raise Refused("Ce départ a déjà eu lieu, ou il est clos.", code="DEPART_PASSE")
    return journey


def change(rights, pk, *, expected_version, day, reason, access) -> Journey:
    """Nouvelle date, nouveau motif ou nouvel accès ; les tâches non traitées suivent la date."""
    with transaction.atomic():
        journey = _announced(rights, pk, expected_version, day)
        if day < (journey.announced_on or day):
            raise Refused("Le dernier jour suit l'annonce.", code="DATE_INVALIDE")
        before = _trace(journey)
        _undo(journey)
        journey.day, journey.reason, journey.access = day, reason, access
        _carry(rights, journey)
        journey.version += 1
        journey.save()
        for task in journey.tasks.filter(closed_at=None, offset_days__isnull=False):
            task.due_on = day + task.offset_days * DAY
            task.version += 1
            task.save()
        audit.record("journey.change", journey, before=before, after=_trace(journey))
        _pass(journey)
        common.changed()
    return journey


def cancel(rights, pk, *, expected_version) -> Journey:
    """Avant la date de fin seulement (11.2)."""
    with transaction.atomic():
        journey = _announced(rights, pk, expected_version)
        _undo(journey)
        journeys.drop(journey)
        arrival = Journey.objects.filter(pk=journey.restore.get("arrival")).first()
        if arrival:
            changes = {"status": Status.RUNNING, "closed_at": None, "closed_by_id": None}
            common.apply(arrival, changes, action="journey.reopen", message="Liste invalide.")
    return journey


def complete(rights, pk, *, expected_version) -> Journey:
    """Clôt le départ et archive le dossier (RG-SAL-05)."""
    from . import employees

    with transaction.atomic():
        row = journeys.visible(rights, TERMINATE).get(pk=pk, kind=JourneyKind.DEPARTURE)
        employee = _lock(row.employee_id, row.day)
        journey = common.locked(Journey, pk, expected_version)
        _allowed(rights, employee)
        _pass(journey)
        if journey.status == Status.ANNOUNCED:
            raise Refused("Le dernier jour n'est pas passé.", code="DEPART_A_VENIR")
        if journey.status != Status.RUNNING:
            raise Refused("Ce départ est clos.", code="PARCOURS_CLOS")
        waiting = journeys.left(journey)
        if waiting:
            raise Refused(
                f"Tâches à terminer, ou à écarter avec un motif : {waiting}.",
                code="TACHES_EN_COURS",
            )
        journeys._close(journey, Status.DONE, "journey.complete")
        contracts.close_over(employee)
        employees.set_archived(employee.pk, expected_version=employee.version, archived=True)
    return journey


def _pass(journey) -> bool:
    """Le dernier jour est passé : le départ est en cours, et les autres modules l'apprennent."""
    if journey.status != Status.ANNOUNCED or journey.day >= common.today():
        return False
    employee = journey.employee
    common.apply(
        journey, {"status": Status.RUNNING}, action="journey.leave", message="Départ invalide."
    )
    domain_events.publish(
        "hr.employee_departed",
        {
            "employee_id": str(employee.pk),
            "membership_id": str(employee.membership_id) if employee.membership_id else None,
            "ended_on": journey.day.isoformat(),
        },
        producer="hr",
    )
    return True


def follow() -> int:
    """Chaque heure ; rejouable sans effet."""
    rows = Journey.objects.filter(
        kind=JourneyKind.DEPARTURE, status=Status.ANNOUNCED, day__lt=common.today()
    )
    count = 0
    for pk in rows.values_list("pk", flat=True):
        with transaction.atomic():
            count += _pass(common.locked(Journey, pk))
    return count


def pending(establishment_id) -> list[str]:
    """Un départ en cours empêche de désactiver le module (9.3)."""
    rows = Journey.objects.filter(kind=JourneyKind.DEPARTURE, status__in=journeys.OPEN)
    here = rows.filter(
        Q(employee__assignments__ends_on__isnull=True)
        | Q(employee__assignments__ends_on__gte=F("day")),
        employee__assignments__establishment=establishment_id,
    )
    count = here.distinct().count()
    return [f"départs en cours : {count}"] if count else []
