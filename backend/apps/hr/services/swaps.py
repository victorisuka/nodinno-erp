"""Échanges de créneaux : deux salariés d'accord, puis le chef (4.5, RG-PLN-04).

Le créneau reste à la personne qui le propose jusqu'à la validation. Valider publie une nouvelle
version du planning, après les mêmes contrôles qu'une publication, pour les deux personnes.
"""

from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from apps.core.context import current
from apps.core.errors_identity import Refused
from apps.core.models import Membership
from apps.core.services import audit, domain_events, notifications

from ..models import Assignment, Department, Employee, ListStatus, Schedule, ScheduleNotice, Shift
from ..models import ShiftSwap as Swap
from . import common, planning, planning_checks, publishing, scope

Status = Swap.Status
OPEN = (Status.PROPOSED, Status.ACCEPTED)
GONE = "Ce créneau a changé ou a commencé : l'échange n'est plus possible."
RECENT = 20


def _rows():
    return Swap.objects.select_related(
        "shift__position",
        "shift__schedule__department__establishment",
        "return_shift__position",
        "return_shift__schedule__department__establishment",
        "giver",
        "taker",
        "decided_by",
    )


def _tell(kind, swap, *employees) -> None:
    """Prévient les personnes qui ont un compte actif."""
    members = {e.membership_id for e in employees if e} - {None}
    active = Membership.objects.filter(pk__in=members, status=Membership.Status.ACTIVE)
    for pk in active.values_list("pk", flat=True):
        notifications.notify(
            pk, f"employee.{kind}", name=str(swap.giver), day=swap.shift.work_date.isoformat()
        )


# Qui peut tenir quel créneau.


def current_of(shift, employee_id) -> Shift | None:
    """Le même créneau dans la version en vigueur : une nouvelle publication l'a recopié."""
    if shift is None:
        return None
    return (
        Shift.objects.filter(
            schedule__department=shift.schedule.department_id,
            in_force=True,
            employee=employee_id,
            position=shift.position_id,
            starts_at=shift.starts_at,
            ends_at=shift.ends_at,
            starts_at__gt=timezone.now(),
        )
        .select_related("position", "schedule__department__establishment", "employee")
        .first()
    )


def _able(department_id, day, position_id):
    """Personnes de ce service qui occupent cette fonction ce jour-là."""
    rows = Assignment.objects.filter(
        department=department_id,
        position=position_id,
        starts_on__lte=day,
        employee__status=ListStatus.ACTIVE,
    )
    return rows.filter(Q(ends_on__isnull=True) | Q(ends_on__gte=day))


def _can_hold(employee_id, shift) -> bool:
    """Même service, même fonction, et ni absence ni contrat fini ce jour-là."""
    day = shift.work_date
    rows = _able(shift.schedule.department_id, day, shift.position_id)
    return rows.filter(employee=employee_id).exists() and not planning.People(
        [employee_id], day, day
    ).away(employee_id, day)


def _mine(employee, shift_id) -> Shift:
    """Créneau publié, à venir, de cette personne."""
    return Shift.objects.select_related(
        "position", "schedule__department__establishment", "employee"
    ).get(pk=shift_id, employee=employee, in_force=True, starts_at__gt=timezone.now())


def colleagues(employee, shift_id) -> list[dict]:
    """À qui proposer ce créneau, et ce que chacun pourrait donner en échange la même semaine.
    Sans compte, une personne ne pourrait pas répondre."""
    shift = _mine(employee, shift_id)
    department = shift.schedule.department_id
    able = _able(department, shift.work_date, shift.position_id).filter(
        employee__membership__status=Membership.Status.ACTIVE
    )
    ids = set(able.values_list("employee", flat=True)) - {employee.pk}
    people = planning.People(ids, shift.work_date, shift.work_date)
    free = [pk for pk in ids if not people.away(pk, shift.work_date)]
    found = {
        row.pk: {"id": row.pk, "name": str(row), "shifts": []}
        for row in Employee.objects.filter(pk__in=free).order_by("first_name", "last_name")
    }
    rows = Shift.objects.filter(
        schedule=shift.schedule_id, employee__in=free, starts_at__gt=timezone.now()
    ).select_related("position", "schedule__department__establishment")
    for row in rows.order_by("starts_at"):
        if _can_hold(employee.pk, row):
            found[row.employee_id]["shifts"].append(row)
    return list(found.values())


