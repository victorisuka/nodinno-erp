"""Ordres de travail, de la création à la clôture (EF-MNT-03, sections 4.4, 4.5 et 4.7)."""

from datetime import timedelta

from django.db import transaction
from django.db.models import Case, F, IntegerField, Max, Min, Q, Value, When
from django.utils import timezone

from apps.core.context import current
from apps.core.errors_identity import PermissionRefused, Refused
from apps.core.services import audit, domain_events, files, notifications, parameters, sequences

from ..models import (
    Equipment,
    ListStatus,
    Location,
    Photo,
    Priority,
    Team,
    TeamMember,
    WorkOrder,
    WorkOrderTask,
    WorkTime,
)
from . import common, equipment, lists, requests, room_blocks

SEQUENCE = "work_order"
CHECK = "work_order.check"
MAX_TASKS, MAX_PHOTOS = 50, 20
MAX_TIME = timedelta(hours=24)
Status, Assignee, Task = WorkOrder.Status, WorkOrder.Assignee, WorkOrderTask.State


def of_place(establishment_id):
    return WorkOrder.objects.filter(establishment_id=establishment_id)


def mine(rows, user_id):
    teams = TeamMember.objects.filter(user_id=user_id).values("team")
    return rows.filter(Q(assignee_id=user_id) | Q(team_id__in=teams))


def pending(establishment_id) -> list[str]:
    found = of_place(establishment_id).exclude(status__in=WorkOrder.ENDED).count()
    return [f"{found} ordre(s) de travail encore ouvert(s)"] if found else []


def late(rows, today):
    """Travail prévu avant aujourd'hui et pas commencé, ou reprise dépassée."""
    return rows.filter(
        Q(status__in=(Status.TO_PLAN, Status.PLANNED), planned_on__lt=today)
        | Q(status=Status.WAITING, resume_on__lt=today)
        # Un passage suivant du plan est arrivé avant la fin de celui-ci (5.2).
        | Q(status__in=WorkOrder.LIVE, missed__gt=0)
    )


def ordered(rows, date="planned_on"):
    """Du plus pressé au moins pressé, puis par date."""
    rank = Case(
        *(When(priority=p, then=Value(i)) for i, p in enumerate(Priority.values)),
        output_field=IntegerField(),
    )
    return rows.annotate(rank=rank).order_by(
        "rank", F(date).asc(nulls_last=True), "created_at", "pk"
    )


def _facts(order) -> dict:
    return {"number": order.number, "title": order.title, "place": order.location.name}


def workers(order) -> set:
    """Personnes à qui l'ordre est confié."""
    if order.assignee_id:
        return {order.assignee_id}
    if order.team_id:
        return {member.user_id for member in order.team.members.all()}
    return set()


# Création et consignes.


def _tasks(labels) -> list[str]:
    found = [label for label in map(common.text, labels or ()) if label]
    if len(found) > MAX_TASKS:
        raise Refused(f"Un ordre porte au plus {MAX_TASKS} consignes.", code="TROP_DE_CONSIGNES")
    return found


def create(
    establishment_id,
    *,
    title,
    location_id=None,
    equipment_id=None,
    kind=WorkOrder.Kind.CORRECTIVE,
    priority=None,
    description="",
    safety="",
    is_blocking=False,
    tasks=(),
    previous_id=None,
) -> WorkOrder:
    title = common.needed(title, "Dites ce qu'il y a à faire.", "TITRE_OBLIGATOIRE")
    labels = _tasks(tasks)
    with transaction.atomic():
        item = None
        if equipment_id is not None:
            item = equipment.usable(establishment_id, equipment_id)
            Equipment.objects.select_for_update().get(pk=item.pk)
        if location_id is None:
            if item is None:
                raise Refused("Choisissez un lieu.", code="LIEU_OBLIGATOIRE")
            place = item.location
        else:
            place = Location.objects.filter(
                establishment_id=establishment_id, pk=location_id
            ).first()
            if place is None:
                raise Refused("Lieu inconnu.", code="ELEMENT_INCONNU")
        previous = None
        if previous_id is not None:
            previous = of_place(establishment_id).filter(pk=previous_id).first()
            if previous is None or previous.status not in WorkOrder.ENDED:
                raise Refused("L'ordre précédent n'est pas terminé.", code="ORDRE_INCONNU")
        order = WorkOrder.objects.create(
            establishment_id=establishment_id,
            number=sequences.take(establishment_id, SEQUENCE)[0],
            kind=kind,
            priority=priority
            or requests.proposed(danger=False, is_blocking=is_blocking, item=item),
            title=title[:150],
            description=common.text(description),
            safety=common.text(safety),
            location=place,
            equipment=item,
            is_blocking=is_blocking,
            previous=previous,
            created_by_id=current().user_id,
        )
        for position, label in enumerate(labels, start=1):
            WorkOrderTask.objects.create(order=order, position=position, label=label[:200])
        audit.record(
            "work_order.create",
            order,
            after={"number": order.number, "title": order.title, "place": place.name},
        )
        common.changed()
    return order


