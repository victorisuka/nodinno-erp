"""Plans d'entretien : portée, échéances et ordres créés d'avance (EF-MNT-04, sections 5.1 et 5.2).

Chaque équipement suivi par un plan a son propre passage : son ordre, son compteur, son historique.
"""

import datetime
from calendar import monthrange

from django.db import transaction

from apps.core.context import current
from apps.core.errors_identity import Refused
from apps.core.services import audit, parameters

from ..models import (
    Contract,
    Equipment,
    Family,
    ListStatus,
    Location,
    Plan,
    PlanSkip,
    PlanTarget,
    PlanTask,
    Team,
    WorkOrder,
    WorkOrderTask,
)
from . import common, equipment, lists, locations, orders

DUPLICATE = "Un plan porte déjà ce nom."
DAY = datetime.timedelta(days=1)
Scope, Unit, Anchor, Assignee = Plan.Scope, Plan.Unit, Plan.Anchor, WorkOrder.Assignee


def of_place(establishment_id):
    return Plan.objects.filter(establishment_id=establishment_id)


# Dates.


def add_months(day, months) -> datetime.date:
    """Même jour, des mois plus tard ; le 31 devient le dernier jour d'un mois plus court."""
    index = day.year * 12 + day.month - 1 + months
    year, month = divmod(index, 12)
    return day.replace(year=year, month=month + 1, day=min(day.day, monthrange(year, month + 1)[1]))


def _step(plan, origin, count) -> datetime.date:
    """Le passage numéro `count` : compté depuis l'origine, il ne dérive pas en fin de mois."""
    if plan.unit == Unit.MONTH:
        return add_months(origin, count * plan.interval)
    return origin + datetime.timedelta(
        days=count * plan.interval * (7 if plan.unit == Unit.WEEK else 1)
    )


def _allowed(plan, day) -> datetime.date:
    """Un mois à éviter repousse le passage au premier jour du mois suivant qui convient."""
    while day.month in plan.avoided_months:
        day = add_months(day.replace(day=1), 1)
    return day


def following(plan, origin, *, after=None, since=None) -> datetime.date | None:
    """Premier passage du calendrier après `after` et au plus tôt à `since`."""
    if not plan.interval:
        return None
    count = 0
    while True:
        day = _allowed(plan, _step(plan, origin, count))
        if (after is None or day > after) and (since is None or day >= since):
            return day
        count += 1


def lead(plan) -> int:
    if plan.lead_days is not None:
        return plan.lead_days
    return parameters.get("maintenance.plan_lead_days", plan.establishment_id)


# Portée : ce que le plan suit aujourd'hui.


def _followed(plan) -> dict:
    """{(équipement, lieu)} ; un équipement sorti arrête ses passages (RG-EQU-02)."""
    if plan.status != ListStatus.ACTIVE:
        return set()
    if plan.scope == Scope.LOCATION:
        return {(None, plan.location_id)} if plan.location.status == ListStatus.ACTIVE else set()
    rows = equipment.of_place(plan.establishment_id).exclude(status=Equipment.Status.OUT)
    if plan.scope == Scope.EQUIPMENT:
        rows = rows.filter(pk=plan.equipment_id)
    else:
        rows = rows.filter(family_id=plan.family_id)
        if plan.location_id:
            rows = rows.filter(location_id__in=locations.below(plan.location))
    return {(pk, None) for pk in rows.values_list("pk", flat=True)}


def sync(plan, today) -> None:
    """Suit les équipements ajoutés, déplacés ou sortis ; un nouveau venu entre dans le rythme."""
    wanted = _followed(plan)
    known = {(t.equipment_id, t.location_id): t for t in plan.targets.select_for_update()}
    for key in wanted - set(known):
        target = PlanTarget(plan=plan, equipment_id=key[0], location_id=key[1])
        _enter(plan, target, today)
        target.save()
    for key, target in known.items():
        if target.active and key not in wanted:
            target.active = False
            target.save(update_fields=["active", "updated_at"])
        elif not target.active and key in wanted:
            target.active = True
            _enter(plan, target, today)
            target.save()


def _enter(plan, target, today) -> None:
    target.counted_from = plan.starts_on
    target.next_due_on = following(plan, plan.starts_on, after=target.last_due_on, since=today)
    target.meter_base = target.equipment.meter_value if target.equipment else None


# Écriture d'un plan.