# Côté salarié.


def of_person(employee):
    """Ses propositions, et celles qu'on lui adresse ; les plus récentes d'abord."""
    since = timezone.now() - 30 * planning.DAY
    rows = _rows().filter(Q(giver=employee) | Q(taker=employee))
    return rows.filter(Q(status__in=OPEN) | Q(updated_at__gte=since)).order_by("-created_at")


def offered(employee) -> list[Swap]:
    """Propositions faites au service, encore libres, que cette personne peut prendre."""
    mine = Assignment.objects.filter(employee=employee).values("department")
    rows = _rows().filter(
        status=Status.PROPOSED,
        taker=None,
        shift__schedule__department__in=mine,
        shift__starts_at__gt=timezone.now(),
    )
    return [
        row
        for row in rows.exclude(giver=employee).order_by("shift__starts_at")
        if _can_hold(employee.pk, row.shift)
    ]


def propose(employee, *, shift_id, colleague_id=None, return_shift_id=None, note="") -> Swap:
    with transaction.atomic():
        shift = _mine(employee, shift_id)
        common.locked(Department, shift.schedule.department_id)
        shift = _mine(employee, shift_id)
        same = Swap.objects.filter(giver=employee, status__in=OPEN)
        if same.filter(shift__starts_at=shift.starts_at).exists():
            raise Refused("Ce créneau est déjà proposé.", code="ECHANGE_EXISTANT")
        choices = {row["id"]: row for row in colleagues(employee, shift.pk)}
        returned = None
        if return_shift_id and not colleague_id:
            raise Refused("Choisissez d'abord un collègue.", code="ELEMENT_INCONNU")
        if colleague_id:
            if colleague_id not in choices:
                raise Refused(
                    "Cette personne ne peut pas prendre ce créneau.", code="ELEMENT_INCONNU"
                )
            theirs = choices[colleague_id]["shifts"]
            returned = next((s for s in theirs if s.pk == return_shift_id), None)
            if return_shift_id and returned is None:
                raise Refused("Ce créneau ne peut pas être échangé.", code="ELEMENT_INCONNU")
        elif not choices:
            raise Refused(
                "Personne dans votre service ne peut prendre ce créneau.",
                code="ECHANGE_IMPOSSIBLE",
            )
        row = Swap.objects.create(
            shift=shift,
            giver=employee,
            taker_id=colleague_id,
            return_shift=returned,
            note=common.text(note),
        )
        audit.record("shift_swap.propose", row, after=_trace(row))
        asked = Employee.objects.filter(pk__in=[colleague_id] if colleague_id else choices)
        _tell("swap_offered", row, *asked)
        common.changed()
    return row


def _trace(row) -> dict:
    return {
        "shift": str(row.shift_id),
        "giver": str(row.giver_id),
        "taker": str(row.taker_id or ""),
        "status": row.status,
    }


def _open_swap(pk, expected_version) -> Swap:
    row = common.locked(Swap, pk, expected_version)
    if row.status not in OPEN:
        raise Refused("Cet échange est déjà terminé.", code="ECHANGE_TERMINE")
    return row


def _move(row, action, status, **changes) -> Swap:
    before = _trace(row)
    row.status, row.version = status, row.version + 1
    for name, value in changes.items():
        setattr(row, name, value)
    row.save()
    audit.record(f"shift_swap.{action}", row, before=before, after=_trace(row))
    common.changed()
    return row


def _addressed(employee, pk) -> None:
    """La proposition est adressée à cette personne, ou à son service."""
    mine = Swap.objects.filter(pk=pk, taker=employee).exists()
    if not mine and pk not in {row.pk for row in offered(employee)}:
        raise Swap.DoesNotExist


def accept(employee, pk, *, expected_version) -> Swap:
    """Premier accord ; le créneau ne change pas encore de main."""
    with transaction.atomic():
        _addressed(employee, pk)
        row = _open_swap(pk, expected_version)
        if row.status != Status.PROPOSED or row.taker_id not in (None, employee.pk):
            raise Refused("Un collègue a déjà accepté.", code="ECHANGE_TERMINE")
        if not _live(row, taker_id=employee.pk):
            raise Refused(GONE, code="ECHANGE_IMPOSSIBLE")
        _move(row, "accept", Status.ACCEPTED, taker=employee, accepted_at=timezone.now())
        _tell("swap_accepted", row, row.giver)
        for member in _approvers(row):
            notifications.notify(
                member,
                "employee.swap_to_approve",
                name=str(row.giver),
                day=row.shift.work_date.isoformat(),
            )
    return row