def originate(order, changes) -> None:
    """Rattache l'ordre au passage d'un plan ou d'un contrôle, avec son exécutant et sa date."""
    if changes.get("assignee_kind"):
        changes["status"] = Status.PLANNED
    common.apply(order, changes, action="work_order.plan")
    common.tell(
        workers(order) - {current().user_id},
        "maintenance.order_assigned",
        **_facts(order),
        day=order.planned_on.isoformat(),
    )


def opened(order_id, expected_version=None, *, within=WorkOrder.LIVE) -> WorkOrder:
    order = common.locked(WorkOrder, order_id, expected_version)
    if order.status in within:
        return order
    if order.status in WorkOrder.ENDED:
        raise Refused("Cet ordre est clos : créez un nouvel ordre lié.", code="ORDRE_FERME")
    raise Refused("L'état de l'ordre ne permet pas ce geste.", code="ETAT_INCOMPATIBLE")


def update(order_id, *, expected_version, title, tasks=None, **values) -> WorkOrder:
    """Modifie la description et les consignes. Une consigne déjà cochée garde son état."""
    with transaction.atomic():
        order = opened(order_id, expected_version)
        title = common.needed(title, "Dites ce qu'il y a à faire.", "TITRE_OBLIGATOIRE")
        changes = {
            "title": title[:150],
            "description": common.text(values.get("description")),
            "safety": common.text(values.get("safety")),
            # Créé par un plan ou pour un contrôle obligatoire, il garde sa sorte.
            "kind": order.kind
            if order.plan_id or order.inspection_id
            else values.get("kind", order.kind),
            "priority": values.get("priority", order.priority),
            "is_blocking": values.get("is_blocking", order.is_blocking),
        }
        if order.is_blocking and not changes["is_blocking"] and room_blocks.wanted(order):
            raise Refused(
                "Cet ordre retient une chambre : levez d'abord son blocage.", code="BLOCAGE_ACTIF"
            )
        common.apply(order, changes, action="work_order.edit")
        if tasks is not None:
            labels = _tasks(tasks)
            known = {task.label: task for task in order.tasks.all()}
            order.tasks.all().delete()
            for position, label in enumerate(labels, start=1):
                old = known.pop(label[:200], None)
                WorkOrderTask.objects.create(
                    order=order,
                    position=position,
                    label=label[:200],
                    state=old.state if old else Task.TO_DO,
                    done_at=old.done_at if old else None,
                    done_by_id=old.done_by_id if old else None,
                    needs_photo=old.needs_photo if old else False,
                )
    return order


def absorb(order, request) -> None:
    """Une demande de plus : l'ordre prend la priorité la plus haute, et devient bloquant."""
    changes = {}
    if requests.RANK[request.priority] < requests.RANK[order.priority]:
        changes["priority"] = request.priority
    if request.is_blocking and not order.is_blocking:
        changes["is_blocking"] = True
    if changes:
        common.apply(order, changes, action="work_order.edit")


# Planifier.


def _assignee(order, *, assignee_kind, user_id, team_id, provider_id, provider_name) -> dict:
    empty = {
        "assignee_kind": assignee_kind,
        "assignee_id": None,
        "team": None,
        "provider_ref": None,
        "provider_name": "",
    }
    place = order.establishment_id
    if assignee_kind == Assignee.PERSON:
        if user_id != order.assignee_id and user_id not in lists.technician_ids(place):
            raise Refused(
                "Cette personne ne peut pas exécuter d'ordre dans cet établissement.",
                code="EXECUTANT_INCONNU",
            )
        if user_id is None:
            raise Refused("Choisissez un technicien.", code="EXECUTANT_INCONNU")
        return {**empty, "assignee_id": user_id}
    if assignee_kind == Assignee.TEAM:
        team = common.in_place(Team, place, team_id, "Équipe")
        if not team.members.exists():
            raise Refused("Cette équipe n'a personne.", code="EXECUTANT_INCONNU")
        return {**empty, "team": team}
    if assignee_kind == Assignee.PROVIDER:
        ref, name = equipment.supplier(place, provider_id, provider_name)
        name = common.needed(name, "Nommez le prestataire.", "EXECUTANT_INCONNU")
        return {**empty, "provider_ref": ref, "provider_name": name[:150]}
    return empty


