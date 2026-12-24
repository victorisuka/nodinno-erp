"""Routes de la maintenance : droits, vie privée, photos (sections 14, 16.1 et 16.5)."""

import io

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
from PIL import Image

from apps.core.models import User
from apps.maintenance.services import orders, requests

from .test_work import ask, closed, give, order_for

pytestmark = pytest.mark.django_db


@pytest.fixture
def api(client, site):
    """`api(personne)` : ses appels, dans l'établissement."""

    def as_(member):
        client.force_login(User.objects.get(pk=member.user_id))
        headers = {
            "X-Organisation-Id": str(site.tenant.organisation.id),
            "X-Establishment-Id": str(site.pk),
        }

        def call(method, name, *args, body=None, **query):
            url = reverse(f"maintenance-{name}", args=args)
            if method == "get":
                return client.get(url, query, headers=headers)
            options = {"content_type": "application/json"} if not query.get("raw") else {}
            return getattr(client, method)(url, body or {}, headers=headers, **options)

        return call

    return as_


def picture(name="photo.png"):
    content = io.BytesIO()
    Image.new("RGB", (40, 30), "red").save(content, "PNG")
    return SimpleUploadedFile(name, content.getvalue(), "image/png")


def test_receptionist_reports_and_follows_only_their_own(api, site):
    ask(site, by=site.head, description="Ampoule")
    rose = api(site.desk)
    options = rose("get", "request-options").json()
    family = next(f["id"] for f in options["families"] if f["name"] == "Plomberie")
    body = {
        "location_id": options["locations"][0]["id"],
        "family_id": family,
        "description": "Fuite",
        "danger": True,
    }
    created = rose("post", "request-list", body=body)
    assert created.status_code == 201, created.content
    data = created.json()
    assert (data["priority"], data["mine"], data["requested_by"]) == ("urgente", True, "rose T")
    listed = rose("get", "request-list").json()["results"]
    assert [row["description"] for row in listed] == ["Fuite"]
    # Le doublon se montre, quel que soit son auteur.
    similar = rose("get", "request-similar", location=body["location_id"], family=family).json()
    assert len(similar) == 2
    hidden = next(row["id"] for row in similar if row["description"] == "Ampoule")
    assert rose("get", "request", hidden).status_code == 404
    assert rose("post", "request-join", hidden).status_code == 200
    assert rose("get", "request", hidden).status_code == 200
    # Ni les ordres, ni le tri.
    assert rose("get", "order-list").status_code == 403
    assert rose("get", "board").status_code == 403
    assert rose("post", "request-assign", hidden, body={"version": 1}).status_code == 403


def test_photos_follow_their_object(api, site):
    mine, theirs = ask(site), ask(site, by=site.head)
    rose = api(site.desk)
    sent = rose("post", "request-photos", mine.pk, body={"file": picture()}, raw=True)
    assert sent.status_code == 200, sent.content
    (photo,) = sent.json()["photos"]
    shown = rose("get", "photo", photo)
    assert shown["Content-Type"] == "image/jpeg" and shown.content[:2] == b"\xff\xd8"
    wrong = SimpleUploadedFile("x.pdf", b"%PDF-1.4", "application/pdf")
    refusal = rose("post", "request-photos", mine.pk, body={"file": wrong}, raw=True)
    assert refusal.json()["code"] == "FICHIER_INVALIDE"
    hidden = rose("post", "request-photos", theirs.pk, body={"file": picture()}, raw=True)
    assert hidden.status_code == 404
    assert api(site.tech)("get", "photo", photo).status_code == 200  # Il voit les ordres.


def test_technician_works_but_does_not_close(api, site):
    order = order_for(site, site.tech, tasks=["Couper"], is_blocking=True)
    theo = api(site.tech)
    assert [o["id"] for o in theo("get", "order-list", mine="1").json()["results"]] == [
        str(order.pk)
    ]
    started = theo("post", "order-start", order.pk).json()
    assert (started["status"], started["working"], started["mine"]) == ("en_cours", True, True)
    task = started["tasks"][0]["id"]
    theo("put", "order-task", order.pk, task, body={"state": "faite"})
    sent = theo(
        "post", "order-photos", order.pk, body={"file": picture(), "moment": "avant"}, raw=True
    )
    assert sent.status_code == 201, sent.content
    done = theo("post", "order-finish", order.pk, body={"solution": "Fait"}).json()
    assert (done["status"], done["must_check"]) == ("termine", True)
    version = {"version": done["version"]}
    assert theo("post", "order-close", order.pk, body=version).status_code == 403
    assert (
        theo("post", "order-check", order.pk, body={**version, "accepted": True}).status_code == 403
    )
    assert theo("post", "order-list", body={}).status_code == 403
    rita = api(site.head)
    checked = rita("post", "order-check", order.pk, body={**version, "accepted": True}).json()
    assert checked["checked_by"] == "rita T"
    ended = rita("post", "order-close", order.pk, body={"version": checked["version"]})
    assert ended.json()["status"] == "cloture"


