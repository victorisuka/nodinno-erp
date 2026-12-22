"""Tarifs et calcul du prix (spécifications du PMS, section 4, lot P-L2)."""

import datetime
from decimal import Decimal

import pytest
from django.db import DatabaseError, transaction

from apps.core.context import tenant_context
from apps.core.errors_identity import Refused
from apps.pms.models import BookingSource, Rate, RatePlan
from apps.pms.services import pricing, rooms, tariffs
from apps.socle.services import customers

pytestmark = pytest.mark.django_db
D = Decimal
DAY = datetime.timedelta(days=1)


@pytest.fixture
def alpha(tenants):
    tenant = tenants[0]
    with tenant_context(organisation_id=tenant.organisation.id, user_id=tenant.user.id):
        yield tenant


@pytest.fixture
def setup(alpha):
    """Un type double, le plan RO, un tarif de base à 80 dès aujourd'hui."""
    room_type = rooms.create_type(
        establishment_id=alpha.establishment.pk,
        code="DBL",
        name="Double",
        max_adults=3,
        max_children=3,
        max_occupancy=5,
    )
    plan = RatePlan.objects.get(establishment=alpha.establishment, code="RO")
    start = rooms.today(alpha.establishment.pk)
    tariffs.set_rate(
        establishment_id=alpha.establishment.pk,
        plan_id=plan.pk,
        room_type_id=room_type.pk,
        price=80,
        valid_from=start,
    )
    return {"type": room_type, "plan": plan, "start": start, "eid": alpha.establishment.pk}


def refused(expected, call, *args, **kwargs):
    with pytest.raises(Refused) as error:
        call(*args, **kwargs)
    assert error.value.detail.code == expected


def next_weekday(start, weekday):
    return start + datetime.timedelta(days=(weekday - start.weekday()) % 7)


def quote(s, arrival, nights=1, **options):
    return pricing.quote(
        establishment_id=s["eid"],
        room_type_id=s["type"].pk,
        plan_id=s["plan"].pk,
        arrival=arrival,
        departure=arrival + nights * DAY,
        adults=options.pop("adults", 2),
        **options,
    )


def test_activation_brings_sources_and_a_room_only_plan(alpha):
    assert BookingSource.objects.filter(code="COMPTOIR", category="direct").exists()
    assert RatePlan.objects.filter(establishment=alpha.establishment, code="RO").exists()


def test_most_specific_rate_wins(setup):
    s = setup
    saturday = next_weekday(s["start"] + 7 * DAY, 5)
    season = tariffs.save_season(
        establishment_id=s["eid"], name="Haute", periods=[(saturday, saturday + DAY)]
    )
    common = {"establishment_id": s["eid"], "plan_id": s["plan"].pk, "room_type_id": s["type"].pk}
    tariffs.set_rate(**common, price=100, valid_from=s["start"], weekday=5)
    tariffs.set_rate(**common, price=120, valid_from=s["start"], season_id=season.pk)
    tariffs.set_rate(**common, price=150, valid_from=s["start"], season_id=season.pk, weekday=5)
    previous_saturday = saturday - 7 * DAY
    assert quote(s, previous_saturday).nights[0].base == D(100)  # Jour précis.
    assert quote(s, saturday).nights[0].base == D(150)  # Saison et jour précis.
    assert quote(s, saturday + DAY).nights[0].base == D(120)  # Saison seule.
    assert quote(s, saturday - DAY).nights[0].base == D(80)  # Base.


def test_a_new_price_closes_the_old_one(setup):
    s = setup
    later = s["start"] + 30 * DAY
    common = {"establishment_id": s["eid"], "plan_id": s["plan"].pk, "room_type_id": s["type"].pk}
    tariffs.set_rate(**common, price=90, valid_from=later)
    old = Rate.objects.get(price=80)
    assert old.valid_to == later
    assert quote(s, later - DAY).nights[0].base == D(80)
    assert quote(s, later).nights[0].base == D(90)
    refused("TARIF_EXISTANT", tariffs.set_rate, **common, price=95, valid_from=later)
    refused("DATE_PASSEE", tariffs.set_rate, **common, price=95, valid_from=s["start"] - DAY)


def test_the_database_refuses_overlapping_rates(setup):
    s = setup
    with pytest.raises(DatabaseError), transaction.atomic():
        Rate.objects.create(
            establishment_id=s["eid"],
            plan=s["plan"],
            room_type=s["type"],
            price=10,
            valid_from=s["start"] + 5 * DAY,
        )