def plan(
    order_id,
    *,
    expected_version,
    assignee_kind="",
    user_id=None,
    team_id=None,
    provider_id=None,
    provider_name="",
    planned_on=None,
    warranty_reason="",
) -> WorkOrder:
    """Fixe l'exécutant et la date. Avec les deux, l'ordre est planifié."""
    with transaction.atomic():
        order = opened(order_id, expected_version)
        before = workers(order)
        changes = _assignee(
            order,
            assignee_kind=assignee_kind,
            user_id=user_id,
            team_id=team_id,
            provider_id=provider_id,
            provider_name=provider_name,
        )
        begun = order.status in (Status.RUNNING, Status.WAITING)
        if begun and not assignee_kind:
            raise Refused("Un ordre commencé garde un exécutant.", code="ORDRE_SANS_EXECUTANT")
        outside = assignee_kind == Assignee.PROVIDER
        reason = common.text(warranty_reason) or (order.warranty_reason if outside else "")
        if outside and order.equipment and equipment.under_warranty(order.equipment) and not reason:
            # RG-EQU-04 : payer un prestataire pour un équipement garanti se justifie.
            raise Refused(
                f"« {order.equipment.name} » est sous garantie jusqu'au"
                f" {order.equipment.warranty_until:%d/%m/%Y} : dites pourquoi payer un"
                " prestataire.",
                code="GARANTIE_ACTIVE",
            )
        changes["warranty_reason"] = reason[:300] if outside else ""
        changes["planned_on"] = planned_on
        if not begun:
            ready = assignee_kind and planned_on
            changes["status"] = Status.PLANNED if ready else Status.TO_PLAN
        common.apply(order, changes, action="work_order.plan")
        order.refresh_from_db()
        after = workers(order)
        if order.times.filter(ended_at=None).exclude(user_id__in=after).exists():
            raise Refused(
                "La personne en place travaille encore dessus : suspendez d'abord l'ordre.",
                code="TRAVAIL_EN_COURS",
            )
        common.tell(
            after - before - {current().user_id},
            "maintenance.order_assigned",
            **_facts(order),
            day=planned_on.isoformat() if planned_on else "",
        )
    return order


# Travailler.


def worker(order, manager) -> bool:
    """Vrai : la personne compte son temps. Un responsable agit pour un prestataire ou un absent."""
    if current().user_id in workers(order):
        return True
    if manager:
        return False
    raise PermissionRefused


def _stop(order, at) -> None:
    """Arrête les temps qui courent. `at` : heure d'un geste fait sans réseau."""
    now = timezone.now()
    for time in order.times.filter(ended_at=None).select_for_update():
        # Un collègue a pu commencer après ce geste : son temps court jusqu'à maintenant.
        from_device = at is not None and (
            at >= time.started_at or time.user_id == current().user_id
        )
        time.ended_at = max(at if from_device else now, time.started_at)
        time.offline = time.offline or from_device
        # Un temps saisi entre-temps garde sa place : les deux ne se chevauchent pas.
        after = WorkTime.objects.filter(
            user_id=time.user_id, started_at__gt=time.started_at, started_at__lt=time.ended_at
        ).aggregate(first=Min("started_at"))["first"]
        time.ended_at = after or time.ended_at
        time.save()


def _free_from(user_id, at):
    """Cette heure, ou la fin du temps déjà compté à ce moment-là."""
    over = WorkTime.objects.filter(user_id=user_id, started_at__lte=at, ended_at__gt=at)
    return over.aggregate(end=Max("ended_at"))["end"] or at


def _waited(order, since, until) -> int:
    """Attente cumulée ; l'heure d'un appareil peut précéder celle du serveur."""
    if since is None:
        return order.waited_seconds
    return order.waited_seconds + max(round((until - since).total_seconds()), 0)


