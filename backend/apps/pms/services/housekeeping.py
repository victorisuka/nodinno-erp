"""Ménage : tâches du jour, contrôle de la gouvernante, signalements (section 10 ; lot P-L7).

Propreté et occupation sont deux informations séparées (décision P8). Le personnel du ménage
voit les chambres, les consignes et ses tâches, jamais le folio ni l'identité du client
(RG-HSK-04) : les tâches ne portent que la chambre, les dates et les consignes.
"""

import math

from django.db import transaction
from django.utils import timezone

from apps.core.context import current
from apps.core.errors_identity import Refused
from apps.core.models import Membership
from apps.core.services import audit, domain_events, events, modules, parameters, rights

from ..models import HousekeepingTask, Reservation, Room, RoomBlock, RoomHold, RoomIssue, Stay
from . import health, rooms

Task = HousekeepingTask
Clean = Room.Cleanliness
Status = Reservation.Status
# Ordre de passage (10.2) : départs du jour, recouches, arrivées attendues, chambres sales.
PRIORITY = {
    Task.Reason.DEPARTURE: 10,
    Task.Reason.OCCUPIED: 20,
    Task.Reason.ARRIVAL: 30,
    Task.Reason.VACANT: 40,
}


def inspection_required(establishment_id) -> bool:
    return bool(parameters.get("pms.inspection_required", establishment_id=establishment_id))


def _situation(establishment_id, day):
    """Par chambre : séjour en cours, départ du jour, arrivée du jour."""
    reservations = Reservation.objects.filter(
        establishment_id=establishment_id, room__isnull=False
    ).select_related("room")
    in_house = {r.room_id: r for r in reservations.filter(status=Status.CHECKED_IN)}
    left_today = {r.room_id for r in reservations.filter(status=Status.CHECKED_OUT, departure=day)}
    arriving = {
        r.room_id: r
        for r in reservations.filter(
            status__in=[Status.CONFIRMED, Status.OPTION], arrival=day
        ).order_by("expected_arrival_time")
    }
    return in_house, left_today, arriving


def _reason(room, in_house, left_today, arriving, day, inspection):
    stay = in_house.get(room.pk)
    if stay is not None:
        return Task.Reason.DEPARTURE if stay.departure <= day else Task.Reason.OCCUPIED
    if room.pk in left_today:
        return Task.Reason.DEPARTURE
    ready = room.cleanliness == Clean.INSPECTED or (
        room.cleanliness == Clean.CLEAN and not inspection
    )
    if room.pk in arriving and not ready:
        return Task.Reason.ARRIVAL
    if room.cleanliness == Clean.DIRTY:
        return Task.Reason.VACANT
    return None


def plan(establishment_id, day=None) -> list[Task]:
    """Liste du jour (10.2), sans doublon : une tâche par chambre et par jour.

    Un départ suivi d'une arrivée le même jour passe en tête. Les tâches déjà commencées
    ou terminées ne bougent pas ; une chambre hors service n'est pas proposée.
    """
    day = day or rooms.today(establishment_id)
    inspection = inspection_required(establishment_id)
    in_house, left_today, arriving = _situation(establishment_id, day)
    with transaction.atomic():
        for room in Room.objects.filter(
            establishment_id=establishment_id, status=Room.Status.ACTIVE
        ):
            if rooms.blocked_on(room, day):
                continue
            reason = _reason(room, in_house, left_today, arriving, day, inspection)
            if reason is None:
                continue
            priority = PRIORITY[reason]
            if reason == Task.Reason.DEPARTURE and room.pk in arriving:
                priority = 5
            task, created = Task.objects.get_or_create(
                establishment_id=establishment_id,
                room=room,
                day=day,
                defaults={"reason": reason, "priority": priority},
            )
            if not created and task.status == Task.Status.TODO:
                task.reason, task.priority = reason, priority
                task.save(update_fields=["reason", "priority", "updated_at"])
        events.emit("housekeeping.changed", payload={"day": day.isoformat()})
    return tasks(establishment_id, day)


def tasks(establishment_id, day, assignee_id=None) -> list[Task]:
    rows = Task.objects.filter(establishment_id=establishment_id, day=day).select_related(
        "room", "room__room_type", "assignee__user"
    )
    if assignee_id is not None:
        rows = rows.filter(assignee_id=assignee_id)
    return sorted(rows, key=lambda t: (t.priority, t.room.floor, t.room.number))


def staff(establishment_id) -> list[Membership]:
    """Personnes qui peuvent exécuter le ménage dans l'établissement."""
    found = []
    for membership in Membership.objects.filter(status=Membership.Status.ACTIVE).select_related(
        "user"
    ):
        if rights.for_membership(membership.pk).has("housekeeping.execute", establishment_id):
            found.append(membership)
    return sorted(found, key=lambda m: (m.user.last_name, m.user.first_name))


