"""Demandes d'intervention : signaler, se joindre, trier, rouvrir (EF-MNT-02, 4.1 à 4.3)."""

from datetime import timedelta

from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from apps.core.context import current
from apps.core.errors_identity import Refused
from apps.core.services import audit, domain_events, files, notifications, parameters, sequences

from ..models import (
    Equipment,
    Family,
    Location,
    Photo,
    Priority,
    Request,
    RequestFollower,
    WorkOrder,
)
from . import common, equipment

SEQUENCE = "maintenance_request"
PLAN = "work_order.plan"
REOPEN_FOR = timedelta(hours=48)
MAX_PHOTOS = 5
Status = Request.Status
RANK = {priority: rank for rank, priority in enumerate(Priority.values)}


def of_place(establishment_id):
    return Request.objects.filter(establishment_id=establishment_id)


def mine(rows, user_id):
    """Ses signalements, et ceux auxquels la personne s'est jointe."""
    joined = RequestFollower.objects.filter(user_id=user_id).values("request")
    return rows.filter(Q(requested_by_id=user_id) | Q(pk__in=joined))


def pending(establishment_id) -> list[str]:
    found = of_place(establishment_id).filter(status__in=Request.OPEN).count()
    return [f"{found} demande(s) d'intervention à traiter"] if found else []


def similar(establishment_id, *, location_id, family_id):
    """Demandes ouvertes pour le même lieu et le même type : l'employé peut s'y joindre."""
    return (
        of_place(establishment_id)
        .filter(location_id=location_id, family_id=family_id, status__in=Request.OPEN)
        .order_by("created_at")
    )


def due(establishment_id, priority, since):
    """Prise en charge attendue avant ; une priorité basse se planifie, sans délai."""

    def value(key):
        return parameters.get(f"maintenance.{key}", establishment_id)

    if priority == Priority.URGENT:
        return since + timedelta(minutes=value("urgent_minutes"))
    if priority == Priority.HIGH:
        return since + timedelta(hours=value("high_hours"))
    if priority == Priority.NORMAL:
        return since + timedelta(days=value("normal_days"))
    return None


def proposed(*, danger, is_blocking, item=None) -> str:
    """4.3 : un danger est urgent ; un lieu ou un équipement vital arrêté passe avant une gêne."""
    if danger:
        return Priority.URGENT
    if is_blocking:
        return Priority.HIGH
    return equipment.PROPOSED[item.criticality] if item else Priority.NORMAL


def _facts(row) -> dict:
    return {"number": row.number, "place": row.location.name, "problem": row.description[:100]}


def concerned(row) -> set:
    return {row.requested_by_id, *row.followers.values_list("user_id", flat=True)}


def create(
    establishment_id,
    *,
    description,
    family_id,
    location_id=None,
    equipment_id=None,
    is_blocking=False,
    danger=False,
    source_module="",
    source_ref="",
    requested_by=None,
) -> Request:
    description = common.needed(description, "Décrivez le problème.", "DESCRIPTION_OBLIGATOIRE")
    with transaction.atomic():
        family = common.in_place(Family, establishment_id, family_id, "Type de problème")
        item = None
        if equipment_id is not None:
            item = equipment.usable(establishment_id, equipment_id)
            Equipment.objects.select_for_update().get(pk=item.pk)
        if item is not None and location_id in (None, item.location_id):
            place = item.location
        else:
            place = common.in_place(Location, establishment_id, location_id, "Lieu")
        priority = proposed(danger=danger, is_blocking=is_blocking, item=item)
        now = timezone.now()
        row = Request.objects.create(
            establishment_id=establishment_id,
            number=sequences.take(establishment_id, SEQUENCE)[0],
            location=place,
            equipment=item,
            family=family,
            description=description[:500],
            priority=priority,
            is_blocking=is_blocking,
            due_at=due(establishment_id, priority, now),
            requested_by_id=requested_by or current().user_id,
            source_module=source_module,
            source_ref=source_ref,
        )
        audit.record(
            "maintenance_request.create",
            row,
            after={"number": row.number, "place": place.name, "priority": priority},
        )
        if is_blocking and item is not None:
            equipment.broken(item)
        urgent = priority == Priority.URGENT
        for member in notifications.holders(PLAN, establishment_id):
            if member.user_id != row.requested_by_id:
                kind = "request_urgent" if urgent else "request_created"
                notifications.notify(member.pk, f"maintenance.{kind}", **_facts(row))
        _publish("request_created", row)
        common.changed()
    return row


