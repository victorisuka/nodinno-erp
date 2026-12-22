"""Planning des chambres et glisser-déposer (spécifications du PMS, 5.3 ; lot P-L4)."""

import datetime
from decimal import Decimal

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext

from apps.core.context import tenant_context
from apps.core.services.legal_entities import VersionConflict
from apps.pms.models import Reservation
from apps.pms.services import planning, reservations, rooms, tariffs

from .test_reservations import book, held, prepare, refused

pytestmark = pytest.mark.django_db
D = Decimal
DAY = datetime.timedelta(days=1)


@pytest.fixture
def alpha(tenants):
    tenant = tenants[0]
    with tenant_context(organisation_id=tenant.organisation.id, user_id=tenant.user.id):
        yield tenant


@pytest.fixture
def h(alpha):
    return prepare(alpha, room_count=2)


def test_board_shows_rooms_bars_blocks_and_free_rooms(h):
    first, second = h["rooms"]
    placed = book(h, offset=2, nights=2, room_id=first.pk)
    floating = book(h, offset=3, nights=1)
    rooms.block(
        second.pk, reason="Peinture", start_date=h["start"] + 5 * DAY, end_date=h["start"] + 6 * DAY
    )
    data = planning.board(h["eid"], h["start"], 7)
    assert [r["number"] for r in data["rooms"]] == ["101", "102"]
    bars = {r["number"]: r for r in data["reservations"]}
    assert bars[placed.number]["room_id"] == first.pk
    assert bars[floating.number]["room_id"] is None
    assert [b["reason"] for b in data["blocks"]] == ["Peinture"]
    # Nuits 2 et 3 : une puis deux chambres prises ; nuit 5 : une chambre hors service.
    assert data["types"][0]["free"] == [2, 2, 1, 0, 2, 1, 2]


def test_cancelled_and_expired_options_leave_the_board(h, monkeypatch):
    from django.utils import timezone

    option = book(h, offset=1, option_expires_at=timezone.now() + datetime.timedelta(hours=1))
    reservations.cancel(book(h, offset=1).pk, reason="x", held=held(h))
    later = timezone.now() + datetime.timedelta(hours=2)
    monkeypatch.setattr(timezone, "now", lambda: later)
    data = planning.board(h["eid"], h["start"], 3)
    assert data["reservations"] == []
    assert option.status == "option"


def test_moving_dates_keeps_the_length_and_reprices(h):
    reservation = book(h, offset=2, nights=2, room_id=h["rooms"][0].pk)
    tariffs.set_rate(
        establishment_id=h["eid"],
        plan_id=h["plan"].pk,
        room_type_id=h["type"].pk,
        price=100,
        valid_from=h["start"] + 4 * DAY,
    )
    result = reservations.move(
        reservation.pk, expected_version=1, room_id=h["rooms"][0].pk, arrival=h["start"] + 3 * DAY
    )
    reservation.refresh_from_db()
    assert (reservation.arrival, reservation.departure) == (
        h["start"] + 3 * DAY,
        h["start"] + 5 * DAY,
    )
    # La nuit 3 était déjà vendue à 80 ; la nuit 4, nouvelle, prend le tarif à 100.
    assert (result["old_total"], result["new_total"]) == (D("185.60"), D("208.80"))


def test_a_refused_move_changes_nothing(h):
    first, second = h["rooms"]
    book(h, offset=2, nights=3, room_id=second.pk)
    reservation = book(h, offset=2, nights=2, room_id=first.pk)
    refused(
        "CHAMBRE_INDISPONIBLE",
        reservations.move,
        reservation.pk,
        expected_version=1,
        room_id=second.pk,
        arrival=reservation.arrival,
    )
    reservation.refresh_from_db()
    assert (reservation.room_id, reservation.version) == (first.pk, 1)
    with pytest.raises(VersionConflict):
        reservations.move(
            reservation.pk, expected_version=7, room_id=None, arrival=reservation.arrival
        )


def test_moving_to_a_room_of_another_type_changes_the_type(h):
    suite = rooms.create_type(establishment_id=h["eid"], code="STE", name="Suite", max_adults=2)
    room = rooms.create_room(establishment_id=h["eid"], number="201", room_type_id=suite.pk)
    tariffs.set_rate(
        establishment_id=h["eid"],
        plan_id=h["plan"].pk,
        room_type_id=suite.pk,
        price=150,
        valid_from=h["start"],
    )
    reservation = book(h, offset=2, nights=2, room_id=h["rooms"][0].pk)
    preview = reservations.move(
        reservation.pk,
        expected_version=1,
        room_id=room.pk,
        arrival=reservation.arrival,
        preview=True,
    )
    assert preview["new_total"] == D("348.00")
    reservations.move(
        reservation.pk, expected_version=1, room_id=room.pk, arrival=reservation.arrival
    )
    reservation.refresh_from_db()
    assert (reservation.room_type_id, reservation.room_id, reservation.total) == (
        suite.pk,
        room.pk,
        D("348.00"),
    )


def test_hundred_rooms_on_four_weeks_take_a_handful_of_queries(alpha):
    h = prepare(alpha, room_count=100)
    for i in range(20):
        book(h, offset=i % 20, nights=3, room_id=h["rooms"][i].pk)
    with CaptureQueriesContext(connection) as queries:
        data = planning.board(h["eid"], h["start"], 28)
    assert len(data["rooms"]) == 100 and len(data["reservations"]) == 20
    assert len(queries) <= 10


def test_api_planning_and_move(client, h):
    tenant = h["tenant"]
    client.force_login(tenant.user)
    headers = {
        "X-Organisation-Id": str(tenant.organisation.id),
        "X-Establishment-Id": str(tenant.establishment.pk),
    }
    reservation = book(h, offset=2, nights=2, room_id=h["rooms"][0].pk)
    board = client.get(f"/api/v1/pms/planning?start={h['start']}&days=14", headers=headers)
    assert board.status_code == 200, board.content
    assert board.json()["reservations"][0]["number"] == reservation.number
    moved = client.post(
        f"/api/v1/pms/reservations/{reservation.pk}/move",
        {"version": 1, "room_id": str(h["rooms"][1].pk), "arrival": str(reservation.arrival)},
        content_type="application/json",
        headers=headers,
    )
    assert moved.status_code == 200, moved.content
    assert moved.json()["difference"] == "0.00"
    assert Reservation.objects.get(pk=reservation.pk).room_id == h["rooms"][1].pk
    stale = client.post(
        f"/api/v1/pms/reservations/{reservation.pk}/move",
        {"version": 1, "room_id": None, "arrival": str(reservation.arrival)},
        content_type="application/json",
        headers=headers,
    )
    assert stale.status_code == 409
    too_long = client.get(f"/api/v1/pms/planning?start={h['start']}&days=400", headers=headers)
    assert too_long.json()["code"] == "PERIODE_INVALIDE"
