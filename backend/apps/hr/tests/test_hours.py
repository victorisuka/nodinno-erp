"""Classement des heures : exemples de 5.4 et 5.5, règles datées, repos à récupérer."""

import datetime
import random
from decimal import Decimal

import pytest

from apps.core.models import AuditLog, LegalEntity
from apps.core.services import rights
from apps.hr.models import LeaveMovement, TimesheetDay
from apps.hr.services import absences, attendance, hours, leave_counters, social, timesheets

from .conftest import acting
from .test_clock import DAY, MONDAY, Desk, moment
from .test_employees import refused

pytestmark = pytest.mark.django_db
LONG_AGO = datetime.date(2000, 1, 1)
SUNDAY = MONDAY + 6 * DAY
RDC = {
    social.WEEK: 45,
    social.FIRST_HOURS: 6,
    social.FIRST_RATE: 30,
    social.NEXT_RATE: 60,
    social.REST_RATE: 100,
    social.NIGHT_START: 19,
    social.NIGHT_END: 5,
    social.NIGHT_RATE: 25,
    social.WEEK_CAP: 12,
}


def rule(code, value, valid_from=LONG_AGO, **more):
    return hours.adopt(code=code, value=value, valid_from=valid_from, source="Essai", **more)


@pytest.fixture
def desk(site):
    return Desk(site)


@pytest.fixture
def profile(desk):
    for code, value in RDC.items():
        rule(code, value)


def work(desk, starts, ends, day=MONDAY, pause=0, **more):
    """Une journée faite comme prévu, puis validée."""
    desk.shift(starts, ends, day, pause=pause, **more)
    desk.punch(f"a{starts}", f"d{ends}", day=day)
    desk.validate(day=day)


def week_of_example(desk):
    """5.4 : 8, 9, 8, 10, 9 et 9 heures, puis quatre heures le dimanche, hors planning."""
    for index, length in enumerate((8, 9, 8, 10, 9, 9)):
        work(desk, "07:00", f"{7 + length:02}:00", MONDAY + index * DAY)
    desk.punch("a08:00", "d12:00", day=SUNDAY)
    desk.act("decide", day=SUNDAY, extra_ok=True)
    desk.validate(day=SUNDAY)


def person(desk, week=MONDAY, departments=None):
    return hours.of_week([desk.marie.pk], week, departments)[0]


def shown(totals) -> dict:
    return {kind: minutes / 60 for kind, minutes in totals.items() if minutes}


def test_the_week_of_the_example(desk, profile):
    week_of_example(desk)
    found = person(desk)
    assert shown(found["totals"]) == {"normal": 45, "first": 6, "second": 2, "rest": 4}
    assert [line.rest for line in found["lines"]] == [False] * 6 + [True]
    assert found["over_week"] and not found["over_year"] and found["missing"] == []
    assert hours.rates_of(found) == {
        "first": 30,
        "second": 60,
        "rest": 100,
        "holiday": None,
        "night": 25,
    }


def test_the_night_of_the_example(desk, profile):
    desk.shift("22:00", "+06:00", pause=30)
    desk.punch("a22:00", "p+02:00", "r+02:30", "d+06:00")
    desk.validate()
    found = person(desk)
    assert shown(found["totals"]) == {"normal": 7.5, "night": 6.5}
    # Après minuit, un jour férié : il compte à part, à l'heure réelle.
    absences.add_holiday(day=MONDAY + DAY, name="Fête")
    found = person(desk)
    assert shown(found["totals"]) == {"normal": 2, "holiday": 5.5, "night": 6.5}
    assert found["lines"][0].holiday == "Fête"
    assert found["missing"] == [social.HOLIDAY_RATE]


def test_nothing_is_classified_without_a_validated_rule(desk):
    work(desk, "07:00", "17:00")
    found = person(desk)
    assert shown(found["totals"]) == {"unsorted": 10}
    assert social.WEEK in found["missing"] and social.NIGHT_START in found["missing"]
    rule(social.WEEK, 8)
    found = person(desk)
    assert shown(found["totals"]) == {"normal": 8, "unsorted": 2}
    assert social.FIRST_HOURS in found["missing"]


def test_the_daily_threshold_applies_only_when_validated(desk, profile):
    work(desk, "07:00", "17:00")
    assert shown(person(desk)["totals"]) == {"normal": 10}
    rule(social.DAY_HOURS, 8)
    assert shown(person(desk)["totals"]) == {"normal": 8, "first": 2}


