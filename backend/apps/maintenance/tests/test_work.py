"""Demandes et ordres de travail (spécifications 4.1 à 4.7)."""

import datetime

import pytest
from django.db import DatabaseError, transaction
from django.utils import timezone

from apps.core.errors_identity import PermissionRefused
from apps.core.models import AuditLog, DomainEvent, Notification
from apps.core.services import parameters
from apps.maintenance.models import Request, WorkOrder, WorkOrderTask, WorkTime
from apps.maintenance.services import common, equipment, lists, orders, requests

from .test_places import refused

pytestmark = pytest.mark.django_db
HOUR = datetime.timedelta(hours=1)


def ask(site, by=None, **values):
    site.act(by or site.desk)
    values.setdefault("description", "Fuite sous le lavabo")
    values.setdefault("family_id", site.families["Plomberie"].pk)
    if "equipment_id" not in values:
        values.setdefault("location_id", site.boiler_room.pk)
    return requests.create(site.pk, **values)


def order_for(site, who=None, *, day=None, **values):
    site.act(site.head)
    values.setdefault("title", "Purger")
    if "equipment_id" not in values:
        values.setdefault("location_id", site.boiler_room.pk)
    order = orders.create(site.pk, **values)
    if who is not None:
        order = give(site, order, who, day=day)
    return order


def give(site, order, who, day=None):
    return orders.plan(
        order.pk,
        expected_version=order.version,
        assignee_kind="technicien",
        user_id=who.user_id,
        planned_on=day or common.today(site.pk),
    )


def done(site, order, solution="Joint changé", by=None):
    site.act(by or site.tech)
    orders.start(order.pk)
    return orders.finish(order.pk, cause="Usure", solution=solution)


def closed(site, order):
    order = done(site, order)
    site.act(site.head)
    order = orders.check(order.pk, expected_version=order.version, accepted=True)
    return orders.close(order.pk, expected_version=order.version)


def told(member) -> list[str]:
    rows = Notification.objects.filter(membership=member).order_by("created_at")
    return [row.kind for row in rows if row.kind.startswith("maintenance.")]


# Demandes.


@pytest.mark.parametrize(
    ("values", "priority", "delay"),
    [
        ({"danger": True}, "urgente", datetime.timedelta(minutes=30)),
        ({"is_blocking": True}, "haute", 4 * HOUR),
        ({}, "normale", datetime.timedelta(days=2)),
    ],
)
def test_priority_is_proposed_with_its_delay(site, values, priority, delay):
    row = ask(site, **values)
    assert row.priority == priority
    assert abs(row.due_at - row.created_at - delay) < datetime.timedelta(seconds=5)
    assert told(site.head) == [
        "maintenance.request_urgent" if values.get("danger") else "maintenance.request_created"
    ]


def test_vital_equipment_raises_the_priority(site):
    boiler = site.machine(criticality="vitale")
    row = ask(site, equipment_id=boiler.pk)
    assert (row.priority, row.location_id) == ("haute", boiler.location_id)


def test_same_problem_is_shown_and_joined(site):
    """Deux personnes, une demande : les deux sont prévenues de la fin."""
    first = ask(site)
    found = requests.similar(site.pk, location_id=first.location_id, family_id=first.family_id)
    assert list(found) == [first]
    refused("DEJA_JOINT", requests.join, first.pk)
    site.act(site.other)
    requests.join(first.pk, note="Chez moi aussi")
    requests.join(first.pk)  # Rejoué : rien de plus.
    assert first.followers.count() == 1
    site.act(site.head)
    first = requests.assign(first.pk, expected_version=first.version)
    closed(site, give(site, first.work_order, site.tech))
    assert "maintenance.request_resolved" in told(site.desk)
    assert "maintenance.request_resolved" in told(site.other)
    kinds = list(
        DomainEvent.objects.filter(producer="maintenance")
        .order_by("created_at")
        .values_list("kind", flat=True)
    )
    assert kinds == [
        "maintenance.request_created",
        "maintenance.request_resolved",
        "maintenance.work_order_closed",
    ]


def test_several_requests_feed_one_order(site):
    calm = ask(site, description="Goutte")
    site.act(site.head)
    order = requests.assign(calm.pk, expected_version=1, priority="basse").work_order
    urgent = ask(site, description="Inondation", danger=True, is_blocking=True)
    site.act(site.head)
    requests.assign(urgent.pk, expected_version=1, work_order_id=order.pk)
    order.refresh_from_db()
    assert (order.priority, order.is_blocking) == ("urgente", True)
    closed(site, give(site, order, site.tech))
    assert {r.status for r in Request.objects.all()} == {"resolue"}