def start(order_id, *, at=None, manager=False) -> WorkOrder:
    """Commence ou reprend. Dans une équipe, chacun démarre son propre temps.

    `at` : heure d'un geste fait sans réseau et reçu plus tard ; vide, c'est maintenant.
    """
    now, user_id = at or timezone.now(), current().user_id
    with transaction.atomic():
        order = opened(order_id)
        if not order.assignee_kind:  # RG-ODT-01
            raise Refused("Désignez d'abord un exécutant.", code="ORDRE_SANS_EXECUTANT")
        counted = worker(order, manager)
        running = order.status == Status.RUNNING
        if counted:
            busy = WorkTime.objects.filter(user_id=user_id, ended_at=None).first()
            if busy is not None and busy.order_id == order.pk:
                return order
            if busy is not None:
                raise Refused(
                    f"Vous travaillez déjà sur {busy.order.number} : suspendez-le d'abord.",
                    code="TRAVAIL_EN_COURS",
                )
        elif running:
            raise Refused("Le travail est déjà commencé.", code="ETAT_INCOMPATIBLE")
        if not running:
            common.apply(
                order,
                {
                    "status": Status.RUNNING,
                    "started_at": order.started_at or now,
                    "wait_reason": "",
                    "wait_note": "",
                    "resume_on": None,
                    "waiting_since": None,
                    "waited_seconds": _waited(order, order.waiting_since, now),
                },
                action="work_order.start",
            )
        if counted:
            WorkTime.objects.create(
                order=order,
                user_id=user_id,
                started_at=_free_from(user_id, now),
                offline=at is not None,
            )
            common.changed()
    return order


def pause(order_id, *, reason, note="", resume_on=None, at=None, manager=False) -> WorkOrder:
    """Met en attente : motif et date de reprise, sauf pour une simple pause (4.5)."""
    with transaction.atomic():
        order = opened(order_id, within=(Status.RUNNING,))
        worker(order, manager)
        if reason != WorkOrder.Wait.BREAK:
            if resume_on is None:
                raise Refused("Indiquez la date de reprise prévue.", code="DATE_OBLIGATOIRE")
            waited = timezone.now().date() - at.date() if at else timedelta()
            if resume_on < common.today(order.establishment_id) - waited:
                raise Refused("La date de reprise est passée.", code="DATES_INVALIDES")
        if reason == WorkOrder.Wait.OTHER:
            common.needed(note, "Précisez le motif.", "MOTIF_OBLIGATOIRE")
        _stop(order, at)
        common.apply(
            order,
            {
                "status": Status.WAITING,
                "wait_reason": reason,
                "wait_note": common.text(note)[:300],
                "resume_on": resume_on,
                "waiting_since": at or timezone.now(),
            },
            action="work_order.pause",
        )
    return order


def set_task(order_id, task_id, state, *, at=None, manager=False) -> WorkOrderTask:
    with transaction.atomic():
        order = opened(order_id, within=(Status.RUNNING, Status.WAITING))
        worker(order, manager)
        task = order.tasks.select_for_update().get(pk=task_id)
        settled = state != Task.TO_DO
        task.state = state
        task.done_at = (at or timezone.now()) if settled else None
        task.done_by_id = current().user_id if settled else None
        task.save()
        common.changed()
    return task


def _reported(order, solution) -> None:
    """RG-ODT-03 : un ordre bloquant ne se finit ni ne se clôture sans compte rendu."""
    if order.is_blocking and not solution:
        raise Refused(
            "Ce lieu était indisponible : dites ce qui a été fait.", code="COMPTE_RENDU_MANQUANT"
        )


def always_checked(establishment_id) -> bool:
    return parameters.get("maintenance.check_before_close", establishment_id)


def must_be_checked(order, always=None) -> bool:
    """Toujours pour un ordre urgent ou bloquant ; pour les autres, selon le réglage (4.5)."""
    if order.priority == Priority.URGENT or order.is_blocking:
        return True
    return always_checked(order.establishment_id) if always is None else always