def test_a_new_rule_never_changes_a_past_day(desk, profile):
    rule(social.DAY_HOURS, 8)
    work(desk, "07:00", "17:00")
    work(desk, "07:00", "17:00", MONDAY + DAY)
    rule(social.DAY_HOURS, 9, valid_from=MONDAY + DAY)
    first, second = person(desk)["lines"]
    assert shown(first.minutes) == {"normal": 8, "first": 2}
    assert shown(second.minutes) == {"normal": 9, "first": 1}


def test_a_manager_says_which_day_was_the_rest_day(desk, profile):
    work(desk, "07:00", "11:00")
    assert not person(desk)["lines"][0].rest
    refused("MOTIF_REQUIS", desk.act, "mark_rest", value=True)
    desk.act("mark_rest", value=True, note="Repos du lundi")
    assert shown(person(desk)["totals"]) == {"rest": 4}
    assert desk.told("rest_changed", desk.member) == 1
    assert AuditLog.objects.filter(action="timesheet.mark_rest").count() == 1
    desk.act("mark_rest", value=None)
    assert shown(person(desk)["totals"]) == {"normal": 4}
    refused("JOURNEE_NON_VALIDEE", _open_day, desk)


def _open_day(desk):
    day = MONDAY + DAY
    desk.shift("07:00", "11:00", day)
    desk.act("mark_rest", day=day, value=True, note="x")


def test_the_deduced_rest_day_can_be_denied(desk, profile):
    week_of_example(desk)
    desk.act("mark_rest", day=SUNDAY, value=False, note="Repos pris un autre jour")
    lines = person(desk)["lines"]
    assert not lines[-1].rest and lines[-2].rest


def test_a_chief_never_marks_his_own_day(desk, site):
    desk.shift("07:00", "11:00", who=desk.lead)
    desk.punch("a07:00", "d11:00", who=desk.lead)
    desk.validate(by="head", who=desk.lead)
    refused(
        "AUTO_VALIDATION_INTERDITE", desk.act, "mark_rest", who=desk.lead, value=True, note="Moi"
    )


def test_refused_hours_stay_visible(desk, profile):
    desk.shift("07:00", "15:00")
    desk.punch("a07:00", "d16:00")
    desk.act("decide", extra_ok=False, note="Non demandé")
    desk.validate()
    found = person(desk)
    assert shown(found["totals"]) == {"normal": 8}
    assert found["refused"] == 60 and found["lines"][0].row.note == "Non demandé"


def test_two_employers_have_two_counts(desk, profile, site):
    """15.1 : deux entités, deux feuilles, deux seuils."""
    for index in range(5):
        work(desk, "07:00", "17:00", MONDAY + index * DAY)
    assert shown(person(desk)["totals"]) == {"normal": 45, "first": 5}
    other = LegalEntity.objects.create(
        legal_name="Autre",
        legal_form="SARL",
        head_office_address="Rue 2",
        accounting_currency="CDF",
    )
    place = TimesheetDay.objects.get(work_date=MONDAY).department.establishment
    rows = list(hours.validated([desk.marie.pk], MONDAY, SUNDAY))
    place.legal_entity_id = other.pk
    rows[0].department.establishment = place
    lines = hours.Sorter().week(rows)
    assert shown(hours.totals(lines)) == {"normal": 50}


def test_a_chief_sees_his_share_of_a_full_week(desk, profile, site):
    for index in range(5):
        work(desk, "07:00", "16:00", MONDAY + index * DAY)
    day = MONDAY + 5 * DAY
    desk.shift("07:00", "11:00", day, department=site.kitchen)
    desk.punch("a07:00", "d11:00", day=day)
    with acting(site.head):
        key = {"employee_id": desk.marie.pk, "department_id": site.kitchen.pk, "day": day}
        timesheets.validate(rights.for_membership(site.head.pk), [{**key, "worked": 240}])
    kitchen = person(desk, departments=[site.kitchen])
    assert shown(kitchen["totals"]) == {"first": 4}
    assert shown(person(desk, departments=[site.floors])["totals"]) == {"normal": 45}


def test_the_yearly_cap(desk, profile):
    rule(social.YEAR_CAP, 5)
    for week in range(2):
        for index in range(5):
            work(desk, "07:00", "16:36", MONDAY + (7 * week + index) * DAY)
    assert not person(desk)["over_year"]
    assert person(desk, MONDAY + 7 * DAY)["over_year"]


