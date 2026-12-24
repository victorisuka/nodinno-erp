"""Gestes du technicien : une seule fois, à l'heure où ils ont été faits (E182, section 16.3)."""

import datetime
import uuid

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from apps.core.errors_identity import PermissionRefused
from apps.maintenance.models import Gesture, WorkOrder, WorkTime
from apps.maintenance.services import common, gestures, lists, orders

from .test_api import api, picture  # noqa: F401
from .test_places import refused
from .test_work import closed, order_for

pytestmark = pytest.mark.django_db
MINUTE = datetime.timedelta(minutes=1)


def ago(minutes):
    return timezone.now() - minutes * MINUTE


@pytest.fixture
def order(site):
    """Un ordre confié à Théo, créé il y a quatre heures."""
    row = order_for(site, site.tech, tasks=["Remettre l'eau"])
    WorkOrder.objects.filter(pk=row.pk).update(created_at=ago(240))
    site.act(site.tech)
    return row


def send(order, kind, minutes=0, *, clock=None, key=None, **values):
    """Un geste fait il y a `minutes` ; `clock` : ce dont l'horloge de l'appareil se trompe."""
    clock = clock or datetime.timedelta()
    gestures.receive(
        order.pk,
        gesture_id=key or uuid.uuid4(),
        kind=kind,
        at=ago(minutes) + clock,
        sent_at=timezone.now() + clock,
        **values,
    )
    order.refresh_from_db()


def near(value, minutes):
    return abs(value - ago(minutes)) < datetime.timedelta(seconds=20)


def test_work_done_without_network_keeps_its_hours(site, order):
    wrong = datetime.timedelta(days=-400)  # L'horloge du téléphone est fausse.
    send(order, "commencer", 90, clock=wrong)
    send(order, "point", 60, clock=wrong, task_id=order.tasks.get().pk, state="faite")
    send(order, "terminer", 30, clock=wrong, cause="Usure", solution="Joint changé")
    assert order.status == "termine" and order.solution == "Joint changé"
    time = order.times.get()
    assert near(time.started_at, 90) and near(time.ended_at, 30) and time.offline
    assert near(order.started_at, 90) and near(order.finished_at, 30)
    assert near(order.tasks.get().done_at, 60)
    assert near(Gesture.objects.get(kind="terminer").entered_at, 30)


def test_a_gesture_counts_once(site, order):
    key, again = uuid.uuid4(), uuid.uuid4()
    send(order, "commencer", 60, key=key)
    send(order, "suspendre", 40, key=again, reason="pause")
    # La réponse s'est perdue : l'appareil renvoie tout.
    send(order, "commencer", 60, key=key)
    send(order, "suspendre", 40, key=again, reason="pause")
    assert order.status == "en_attente"
    assert order.times.count() == 1 and Gesture.objects.count() == 2


def test_an_immediate_gesture_uses_the_server_clock(site, order):
    send(order, "commencer")
    assert not order.times.get().offline
    send(order, "suspendre", reason="pause")
    assert not order.times.get().offline


def test_a_refused_gesture_leaves_no_trace_and_can_be_sent_again(site, order):
    key = uuid.uuid4()
    refused("ETAT_INCOMPATIBLE", send, order, "terminer", 10, key=key)
    assert not Gesture.objects.exists()
    send(order, "commencer", 30)
    send(order, "point", 20, task_id=order.tasks.get().pk, state="faite")
    send(order, "terminer", 10, key=key)
    assert order.status == "termine"


def test_a_time_never_starts_before_the_order_nor_over_another(site, order):
    other = order_for(site, site.tech)
    site.act(site.tech)
    send(order, "commencer", 60 * 24 * 900)
    assert order.times.get().started_at == order.created_at
    send(order, "suspendre", 30, reason="pause")
    WorkOrder.objects.filter(pk=other.pk).update(created_at=ago(240))
    # Dit commencé pendant que l'autre courait : il part de la fin du premier.
    send(other, "commencer", 50)
    first, second = WorkTime.objects.order_by("started_at")
    assert second.started_at == first.ended_at


def test_a_time_entered_meanwhile_is_not_counted_twice(site, order):
    send(order, "commencer", 90)
    orders.pause(order.pk, reason="pause")
    WorkTime.objects.update(ended_at=None)
    WorkOrder.objects.update(status="en_cours")
    entered = WorkTime.objects.create(
        order=order, user_id=site.tech.user_id, started_at=ago(60), ended_at=ago(50)
    )
    send(order, "suspendre", 30, reason="pause")
    time = order.times.exclude(pk=entered.pk).get()
    assert time.ended_at == entered.started_at


