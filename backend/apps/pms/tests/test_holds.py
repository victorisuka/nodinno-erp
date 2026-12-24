"""Mises hors service partagées : retenues, prolongation, réponses (Maintenance, section 4.6)."""

import datetime

import pytest
from django.db import IntegrityError, transaction

from apps.core.context import tenant_context
from apps.core.models import AuditLog
from apps.pms.models import Room, RoomBlock, RoomHold, Stay
from apps.pms.services import availability, housekeeping, rooms, stays
from apps.socle.services import customers

from .test_housekeeping import later
from .test_reservations import book, prepare, refused

pytestmark = pytest.mark.django_db
DAY = datetime.timedelta(days=1)


@pytest.fixture
def h(tenants):
    tenant = tenants[0]
    with tenant_context(organisation_id=tenant.organisation.id, user_id=tenant.user.id):
        customers.update_sensitive(
            tenant.customer.pk, documents=[{"doc_type": "passeport", "number": "OP-0003"}]
        )
        yield prepare(tenant, room_count=2)


def ask(h, holder="a", *, start=0, end=None, room=0):
    return rooms.hold(
        h["rooms"][room].pk,
        holder=holder,
        reason=f"Ordre {holder}",
        start_date=h["start"] + start * DAY,
        end_date=h["start"] + end * DAY if end is not None else None,
    )


def periods(h, room=0):
    rows = h["rooms"][room].blocks.filter(released_at=None).order_by("start_date")
    return [
        ((r.start_date - h["start"]).days, (r.end_date - h["start"]).days if r.end_date else None)
        for r in rows
    ]


def on_sale(h, day=0, room=0):
    day = h["start"] + day * DAY
    free = {r.pk for r in availability.free_rooms(h["type"], day, day + DAY)}
    return h["rooms"][room].pk in free


def test_same_request_twice_blocks_once(h):
    assert ask(h).status == ask(h).status == "bloquee"
    assert periods(h) == [(0, None)]
    assert AuditLog.objects.filter(action="room.block").count() == 1


def test_room_comes_back_with_the_last_holder(h):
    first = h["rooms"][0].pk
    ask(h, "a"), ask(h, "b", end=4)
    rooms.free(first, holder="a")
    assert periods(h) == [(0, 4)] and not on_sale(h)
    rooms.free(first, holder="b")
    rooms.free(first, holder="b")  # Rejouée, sans effet.
    assert periods(h) == [] and on_sale(h)


def test_running_block_leaves_the_room_dirty_only_at_the_end(h, monkeypatch):
    room = h["rooms"][0]
    ask(h, "a"), ask(h, "b")
    later(monkeypatch, h, 2)
    Room.objects.filter(pk=room.pk).update(cleanliness="propre")
    rooms.free(room.pk, holder="a")
    assert Room.objects.get(pk=room.pk).cleanliness == "propre"
    rooms.free(room.pk, holder="b", user_id=h["tenant"].user.pk)
    assert Room.objects.get(pk=room.pk).cleanliness == "sale"
    block = RoomBlock.objects.get()
    assert (block.end_date, block.released_by_id) == (h["start"] + 2 * DAY, h["tenant"].user.pk)
    assert not RoomHold.objects.exists()


def test_separate_periods_stay_separate(h):
    ask(h, "a", end=2), ask(h, "b", start=5, end=7)
    assert periods(h) == [(0, 2), (5, 7)]
    # Une troisième les relie, puis s'en va : l'intervalle revient à la vente.
    ask(h, "c", start=1, end=6)
    assert periods(h) == [(0, 7)]
    rooms.free(h["rooms"][0].pk, holder="c")
    assert periods(h) == [(0, 2), (5, 7)] and on_sale(h, 3)


def test_a_holder_still_to_come_does_not_keep_the_room_today(h, monkeypatch):
    ask(h, "a", end=9), ask(h, "b", start=6, end=9)
    later(monkeypatch, h, 1)
    rooms.free(h["rooms"][0].pk, holder="a")
    assert periods(h) == [(6, 9)]
    assert on_sale(h, 1)


def test_extension_checks_the_reservations_again(h):
    ask(h, end=3)
    booked = book(h, offset=5, nights=2, room_id=h["rooms"][0].pk)
    answer = ask(h, end=6)
    assert answer.status == "conflit" and booked.number in answer.detail
    assert periods(h) == [(0, 3)]
    assert ask(h, end=5).status == "bloquee"
    assert periods(h) == [(0, 5)]
    assert ask(h, end=1).status == "bloquee"
    assert periods(h) == [(0, 1)]


