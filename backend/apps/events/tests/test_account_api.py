"""Routes de la confirmation, des acomptes et de la facture : droits et contenu (14.1 et 16.1)."""

import pytest

from apps.events.services import quotes

from .conftest import DAY
from .test_api import api  # noqa: F401 (fixture)
from .test_outcome import confirm, feast, fresh, pay
from .test_quotes import sale  # noqa: F401 (fixture)

pytestmark = pytest.mark.django_db


@pytest.fixture
def people(sale):  # noqa: F811
    sale.boss = sale.person("max", "directeur")
    sale.books = sale.person("luc", "comptable")
    sale.waiter = sale.person("sam", "serveur")
    return sale


def test_de_l_acompte_a_la_facture(people, api, monkeypatch):  # noqa: F811
    house, pk = people, people.booking.pk
    seller = api(house.seller)
    assert seller("get", "booking-account", pk).status_code == 204
    feast(house)
    data = seller("get", "booking", pk).json()
    contract = data["contract"]
    assert (contract["total"], contract["missing"], contract["received"]) == (
        "3132.00",
        "1252.80",
        "0.00",
    )
    assert contract["penalty"]["amount"] == "1252.80"
    body = {"version": data["version"]}
    refusal = seller("post", "booking-confirm", pk, body={**body, "reason": "Ambassade"})
    assert refusal.status_code == 409 and refusal.json()["code"] == "ACOMPTE_MANQUANT"
    pay(house, "1252.80")
    done = seller("post", "booking-confirm", pk, body=body).json()
    assert (done["status"], done["guaranteed"]) == ("confirme", 80)
    assert done["guaranteed_until"] == "2090-03-01" and done["slots"][0]["state"] == "confirme"
    (deposit,) = done["contract"]["deposits"]
    assert (deposit["value"], deposit["available"]) == ("1252.80", "1252.80")
    more = seller(
        "post", "booking-guaranteed", pk, body={"version": done["version"], "guests": 85}
    ).json()
    assert more["guaranteed"] == 85

    charge = {"label": "Heure", "quantity": "2", "unit_price": "50", "sales_family": "essai"}
    assert (
        seller("post", "booking-charges", pk, body={**charge, "quantity": "0"}).status_code == 400
    )
    seen = seller("post", "booking-charges", pk, body=charge)
    assert seen.status_code == 201 and not seen.json()["can_finish"]
    line = seen.json()["lines"][-1]
    assert (line["planned"], line["count"], line["total_ht"]) == ("0", "2", "100.00")
    seen = seller("delete", "booking-charge", pk, line["supplement_id"]).json()
    assert len(seen["lines"]) == 3

    monkeypatch.setattr(quotes, "today", lambda place: DAY)
    account = api(house.books)
    seen = account("get", "booking-account", pk).json()
    assert seen["can_finish"] and (seen["guests"], seen["quote_total"]) == (85, "3132.00")
    body = {"version": seen["version"], "present": 80}
    seen = account("post", "booking-finish", pk, body=body).json()
    body = {"version": seen["version"], "present": 86}
    seen = account("post", "booking-finish", pk, body=body).json()
    assert (seen["status"], seen["total"], seen["left"]) == ("termine", "3306.00", "2053.20")
    body = {"version": seen["version"], "total": seen["total"]}
    seen = account("post", "booking-invoice", pk, body=body)
    assert seen.status_code == 201 and seen.json()["status"] == "clos"
    data = api(house.seller)("get", "booking", pk).json()
    assert (data["invoice"]["total"], data["invoice"]["left"]) == ("3306.00", "2053.20")
    assert data["contract"]["deposits"][0]["available"] == "0.00"
    # Une taxe ou un droit ne change rien à une facture émise : elle ne se refait pas.
    assert account("post", "booking-invoice", pk, body=body).status_code == 409


def test_les_droits(people, api):  # noqa: F811
    house, pk = people, people.booking.pk
    feast(house)
    body = {"version": fresh(house).version}
    waiter = api(house.waiter)
    for method, name in (
        ("get", "due"),
        ("get", "booking-account"),
        ("post", "booking-confirm"),
        ("post", "booking-cancel"),
    ):
        args = [] if name == "due" else [pk]
        assert waiter(method, name, *args, body={}).status_code == 403
    # Le comptable suit le compte ; il ne confirme ni n'annule.
    books = api(house.books)
    assert books("get", "booking-account", pk).status_code == 200
    assert books("post", "booking-confirm", pk, body=body).status_code == 403
    boss = api(house.boss)
    done = boss("post", "booking-confirm", pk, body={**body, "reason": "Ambassade"}).json()
    assert done["unpaid_reason"] == "Ambassade" and done["confirmed_by"] == "max T"
    body = {"version": done["version"], "reason": "Report", "waive": True}
    refusal = api(house.seller)("post", "booking-cancel", pk, body=body)
    assert refusal.json()["code"] == "DEROGATION_REFUSEE"
    done = api(house.boss)("post", "booking-cancel", pk, body=body).json()
    assert (done["status"], done["cancel_reason"], done["penalty_invoice"]) == (
        "annule",
        "Report",
        None,
    )
    assert done["contract"]["penalty"] is None


def test_echeances_et_relance(people, api):  # noqa: F811
    house = people
    feast(house)
    seller = api(house.seller)
    data = seller("get", "due").json()
    (option,) = data["options"]
    assert option["number"] == house.booking.number and len(data["instalments"]) == 2
    first = data["instalments"][0]
    assert (first["state"], first["left"], first["customer"]) == (
        "a_venir",
        "1252.80",
        "Aline Kabeya",
    )
    refusal = seller("post", "instalment-remind", first["id"], body={})
    assert refusal.json()["code"] == "EMAIL_OBLIGATOIRE"
    sent = seller("post", "instalment-remind", first["id"], body={"email": "a@example.org"})
    assert sent.status_code == 204
    (row,) = seller("get", "booking", house.booking.pk).json()["contract"]["reminders"]
    assert row["email"] == "a@example.org"
    confirm(house, reason="x", may_override=True)
    assert seller("get", "due").json()["options"] == []


def test_le_calendrier_montre_un_evenement_confirme(people, api):  # noqa: F811
    house = people
    feast(house)
    confirm(house, reason="x", may_override=True)
    seller = api(house.seller)
    shown = seller("get", "calendar", start="2090-03-08", end="2090-03-08").json()
    assert [s["state"] for s in shown["slots"]] == ["confirme"]


def test_une_baisse_se_montre_avant_l_envoi(people, api):  # noqa: F811
    from .test_quotes import line, write

    house = people
    feast(house)
    confirm(house, reason="x", may_override=True)
    amendment = quotes.revise(house.quote.pk)
    write(house, amendment, line("Salle", 500))
    seen = api(house.seller)("get", "quote", amendment.pk).json()
    assert seen["decrease"] == "2552.00" and seen["needs_approval"]