def test_recovery_follows_every_change(desk, profile):
    recovery = lambda: leave_counters.balance(desk.marie.pk, "recuperation")["available"]  # noqa: E731
    week_of_example(desk)
    assert recovery() == 0
    given = rule(social.RECOVERY_HOURS, 8)
    assert recovery() == Decimal("0.50")
    # Une nouvelle décision rouvre la journée ; la validation suivante rend le repos.
    desk.act("decide", day=SUNDAY, extra_ok=True)
    assert recovery() == 0
    desk.validate(day=SUNDAY)
    assert recovery() == Decimal("0.50")
    # Un pointage reçu en retard aussi.
    timesheets.follow(desk.punch("p10:00", day=SUNDAY))
    assert recovery() == 0
    hours.withdraw(given.pk)
    assert recovery() == 0
    lines = LeaveMovement.objects.filter(kind="repos_travaille")
    assert (
        sorted(lines.values_list("days", flat=True))
        == [Decimal("-0.50")] * 2 + [Decimal("0.50")] * 2
    )


def test_a_dispute_keeps_the_recovery(desk, profile):
    rule(social.RECOVERY_HOURS, 8)
    work(desk, "07:00", "15:00")
    desk.act("mark_rest", value=True, note="Repos")
    timesheets.dispute(desk.marie, department_id=desk.site.floors.pk, day=MONDAY, note="Non")
    desk.act("maintain", answer="Vu")
    assert LeaveMovement.objects.filter(kind="repos_travaille").count() == 1


def test_a_day_validated_before_is_not_guessed(desk, profile):
    work(desk, "07:00", "15:00")
    row = TimesheetDay.objects.get()
    row.figures.pop("spans")
    row.save()
    # Les pointages donnent la durée validée : les heures réelles sont retrouvées.
    assert shown(person(desk)["totals"]) == {"normal": 8}
    row.figures["worked"] = 420
    row.save()
    found = person(desk)
    assert shown(found["totals"]) == {"unsorted": 7} and found["outdated"] == 1


def test_an_unpunched_break_sits_in_the_middle(desk, profile):
    work(desk, "18:00", "+04:00", pause=60)
    [span_a, span_b] = TimesheetDay.objects.get().figures["spans"]
    assert span_a[1].startswith("2026-06-08T22:30") and span_b[0].startswith("2026-06-08T23:30")


def test_every_kept_minute_has_its_real_hour():
    """La durée des intervalles gardés est toujours celle des heures retenues."""
    rng = random.Random(6)  # noqa: S311
    for _ in range(600):
        start = moment(MONDAY, "08:00")
        minute = lambda a, b: start + rng.randint(a, b) * attendance.MINUTE  # noqa: B023, E731
        shifts = [(start, minute(200, 500), rng.choice([0, 30, 60]))] * rng.randint(0, 1)
        row = attendance.Presence(start=minute(-90, 60), end=minute(180, 640))
        if rng.random() < 0.5:
            first = minute(80, 120)
            row.breaks = [[first, first + rng.randint(1, 50) * attendance.MINUTE]]
        found = attendance.figures(
            shifts,
            [row],
            now=moment(SUNDAY, "08:00"),
            tolerance=5,
            early_ok=rng.random() < 0.5,
            extra_ok=rng.random() < 0.5,
            rest=rng.choice([None, 0, 45, 900]),
        )
        spans = [[datetime.datetime.fromisoformat(m) for m in span] for span in found["spans"]]
        assert attendance._length(spans) == found["worked"]
        assert all(a[1] <= b[0] for a, b in zip(spans, spans[1:], strict=False))


def test_routes(desk, profile, site, api):
    week_of_example(desk)
    body = api(site.chief, "get", f"timesheets/hours?week={MONDAY}")
    [marie] = [p for p in body["people"] if p["employee_id"] == str(desk.marie.pk)]
    assert marie["totals"]["second"] == 120 and marie["days"][-1]["rest_day"]
    assert body["rates"]["first"] == 30 and body["rates"]["holiday"] is None
    key = {"employee_id": str(desk.marie.pk), "department_id": str(site.floors.pk)}
    entry = {**key, "day": str(SUNDAY), "value": False, "note": "Échangé"}
    api(site.chief, "post", "timesheets/rest-day", entry, 204)
    entry["department_id"] = str(site.kitchen.pk)
    api(site.chief, "post", "timesheets/rest-day", entry, 404)
    api(site.chief, "get", f"timesheets/hours?department={site.kitchen.pk}", status=404)
    api(desk.member, "get", "timesheets/hours", status=404)
    api(desk.member, "post", "timesheets/rest-day", entry, 404)
    mine = api(desk.member, "get", f"me/timesheets?week={MONDAY}")
    assert mine["hours"]["totals"]["normal"] == 45 * 60 and mine["rates"]["night"] == 25
    themes = [r["theme"] for r in api(site.head, "get", "social-profile")["rules"]]
    assert len(themes) == len(social.CODES) == len(set(social.CODES))