def test_reject_needs_a_reason(site):
    row = ask(site)
    site.act(site.head)
    refused("MOTIF_OBLIGATOIRE", requests.reject, row.pk, expected_version=1, reason=" ")
    requests.reject(row.pk, expected_version=1, reason="Déjà prévu en janvier")
    assert "maintenance.request_rejected" in told(site.desk)
    refused("DEMANDE_CLOSE", requests.assign, row.pk, expected_version=2)


def test_reopen_within_two_days_links_a_new_order(site):
    """RG-ODT-07 : l'ordre clôturé reste clos."""
    row = ask(site)
    site.act(site.head)
    old = requests.assign(row.pk, expected_version=1).work_order
    closed(site, give(site, old, site.tech))
    site.act(site.other)
    refused("PAS_LE_DEMANDEUR", requests.reopen, row.pk, reason="Encore")
    site.act(site.desk)
    row = requests.reopen(row.pk, reason="Ça fuit encore")
    assert (row.status, row.work_order_id, row.previous_order_id) == ("nouvelle", None, old.pk)
    site.act(site.head)
    new = requests.assign(row.pk, expected_version=row.version).work_order
    assert new.previous_id == old.pk
    old.refresh_from_db()
    assert old.status == "cloture"


def test_reopen_after_two_days_is_refused(site):
    row = ask(site)
    site.act(site.head)
    order = requests.assign(row.pk, expected_version=1).work_order
    closed(site, give(site, order, site.tech))
    Request.objects.update(solved_at=timezone.now() - 49 * HOUR)
    site.act(site.desk)
    refused("DELAI_DEPASSE", requests.reopen, row.pk, reason="Encore")


def test_late_request_warns_once(site):
    row = ask(site)
    assert requests.warn_late() == 0
    Request.objects.update(due_at=timezone.now() - HOUR)
    assert (requests.warn_late(), requests.warn_late()) == (1, 0)
    assert told(site.head).count("maintenance.request_late") == 1
    site.act(site.head)
    row.refresh_from_db()
    row = requests.set_priority(row.pk, expected_version=row.version, priority="basse")
    assert row.due_at is None


def test_delays_are_adjustable(site):
    parameters.update(
        "etablissement",
        values={"maintenance.urgent_minutes": 10},
        establishment=site.tenant.establishment,
    )
    row = ask(site, danger=True)
    assert abs(row.due_at - row.created_at - datetime.timedelta(minutes=10)) < HOUR / 60


# Ordres.


def test_full_course_of_an_order(site):
    order = order_for(site)
    assert (order.status, order.number) == ("a_planifier", f"OT-H-ALPHA-{timezone.now():%Y}-000001")
    order = give(site, order, site.tech)
    assert order.status == "planifie" and told(site.tech) == ["maintenance.order_assigned"]
    site.act(site.tech)
    order = orders.start(order.pk)
    tomorrow = common.today(site.pk) + datetime.timedelta(days=1)
    refused("DATE_OBLIGATOIRE", orders.pause, order.pk, reason="piece")
    order = orders.pause(order.pk, reason="piece", note="Joint", resume_on=tomorrow)
    assert (order.status, order.resume_on) == ("en_attente", tomorrow)
    order = orders.start(order.pk)
    assert (order.wait_reason, order.resume_on) == ("", None)
    order = orders.finish(order.pk, solution="Fait")
    assert order.times.count() == 2 and not order.times.filter(ended_at=None).exists()
    site.act(site.head)
    order = orders.close(order.pk, expected_version=order.version)
    assert (order.status, order.closed_by_id) == ("cloture", site.head.user_id)


def test_no_start_without_an_assignee(site):
    """RG-ODT-01, dans le service et en base."""
    order = order_for(site)
    refused("ORDRE_SANS_EXECUTANT", orders.start, order.pk, manager=True)
    with pytest.raises(DatabaseError), transaction.atomic():
        WorkOrder.objects.filter(pk=order.pk).update(status="en_cours")