def _scope(establishment_id, values, plan=None) -> dict:
    scope = values["scope"]
    chosen = {"scope": scope, "equipment": None, "family": None, "location": None}
    if scope == Scope.EQUIPMENT:
        chosen["equipment"] = equipment.usable(establishment_id, values.get("equipment_id"))
    elif scope == Scope.FAMILY:
        family_id = values.get("family_id")
        if plan is not None and plan.family_id == family_id and family_id:
            chosen["family"] = plan.family
        else:
            chosen["family"] = common.in_place(Family, establishment_id, family_id, "Famille")
    if scope == Scope.LOCATION or (scope == Scope.FAMILY and values.get("location_id")):
        chosen["location"] = common.in_place(
            Location, establishment_id, values.get("location_id"), "Lieu"
        )
    return chosen


def _trigger(values, scope) -> dict:
    interval, step = values.get("interval"), values.get("meter_step")
    if not interval and not step:
        raise Refused(
            "Indiquez un rythme : une période, un compteur ou les deux.",
            code="DECLENCHEUR_OBLIGATOIRE",
        )
    if interval and not (values.get("unit") and values.get("starts_on")):
        raise Refused(
            "Indiquez l'unité de la période et la date du premier passage.",
            code="DATE_OBLIGATOIRE",
        )
    if step:
        if scope["scope"] == Scope.LOCATION:
            raise Refused("Un lieu n'a pas de compteur.", code="DECLENCHEUR_INVALIDE")
        item = scope["equipment"]
        if item is not None and not item.meter_unit:
            raise Refused(
                f"« {item.name} » n'a pas de compteur : ajoutez-le sur sa fiche.",
                code="DECLENCHEUR_INVALIDE",
            )
    months = sorted(set(values.get("avoided_months") or []))
    if len(months) == 12:
        raise Refused("Laissez au moins un mois pour ce travail.", code="DECLENCHEUR_INVALIDE")
    return {
        "interval": interval or None,
        "unit": values["unit"] if interval else "",
        "starts_on": values["starts_on"] if interval else None,
        "meter_step": step or None,
        "anchor": values.get("anchor") or Anchor.PLANNED,
        "avoided_months": months if interval else [],
    }


def _worker(establishment_id, values, plan=None) -> dict:
    empty = {
        "assignee_kind": values.get("assignee_kind") or "",
        "assignee_id": None,
        "team": None,
        "contract": None,
        "provider_ref": None,
        "provider_name": "",
    }
    kind = empty["assignee_kind"]
    if kind == Assignee.PERSON:
        user_id = values.get("user_id")
        kept = plan is not None and plan.assignee_id == user_id
        if user_id is None or not (kept or user_id in lists.technician_ids(establishment_id)):
            raise Refused(
                "Cette personne ne peut pas exécuter d'ordre dans cet établissement.",
                code="EXECUTANT_INCONNU",
            )
        return {**empty, "assignee_id": user_id}
    if kind == Assignee.TEAM:
        return {
            **empty,
            "team": common.in_place(Team, establishment_id, values.get("team_id"), "Équipe"),
        }
    if kind == Assignee.PROVIDER:
        if values.get("contract_id"):
            contract = common.in_place(Contract, establishment_id, values["contract_id"], "Contrat")
            return {**empty, "contract": contract}
        ref, name = equipment.supplier(
            establishment_id, values.get("provider_id"), values.get("provider_name")
        )
        name = common.needed(name, "Nommez le prestataire.", "EXECUTANT_INCONNU")
        return {**empty, "provider_ref": ref, "provider_name": name[:150]}
    return empty


def _clean(establishment_id, values, plan=None) -> dict:
    scope = _scope(establishment_id, values, plan)
    return {
        "name": common.needed(values.get("name"), "Donnez un nom au plan.", "NOM_OBLIGATOIRE"),
        **scope,
        **_trigger(values, scope),
        **_worker(establishment_id, values, plan),
        "lead_days": values.get("lead_days"),
        "priority": values.get("priority") or Plan._meta.get_field("priority").default,
        "expected_minutes": values.get("expected_minutes") or None,
        "parts": common.text(values.get("parts")),
        "safety": common.text(values.get("safety")),
    }


