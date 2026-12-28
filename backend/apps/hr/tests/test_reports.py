"""Rapports : effectif, mouvements, heures, absences sans désigner personne (14.3)."""

import datetime
from decimal import Decimal

import pytest

from apps.core.services import modules, rights
from apps.hr.services import contracts, forecasts, leave_counters, reports, social

from .conftest import acting
from .test_clock import DAY, MONDAY
from .test_employees import refused
from .test_hours import profile, week_of_example, work  # noqa: F401 (fixture)
from .test_payroll import Pay, rule
from .test_planning import sign

pytestmark = pytest.mark.django_db
D = datetime.date
JUNE = {"first": D(2026, 6, 1), "last": D(2026, 6, 30)}


@pytest.fixture
def desk(site):
    return Pay(site)


def report(desk, **values):
    held = rights.for_membership(desk.site.boss.pk)
    with acting(desk.site.boss):
        return reports.build(held, desk.site.pk, **{**JUNE, "horizon": 60, **values})


def row(rows, department="Étages"):
    return next(r for r in rows if r["department"] == department)


def test_headcount_and_moves(desk, site):
    sign(site, desk.marie, signed_on=D(2026, 1, 1))
    late = site.hire("Zoé", "Late", starts_on=D(2026, 6, 15))
    sign(site, late, signed_on=D(2026, 6, 15), starts_on=D(2026, 6, 15))
    gone = site.hire("Léo", "Parti")
    contract = sign(site, gone, signed_on=D(2026, 1, 1))
    contracts.terminate(
        contract.pk, expected_version=2, ended_on=D(2026, 6, 20), end_reason="demission"
    )
    found = report(desk)
    kinds = {(r["department"], r["kind"]): r["count"] for r in found["headcount"]["rows"]}
    assert kinds[("Étages", "duree_indeterminee")] == 2
    assert found["headcount"]["total"] == sum(kinds.values())
    moves = found["moves"]
    assert (moves["arrivals"], moves["departures"]) == (1, 1)
    assert moves["rate"] == round(1 / moves["average"], 4)


def test_planned_and_worked_hours(desk):
    work(desk, "08:00", "16:00")
    desk.shift("08:00", "16:00", MONDAY + DAY)  # Jamais validé.
    found = row(report(desk)["time"])
    assert (found["planned"], found["worked"], found["unvalidated"]) == (960, 480, 1)
    assert found["rate"] == 0


def test_absence_without_naming_anyone(desk, site):
    rule(social.LEAVE_WEEK, 6)
    sign(site, desk.paul, signed_on=D(2026, 1, 1))
    work(desk, "08:00", "16:00")
    desk.leave(MONDAY, MONDAY + DAY)  # Paul, deux jours à 45 heures par semaine.
    found = report(desk)
    assert found["headcount"]["total"] < reports.FEW
    assert (found["absences"]["few"], found["absences"]["reasons"]) == (True, [])
    away = row(found["time"])
    assert away["absent"] == 900
    assert away["rate"] == round(Decimal(900) / 1380, 4)
    for n in range(4):
        site.hire(f"P{n}", "Autre")
    (reason,) = report(desk)["absences"]["reasons"]
    assert reason["minutes"] == 900


def test_annual_leave_is_not_absenteeism(desk, site):
    rule(social.LEAVE_WEEK, 6)
    sign(site, desk.paul, signed_on=D(2026, 1, 1))
    leave_counters.adjust(
        employee_id=desk.paul.pk,
        counter="conge_annuel",
        kind="reprise",
        days=Decimal(10),
        effective_on=D(2026, 1, 1),
        reason="Essai",
    )
    desk.leave(MONDAY, MONDAY + DAY, code="conge_annuel")
    assert report(desk)["time"] == []


def test_overtime_with_what_the_chief_wrote(desk, profile):  # noqa: F811
    week_of_example(desk)
    found = report(desk)["overtime"]
    total = row(found["rows"])
    assert (total["first"], total["second"], total["rest"]) == (360, 120, 240)
    assert sum(d["minutes"] for d in found["detail"]) == 720
    assert {d["employee"] for d in found["detail"]} == {"Marie Ilunga"}


def test_work_per_hour(desk, site, monkeypatch):
    from apps.pms.services import forecasts as pms
    from apps.pos.services import staffing

    for code in ("pms", "pos"):
        modules.subscribe(code, starts_on=D(2020, 1, 1))
        modules.activate(site.pk, code)
    work(desk, "08:00", "16:00")
    assert (report(desk)["rooms"], report(desk)["covers"]) == (None, [])
    day = {
        "department_id": site.floors.pk,
        "capacity": Decimal(15),
        "starts": datetime.time(8),
        "ends": datetime.time(16),
    }
    forecasts.set_rule(
        site.pk,
        source="menage",
        departure_points=Decimal(1),
        stayover_points=Decimal("0.5"),
        **day,
    )
    forecasts.set_rule(site.pk, source="couverts", **day)
    monkeypatch.setattr(pms, "cleaned", lambda *a: {"depart": 10, "recouche": 4, "arrivee": 9})
    monkeypatch.setattr(staffing, "served", lambda *a: {MONDAY: 60, MONDAY + DAY: 20})
    found = report(desk)
    assert (found["rooms"]["points"], found["rooms"]["per_hour"]) == (12, Decimal("1.50"))
    assert row(found["covers"])["per_hour"] == 10


def test_one_department_and_a_sound_period(desk, site):
    work(desk, "08:00", "16:00")
    found = report(desk, department_id=site.kitchen.pk)
    assert (found["headcount"]["total"], found["time"]) == (0, [])
    refused("PERIODE_INVALIDE", report, desk, last=D(2026, 5, 1))
    refused("PERIODE_INVALIDE", report, desk, last=D(2028, 5, 1))


def test_through_the_api(desk, site, api, elsewhere):
    path = "reports?first=2026-06-01&last=2026-06-30"
    work(desk, "08:00", "16:00")
    data = api(site.boss, "get", path)
    assert data["until"] == "2026-06-30" and row(data["time"])["worked"] == 480
    assert "salary" not in str(data)
    api(site.head, "get", path)
    api(site.chief, "get", path, status=403)
    api(site.boss, "get", f"{path}&department={elsewhere.pk}", status=404)