def _publish(kind, row) -> None:
    domain_events.publish(
        f"maintenance.{kind}",
        {
            "request_id": str(row.pk),
            "number": row.number,
            "establishment_id": str(row.establishment_id),
            "location_id": str(row.location_id),
            "is_blocking": row.is_blocking,
            "source_module": row.source_module,
            "source_ref": row.source_ref,
        },
        producer="maintenance",
    )


def add_photo(request_id, content) -> Photo:
    body, content_type, extension = common.photo(content)
    with transaction.atomic():
        row = common.locked(Request, request_id)
        if row.status not in Request.OPEN:
            raise Refused("Cette demande est close.", code="DEMANDE_CLOSE")
        if row.photos.count() >= MAX_PHOTOS:
            raise Refused(
                f"Une demande porte au plus {MAX_PHOTOS} photos.", code="TROP_DE_DOCUMENTS"
            )
        stored = files.store(body, name=f"{row.number}.{extension}", content_type=content_type)
        found = Photo.objects.create(
            request=row, moment=Photo.Moment.REPORT, file=stored, added_by_id=current().user_id
        )
        common.changed()
    return found


def join(request_id, *, note="") -> Request:
    """« J'ai le même problème » : la personne sera prévenue, sans seconde demande."""
    user_id = current().user_id
    with transaction.atomic():
        row = common.locked(Request, request_id)
        if row.status not in Request.OPEN:
            raise Refused("Cette demande est close.", code="DEMANDE_CLOSE")
        if row.requested_by_id == user_id:
            raise Refused("Cette demande est déjà la vôtre.", code="DEJA_JOINT")
        _, created = RequestFollower.objects.get_or_create(
            request=row, user_id=user_id, defaults={"note": common.text(note)[:300]}
        )
        if created:
            audit.record("maintenance_request.join", row, after={"number": row.number})
            common.changed()
    return row


def set_priority(request_id, *, expected_version, priority) -> Request:
    """Le responsable trie : le délai repart du signalement."""
    with transaction.atomic():
        row = common.locked(Request, request_id, expected_version)
        if row.status != Status.NEW:
            raise Refused("Cette demande est déjà traitée.", code="DEMANDE_CLOSE")
        limit = due(row.establishment_id, priority, row.created_at)
        common.apply(
            row,
            {"priority": priority, "due_at": limit, "late_warned_at": None},
            action="maintenance_request.priority",
        )
    return row


def assign(request_id, *, expected_version, work_order_id=None, **values) -> Request:
    """Rattache la demande à un ordre ouvert, ou en crée un (4.2)."""
    from . import orders

    with transaction.atomic():
        row = common.locked(Request, request_id, expected_version)
        if row.status != Status.NEW:
            raise Refused("Cette demande est déjà traitée.", code="DEMANDE_CLOSE")
        if work_order_id is None:
            order = orders.create(
                row.establishment_id,
                kind=WorkOrder.Kind.CORRECTIVE,
                priority=values.get("priority") or row.priority,
                title=common.text(values.get("title")) or row.description[:150],
                description=row.description,
                location_id=row.location_id,
                equipment_id=row.equipment_id,
                is_blocking=row.is_blocking,
                safety=values.get("safety", ""),
                previous_id=row.previous_order_id,
            )
        else:
            order = WorkOrder.objects.select_for_update().get(
                pk=work_order_id, establishment_id=row.establishment_id
            )
            if order.status not in WorkOrder.LIVE:
                raise Refused("Cet ordre n'est plus ouvert.", code="ORDRE_FERME")
            orders.absorb(order, row)
        common.apply(
            row,
            {"status": Status.TAKEN, "work_order": order},
            action="maintenance_request.assign",
        )
        common.tell(
            concerned(row) - {current().user_id}, "maintenance.request_taken", **_facts(row)
        )
    return row