def _tasks(plan, tasks) -> None:
    rows = [(common.text(t["label"]), t.get("needs_photo", False)) for t in tasks or ()]
    rows = [row for row in rows if row[0]]
    if len(rows) > orders.MAX_TASKS:
        raise Refused(
            f"Un ordre porte au plus {orders.MAX_TASKS} consignes.", code="TROP_DE_CONSIGNES"
        )
    plan.tasks.all().delete()
    for position, (label, needs_photo) in enumerate(rows, start=1):
        PlanTask.objects.create(
            plan=plan, position=position, label=label[:200], needs_photo=needs_photo
        )


def create(establishment_id, *, tasks=(), **values) -> Plan:
    with transaction.atomic():
        plan = Plan(establishment_id=establishment_id, **_clean(establishment_id, values))
        common.save(plan, DUPLICATE)
        _tasks(plan, tasks)
        sync(plan, common.today(establishment_id))
        audit.record("maintenance_plan.create", plan, after={"name": plan.name})
        common.changed()
    return plan


RHYTHM = ("interval", "unit", "starts_on", "avoided_months")


def update(plan_id, *, expected_version, tasks=None, **values) -> Plan:
    """RG-MPR-02 : les ordres déjà créés ne changent pas ; les prochains passages, si."""
    with transaction.atomic():
        plan = common.locked(Plan, plan_id, expected_version)
        if plan.status != ListStatus.ACTIVE:
            raise Refused("Ce plan est arrêté : reprenez-le d'abord.", code="ETAT_INCOMPATIBLE")
        before = [getattr(plan, name) for name in RHYTHM]
        start = plan.starts_on
        common.apply(
            plan,
            _clean(plan.establishment_id, values, plan),
            action="maintenance_plan.edit",
            duplicate=DUPLICATE,
        )
        if tasks is not None:
            _tasks(plan, tasks)
        today = common.today(plan.establishment_id)
        sync(plan, today)
        if before != [getattr(plan, name) for name in RHYTHM]:
            for target in plan.targets.select_for_update().filter(active=True):
                if plan.starts_on != start or target.counted_from is None:
                    target.counted_from = plan.starts_on
                target.next_due_on = following(
                    plan, target.counted_from, after=target.last_due_on, since=today
                )
                target.save()
    return plan


def archive(plan_id, *, expected_version, archived) -> Plan:
    """Arrêté, un plan ne crée plus rien ; ses ordres ouverts restent à finir."""
    with transaction.atomic():
        plan = common.locked(Plan, plan_id, expected_version)
        status = ListStatus.ARCHIVED if archived else ListStatus.ACTIVE
        common.apply(plan, {"status": status}, action="maintenance_plan.status")
        sync(plan, common.today(plan.establishment_id))
    return plan


# Passages.


def meter_due(plan, target) -> bool:
    if not plan.meter_step or target.equipment is None:
        return False
    value = target.equipment.meter_value
    return (
        value is not None
        and target.meter_base is not None
        and value - target.meter_base >= plan.meter_step
    )


def _advance(plan, target, due, day, *, by_meter) -> None:
    """Le passage est créé, sauté ou manqué : on vise le suivant, au calendrier et au compteur."""
    target.passages += 1
    if by_meter:
        # Le compteur a gagné : la période repart de ce jour, pour ne pas revenir trop tôt.
        steps = (target.equipment.meter_value - target.meter_base) // plan.meter_step
        target.meter_base += steps * plan.meter_step
        target.counted_from = day if plan.interval else None
        target.next_due_on = following(plan, day, after=day)
    else:
        target.last_due_on = due
        target.next_due_on = following(plan, target.counted_from, after=due)
        if target.equipment and target.equipment.meter_value is not None:
            target.meter_base = target.equipment.meter_value
    target.save()


def _open_order(target) -> WorkOrder | None:
    return (
        target.orders.select_for_update().exclude(status__in=WorkOrder.ENDED).first()
        if target.pk
        else None
    )


def _free_day(place, due, today, days) -> datetime.date:
    """Pour une chambre, le jour libre le plus proche de l'échéance, plutôt avant (5.1)."""
    wished = max(due, today)
    if place.source_module != "pms" or place.kind != Location.Kind.ROOM:
        return wished
    if not common.active(place.establishment_id, "pms"):
        return wished
    from apps.pms.services import rooms

    free = rooms.free_days(place.source_ref, today, wished + datetime.timedelta(days=days))
    before = [day for day in free if day <= wished]
    return before[-1] if before else (free[0] if free else wished)