def finish(order_id, *, cause="", solution="", at=None, manager=False) -> WorkOrder:
    with transaction.atomic():
        order = opened(order_id, within=(Status.RUNNING,))
        worker(order, manager)
        if order.tasks.filter(state=Task.TO_DO).exists():
            raise Refused(
                "Il reste des consignes à cocher ou à marquer sans objet.",
                code="CONSIGNES_RESTANTES",
            )
        if order.tasks.filter(state=Task.DONE, needs_photo=True).exists() and not (
            order.photos.exists()
        ):
            raise Refused(
                "Une consigne demande une photo : ajoutez-la avant de terminer.",
                code="PHOTO_OBLIGATOIRE",
            )
        solution = common.text(solution)
        _reported(order, solution)
        _stop(order, at)
        common.apply(
            order,
            {
                "status": Status.DONE,
                "finished_at": at or timezone.now(),
                "finished_by_id": current().user_id,
                "cause": common.text(cause),
                "solution": solution,
                "checked_at": None,
                "checked_by_id": None,
            },
            action="work_order.finish",
        )
        for member in notifications.holders(CHECK, order.establishment_id):
            if member.user_id != current().user_id:
                notifications.notify(member.pk, "maintenance.order_done", **_facts(order))
    return order


# Temps saisi après coup.


def add_time(order_id, *, started_at, ended_at, user_id=None, note="", manager=False) -> WorkTime:
    user_id = user_id or current().user_id
    with transaction.atomic():
        order = opened(order_id, within=(Status.RUNNING, Status.WAITING, Status.DONE))
        worker(order, manager)
        if user_id != current().user_id and not manager:
            raise PermissionRefused
        if user_id not in workers(order) | lists.technician_ids(order.establishment_id):
            raise Refused(
                "Cette personne ne peut pas exécuter d'ordre dans cet établissement.",
                code="EXECUTANT_INCONNU",
            )
        if ended_at <= started_at or ended_at > timezone.now():
            raise Refused("Vérifiez les heures de début et de fin.", code="DATES_INVALIDES")
        if ended_at - started_at > MAX_TIME:
            raise Refused("Une saisie ne dépasse pas 24 heures.", code="DATES_INVALIDES")
        same = WorkTime.objects.filter(user_id=user_id, started_at__lt=ended_at)
        if same.filter(Q(ended_at=None) | Q(ended_at__gt=started_at)).exists():
            raise Refused(
                "Cette personne a déjà du temps compté à ces heures.", code="TEMPS_CHEVAUCHE"
            )
        time = WorkTime.objects.create(
            order=order,
            user_id=user_id,
            started_at=started_at,
            ended_at=ended_at,
            entered_later=True,
            note=common.text(note)[:200],
        )
        audit.record(
            "work_order.time",
            order,
            after={"user": str(user_id), "from": str(started_at), "to": str(ended_at)},
        )
        common.changed()
    return time


def remove_time(order_id, time_id, *, manager=False) -> None:
    """Une saisie erronée se retire tant que l'ordre n'est pas clos, avec sa trace."""
    with transaction.atomic():
        order = opened(order_id, within=(Status.RUNNING, Status.WAITING, Status.DONE))
        time = order.times.select_for_update().get(pk=time_id)
        if time.user_id != current().user_id and not manager:
            raise PermissionRefused
        if time.ended_at is None:
            raise Refused("Ce temps court encore : suspendez l'ordre.", code="TRAVAIL_EN_COURS")
        audit.record(
            "work_order.time_removed",
            order,
            before={
                "user": str(time.user_id),
                "from": str(time.started_at),
                "to": str(time.ended_at),
            },
        )
        time.delete()
        common.changed()


def add_photo(order_id, moment, content, *, manager=False) -> Photo:
    body, content_type, extension = common.photo(content)
    with transaction.atomic():
        order = opened(order_id, within=(*WorkOrder.LIVE, Status.DONE))
        worker(order, manager)
        if order.photos.count() >= MAX_PHOTOS:
            raise Refused(f"Un ordre porte au plus {MAX_PHOTOS} photos.", code="TROP_DE_DOCUMENTS")
        stored = files.store(body, name=f"{order.number}.{extension}", content_type=content_type)
        photo = Photo.objects.create(
            order=order, moment=moment, file=stored, added_by_id=current().user_id
        )
        common.changed()
    return photo


# Contrôler et clore.


def _worked(order) -> bool:
    """La personne a fini l'ordre ou y a travaillé."""
    user_id = current().user_id
    return order.finished_by_id == user_id or order.times.filter(user_id=user_id).exists()


