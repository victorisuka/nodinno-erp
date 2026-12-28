"""Besoin calculé : exemples de 4.2 et 16.1, ce que le chef accepte, modules absents."""

import datetime
import uuid
from decimal import Decimal
from types import SimpleNamespace

import pytest

from apps.core.models import AuditLog
from apps.core.services import modules
from apps.core.services.legal_entities import VersionConflict
from apps.hr.models import StaffingNeed, StaffingRule
from apps.hr.services import accounts, forecasts, lists, planning

from .test_employees import refused
from .test_planning import DAY, Board, week  # noqa: F401 (fixture)

pytestmark = pytest.mark.django_db
D, T = Decimal, datetime.time
BAR = uuid.UUID("00000000-0000-0000-0000-0000000000b1")


class Hotel(Board):
    """Prévisions données par l'essai, à la place des autres modules."""

    def __init__(self, site, week, monkeypatch):  # noqa: F811
        super().__init__(site, week)
        from apps.pms.services import forecasts as pms
        from apps.pos.services import staffing

        for code in ("pms", "pos"):
            modules.subscribe(code, starts_on=datetime.date(2020, 1, 1))
            modules.activate(site.pk, code)
        self.rooms, self.covers = {}, {}
        empty = {"arrivals": 0, "departures": 0, "stayovers": 0}
        none = {"reserved": 0, "average": None}

        def days(first, last):
            return [first + n * DAY for n in range((last - first).days + 1)]

        monkeypatch.setattr(
            pms,
            "movements",
            lambda place, first, last: {
                d: {**empty, **self.rooms.get(d, {})} for d in days(first, last)
            },
        )
        monkeypatch.setattr(
            staffing,
            "expected",
            lambda place, first, last, outlet=None: {
                d: {**none, **self.covers.get(d, {})} for d in days(first, last)
            },
        )
        bar = SimpleNamespace(pk=BAR, id=BAR, name="Bar")
        monkeypatch.setattr(staffing, "outlets", lambda place: [bar])

    def rule(self, source="menage", **values):
        if source == "menage":
            values = {"departure_points": D(1), "stayover_points": D("0.5"), **values}
        base = {
            "department_id": self.site.floors.pk,
            "source": source,
            "capacity": D(15),
            "starts": T(8),
            "ends": T(16),
        }
        return forecasts.set_rule(self.site.pk, **{**base, **values})

    def shown(self):
        return forecasts.shown(self.site.floors, self.week)

    def accept(self, *keys):
        return forecasts.accept(self.rights, self.site.floors.pk, self.week, keys)


@pytest.fixture
def hotel(site, week, monkeypatch):  # noqa: F811
    return Hotel(site, week, monkeypatch)


def test_the_example_of_the_specifications(hotel):
    """35 départs et 20 recouches : 45 points ; à 15 par personne, trois personnes."""
    hotel.rule(position_id=hotel.site.maid.pk)
    hotel.rooms[hotel.week] = {"departures": 35, "stayovers": 20}
    hotel.rooms[hotel.week + DAY] = {"departures": 15, "stayovers": 1}
    first, second = hotel.shown()
    assert (first["count"], first["reasons"][0]["points"], first["current"]) == (3, 45, None)
    assert (second["count"], first["position"]) == (2, "Femme de chambre")
    assert not StaffingNeed.objects.exists()  # Rien ne s'écrit seul.
    assert hotel.accept(first["key"]) == 1
    need = StaffingNeed.objects.get()
    assert (need.required, need.source, need.suggested) == (3, "menage", 3)
    assert [p["current"] for p in hotel.shown()] == [3, None]


def test_accepting_replaces_only_that_slot(hotel):
    hotel.rule()
    hotel.rooms[hotel.week] = {"departures": 16}
    key = hotel.shown()[0]["key"]
    mine = {"starts": T(8), "ends": T(16), "required": 9}
    late = {"starts": T(18), "ends": T(22), "required": 1}
    save = hotel.rights, hotel.site.floors.pk, [hotel.week]
    planning.set_needs(*save, [mine, late])
    hotel.accept(key)
    rows = StaffingNeed.objects.order_by("starts_at")
    assert [(r.required, r.source) for r in rows] == [(2, "menage"), (1, "")]
    # Le chef corrige à la main : la proposition d'origine reste lisible.
    planning.set_needs(*save, [{**mine, "required": 4}, late])
    row = StaffingNeed.objects.get(starts_at=T(8))
    assert (row.required, row.suggested) == (4, 2)
    assert AuditLog.objects.filter(action="staffing_need.accept").count() == 1


def test_a_changed_forecast_must_be_read_again(hotel):
    hotel.rule()
    hotel.rooms[hotel.week] = {"departures": 5}
    key = hotel.shown()[0]["key"]
    hotel.rooms.clear()
    refused("PREVISION_CHANGEE", hotel.accept, key)


def test_the_larger_of_booked_and_usual_covers(hotel):
    hotel.rule("couverts", capacity=D(20), outlet_id=BAR)
    hotel.covers = {
        hotel.week: {"reserved": 41, "average": D("30.5")},
        hotel.week + DAY: {"reserved": 3, "average": D("30.5")},
        hotel.week + 2 * DAY: {"reserved": 20},
    }
    found = hotel.shown()
    assert [p["count"] for p in found] == [3, 2, 1]
    assert found[0]["reasons"][0]["outlet"] == "Bar"