def _assignment(plan, item) -> dict:
    """L'exécutant du plan, s'il peut encore l'être ; sinon l'ordre reste à planifier."""
    if plan.assignee_kind == Assignee.PERSON:
        if plan.assignee_id in lists.technician_ids(plan.establishment_id):
            return {"assignee_kind": plan.assignee_kind, "assignee_id": plan.assignee_id}
    elif plan.assignee_kind == Assignee.TEAM:
        if plan.team.status == ListStatus.ACTIVE and plan.team.members.exists():
            return {"assignee_kind": plan.assignee_kind, "team": plan.team}
    elif plan.assignee_kind == Assignee.PROVIDER:
        # RG-EQU-04 : sous garantie, un responsable justifie le prestataire.
        if item is not None and equipment.under_warranty(item):
            return {}
        contract = plan.contract
        if contract is None:
            ref, name = plan.provider_ref, plan.provider_name
        elif contract.status == ListStatus.ACTIVE:
            ref, name = contract.supplier_ref, contract.supplier_name
        else:
            return {}
        return {"assignee_kind": plan.assignee_kind, "provider_ref": ref, "provider_name": name}
    return {}


def _create_order(plan, target, due, today) -> WorkOrder:
    item = target.equipment
    place = item.location if item else target.location
    order = orders.create(
        plan.establishment_id,
        title=plan.name,
        kind=WorkOrder.Kind.PREVENTIVE,
        priority=plan.priority,
        location_id=place.pk,
        equipment_id=item.pk if item else None,
        description=f"Pièces à prévoir : {plan.parts}" if plan.parts else "",
        safety=plan.safety,
    )
    for task in plan.tasks.order_by("position"):
        WorkOrderTask.objects.create(
            order=order, position=task.position, label=task.label, needs_photo=task.needs_photo
        )
    orders.originate(
        order,
        {
            "plan": plan,
            "target": target,
            "due_key": f"{target.pk}:{target.passages + 1}",
            "due_on": due,
            "expected_minutes": plan.expected_minutes,
            "planned_on": _free_day(place, due, today, lead(plan)),
            **_assignment(plan, item),
        },
    )
    return order


def _pass(plan, target, today) -> int:
    """Traite une cible ; relancé, ne crée rien de plus (RG-MPR-01)."""
    if target.meter_base is None and target.equipment and plan.meter_step:
        # Premier relevé depuis que le plan suit cet équipement.
        if target.equipment.meter_value is not None:
            target.meter_base = target.equipment.meter_value
            target.save()
    order = _open_order(target)
    if order is not None:
        if order.status not in WorkOrder.LIVE:
            return 0  # Travail fini : il ne manque que la clôture.
        missed = 0
        while target.next_due_on is not None and target.next_due_on <= today:
            _advance(plan, target, target.next_due_on, today, by_meter=False)
            missed += 1
        if meter_due(plan, target):
            _advance(plan, target, None, today, by_meter=True)
            missed += 1
        if missed:
            common.apply(
                order, {"missed": order.missed + missed}, action="work_order.passage_missed"
            )
        return 0
    ahead = today + datetime.timedelta(days=lead(plan))
    dated = target.next_due_on is not None and target.next_due_on <= ahead
    # À la date prévue, le calendrier passe d'abord ; avant elle, un compteur atteint l'emporte.
    by_meter = meter_due(plan, target) and not (dated and target.next_due_on <= today)
    if not (dated or by_meter):
        return 0
    due = today if by_meter else target.next_due_on
    _create_order(plan, target, due, today)
    _advance(plan, target, due, today, by_meter=by_meter)
    return 1


def run(establishment_id=None) -> int:
    """Crée les ordres à venir. Sans établissement : tous ceux où la maintenance est active."""
    rows = Plan.objects.filter(status=ListStatus.ACTIVE)
    if establishment_id is not None:
        rows = rows.filter(establishment_id=establishment_id)
    count = 0
    for plan_id, place in list(rows.values_list("pk", "establishment_id")):
        if not common.active(place, "maintenance"):
            continue
        with transaction.atomic():
            plan = Plan.objects.select_for_update().get(pk=plan_id)
            today = common.today(place)
            sync(plan, today)
            for target in (
                plan.targets.select_for_update(of=("self",))
                .filter(active=True)
                .select_related("equipment__location", "location")
                .order_by("created_at", "pk")
            ):
                count += _pass(plan, target, today)
    return count