def check(order_id, *, expected_version, accepted, reason="") -> WorkOrder:
    """Travail conforme, ou renvoyé en cours avec un motif (RG-ODT-05)."""
    with transaction.atomic():
        order = opened(order_id, expected_version, within=(Status.DONE,))
        own = _worked(order)
        if accepted and own and must_be_checked(order):
            if not parameters.get("maintenance.self_check", order.establishment_id):
                raise Refused(
                    "Vous avez fait ce travail : une autre personne le contrôle.",
                    code="PROPRE_TRAVAIL",
                )
        if accepted:
            changes = {"checked_at": timezone.now(), "checked_by_id": current().user_id}
            common.apply(order, {**changes, "return_reason": ""}, action="work_order.check")
            if own:
                audit.record("work_order.self_checked", order, after={"number": order.number})
            return order
        reason = common.needed(reason, "Dites ce qu'il faut reprendre.", "MOTIF_OBLIGATOIRE")
        common.apply(
            order,
            {
                "status": Status.RUNNING,
                "return_reason": reason[:300],
                "waited_seconds": _waited(order, order.finished_at, timezone.now()),
                "finished_at": None,
                "finished_by_id": None,
                "checked_at": None,
                "checked_by_id": None,
            },
            action="work_order.return",
        )
        common.tell(
            workers(order) - {current().user_id},
            "maintenance.order_returned",
            **_facts(order),
            reason=reason[:100],
        )
    return order


def needs_report(order) -> bool:
    """Contrôle obligatoire dont le rapport manque encore."""
    return order.inspection_id is not None and not order.reports.exists()


def close(order_id, *, expected_version, to_capitalise=False) -> WorkOrder:
    """Dernier geste : l'ordre et ses coûts se figent, ses demandes sont résolues."""
    from . import costs, plans

    with transaction.atomic():
        order = opened(order_id, expected_version, within=(Status.DONE,))
        _reported(order, order.solution)
        if must_be_checked(order) and order.checked_at is None:
            raise Refused("Cet ordre se contrôle avant de se clôturer.", code="CONTROLE_REQUIS")
        if needs_report(order):  # RG-MPR-03
            raise Refused(
                "Déposez d'abord le rapport de ce contrôle obligatoire.",
                code="RAPPORT_OBLIGATOIRE",
            )
        common.apply(
            order,
            {
                "status": Status.CLOSED,
                "closed_at": timezone.now(),
                "closed_by_id": current().user_id,
                "to_capitalise": to_capitalise,
                **costs.settled(order),
            },
            action="work_order.close",
        )
        requests.solve(order)
        room_blocks.drop(order)
        if order.equipment is not None and order.kind == WorkOrder.Kind.CORRECTIVE:
            equipment.repaired(order.equipment)
        plans.done(order)
        costs.tell_accountant(order)
        domain_events.publish(
            "maintenance.work_order_closed",
            {
                "work_order_id": str(order.pk),
                "number": order.number,
                "establishment_id": str(order.establishment_id),
                "location_id": str(order.location_id),
                "equipment_id": str(order.equipment_id) if order.equipment_id else None,
                "kind": order.kind,
                "costs": costs.published(order),
                "to_capitalise": order.to_capitalise,
            },
            producer="maintenance",
            version=2,
        )
    return order


def cancel(order_id, *, expected_version, reason) -> WorkOrder:
    from . import parts

    reason = common.needed(reason, "Dites pourquoi l'ordre est annulé.", "MOTIF_OBLIGATOIRE")
    with transaction.atomic():
        order = opened(
            order_id, expected_version, within=(Status.TO_PLAN, Status.PLANNED, Status.WAITING)
        )
        if needs_report(order) and order.inspection.status == ListStatus.ACTIVE:
            raise Refused(
                "Un contrôle obligatoire ne se saute pas. S'il ne s'applique plus, arrêtez-le"
                " d'abord dans les contrôles.",
                code="CONTROLE_OBLIGATOIRE",
            )
        if parts.kept(order):
            raise Refused(
                "Des pièces du stock sont encore sur cet ordre : rendez-les d'abord, ou terminez"
                " l'ordre si elles ont servi.",
                code="PIECES_A_RENDRE",
            )
        told = workers(order) - {current().user_id}
        requests.release(order)
        room_blocks.drop(order)
        common.apply(
            order,
            {"status": Status.CANCELLED, "cancel_reason": reason[:300]},
            action="work_order.cancel",
        )
        common.tell(told, "maintenance.order_cancelled", **_facts(order))
    return order