def _approvers(row) -> set:
    """Chef du service ; à défaut, ou s'il est concerné, qui publie pour tout l'établissement."""
    department = row.shift.schedule.department
    chief = department.manager
    people = {row.giver_id, row.taker_id}
    if chief and chief.membership_id and chief.pk not in people:
        return {chief.membership_id}
    place = department.establishment_id
    wide = {m.pk for m in notifications.holders(scope.VIEW_ALL, place)}
    found = {m.pk for m in notifications.holders(planning.PUBLISH, place)} & wide
    own = Employee.objects.filter(pk__in=people).values_list("membership_id", flat=True)
    return found - set(own)


def decline(employee, pk, *, expected_version) -> Swap:
    """Le collègue refuse, ou revient sur son accord avant la validation."""
    with transaction.atomic():
        Swap.objects.get(pk=pk, taker=employee)
        row = _open_swap(pk, expected_version)
        _move(row, "decline", Status.REFUSED)
        _tell("swap_declined", row, row.giver)
    return row


def withdraw(employee, pk, *, expected_version) -> Swap:
    with transaction.atomic():
        Swap.objects.get(pk=pk, giver=employee)
        row = _open_swap(pk, expected_version)
        _move(row, "withdraw", Status.WITHDRAWN)
        _tell("swap_withdrawn", row, row.taker)
    return row


# Côté chef.


def visible(rights):
    return _rows().filter(
        shift__schedule__department__in=planning.departments(rights, planning.PUBLISH).values("pk")
    )


def waiting(rights):
    return visible(rights).filter(status=Status.ACCEPTED).order_by("shift__starts_at")


def recent(rights):
    return visible(rights).exclude(status__in=OPEN).order_by("-updated_at")[:RECENT]


def is_own(rights, row) -> bool:
    mine = rights.membership_id
    return mine is not None and mine in {
        p.membership_id for p in (row.giver, row.taker) if p is not None
    }


def _live(row, taker_id=None) -> tuple | None:
    """Les deux créneaux tels qu'ils sont publiés aujourd'hui ; None si l'un n'existe plus."""
    taker_id = taker_id or row.taker_id
    given = current_of(row.shift, row.giver_id)
    back = current_of(row.return_shift, taker_id)
    if given is None or (row.return_shift_id and back is None):
        return None
    if not _can_hold(taker_id, given) or (back and not _can_hold(row.giver_id, back)):
        return None
    return given, back


def _swapped(row, given, back):
    """Changement à appliquer à chaque version : le créneau passe à l'autre personne."""
    moves = {(row.giver_id, given.starts_at, given.ends_at, given.position_id): row.taker_id}
    if back:
        moves[(row.taker_id, back.starts_at, back.ends_at, back.position_id)] = row.giver_id

    def change(shift):
        key = shift.employee_id, shift.starts_at, shift.ends_at, shift.position_id
        if key in moves:
            shift.employee_id = moves[key]
            shift.borrowed, shift.agreed_by = False, None

    return change


def _found(rights, pk) -> Swap:
    """Verrous dans l'ordre d'une publication : service, plannings, salariés, puis l'échange."""
    row = visible(rights).get(pk=pk)
    common.locked(Department, row.shift.schedule.department_id)
    return row


def _renew(row, judge) -> Schedule:
    """Publie la nouvelle version ; `judge(planning, ancien, contrôles)` reçoit avant les contrôles
    nouveaux pour ces deux personnes."""
    pair = _live(row)
    if pair is None:
        raise Refused(GONE, code="ECHANGE_IMPOSSIBLE")
    given, back = pair

    def check(schedule, old):
        people = {row.giver_id, row.taker_id}
        list(
            Employee.objects.select_for_update(no_key=True)
            .filter(pk__in=people)
            .order_by("pk")
            .values_list("pk")
        )
        known = {_mark(i) for i in planning_checks.review(old)}
        issues = [
            i
            for i in planning_checks.review(schedule)
            if i["employee_id"] in people and _mark(i) not in known
        ]
        return judge(schedule, old, issues)

    return publishing.revise(given.schedule, _swapped(row, given, back), check)