def propose(establishment_id, day, member_ids) -> list[Task]:
    """Répartition équilibrée (10.2) : des blocs d'étages consécutifs, de tailles égales."""
    members = list(dict.fromkeys(member_ids))
    if not members:
        raise Refused("Choisissez au moins une personne.")
    allowed = {str(m.pk) for m in staff(establishment_id)}
    if any(str(m) not in allowed for m in members):
        raise Refused("Une personne choisie ne fait pas le ménage ici.")
    with transaction.atomic():
        todo = [
            t
            for t in sorted(
                Task.objects.filter(
                    establishment_id=establishment_id, day=day, status=Task.Status.TODO
                ).select_related("room"),
                key=lambda t: (t.room.building, t.room.floor, t.room.number),
            )
        ]
        size = math.ceil(len(todo) / len(members)) if todo else 0
        for index, task in enumerate(todo):
            task.assignee_id = members[index // size] if size else None
            task.save(update_fields=["assignee", "updated_at"])
        if todo:
            audit.record(
                "housekeeping.propose",
                todo[0],
                after={"day": day.isoformat(), "tasks": len(todo), "people": len(members)},
            )
        events.emit("housekeeping.changed", payload={"day": day.isoformat()})
    return tasks(establishment_id, day)


def assign(task_id, member_id) -> Task:
    with transaction.atomic():
        task = Task.objects.select_for_update().get(pk=task_id)
        if member_id and str(member_id) not in {str(m.pk) for m in staff(task.establishment_id)}:
            raise Refused("Cette personne ne fait pas le ménage ici.")
        task.assignee_id = member_id
        task.save(update_fields=["assignee", "updated_at"])
        events.emit("housekeeping.changed", payload={"task_id": str(task.pk)})
    return task


def _mine(task_id, membership_id, may_manage) -> Task:
    task = Task.objects.select_for_update().select_related("room").get(pk=task_id)
    if not may_manage and task.assignee_id != membership_id:
        raise Refused("Cette tâche est attribuée à une autre personne.", code="TACHE_AUTRE")
    return task


def _stay_in(room):
    return Stay.objects.filter(
        reservation__room=room, reservation__status=Status.CHECKED_IN
    ).first()


def start(task_id, *, membership_id, may_manage=False) -> Task:
    """« Commencé » ; une chambre occupée « ne pas déranger » ne se fait pas (10.2)."""
    with transaction.atomic():
        task = _mine(task_id, membership_id, may_manage)
        if task.status != Task.Status.TODO:
            raise Refused("Cette tâche est déjà commencée.", code="TACHE_COMMENCEE")
        stay = _stay_in(task.room)
        if stay and stay.service_request == Stay.Service.DO_NOT_DISTURB:
            raise Refused("Le client demande de ne pas le déranger.", code="NE_PAS_DERANGER")
        task.status, task.started_at = Task.Status.STARTED, timezone.now()
        task.save(update_fields=["status", "started_at", "updated_at"])
        events.emit("housekeeping.changed", payload={"task_id": str(task.pk)})
    return task


def asks_linen(establishment_id) -> bool:
    """La fin du ménage déplace le linge : la personne dit si elle l'a remplacé."""
    state = modules.situation().state(establishment_id, "laundry")
    return state == modules.State.ACTIVE and bool(
        parameters.get("laundry.auto_after_housekeeping", establishment_id)
    )


def finish(task_id, *, membership_id, may_manage=False, linen_changed=None) -> Task:
    """« Terminé » : la chambre passe à propre, en attente du contrôle s'il est exigé.

    `linen_changed` : linge remplacé ; non dit, il l'est, sauf quand le client reste."""
    with transaction.atomic():
        task = _mine(task_id, membership_id, may_manage)
        if task.status == Task.Status.DONE:
            raise Refused("Cette tâche est déjà terminée.", code="TACHE_TERMINEE")
        task.status, task.finished_at = Task.Status.DONE, timezone.now()
        task.started_at = task.started_at or task.finished_at
        task.save(update_fields=["status", "started_at", "finished_at", "updated_at"])
        room = Room.objects.select_for_update().get(pk=task.room_id)
        rooms.set_cleanliness(room, Clean.CLEAN, reason="Ménage terminé")
        if linen_changed is None:
            linen_changed = task.reason != Task.Reason.OCCUPIED
        domain_events.publish(
            "housekeeping.finished",
            {
                "task_id": str(task.pk),
                "establishment_id": str(room.establishment_id),
                "room_id": str(room.pk),
                "room_type_id": str(room.room_type_id),
                "number": room.number,
                "floor": room.floor,
                "reason": task.reason,
                "linen_changed": linen_changed,
            },
            producer="pms",
        )
    return task


def inspect(room_id, *, passed, reason="") -> Room:
    """Contrôle de la gouvernante : inspectée, ou refusée et remise à faire avec motif."""
    with transaction.atomic():
        room = Room.objects.select_for_update().get(pk=room_id)
        if passed:
            if room.cleanliness != Clean.CLEAN:
                raise Refused("Seule une chambre propre se contrôle.", code="CHAMBRE_PAS_PROPRE")
            rooms.set_cleanliness(room, Clean.INSPECTED, reason="Contrôle réussi")
            return room
        reason = (reason or "").strip()
        if not reason:
            raise Refused("Le motif du refus est obligatoire.", code="MOTIF_OBLIGATOIRE")
        rooms.set_cleanliness(room, Clean.DIRTY, reason=f"Contrôle refusé : {reason}")
        day = rooms.today(room.establishment_id)
        Task.objects.filter(room=room, day=day).update(
            status=Task.Status.TODO, started_at=None, finished_at=None
        )
        audit.record("housekeeping.inspection_refused", room, after={"reason": reason})
    return room


def set_cleanliness(room_id, state, *, reason) -> Room:
    """Correction manuelle de la gouvernante, motif obligatoire (RG-HSK-03)."""
    reason = (reason or "").strip()
    if not reason:
        raise Refused("Le motif est obligatoire.", code="MOTIF_OBLIGATOIRE")
    with transaction.atomic():
        room = Room.objects.select_for_update().get(pk=room_id)
        before = room.cleanliness
        rooms.set_cleanliness(room, state, reason=reason)
        audit.record(
            "room.cleanliness",
            room,
            before={"state": before},
            after={"state": state, "reason": reason},
        )
    return room


def set_service(room_id, request) -> Stay:
    """« Ne pas déranger » ou « à nettoyer » pour la chambre occupée."""
    with transaction.atomic():
        room = Room.objects.get(pk=room_id)
        stay = _stay_in(room)
        if stay is None:
            raise Refused("Aucun client n'occupe cette chambre.", code="CHAMBRE_LIBRE")
        stay.service_request = request
        stay.save(update_fields=["service_request", "updated_at"])
        events.emit("housekeeping.changed", payload={"room_id": str(room.pk)})
    return stay


def board(establishment_id, day=None) -> dict:
    """E78 : chaque chambre avec sa propreté, son occupation, sa tâche et ses pannes."""
    day = day or rooms.today(establishment_id)
    in_house, left_today, arriving = _situation(establishment_id, day)
    by_room = {t.room_id: t for t in tasks(establishment_id, day)}
    open_issues = {}
    for issue in RoomIssue.objects.filter(
        room__establishment_id=establishment_id, status=RoomIssue.Status.OPEN
    ):
        open_issues[issue.room_id] = open_issues.get(issue.room_id, 0) + 1
    stays = {
        s.reservation.room_id: s
        for s in Stay.objects.filter(
            reservation__establishment_id=establishment_id,
            reservation__status=Status.CHECKED_IN,
        ).select_related("reservation")
    }
    care = health.instructions([*in_house.values(), *arriving.values()])
    rows = []
    for room in (
        Room.objects.filter(establishment_id=establishment_id, status=Room.Status.ACTIVE)
        .select_related("room_type")
        .order_by("building", "floor", "number")
    ):
        reservation = in_house.get(room.pk)
        stay = stays.get(room.pk)
        rows.append(
            {
                "room": room,
                "out_of_service": rooms.blocked_on(room, day) is not None,
                "occupied": reservation is not None,
                "departure_today": bool(reservation and reservation.departure <= day)
                or room.pk in left_today,
                "arrival_today": room.pk in arriving,
                "service_request": stay.service_request if stay else None,
                "requests": health.requests_of(reservation or arriving.get(room.pk), care),
                "task": by_room.get(room.pk),
                "open_issues": open_issues.get(room.pk, 0),
            }
        )
    return {"day": day, "inspection_required": inspection_required(establishment_id), "rooms": rows}


# Signalements (10.3, RG-HSK-05).


def report(room_id, *, description, blocking=False, may_block=False) -> RoomIssue:
    """Panne signalée : reste dans le PMS ; bloquante, elle met la chambre hors service."""
    description = (description or "").strip()
    if not description:
        raise Refused("Décrivez le problème.", code="DESCRIPTION_OBLIGATOIRE")
    if blocking and not may_block:
        raise Refused(
            "Mettre la chambre hors service demande la permission de bloquer les chambres.",
            code="DEROGATION_REFUSEE",
        )
    with transaction.atomic():
        room = Room.objects.get(pk=room_id)
        issue = RoomIssue.objects.create(
            room=room,
            description=description,
            blocking=blocking,
            reported_by_id=current().user_id,
        )
        if blocking:
            answer = rooms.hold(
                room.pk,
                holder=_holder(issue),
                reason=f"Panne : {description}"[:200],
                start_date=rooms.today(room.establishment_id),
            )
            if answer.status != rooms.Answer.ACCEPTED:
                raise Refused(answer.detail, code=answer.code)
            issue.block = RoomBlock.objects.get(holds__holder=_holder(issue))
            issue.save(update_fields=["block", "updated_at"])
        audit.record("room.issue", issue, after={"room": room.number, "blocking": blocking})
        domain_events.publish(
            "room.issue_reported",
            {
                "issue_id": str(issue.pk),
                "room_id": str(room.pk),
                "number": room.number,
                "establishment_id": str(room.establishment_id),
                "description": description,
                "blocking": blocking,
            },
            producer="pms",
        )
        events.emit("housekeeping.changed", payload={"room_id": str(room.pk)})
    return issue


def _holder(issue) -> str:
    return f"issue:{issue.pk}"


def unfollowed(establishment_id) -> list[dict]:
    """Pannes ouvertes qu'aucun module n'a encore prises en charge."""
    rows = RoomIssue.objects.filter(
        room__establishment_id=establishment_id,
        status=RoomIssue.Status.OPEN,
        maintenance_reference="",
    )
    return [
        {
            "id": str(row.pk),
            "room_id": str(row.room_id),
            "description": row.description,
            "blocking": row.blocking,
            "reported_by": row.reported_by_id,
        }
        for row in rows.order_by("created_at")
    ]


def follow(issue_id, reference) -> None:
    """La panne est suivie ailleurs, sous cette référence ; vide, elle se règle ici de nouveau."""
    RoomIssue.objects.filter(pk=issue_id).update(maintenance_reference=reference)
    events.emit("housekeeping.changed", payload={"issue_id": str(issue_id)})


def followed(issue) -> bool:
    """La maintenance s'en occupe ; arrêtée, elle rend la main au ménage."""
    if not issue.maintenance_reference:
        return False
    state = modules.situation().state(issue.room.establishment_id, "maintenance")
    return state == modules.State.ACTIVE


def settled(issue_id, *, resolution, user_id) -> None:
    """Le module qui suivait la panne l'a réglée. Rejouable."""
    if RoomIssue.objects.filter(pk=issue_id, status=RoomIssue.Status.OPEN).exists():
        resolve(issue_id, resolution=resolution, user_id=user_id, by_maintenance=True)


def resolve(issue_id, *, resolution="", user_id=None, by_maintenance=False) -> RoomIssue:
    """Panne réglée ; sa mise hors service est levée et la chambre reste sale jusqu'au ménage."""
    with transaction.atomic():
        issue = RoomIssue.objects.select_for_update().get(pk=issue_id)
        if issue.status == RoomIssue.Status.RESOLVED:
            raise Refused("Ce signalement est déjà réglé.", code="DEJA_REGLE")
        establishment_id = issue.room.establishment_id
        if not by_maintenance and followed(issue):
            raise Refused(
                f"La maintenance suit cette panne ({issue.maintenance_reference}) : elle se"
                " règle avec son ordre de travail.",
                code="SUIVI_PAR_MAINTENANCE",
            )
        issue.status = RoomIssue.Status.RESOLVED
        issue.resolved_at = timezone.now()
        issue.resolution = (resolution or "").strip()[:200]
        issue.save()
        block = issue.block
        if RoomHold.objects.filter(holder=_holder(issue)).exists():
            rooms.free(issue.room_id, holder=_holder(issue), user_id=user_id)
        elif block is not None and block.released_at is None and not block.holds.exists():
            # Signalée avant les retenues : la mise hors service n'était que pour elle.
            day = rooms.today(establishment_id)
            if block.end_date is None or block.end_date > day:
                rooms.release(block.pk, user_id=user_id)
        if issue.blocking:
            # Après une réparation, la chambre passe par le ménage avant d'être revendue.
            room = Room.objects.select_for_update().get(pk=issue.room_id)
            rooms.set_cleanliness(room, Clean.DIRTY, reason="Panne réglée")
        audit.record("room.issue_resolved", issue, after={"resolution": issue.resolution})
        events.emit("housekeeping.changed", payload={"issue_id": str(issue.pk)})
    return issue
