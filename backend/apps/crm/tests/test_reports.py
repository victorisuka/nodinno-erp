"""Rapports de la relation client (14.4 ; CRM-L9)."""

import json
from decimal import Decimal

import pytest

from apps.crm.models import CustomerFact, CustomerProfile
from apps.crm.services import complaints, loyalty, reports, tastes
from apps.crm.services import loyalty_program as programs
from apps.pos.tests.test_orders import alpha  # noqa: F401 (fixture)

from .conftest import DAY, acting, refused
from .test_history import example, h, till, told  # noqa: F401 (fixtures)
from .test_loyalty import club  # noqa: F401 (fixture)

pytestmark = pytest.mark.django_db
D = Decimal


def stay(house, customer, ended, origin="direct", nights=2):
    profile, _ = CustomerProfile.objects.get_or_create(customer=customer)
    end = tastes.today(house.pk) - ended * DAY
    number = CustomerFact.objects.count()
    CustomerFact.objects.create(
        profile=profile, establishment_id=house.pk, kind="stay", source_module="pms",
        source_ref=f"essai-{number}", occurred_on=end, starts_on=end - nights * DAY, ends_on=end,
        nights=nights, done=True, main=True, origin=origin,
    )  # fmt: skip


def build(house, days=30):
    today = tastes.today(house.pk)
    return reports.build(house.pk, first=today - days * DAY, last=today)


def test_les_clients_revenus_et_regagnes(house):
    first, second, third = (house.customer(name, values=()) for name in ("A", "B", "C"))
    stay(house, first, 200, "plateforme")
    stay(house, first, 5, "direct")
    stay(house, second, 3, "plateforme")
    stay(house, third, 400, "direct")
    stay(house, third, 2, "direct")
    found = build(house)
    assert found["returning"] == {"guests": 3, "returning": 1, "percent": D("33.3")}
    assert found["regained"] == {"guests": 2, "regained": 1, "percent": D("50.0")}
    assert sum(row["first"] for row in found["arrivals"]) == 1
    assert sum(row["again"] for row in found["arrivals"]) == 2


def test_les_accords_par_equipe_jamais_par_personne(ready):
    stay(ready, ready.grace, 1)
    with acting(ready.desk):
        ready.yes(ready.grace, user_id=ready.desk.user_id)
    found = build(ready)["agreements"]
    assert found["guests"] == 1
    assert {row["channel"]: row["count"] for row in found["channels"]} == {"email": 1, "sms": 0}
    assert found["teams"] == [
        {"team": "Réceptionniste", "asked": 1, "agreed": 1, "percent": D("100.0")}
    ]


def test_la_fidelite_de_la_periode(club):  # noqa: F811
    account = club.member()
    club.sell(("hebergement", 200))
    found = build(club)["loyalty"]
    assert (found["members"], found["joined"], found["earned"], found["used"]) == (1, 1, 200, 0)
    assert found["left"]["value"] == 10
    assert loyalty.balance(account) == 200
    assert programs.last() is not None


def test_les_reclamations_par_cause(house):
    assert build(house)["complaints"]["per_100_stays"] is None
    assert build(house)["complaints"]["count"] == 0
    assert complaints.pending(house.pk) == []


def test_un_an_au_plus(house):
    with refused("PERIODE_INVALIDE"):
        build(house, days=400)


def test_qui_lit_les_rapports(client, example):  # noqa: F811
    from .conftest import House

    house = House(example["till"])
    boss, books = house.person("denis", "directeur"), house.person("nora", "comptable")
    desk, today = house.person("rosa", "receptionniste"), tastes.today(house.pk).isoformat()

    def get(member, path):
        client.force_login(member.user)
        return client.get(f"/api/v1/crm/{path}", headers=house.headers)

    path = f"reports?first={today}&last={today}"
    page = get(boss, path)
    assert page.status_code == 200, page.content
    assert "Kabongo" not in json.dumps(page.json())
    assert get(books, path).status_code == get(desk, path).status_code == 403
    assert get(books, "loyalty/values").json() == {"now": None, "months": []}
    assert get(desk, "loyalty/values").status_code == 403