def _mark(issue) -> tuple:
    return issue["code"], issue["employee_id"], issue["message"]


def preview(rights, pk) -> list[dict]:
    """Ce que les contrôles diraient ; rien n'est gardé."""
    issues = []
    with transaction.atomic():
        row = _found(rights, pk)
        if row.status != Status.ACCEPTED:
            return []
        try:
            _renew(row, lambda _schedule, _old, found: issues.extend(found))
        except Refused:
            # Deux créneaux qui se chevauchent : le contrôle l'a déjà dit, sinon on le dit.
            if not issues:
                raise
        transaction.set_rollback(True)
    return issues


def approve(rights, pk, *, expected_version, override_reason="") -> Swap:
    """Les contrôles sont refaits pour les deux personnes, puis la version est publiée."""
    with transaction.atomic():
        row = _found(rights, pk)
        if is_own(rights, row):
            raise Refused(
                "Une autre personne valide votre propre échange.", code="AUTO_VALIDATION_INTERDITE"
            )
        locked = _open_swap(pk, expected_version)
        if locked.status != Status.ACCEPTED:
            raise Refused("Aucun collègue n'a encore accepté.", code="ECHANGE_SANS_ACCORD")
        reason = common.text(override_reason)
        overridden = []

        def judge(schedule, old, issues):
            for issue in issues:
                if issue["level"] == planning_checks.BLOCK:
                    raise Refused(issue["message"], code=issue["code"])
            alerts = [i for i in issues if i["level"] == planning_checks.ALERT]
            if not alerts:
                return None
            if not rights.has(planning.OVERRIDE, schedule.department.establishment_id):
                raise Refused(
                    "Ces alertes demandent une personne qui peut passer outre.",
                    code="ALERTE_SANS_DROIT",
                )
            if not reason:
                raise Refused(alerts[0]["message"], code=alerts[0]["code"])
            overridden.extend(alerts)
            return sorted({*old.override_codes, *(i["code"] for i in alerts)}), reason

        schedule = _renew(row, judge)
        _move(
            row,
            "approve",
            Status.APPROVED,
            decided_by_id=current().user_id,
            decided_at=timezone.now(),
            reason=reason if overridden else "",
        )
        now = timezone.now()
        for person in (row.giver, row.taker):  # Les deux l'ont demandé : rien à confirmer.
            ScheduleNotice.objects.create(schedule=schedule, employee=person, seen_at=now)
        _tell("swap_approved", row, row.giver, row.taker)
        domain_events.publish(
            "hr.shift_swapped",
            {
                "department_id": str(schedule.department_id),
                "establishment_id": str(schedule.department.establishment_id),
                "day": row.shift.work_date.isoformat(),
            },
            producer="hr",
        )
    return row


def refuse(rights, pk, *, expected_version, reason) -> Swap:
    reason = common.needed(reason, "Dites pourquoi.", "MOTIF_OBLIGATOIRE")
    with transaction.atomic():
        found = _found(rights, pk)
        if is_own(rights, found):
            raise Refused(
                "Une autre personne répond à votre propre échange.",
                code="AUTO_VALIDATION_INTERDITE",
            )
        row = _open_swap(pk, expected_version)
        _move(
            row,
            "refuse",
            Status.REFUSED,
            decided_by_id=current().user_id,
            decided_at=timezone.now(),
            reason=reason,
        )
        _tell("swap_refused", row, row.giver, row.taker)
    return row


# Expiration.


def expire() -> int:
    """Commencé, libéré ou replanifié depuis : la proposition n'a plus d'objet."""
    count = 0
    for found in _rows().filter(status__in=OPEN):
        given = current_of(found.shift, found.giver_id)
        back = found.return_shift_id is None or current_of(found.return_shift, found.taker_id)
        if given and back:
            continue
        with transaction.atomic():
            row = Swap.objects.select_for_update().get(pk=found.pk)
            if row.status not in OPEN:
                continue
            _move(row, "expire", Status.EXPIRED)
            _tell("swap_expired", row, row.giver, row.taker)
            count += 1
    return count
