"""Routes des événements : droits, heures du lieu, fichiers (sections 14.1 et 16.1)."""

import io

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
from PIL import Image

from apps.core.models import User
from apps.events.models import Booking

pytestmark = pytest.mark.django_db


@pytest.fixture
def api(client, house):
    def as_(member):
        client.force_login(User.objects.get(pk=member.user_id))
        headers = {
            "X-Organisation-Id": str(house.tenant.organisation.id),
            "X-Establishment-Id": str(house.pk),
        }

        def call(method, name, *args, body=None, **query):
            url = reverse(f"events-{name}", args=args)
            if method in ("get", "delete"):
                asked = "&".join(f"{k}={v}" for k, v in query.items())
                return getattr(client, method)(f"{url}?{asked}", headers=headers)
            options = {} if query.get("raw") else {"content_type": "application/json"}
            return getattr(client, method)(url, body or {}, headers=headers, **options)

        return call

    return as_


def slot(house, **values):
    return {
        "space_id": str(house.a.pk),
        "layout": "banquet",
        "guests": 80,
        "starts_at": "2090-03-08T18:00",
        "ends_at": "2090-03-09T02:00",
        **values,
    }


def body(house, **values):
    return {
        "title": "Mariage Kabeya",
        "type": "mariage",
        "customer_id": str(house.client.pk),
        "starts_on": "2090-03-08",
        "ends_on": "2090-03-08",
        "expected": 80,
        **values,
    }


def test_from_the_calendar_to_an_option(api, house):
    lise = api(house.seller)
    made = lise("post", "booking-list", body=body(house, slot=slot(house)))
    assert made.status_code == 201, made.content
    data = made.json()
    assert data["number"].startswith("EV-") and data["owner"] == "lise T"
    (line,) = data["slots"]
    # L'heure du lieu revient comme elle a été saisie ; le montage réglé est repris.
    assert (line["starts_at"], line["ends_at"]) == ("2090-03-08T18:00", "2090-03-09T02:00")
    assert (line["setup_minutes"], line["business_date"]) == (60, "2090-03-08")
    held = lise("post", "booking-option", data["id"], body={"version": data["version"]})
    assert held.status_code == 200, held.content
    assert held.json()["status"] == "option"
    shown = lise("get", "calendar", start="2090-03-09", end="2090-03-09").json()
    (event,) = shown["slots"]
    assert (event["held_from"], event["held_to"]) == ("2090-03-08T17:00", "2090-03-09T02:30")
    assert (event["state"], event["space_ids"]) == ("option", [str(house.a.pk)])
    free = lise(
        "get", "availability", starts_at="2090-03-08T20:00", ends_at="2090-03-08T22:00"
    ).json()
    states = {row["name"]: row["state"] for row in free["spaces"]}
    assert states == {"Salle A": "occupe", "Salle B": "libre", "Salle AB": "occupe"}
    version = held.json()["version"]
    longer = {"version": version, "until": "2090-03-01T12:00"}
    kept = lise("put", "booking-option", data["id"], body=longer).json()
    assert kept["option_until"] == "2090-03-01T12:00"
    freed = lise("delete", "booking-option", data["id"], version=kept["version"])
    assert freed.json()["status"] == "demande"


def test_a_refused_slot_leaves_no_half_file(api, house):
    lise = api(house.seller)
    answer = lise("post", "booking-list", body=body(house, slot=slot(house, guests=101)))
    assert answer.json()["code"] == "CAPACITE_DEPASSEE"
    assert not Booking.objects.exists()
    assert lise("post", "booking-list", body=body(house, slot={"space_id": "x"})).status_code == 400
    wrong = body(house, slot=slot(house, starts_at="demain"))
    assert lise("post", "booking-list", body=wrong).status_code == 400


def test_list_filters(api, house):
    house.ask(house.slot(house.a), title="Séminaire")
    lost = house.ask(title="Conférence")
    lise = api(house.seller)
    lise("post", "booking-lose", lost.pk, body={"version": 1, "reason": "Ailleurs"})

    def titles(**query):
        return [row["title"] for row in lise("get", "booking-list", **query).json()["results"]]

    assert titles(status="perdu") == ["Conférence"]
    assert titles(search="seminaire") == [] and titles(search="kabeya") != []
    assert titles(start="2090-03-09") == []
    assert titles(status="demande", owner=house.seller.user_id) == ["Séminaire"]


def test_rights(api, house):
    row = house.ask()
    lise, max_ = api(house.seller), house.person("max", "serveur")
    # La commerciale voit les espaces ; elle ne les règle pas (16.1).
    assert lise("get", "space-list").status_code == 200
    assert lise("post", "space-list", body={"code": "Z", "name": "Z"}).status_code == 403
    assert lise("post", "resource-list", body={"name": "Z", "quantity": 1}).status_code == 403
    server = api(max_)
    assert server("get", "calendar", start="2090-03-08", end="2090-03-08").status_code == 403
    assert server("get", "booking", row.pk).status_code == 403


def picture():
    content = io.BytesIO()
    Image.new("RGB", (40, 30), "red").save(content, "PNG")
    return SimpleUploadedFile("photo.png", content.getvalue(), "image/png")


def test_space_settings_and_files(api, house):
    from types import SimpleNamespace

    boss = api(SimpleNamespace(user_id=house.tenant.user.pk))
    values = {
        "code": "T",
        "name": "Terrasse",
        "opens_at": "08:00",
        "closes_at": "02:00",
        "layouts": [{"layout": "cocktail", "capacity": 60}],
        "rates": [{"unit": "soiree", "price": "500", "weekdays": [6, 5, 5], "season": "Haute"}],
    }
    made = boss("post", "space-list", body=values)
    assert made.status_code == 201, made.content
    data = made.json()
    assert data["rates"][0]["weekdays"] == [5, 6] and data["opens_at"] == "08:00"
    assert data["rates"][0]["price"] == "500.00"
    edited = boss("put", "space", data["id"], body={**values, "version": 1, "rates": []}).json()
    assert edited["rates"] == [] and edited["layouts"][0]["capacity"] == 60
    assert boss("get", "space-plan", data["id"]).status_code == 204
    file = boss("post", "space-photos", data["id"], body={"file": picture()}, raw=True)
    (photo,) = file.json()["photos"]
    assert boss("get", "photo", photo).status_code == 200
    assert boss("delete", "photo", photo).status_code == 204
    plan = boss("post", "space-plan", data["id"], body={"file": picture()}, raw=True)
    assert plan.json()["has_plan"] is True
    assert boss("get", "space-plan", data["id"]).status_code == 200


def test_block_and_unblock(api, house):
    lise = api(house.seller)
    values = {
        "space_id": str(house.both.pk),
        "kind": "interne",
        "label": "Formation",
        "starts_at": "2090-03-08T08:00",
        "ends_at": "2090-03-08T12:00",
    }
    made = lise("post", "block-list", body=values)
    assert made.status_code == 201, made.content
    assert (made.json()["state"], len(made.json()["space_ids"])) == ("interne", 2)
    assert lise("delete", "block", made.json()["id"], version=1).status_code == 204


def test_core_journal_keeps_its_address(api, house):
    """`/api/v1/events` et `/api/v1/events/<id>` restent au journal des messages du CORE."""
    assert reverse("event-list") == "/api/v1/events"
    assert reverse("events-space-list") == "/api/v1/events/spaces"