def test_only_the_assignee_works(site):
    order = order_for(site, site.tech)
    site.act(site.other)
    with pytest.raises(PermissionRefused):
        orders.start(order.pk)
    site.act(site.head)  # Le responsable agit, sans compter son temps.
    orders.start(order.pk, manager=True)
    assert not WorkTime.objects.exists()


def test_only_a_technician_is_assigned(site):
    order = order_for(site)
    refused("EXECUTANT_INCONNU", give, site, order, site.desk)


def test_one_task_at_a_time(site):
    first, second = order_for(site, site.tech), order_for(site, site.tech, title="Vidanger")
    site.act(site.tech)
    orders.start(first.pk)
    assert first.number in refused("TRAVAIL_EN_COURS", orders.start, second.pk)
    orders.pause(first.pk, reason="pause")
    orders.start(second.pk)


def test_team_members_count_their_own_time(site):
    site.act(site.head)
    team = lists.save_team(site.pk, name="Jour", user_ids=[site.tech.user_id, site.other.user_id])
    order = order_for(site)
    order = orders.plan(
        order.pk, expected_version=order.version, assignee_kind="equipe", team_id=team.pk
    )
    assert order.status == "a_planifier"  # Sans date.
    for member in (site.tech, site.other):
        site.act(member)
        orders.start(order.pk)
    orders.finish(order.pk)
    assert {t.user_id for t in order.times.exclude(ended_at=None)} == {
        site.tech.user_id,
        site.other.user_id,
    }


def test_assignee_does_not_change_under_someone_at_work(site):
    order = order_for(site, site.tech)
    site.act(site.tech)
    order = orders.start(order.pk)
    site.act(site.head)
    refused("TRAVAIL_EN_COURS", give, site, order, site.other)


def test_checklist_is_settled_before_finishing(site):
    order = order_for(site, site.tech, tasks=["Couper l'eau", " ", "Purger"])
    site.act(site.tech)
    orders.start(order.pk)
    first, second = order.tasks.order_by("position")
    refused("CONSIGNES_RESTANTES", orders.finish, order.pk)
    orders.set_task(order.pk, first.pk, "faite")
    orders.set_task(order.pk, second.pk, "sans_objet")
    # Modifier les consignes garde ce qui est coché.
    order.refresh_from_db()
    site.act(site.head)
    orders.update(
        order.pk, expected_version=order.version, title="Purger", tasks=["Purger", "Couper l'eau"]
    )
    states = list(order.tasks.order_by("position").values_list("state", flat=True))
    assert states == ["sans_objet", "faite"]
    site.act(site.tech)
    orders.finish(order.pk)


def test_blocking_order_needs_a_report(site):
    """RG-ODT-03."""
    order = order_for(site, site.tech, is_blocking=True)
    refused("COMPTE_RENDU_MANQUANT", done, site, order, " ")
    order.refresh_from_db()
    assert order.status == "en_cours"
    orders.finish(order.pk, solution="Joint changé")


@pytest.mark.parametrize("values", [{"priority": "urgente"}, {"is_blocking": True}])
def test_check_is_required_and_not_by_the_worker(site, values):
    """RG-ODT-05."""
    order = done(site, order_for(site, site.tech, **values))
    site.act(site.head)
    refused("CONTROLE_REQUIS", orders.close, order.pk, expected_version=order.version)
    site.act(site.tech)
    refused("PROPRE_TRAVAIL", orders.check, order.pk, expected_version=order.version, accepted=True)
    parameters.update(
        "etablissement",
        values={"maintenance.self_check": True},
        establishment=site.tenant.establishment,
    )
    orders.check(order.pk, expected_version=order.version, accepted=True)
    assert AuditLog.objects.filter(action="work_order.self_checked").exists()


def test_ordinary_order_closes_without_a_check_unless_asked(site):
    order = done(site, order_for(site, site.tech))
    parameters.update(
        "etablissement",
        values={"maintenance.check_before_close": True},
        establishment=site.tenant.establishment,
    )
    site.act(site.head)
    refused("CONTROLE_REQUIS", orders.close, order.pk, expected_version=order.version)


def test_check_sends_the_work_back(site):
    order = done(site, order_for(site, site.tech, is_blocking=True))
    site.act(site.head)
    order = orders.check(
        order.pk, expected_version=order.version, accepted=False, reason="Fuite encore"
    )
    assert (order.status, order.return_reason) == ("en_cours", "Fuite encore")
    assert told(site.tech)[-1] == "maintenance.order_returned"
    site.act(site.tech)
    orders.start(order.pk)  # Son temps reprend.
    orders.finish(order.pk, solution="Refait")