def test_occupied_room_is_told_apart(h, monkeypatch):
    stays.check_in(book(h, offset=0, nights=2).pk, room_id=h["rooms"][0].pk)
    answer = ask(h)
    assert answer.status == "occupee" and "occupée jusqu'au" in answer.detail
    assert ask(h, start=2).status == "bloquee"  # Après son départ, elle est libre.
    rooms.free(h["rooms"][0].pk, holder="a")
    later(monkeypatch, h, 3)  # Parti en retard : la chambre reste occupée.
    assert ask(h, start=3).status == "occupee"
    assert not RoomBlock.objects.exists()


def test_guest_due_out_is_seen_before_the_night_audit(h, monkeypatch):
    stays.check_in(book(h, offset=0, nights=1).pk, room_id=h["rooms"][0].pk)
    monkeypatch.setattr(rooms, "clock_day", lambda establishment_id: h["start"] + DAY)
    book(h, offset=2, nights=1, room_id=h["rooms"][0].pk)
    assert ask(h, start=1).status == "occupee"  # Le client passe avant les réservations à venir.


def test_manual_block_keeps_its_own_hold(h):
    block = rooms.block(
        h["rooms"][0].pk, reason="Travaux", start_date=h["start"], end_date=h["start"] + 5 * DAY
    )
    ask(h, "a", end=8)
    assert periods(h) == [(0, 8)]
    rooms.free(h["rooms"][0].pk, holder="a")
    assert periods(h) == [(0, 5)]
    block.refresh_from_db()
    assert block.reason == "Travaux"
    rooms.extend(block.pk, end_date=h["start"] + 6 * DAY)
    assert periods(h) == [(0, 6)]
    refused("PERIODE_INVALIDE", rooms.extend, block.pk, end_date=h["start"])
    book(h, offset=7, nights=1, room_id=h["rooms"][0].pk)
    refused("RESERVATIONS_EN_CONFLIT", rooms.extend, block.pk)
    rooms.release(block.pk, user_id=None)
    assert periods(h) == []


def test_two_issues_and_one_room(h):
    room = h["rooms"][0].pk
    leak, light = (
        housekeeping.report(room, description=text, blocking=True, may_block=True)
        for text in ("Fuite", "Prise brûlée")
    )
    housekeeping.resolve(leak.pk)
    assert periods(h) == [(0, None)] and not on_sale(h)
    assert RoomBlock.objects.get().reason == "Panne : Prise brûlée"
    housekeeping.resolve(light.pk)
    assert periods(h) == []


def test_issue_reported_before_the_holds_is_still_released(h):
    room = h["rooms"][0].pk
    issue = housekeeping.report(room, description="Fuite", blocking=True, may_block=True)
    RoomHold.objects.all().delete()  # Comme avant ce lot.
    ask(h, "a")
    housekeeping.resolve(issue.pk)
    assert periods(h) == [(0, None)]
    rooms.free(room, holder="a")
    assert periods(h) == []


def test_situation_names_nobody(h):
    stays.check_in(book(h, offset=0, nights=2).pk, room_id=h["rooms"][0].pk)
    Stay.objects.update(service_request="ne_pas_deranger")
    ask(h, end=4, room=1)
    first, second = (str(r.pk) for r in h["rooms"][:2])
    found = rooms.situation(h["eid"], [first, second])
    assert found[first] == {
        "number": "101",
        "today": h["start"],
        "occupied": True,
        "do_not_disturb": True,
        "out_of_service": False,
        "back_on": None,
    }
    assert found[second]["back_on"] == h["start"] + 4 * DAY


def test_database_refuses_a_second_hold_for_one_holder(h):
    ask(h, "a")
    hold = RoomHold.objects.get()
    with pytest.raises(IntegrityError), transaction.atomic():
        RoomHold.objects.create(
            block=hold.block, holder="a", reason="x", start_date=hold.start_date
        )


def test_period_by_the_api(client, h):
    block = rooms.block(h["rooms"][0].pk, reason="Travaux", start_date=h["start"])
    client.force_login(h["tenant"].user)
    headers = {
        "X-Organisation-Id": str(h["tenant"].organisation.id),
        "X-Establishment-Id": str(h["eid"]),
    }
    found = client.put(
        f"/api/v1/pms/blocks/{block.pk}",
        {"end_date": (h["start"] + 3 * DAY).isoformat()},
        headers=headers,
        content_type="application/json",
    )
    assert found.status_code == 200, found.content
    assert found.json()["blocks"][0]["end_date"] == (h["start"] + 3 * DAY).isoformat()
    assert found.json()["blocks"][0]["held_by"] == []