def done(order) -> None:
    """Ordre clôturé : un plan compté depuis la réalisation repart de ce jour."""
    if order.target_id is None or order.plan.anchor != Anchor.DONE:
        return
    plan = order.plan
    target = PlanTarget.objects.select_for_update(of=("self",)).get(pk=order.target_id)
    if plan.interval and target.active:
        day = common.local_day(order.establishment_id, order.finished_at)
        target.counted_from, target.last_due_on = day, day
        target.next_due_on = following(plan, day, after=day)
    if target.equipment and target.equipment.meter_value is not None:
        target.meter_base = target.equipment.meter_value
    target.save()


def meter_replaced(item, old, new) -> None:
    """Le nouveau compteur repart d'ailleurs : ce qui était déjà parcouru reste compté (16.3)."""
    for target in PlanTarget.objects.select_for_update().filter(
        equipment=item, meter_base__isnull=False
    ):
        target.meter_base += new - old
        target.save()


def skip(plan_id, *, expected_version, reason, target_ids=None) -> Plan:
    """Saute le prochain passage, avec un motif. Un ordre déjà créé s'annule sur sa fiche."""
    reason = common.needed(reason, "Dites pourquoi ce passage est sauté.", "MOTIF_OBLIGATOIRE")
    with transaction.atomic():
        plan = common.locked(Plan, plan_id, expected_version)
        rows = plan.targets.select_for_update(of=("self",)).filter(active=True)
        if target_ids:
            rows = rows.filter(pk__in=target_ids)
        rows = list(rows.select_related("equipment"))
        if not rows or (target_ids and len(rows) != len(set(target_ids))):
            raise Refused("Rien à sauter dans ce plan.", code="ELEMENT_INCONNU")
        today = common.today(plan.establishment_id)
        for target in rows:
            by_meter = target.next_due_on is None
            if by_meter and not meter_due(plan, target):
                raise Refused(
                    "Ce passage dépend du compteur, qui n'est pas atteint.",
                    code="ETAT_INCOMPATIBLE",
                )
            PlanSkip.objects.create(
                target=target,
                due_on=target.next_due_on,
                reason=reason[:300],
                skipped_by_id=current().user_id,
            )
            audit.record(
                "maintenance_plan.skip",
                plan,
                after={"due_on": str(target.next_due_on or ""), "reason": reason},
            )
            _advance(plan, target, target.next_due_on, today, by_meter=by_meter)
        plan.version += 1
        plan.save()
        common.changed()
    return plan


# Charge à venir.

WEEKS = 8


def load(establishment_id) -> dict:
    """Minutes prévues par semaine et par exécutant : ordres datés et passages encore à créer."""
    today = common.today(establishment_id)
    monday = today - datetime.timedelta(days=today.weekday())
    weeks = [monday + datetime.timedelta(weeks=i) for i in range(WEEKS)]
    end = weeks[-1] + 6 * DAY
    rows = {}

    def add(key, day, minutes):
        # Un travail en retard pèse sur cette semaine.
        index = max((day - monday).days // 7, 0)
        cell = rows.setdefault(key, [[0, 0] for _ in weeks])[index]
        cell[0] += minutes or 0
        cell[1] += 1

    live = orders.of_place(establishment_id).filter(status__in=WorkOrder.LIVE, planned_on__lte=end)
    for order in live.select_related("team"):
        name = order.team.name if order.team_id else order.provider_name
        add(
            (order.assignee_kind, order.assignee_id, name), order.planned_on, order.expected_minutes
        )
    targets = PlanTarget.objects.filter(
        plan__establishment_id=establishment_id, plan__status=ListStatus.ACTIVE, active=True
    )
    for target in targets.select_related("plan__team", "plan__contract"):
        plan, day = target.plan, target.next_due_on
        name = plan.team.name if plan.team_id else plan.provider_name
        if plan.contract_id:
            name = plan.contract.supplier_name
        while day is not None and day <= end:
            add((plan.assignee_kind, plan.assignee_id, name), day, plan.expected_minutes)
            day = following(plan, target.counted_from, after=day)
    return {
        "weeks": weeks,
        "rows": [
            {
                "assignee_kind": kind,
                "assignee_id": user_id,
                "name": name,
                "minutes": [cell[0] for cell in cells],
                "orders": [cell[1] for cell in cells],
            }
            for (kind, user_id, name), cells in rows.items()
        ],
    }