def test_closed_order_is_frozen(site):
    """En service et en base, avec tout ce qu'il contient."""
    order = order_for(site, site.tech, tasks=["Couper"])
    site.act(site.tech)
    orders.start(order.pk)
    orders.set_task(order.pk, order.tasks.get().pk, "faite")
    order = orders.finish(order.pk)
    site.act(site.head)
    order = orders.close(order.pk, expected_version=order.version)
    refused("ORDRE_FERME", orders.update, order.pk, expected_version=order.version, title="Autre")
    refused("ORDRE_FERME", orders.start, order.pk)
    for change in (
        lambda: WorkOrder.objects.filter(pk=order.pk).update(title="x"),
        lambda: WorkOrderTask.objects.update(state="a_faire"),
        lambda: WorkTime.objects.all().delete(),
        lambda: WorkOrderTask.objects.create(order=order, position=9, label="x"),
    ):
        with pytest.raises(DatabaseError), transaction.atomic():
            change()


def test_cancelled_order_gives_its_requests_back(site):
    row = ask(site)
    site.act(site.head)
    order = requests.assign(row.pk, expected_version=1).work_order
    refused("MOTIF_OBLIGATOIRE", orders.cancel, order.pk, expected_version=1, reason="")
    orders.cancel(order.pk, expected_version=1, reason="Doublon")
    row.refresh_from_db()
    assert (row.status, row.work_order_id) == ("nouvelle", None)


def test_running_order_is_not_cancelled(site):
    order = order_for(site, site.tech)
    site.act(site.tech)
    order = orders.start(order.pk)
    refused(
        "ETAT_INCOMPATIBLE", orders.cancel, order.pk, expected_version=order.version, reason="x"
    )


def test_provider_on_warranted_equipment_needs_a_reason(site):
    """RG-EQU-04."""
    boiler = site.machine(warranty_until=common.today(site.pk))
    order = order_for(site, equipment_id=boiler.pk)
    asked = {
        "expected_version": order.version,
        "assignee_kind": "prestataire",
        "provider_name": "Froid Service",
    }
    refused("GARANTIE_ACTIVE", orders.plan, order.pk, **asked)
    order = orders.plan(order.pk, **asked, warranty_reason="Garantie refusée par le fabricant")
    assert order.provider_name == "Froid Service"
    orders.start(order.pk, manager=True)
    orders.finish(order.pk, manager=True)
    assert not WorkTime.objects.exists()


def test_blocking_problem_stops_the_equipment_until_solved(site):
    boiler = site.machine()
    row = ask(site, equipment_id=boiler.pk, is_blocking=True)
    boiler.refresh_from_db()
    assert boiler.status == "en_panne"
    site.act(site.head)
    order = requests.assign(row.pk, expected_version=1).work_order
    # L'équipement déménage pendant l'ordre : l'ordre garde son lieu (16.3).
    equipment.move(boiler.pk, location_id=site.place("Cour", "zone").pk)
    closed(site, give(site, order, site.tech))
    boiler.refresh_from_db()
    order.refresh_from_db()
    assert boiler.status == "en_service" and order.location_id == site.boiler_room.pk


def test_time_entered_later(site):
    order = order_for(site, site.tech)
    site.act(site.tech)
    orders.start(order.pk)
    now = timezone.now()
    slot = {"started_at": now - 3 * HOUR, "ended_at": now - 2 * HOUR}
    time = orders.add_time(order.pk, **slot)
    refused("TEMPS_CHEVAUCHE", orders.add_time, order.pk, **slot)
    refused("DATES_INVALIDES", orders.add_time, order.pk, started_at=now, ended_at=now + HOUR)
    with pytest.raises(PermissionRefused):
        orders.add_time(order.pk, user_id=site.other.user_id, **slot)
    orders.remove_time(order.pk, time.pk)
    assert AuditLog.objects.filter(action="work_order.time_removed").exists()
    running = order.times.get()
    refused("TRAVAIL_EN_COURS", orders.remove_time, order.pk, running.pk)


def test_late_orders(site):
    today = common.today(site.pk)
    yesterday = today - datetime.timedelta(days=1)
    late = order_for(site, site.tech, day=yesterday)
    order_for(site, site.tech, day=today)
    assert list(orders.late(orders.of_place(site.pk), today)) == [late]