def test_a_late_pause_does_not_cut_a_colleague(site):
    team = lists.save_team(site.pk, name="Froid", user_ids=[site.tech.user_id, site.other.user_id])
    site.act(site.head)
    order = orders.create(site.pk, title="Purger", location_id=site.boiler_room.pk)
    order = orders.plan(
        order.pk,
        expected_version=order.version,
        assignee_kind="equipe",
        team_id=team.pk,
        planned_on=common.today(site.pk),
    )
    WorkOrder.objects.filter(pk=order.pk).update(created_at=ago(240))
    site.act(site.tech)
    send(order, "commencer", 90)
    site.act(site.other)
    send(order, "commencer", 40)
    site.act(site.tech)
    send(order, "suspendre", 60, reason="pause")
    assert near(order.times.get(user_id=site.tech.user_id).ended_at, 60)
    assert near(order.times.get(user_id=site.other.user_id).ended_at, 0)


def test_the_resume_date_is_judged_on_the_day_of_the_gesture(site, order):
    WorkOrder.objects.filter(pk=order.pk).update(created_at=ago(60 * 24 * 5))
    day = common.today(site.pk)
    send(order, "commencer", 60 * 24 * 3)
    values = {"reason": "piece", "resume_on": day - datetime.timedelta(days=2)}
    refused("DATES_INVALIDES", send, order, "suspendre", 0, **values)
    send(order, "suspendre", 60 * 24 * 3 - 30, **values)
    assert order.status == "en_attente"


def test_someone_else_and_a_closed_order_are_refused(site, order):
    site.act(site.other)
    with pytest.raises(PermissionRefused):
        send(order, "commencer", 10)
    done = closed(site, order_for(site, site.tech))
    site.act(site.tech)
    refused("ORDRE_FERME", send, done, "commencer", 10)


# Routes.


def body(kind, **values):
    now = timezone.now()
    return {
        "gesture_id": str(uuid.uuid4()),
        "kind": kind,
        "at": (now - 20 * MINUTE).isoformat(),
        "sent_at": now.isoformat(),
        **values,
    }


def test_my_work_gives_everything_needed_offline(api, site, order):  # noqa: F811
    order_for(site, site.other)
    theo = api(site.tech)
    found = theo("get", "my-work").json()
    assert [row["id"] for row in found["orders"]] == [str(order.pk)]
    row = found["orders"][0]
    assert row["tasks"][0]["label"] == "Remettre l'eau" and row["mine"] and not row["working"]
    with CaptureQueriesContext(connection) as one:
        theo("get", "my-work")
    for _ in range(3):
        order_for(site, site.tech, tasks=["Purger"])
    with CaptureQueriesContext(connection) as four:
        assert len(theo("get", "my-work").json()["orders"]) == 4
    assert len(four) == len(one)
    assert api(site.desk)("get", "my-work").status_code == 403


def test_gestures_through_the_route(api, site, order):  # noqa: F811
    theo = api(site.tech)
    started = theo("post", "order-gestures", order.pk, body=body("commencer")).json()
    assert started["working"] and started["times"][0]["offline"]
    incomplete = theo("post", "order-gestures", order.pk, body=body("point"))
    assert incomplete.status_code == 400 and set(incomplete.json()["fields"]) == {
        "task_id",
        "state",
    }
    task = {"task_id": str(order.tasks.get().pk), "state": "faite"}
    assert theo("post", "order-gestures", order.pk, body=body("point", **task)).status_code == 200
    report = {"cause": "", "solution": "Purgé"}
    done = theo("post", "order-gestures", order.pk, body=body("terminer", finish=report)).json()
    assert done["status"] == "termine" and done["solution"] == "Purgé"
    # Terminé aujourd'hui : la personne le voit encore.
    assert theo("get", "my-work").json()["orders"][0]["status"] == "termine"
    assert api(site.other)(
        "post", "order-gestures", order.pk, body=body("commencer")
    ).status_code in (403, 409)


def test_a_photo_sent_twice_is_kept_once(api, site, order):  # noqa: F811
    theo = api(site.tech)
    stamp = body("photo")
    del stamp["kind"]
    for _ in range(2):
        sent = theo(
            "post",
            "order-photos",
            order.pk,
            body={"file": picture(), "moment": "avant", **stamp},
            raw=True,
        )
        assert sent.status_code == 201, sent.content
    assert len(sent.json()["photos"]) == 1
    del stamp["at"]
    partial = theo(
        "post",
        "order-photos",
        order.pk,
        body={"file": picture(), "moment": "avant", **stamp},
        raw=True,
    )
    assert partial.status_code == 400