def reject(request_id, *, expected_version, reason) -> Request:
    from . import issues

    reason = common.needed(reason, "Dites pourquoi la demande est refusée.", "MOTIF_OBLIGATOIRE")
    with transaction.atomic():
        row = common.locked(Request, request_id, expected_version)
        if row.status != Status.NEW:
            raise Refused("Cette demande est déjà traitée.", code="DEMANDE_CLOSE")
        common.apply(
            row,
            {"status": Status.REJECTED, "rejection_reason": reason[:300]},
            action="maintenance_request.reject",
        )
        if row.equipment is not None and row.is_blocking:
            equipment.repaired(row.equipment)
        issues.left(row)
        common.tell(
            concerned(row) - {current().user_id},
            "maintenance.request_rejected",
            **_facts(row),
            reason=reason[:100],
        )
    return row


def may_reopen(row, now=None) -> bool:
    if row.status != Status.SOLVED or row.solved_at is None:
        return False
    return (now or timezone.now()) <= row.solved_at + REOPEN_FOR


def reopen(request_id, *, reason, manager=False) -> Request:
    """Le problème revient dans les 48 heures : la demande repart au tri. L'ordre clôturé reste
    clos ; le suivant lui sera lié (RG-ODT-07)."""
    reason = common.needed(reason, "Dites ce qui ne va toujours pas.", "MOTIF_OBLIGATOIRE")
    with transaction.atomic():
        row = common.locked(Request, request_id)
        if not manager and current().user_id not in concerned(row):
            raise Refused("Seul un demandeur peut rouvrir sa demande.", code="PAS_LE_DEMANDEUR")
        if row.status != Status.SOLVED:
            raise Refused("Cette demande n'est pas résolue.", code="DEMANDE_CLOSE")
        if not may_reopen(row):
            raise Refused(
                "Les 48 heures sont passées : signalez un nouveau problème.", code="DELAI_DEPASSE"
            )
        now = timezone.now()
        common.apply(
            row,
            {
                "status": Status.NEW,
                "previous_order": row.work_order,
                "work_order": None,
                "reopen_reason": reason[:300],
                "solved_at": None,
                "due_at": due(row.establishment_id, row.priority, now),
                "late_warned_at": None,
            },
            action="maintenance_request.reopen",
        )
        if row.equipment is not None and row.is_blocking:
            equipment.broken(row.equipment)
        for member in notifications.holders(PLAN, row.establishment_id):
            if member.user_id != current().user_id:
                notifications.notify(member.pk, "maintenance.request_reopened", **_facts(row))
    return row


def solve(order) -> None:
    """L'ordre est clôturé : ses demandes sont résolues et leurs demandeurs prévenus."""
    from . import issues

    for row in order.requests.filter(status=Status.TAKEN).select_for_update(of=("self",)):
        common.apply(
            row,
            {"status": Status.SOLVED, "solved_at": timezone.now()},
            action="maintenance_request.solve",
        )
        issues.solved(row, order.solution)
        common.tell(concerned(row), "maintenance.request_resolved", **_facts(row))
        _publish("request_resolved", row)


def release(order) -> None:
    """L'ordre est annulé : le problème demeure, ses demandes reviennent au tri."""
    now = timezone.now()
    for row in order.requests.filter(status=Status.TAKEN).select_for_update(of=("self",)):
        common.apply(
            row,
            {
                "status": Status.NEW,
                "work_order": None,
                "due_at": due(row.establishment_id, row.priority, now),
                "late_warned_at": None,
            },
            action="maintenance_request.release",
        )


def late(rows, now=None):
    return rows.filter(status=Status.NEW, due_at__lt=now or timezone.now())


def warn_late() -> int:
    """Prévient une fois les responsables d'une demande restée sans prise en charge (4.3)."""
    count = 0
    with transaction.atomic():
        rows = late(Request.objects.filter(late_warned_at=None))
        for row in rows.select_for_update(of=("self",), skip_locked=True):
            if not common.active(row.establishment_id, "maintenance"):
                continue
            notifications.notify_holders(
                PLAN, row.establishment_id, "maintenance.request_late", **_facts(row)
            )
            row.late_warned_at = timezone.now()
            row.save(update_fields=["late_warned_at", "updated_at"])
            count += 1
    return count
