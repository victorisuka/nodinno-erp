"""Indicateurs de la maintenance (section 5.4)."""

import datetime
from decimal import Decimal

import pytest
from django.utils import timezone

from apps.maintenance.models import BlockedPeriod, PlanSkip, Request, RoomBlock, WorkOrder
from apps.maintenance.services import common, costs, orders, reports, requests, room_blocks

from .test_api import api  # noqa: F401
from .test_places import refused
from .test_plans import plan_for
from .test_rooms import h, room_order  # noqa: F401
from .test_work import ask, closed, give, order_for

pytestmark = pytest.mark.django_db
DAY = datetime.timedelta(days=1)
MINUTE = datetime.timedelta(minutes=1)


def figures(site, *, back=30, ahead=0):
    today = common.today(site.pk)
    return reports.of_period(site.pk, start=today - back * DAY, end=today + ahead * DAY)


def test_nothing_measured_is_not_zero(site):
    found = figures(site)
    assert (found["takeup_minutes"], found["repair_minutes"]) == (None, None)
    assert (found["preventive_due"], found["lost_nights"], found["costs"]["total"]) == (0, 0, 0)
    refused(
        "DATES_INVALIDES",
        reports.of_period,
        site.pk,
        start=datetime.date(2026, 1, 2),
        end=datetime.date(2026, 1, 1),
    )


def test_the_delay_runs_from_the_report_to_the_work(site):
    request = ask(site)
    site.act(site.head)
    request = requests.assign(request.pk, expected_version=request.version)
    give(site, request.work_order, site.tech)
    site.act(site.tech)
    orders.start(request.work_order_id)
    started = WorkOrder.objects.get(pk=request.work_order_id).started_at
    Request.objects.filter(pk=request.pk).update(created_at=started - 40 * MINUTE)
    # Ajoutée pendant le travail : elle n'a pas attendu.
    late = ask(site, description="Encore")
    site.act(site.head)
    requests.assign(late.pk, expected_version=late.version, work_order_id=request.work_order_id)
    found = figures(site)
    assert (found["takeup_minutes"], found["takeup_count"]) == (40, 1)


def test_waiting_is_not_repairing(site):
    """Deux heures du début à la fin, dont trente minutes d'attente et le contrôle renvoyé."""
    order = order_for(site, site.tech)
    site.act(site.tech)
    now = timezone.now()
    orders.start(order.pk, at=now - 120 * MINUTE)
    orders.pause(order.pk, reason="pause", at=now - 100 * MINUTE)
    orders.start(order.pk, at=now - 70 * MINUTE)
    order = orders.finish(order.pk, solution="Fait", at=now - 40 * MINUTE)
    assert figures(site)["repair_minutes"] == 50
    site.act(site.head)
    orders.check(order.pk, expected_version=order.version, accepted=False, reason="Fuit encore")
    order.refresh_from_db()
    assert order.waited_seconds == pytest.approx(70 * 60, abs=5)
    site.act(site.tech)
    orders.finish(order.pk, solution="Refait")
    found = figures(site)
    assert (found["repair_minutes"], found["repair_count"]) == (50, 1)


def test_preventive_work_on_time(site):
    today = common.today(site.pk)
    plan, other = (
        plan_for(site, site.machine()),
        plan_for(site, site.machine("Pompe"), name="Pompe"),
    )

    def visit(due, *, finished=None, missed=0, status="cloture", plan=plan):
        WorkOrder.objects.create(
            establishment_id=site.pk,
            number=f"T-{due}-{missed}",
            title="Entretien",
            kind="preventif",
            location=site.boiler_room,
            plan=plan,
            target=plan.targets.get(),
            due_on=due,
            due_key=f"{due}",
            missed=missed,
            status=status,
            finished_at=finished,
            assignee_kind="prestataire",
            provider_name="Froid Service",
        )

    now = timezone.now()
    visit(today - 9 * DAY, finished=now - 9 * DAY)
    visit(today - 8 * DAY, finished=now)  # En retard.
    visit(today - 7 * DAY, missed=2, status="planifie")  # Trois passages dus, aucun fait.
    visit(today, status="planifie", plan=other)  # Dû ce jour : pas encore en retard.
    PlanSkip.objects.create(target=plan.targets.get(), due_on=today - 3 * DAY, reason="Fermé")
    found = figures(site)
    assert (found["preventive_due"], found["preventive_on_time"]) == (5, 1)
    assert found["preventive_skipped"] == 1


def test_lost_nights_are_counted_once_per_room(site, h):  # noqa: F811
    first, second = room_order(site, h, site.tech), room_order(site, h, site.tech)
    room_blocks.ask(first.pk)
    room_blocks.ask(second.pk)
    today = room_blocks.day_of(site.pk)
    assert BlockedPeriod.objects.count() == 2 and figures(site)["lost_nights"] == 0
    # La même chambre, bloquée depuis trois et cinq nuits.
    for order, nights in ((first, 3), (second, 5)):
        begun = today - nights * DAY
        RoomBlock.objects.filter(order=order).update(start_date=begun)
        BlockedPeriod.objects.filter(block__order=order).update(start_date=begun)
    found = figures(site)
    assert found["lost_nights"] == 5 and [r["nights"] for r in found["rooms"]] == [5]
    closed(site, first)
    closed(site, second)
    assert not BlockedPeriod.objects.filter(end_date=None).exists()
    assert figures(site)["lost_nights"] == 5
    assert figures(site, back=2)["lost_nights"] == 2


def test_cost_and_failures_by_equipment(site):
    boiler = site.machine(purchase_value=Decimal(500))
    for amount in (30, 40, 50):
        order = order_for(site, site.tech, equipment_id=boiler.pk)
        costs.add_expense(order.pk, amount=Decimal(amount), label="Pièce")
        closed(site, order)
    found = figures(site)
    (row,) = found["equipment"]
    assert (row["cost"], row["total"], row["purchase_value"], row["orders"]) == (120, 120, 500, 3)
    assert [(r["name"], r["failures"]) for r in found["repeated"]] == [("Chaudière", 3)]
    assert [r["kind"] for r in found["kinds"]] == ["correctif"]


def test_the_report_through_the_api(api, site):  # noqa: F811
    closed(site, order_for(site, site.tech))
    today = common.today(site.pk)
    found = api(site.head)("get", "reports", start=today, end=today)
    assert found.status_code == 200, found.content
    data = found.json()
    default = api(site.head)("get", "reports").json()
    assert (default["start"], default["end"]) == (str(today - 89 * DAY), str(today))
    assert (data["costs"]["orders"], data["costs"]["total"]) == (1, "0.00")
    assert api(site.desk)("get", "reports", start=today, end=today).status_code == 403