def test_no_rate_no_price(setup):
    s = setup
    tariffs.close_rate(Rate.objects.get(price=80).pk, valid_to=s["start"] + 3 * DAY)
    with pytest.raises(Refused) as error:
        quote(s, s["start"] + 2 * DAY, nights=3)
    assert error.value.detail.code == "TARIF_ABSENT"
    assert f"{s['start'] + 3 * DAY:%d/%m/%Y}" in str(error.value.detail)


def test_supplements_discount_and_taxes(setup):
    s = setup
    tariffs.set_supplement(establishment_id=s["eid"], kind="adulte", price=20)
    tariffs.set_supplement(
        establishment_id=s["eid"],
        kind="enfant",
        price=10,
        age_bands=[{"up_to_age": 2, "percent": 0}, {"up_to_age": 11, "percent": 50}],
    )
    tariffs.update_plan(s["plan"].pk, expected_version=1, discount_percent=D(10))
    s["plan"].refresh_from_db()
    night = quote(s, s["start"], adults=3, children_ages=[1, 8]).nights[0]
    # 80 + 20 (3e adulte) + 0 (1 an) + 5 (8 ans, demi-tarif) = 105 ; remise 10 % = 10,50.
    assert (night.supplements, night.discount, night.price) == (D(25), D("10.50"), D("94.50"))
    # TVA 16 % ajoutée.
    assert (night.total_tax, night.total) == (D("15.12"), D("109.62"))
    teen = quote(s, s["start"], adults=2, children_ages=[15]).nights[0]
    assert teen.supplements == D(10)  # Au-delà des tranches : prix plein.


def test_the_same_stay_always_gives_the_same_price(setup):
    s = setup
    first = quote(s, s["start"], nights=4)
    second = quote(s, s["start"], nights=4)
    assert (first.total, len(first.nights)) == (second.total, 4)


def test_restrictions_are_reported(setup):
    s = setup
    arrival = s["start"] + 10 * DAY
    tariffs.add_restriction(
        establishment_id=s["eid"],
        start_date=arrival,
        end_date=arrival,
        min_stay=3,
        closed_to_arrival=True,
    )
    tariffs.add_restriction(
        establishment_id=s["eid"],
        plan_id=s["plan"].pk,
        start_date=arrival + 2 * DAY,
        end_date=arrival + 2 * DAY,
        closed_to_departure=True,
    )
    found = quote(s, arrival, nights=2).violations
    assert len(found) == 3
    assert quote(s, arrival + 5 * DAY, nights=1).violations == []


def test_capacity_and_plan_audience(setup, alpha):
    s = setup
    refused("CAPACITE_DEPASSEE", quote, s, s["start"], adults=4)
    refused("CAPACITE_DEPASSEE", quote, s, s["start"], adults=3, children_ages=[5, 6, 7])
    company = customers.create(kind="societe", company_name="Mines SA")
    employee = customers.create(kind="personne", last_name="Kasongo", company_id=company.pk)
    plan = tariffs.create_plan(
        establishment_id=s["eid"],
        code="CORP",
        name="Société",
        audience="societe",
        company_id=company.pk,
    )
    tariffs.set_rate(
        establishment_id=s["eid"],
        plan_id=plan.pk,
        room_type_id=s["type"].pk,
        price=70,
        valid_from=s["start"],
    )
    s2 = {**s, "plan": plan}
    refused("PLAN_RESERVE", quote, s2, s["start"])
    refused("PLAN_RESERVE", quote, s2, s["start"], customer_id=alpha.customer.pk)
    assert quote(s2, s["start"], customer_id=employee.pk).nights[0].base == D(70)


def test_seasons_never_overlap(setup):
    s = setup
    day = s["start"] + 40 * DAY
    tariffs.save_season(establishment_id=s["eid"], name="Haute", periods=[(day, day + 9 * DAY)])
    refused(
        "SAISONS_CHEVAUCHENT",
        tariffs.save_season,
        establishment_id=s["eid"],
        name="Fêtes",
        periods=[(day + 5 * DAY, day + 12 * DAY)],
    )


def test_api_quote(client, alpha, setup):
    client.force_login(alpha.user)
    s = setup
    response = client.post(
        "/api/v1/pms/prices/quote",
        {
            "room_type_id": str(s["type"].pk),
            "plan_id": str(s["plan"].pk),
            "arrival": str(s["start"]),
            "departure": str(s["start"] + 2 * DAY),
            "adults": 2,
        },
        content_type="application/json",
        headers={
            "X-Organisation-Id": str(alpha.organisation.id),
            "X-Establishment-Id": str(alpha.establishment.pk),
        },
    )
    assert response.status_code == 200, response.content
    body = response.json()
    assert (len(body["nights"]), body["total_ht"], body["total"]) == (2, "160.00", "185.60")