def test_technician_never_sees_a_guest(api, site):
    """RG-ODT-08 : un numéro de chambre, jamais un client."""
    order = order_for(site, site.tech)
    body = api(site.tech)("get", "order", order.pk).json()
    assert not {"guest", "customer", "client", "folio"} & set(body)


def test_board_counts(api, site):
    ask(site, danger=True)
    site.act(site.head)
    boiler = site.machine()
    ask(site, equipment_id=boiler.pk, is_blocking=True)
    order = order_for(site, site.tech, is_blocking=True)
    board = api(site.head)("get", "board").json()
    assert (board["new_requests"], board["late_requests"]) == (2, 0)
    assert (board["blocked_places"], board["broken_equipment"]) == (1, 1)
    assert board["requests"][0]["priority"] == "urgente"
    assert len(board["orders"]) == 1
    # Travail fini, pas encore clos : le lieu reste indisponible.
    site.act(site.tech)
    orders.start(order.pk)
    orders.finish(order.pk, solution="Joint changé")
    board = api(site.head)("get", "board").json()
    assert (board["blocked_places"], board["to_check"]) == (1, 1)


def test_planning_separates_planned_from_waiting(api, site):
    planned, waiting = order_for(site, site.tech), order_for(site, title="Peindre")
    day = planned.planned_on.isoformat()
    rita = api(site.head)
    data = rita("get", "planning", start=day, end=day).json()
    assert [o["id"] for o in data["planned"]] == [str(planned.pk)]
    assert [o["id"] for o in data["waiting"]] == [str(waiting.pk)]
    # Le Responsable technique exécute aussi ; l'Administrateur a tous les droits.
    assert {"rita T", "theo T", "tina T"} <= {p["name"] for p in data["technicians"]}
    assert rita("get", "planning", start="2026-01-01", end="2026-03-01").status_code == 400
    assert api(site.tech)("get", "planning", start=day, end=day).status_code == 403


def test_equipment_card(api, site):
    rita = api(site.head)
    options = rita("get", "equipment-options").json()
    body = {
        "name": "Chaudière",
        "family_id": options["families"][0]["id"],
        "location_id": options["locations"][0]["id"],
        "criticality": "vitale",
        "warranty_until": "2099-01-01",
        "meter_unit": "heures",
    }
    card = rita("post", "equipment-list", body=body)
    assert card.status_code == 201, card.content
    card = card.json()
    assert card["under_warranty"] and card["location"] == "Chaufferie"
    pk = card["id"]
    assert rita("get", "equipment-photo", pk).status_code == 204
    sent = rita("post", "equipment-photo", pk, body={"file": picture()}, raw=True).json()
    assert sent["has_photo"]
    theo = api(site.tech)
    assert (
        theo("post", "equipment-readings", pk, body={"value": "10.5"}).json()["meter_value"]
        == "10.50"
    )
    low = theo("post", "equipment-readings", pk, body={"value": "9"})
    assert low.json()["code"] == "RELEVE_INVALIDE"
    assert theo("put", "equipment", pk, body={}).status_code == 403
    assert len(theo("get", "equipment-history", pk).json()) == 1
    found = theo("get", "equipment-list", location=options["locations"][0]["id"], warranty="1")
    assert found.json()["count"] == 1


def test_locations_answer_with_the_whole_tree(api, site):
    rita = api(site.head)
    tree = rita("post", "location-list", body={"name": "Aile", "kind": "batiment"}).json()
    aile = next(row for row in tree if row["name"] == "Aile")
    boiler = next(row for row in tree if row["name"] == "Chaufferie")
    body = {"version": 1, "name": "Chaufferie", "kind": "local", "parent_id": aile["id"]}
    tree = rita("put", "location", boiler["id"], body=body).json()
    assert [(r["depth"], r["path"]) for r in tree] == [(0, "Aile"), (1, "Aile › Chaufferie")]
    assert rita("delete", "location", aile["id"]).json()["code"] == "ELEMENT_UTILISE"
    assert api(site.desk)("get", "location-list").status_code == 403


def test_stale_version_is_refused(api, site):
    order = order_for(site)
    rita = api(site.head)
    body = {"version": 1, "planned_on": "2030-01-01"}
    assert rita("post", "order-plan", order.pk, body=body).status_code == 200
    again = rita("post", "order-plan", order.pk, body=body)
    assert again.json()["code"] == "VERSION_DEPASSEE"


def test_requester_reopens_through_the_api(api, site):
    row = ask(site)
    site.act(site.head)
    order = requests.assign(row.pk, expected_version=1).work_order
    closed(site, give(site, order, site.tech))
    rose = api(site.desk)
    shown = rose("get", "request", row.pk).json()
    assert shown["can_reopen"] and shown["solution"] == "Joint changé"
    again = rose("post", "request-reopen", row.pk, body={"reason": "Encore"}).json()
    assert (again["status"], again["reopen_reason"]) == ("nouvelle", "Encore")
    assert orders.of_place(site.pk).get().status == "cloture"