def test_arrivals_and_departures_feed_the_desk(hotel):
    hotel.rule("reception", capacity=D(10))
    hotel.rooms[hotel.week] = {"arrivals": 6, "departures": 5, "stayovers": 50}
    assert [p["count"] for p in hotel.shown()] == [2]


def test_the_staff_asked_by_an_event(hotel, monkeypatch):
    from zoneinfo import ZoneInfo

    from apps.events.services import sheets

    modules.subscribe("events", starts_on=datetime.date(2020, 1, 1))
    modules.activate(hotel.site.pk, "events")
    zone = ZoneInfo("Africa/Lubumbashi")
    start = datetime.datetime.combine(hotel.week, T(18), zone)
    booking = SimpleNamespace(title="Mariage")
    rows = [
        SimpleNamespace(
            starts_at=start,
            ends_at=start + datetime.timedelta(hours=8),
            guests=count,
            label=label,
            sheet=SimpleNamespace(booking=booking),
        )
        for count, label in ((6, "Service"), (2, "Vestiaire"))
    ]
    monkeypatch.setattr(sheets, "staff", lambda place, team, first, last: rows)
    monkeypatch.setattr(planning, "zone", lambda place: zone)
    refused("REGLE_INCOMPLETE", hotel.rule, "evenements")
    rule = hotel.rule("evenements", team="salle")
    assert (rule.capacity, rule.starts_at) == (None, None)
    (found,) = hotel.shown()
    assert (found["count"], found["starts"], found["ends"]) == (8, T(18), T(2))
    assert [r["people"] for r in found["reasons"]] == [6, 2]


def test_no_rule_no_module_no_proposal(hotel, site):
    hotel.rooms[hotel.week] = {"departures": 5}
    assert hotel.shown() == []
    hotel.rule()
    modules.read_only(site.pk, "pms")
    modules.deactivate(site.pk, "pms")
    assert hotel.shown() == []
    assert forecasts.sources(site.pk) == ["couverts"]
    refused("MODULE_INACTIF", hotel.rule)


def test_a_past_week_proposes_nothing(hotel):
    hotel.rule()
    past = hotel.week - 21 * DAY
    hotel.rooms[past] = {"departures": 5}
    assert forecasts.proposals(hotel.site.floors, past) == []


def test_a_rule_says_everything_it_needs(hotel, elsewhere):
    refused("REGLE_INCOMPLETE", hotel.rule, capacity=None)
    refused("REGLE_INCOMPLETE", hotel.rule, starts=None)
    refused("REGLE_INCOMPLETE", hotel.rule, stayover_points=None)
    refused("REGLE_INCOMPLETE", hotel.rule, departure_points=D(0), stayover_points=D(0))
    refused("HORAIRE_INVALIDE", hotel.rule, ends=T(8))
    refused("ELEMENT_INCONNU", hotel.rule, "couverts", outlet_id=uuid.uuid4())
    with pytest.raises(type(elsewhere).DoesNotExist):
        hotel.rule(department_id=elsewhere.pk)
    row = hotel.rule()
    refused("CODE_EXISTANT", hotel.rule)
    with pytest.raises(VersionConflict):
        forecasts.drop_rule(hotel.site.pk, row.pk, expected_version=9)
    forecasts.drop_rule(hotel.site.pk, row.pk, expected_version=1)
    assert not StaffingRule.objects.exists()


def test_through_the_api(hotel, site, api):
    lead = site.hire("Chloé", "Mbuyi")
    accounts.link(lead.pk, expected_version=1, membership_id=site.chief.pk)
    lists.update_department(site.floors.pk, expected_version=1, name="Étages", manager_id=lead.pk)
    body = {
        "department_id": str(site.floors.pk), "source": "menage", "capacity": "15",
        "departure_points": "1", "stayover_points": "0.5", "starts": "08:00", "ends": "16:00",
    }  # fmt: skip
    api(site.chief, "post", "staffing-rules", body, 403)
    api(site.head, "post", "staffing-rules", body, 204)
    shown = api(site.head, "get", "staffing-rules")
    assert shown["sources"] == ["menage", "reception", "couverts"]
    (row,) = shown["rules"]
    assert (row["capacity"], row["starts"], row["outlet"]) == ("15.00", "08:00", "")
    path = f"staffing-rules/{row['id']}"
    api(site.head, "put", path, {**body, "capacity": "10", "version": 1}, 204)
    hotel.rooms[hotel.week] = {"departures": 20}
    where = f"department={site.floors.pk}&week={hotel.week}"
    api(site.boss, "get", f"staffing-proposals?{where}", status=403)
    (found,) = api(site.chief, "get", f"staffing-proposals?{where}")
    assert (found["count"], found["reasons"][0]["points"]) == (2, "20.00")
    body = {
        "department_id": str(site.floors.pk),
        "week": str(hotel.week),
        "keys": [found["key"]],
    }
    api(site.chief, "post", "staffing-proposals", body, 204)
    (need,) = api(site.chief, "get", f"schedules?{where}")["needs"]
    assert (need["required"], need["source"], need["suggested"]) == (2, "menage", 2)
    api(site.head, "delete", f"{path}?version=2", status=204)
