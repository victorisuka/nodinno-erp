"""Blocage des chambres et pannes du ménage (sections 4.1, 4.6 et 17.1)."""

import datetime

import pytest

from apps.core.models import AuditLog, Notification
from apps.core.services import domain_events, modules
from apps.maintenance.models import Location, Request, RoomBlock
from apps.maintenance.services import issues, locations, orders, requests, room_blocks
from apps.pms.models import Room, RoomIssue, Stay
from apps.pms.models import RoomBlock as OutOfService
from apps.pms.services import housekeeping, reservations, rooms, stays
from apps.pms.tests.test_housekeeping import maid
from apps.pms.tests.test_reservations import book, held, prepare
from apps.socle.services import customers

from .test_api import api  # noqa: F401
from .test_places import refused
from .test_work import closed, done, give, order_for

pytestmark = pytest.mark.django_db
DAY = datetime.timedelta(days=1)


@pytest.fixture
def h(site):
    customers.update_sensitive(
        site.tenant.customer.pk, documents=[{"doc_type": "passeport", "number": "OP-0003"}]
    )
    found = prepare(site.tenant, room_count=2)
    domain_events.deliver()
    return found


def place(h, room=0):
    return Location.objects.get(source_ref=str(h["rooms"][room].pk))


def room_order(site, h, who=None, room=0, **values):
    return order_for(site, who, location_id=place(h, room).pk, **values)


def closed_rooms():
    return OutOfService.objects.filter(released_at=None).count()


def told(member, kind):
    return Notification.objects.filter(membership_id=member.pk, kind=f"maintenance.{kind}").count()


def status(order):
    return RoomBlock.objects.get(order=order).status


# Demander, prolonger, lever.


def test_two_blocking_orders_one_return(site, h):
    first, second = room_order(site, h, site.tech), room_order(site, h, site.tech)
    room_blocks.ask(first.pk)
    room_blocks.ask(first.pk)  # Envoyée deux fois.
    room_blocks.ask(second.pk)
    assert closed_rooms() == 1 and status(first) == "bloquee"
    closed(site, first)
    assert closed_rooms() == 1 and status(first) == "levee"
    closed(site, second)
    assert closed_rooms() == 0
    assert AuditLog.objects.filter(action="work_order.block_room").count() == 3
    assert AuditLog.objects.filter(action="work_order.release_room").count() == 2


def test_cancelling_lifts_the_block_but_finishing_does_not(site, h):
    order = room_order(site, h, site.tech)
    room_blocks.ask(order.pk)
    done(site, order)
    assert closed_rooms() == 1
    site.act(site.head)
    other = room_order(site, h, room=1)
    room_blocks.ask(other.pk)
    other.refresh_from_db()
    orders.cancel(other.pk, expected_version=other.version, reason="Erreur")
    assert closed_rooms() == 1 and status(other) == "levee"


def test_only_a_room_of_the_pms_is_blocked(site, h):
    order = order_for(site)
    refused("PAS_UNE_CHAMBRE", room_blocks.ask, order.pk)
    refused("DEJA_LEVE", room_blocks.withdraw, order.pk)
    ended = closed(site, room_order(site, h, site.tech))
    refused("ORDRE_FERME", room_blocks.ask, ended.pk)


def test_order_on_a_whole_building(api, site, h):  # noqa: F811
    """Un bâtiment et un étage viennent de l'hébergement, mais ne sont pas des chambres."""
    room = place(h)
    Room.objects.filter(pk=h["rooms"][0].pk).update(building="A", floor="1")
    locations.follow_rooms(room.establishment_id)
    floor = place(h).parent
    for item in (floor, floor.parent):
        order = order_for(site, site.tech, location_id=item.pk)
        refused("PAS_UNE_CHAMBRE", room_blocks.ask, order.pk)
    found = api(site.head)("get", "order-list")
    assert found.status_code == 200 and len(found.json()["results"]) == 2


def test_conflict_waits_for_reception_then_goes_through(site, h):
    booked = book(h, offset=1, nights=2, room_id=h["rooms"][0].pk)
    order = room_order(site, h, site.tech)
    room_blocks.ask(order.pk)
    row = RoomBlock.objects.get()
    assert row.status == "conflit" and booked.number in row.answer
    assert closed_rooms() == 0 and told(site.desk, "room_conflict") == 1
    assert room_blocks.follow() == 0  # Rien n'a changé : personne n'est prévenu deux fois.
    assert told(site.desk, "room_conflict") == 1
    reservations.cancel(booked.pk, reason="x", held=held(h))
    assert room_blocks.follow() == 1
    assert status(order) == "bloquee" and closed_rooms() == 1
    assert told(site.tech, "room_blocked") == told(site.head, "room_blocked") == 1


def test_occupied_room_waits_for_a_decision(site, h):
    stays.check_in(book(h, offset=0, nights=2).pk, room_id=h["rooms"][0].pk)
    order = room_order(site, h)
    room_blocks.ask(order.pk)
    assert status(order) == "occupee" and closed_rooms() == 0
    assert told(site.desk, "room_occupied") == 1


def test_late_night_audit_does_not_shift_the_block(site, h, monkeypatch):
    """La journée de l'hôtel n'est pas clôturée : la chambre se ferme dès cette journée-là."""
    monkeypatch.setattr(rooms, "today", lambda establishment_id: h["start"] - DAY)
    order = room_order(site, h)
    room_blocks.ask(order.pk)
    assert RoomBlock.objects.get().start_date == h["start"] - DAY
    assert rooms.blocked_on(h["rooms"][0], h["start"] - DAY)


def test_refused_extension_keeps_the_block(site, h):
    order = room_order(site, h)
    room_blocks.ask(order.pk, end_date=h["start"] + 2 * DAY)
    book(h, offset=3, nights=2, room_id=h["rooms"][0].pk)
    refused("BLOCAGE_EN_CONFLIT", room_blocks.ask, order.pk, end_date=h["start"] + 4 * DAY)
    refused("PERIODE_INVALIDE", room_blocks.ask, order.pk, end_date=h["start"])
    row = RoomBlock.objects.get()
    assert (row.status, row.end_date) == ("bloquee", h["start"] + 2 * DAY)
    room_blocks.ask(order.pk, end_date=h["start"] + 3 * DAY)
    assert OutOfService.objects.get().end_date == h["start"] + 3 * DAY


def test_block_past_its_end_is_told_once(site, h, monkeypatch):
    order = room_order(site, h, site.tech)
    room_blocks.ask(order.pk, end_date=h["start"] + DAY)
    monkeypatch.setattr(rooms, "today", lambda establishment_id: h["start"] + DAY)
    assert (room_blocks.follow(), room_blocks.follow()) == (1, 0)
    assert status(order) == "echue" and told(site.head, "room_back") == 1


def test_silent_pms_keeps_the_request(site, h):
    order = room_order(site, h)
    modules.read_only(site.pk, "pms")
    room_blocks.ask(order.pk)
    assert status(order) == "demande" and closed_rooms() == 0
    assert room_blocks.follow() == 0
    modules.activate(site.pk, "pms")
    assert room_blocks.follow() == 1 and status(order) == "bloquee"


def test_withdrawing_and_unticking(site, h):
    order = room_order(site, h)
    room_blocks.ask(order.pk)
    order.refresh_from_db()
    assert order.is_blocking
    refused(
        "BLOCAGE_ACTIF",
        orders.update,
        order.pk,
        expected_version=order.version,
        title="Purger",
        is_blocking=False,
    )
    order = room_blocks.withdraw(order.pk)
    assert not order.is_blocking and closed_rooms() == 0


def test_reception_cannot_free_a_room_held_by_an_order(site, h):
    order = room_order(site, h)
    room_blocks.ask(order.pk)
    block = OutOfService.objects.get()
    refused("CHAMBRE_RETENUE", rooms.release, block.pk, user_id=None)
    refused("CHAMBRE_RETENUE", rooms.extend, block.pk)
    # Module arrêté : l'hébergement reprend la main, puis l'ordre la redemande à son retour.
    modules.read_only(site.pk, "maintenance")
    rooms.release(block.pk, user_id=None)
    assert closed_rooms() == 0
    modules.activate(site.pk, "maintenance")
    assert room_blocks.follow() == 0 and closed_rooms() == 1


def test_blocked_room_is_named_before_deactivation(site, h):
    order = room_order(site, h)
    room_blocks.ask(order.pk)
    assert room_blocks.pending(site.pk) == [f"101 hors service pour {order.number}"]


# Pannes du ménage.


def report(site, h, **values):
    awa = maid()
    site.act(awa)
    issue = housekeeping.report(h["rooms"][0].pk, description="Fuite", **values)
    domain_events.deliver()
    return awa, issue


def test_from_the_leak_to_the_sale(site, h):
    """17.2 : signaler depuis le ménage, bloquer, réparer, remettre en vente."""
    awa, issue = report(site, h, blocking=True, may_block=True)
    row = Request.objects.get()
    issue.refresh_from_db()
    assert issue.maintenance_reference == row.number
    assert (row.location, row.requested_by_id) == (place(h), awa.user_id)
    assert (row.family.name, row.priority, row.is_blocking) == ("Autre", "haute", True)
    refused("SUIVI_PAR_MAINTENANCE", housekeeping.resolve, issue.pk)
    site.act(site.head)
    order = requests.assign(row.pk, expected_version=row.version).work_order
    room_blocks.ask(order.pk)
    assert closed_rooms() == 1  # La panne et l'ordre retiennent la même chambre.
    order.refresh_from_db()
    closed(site, give(site, order, site.tech))
    issue.refresh_from_db()
    assert (issue.status, issue.resolution) == ("resolu", "Joint changé")
    assert closed_rooms() == 0
    assert Room.objects.get(pk=h["rooms"][0].pk).cleanliness == "sale"
    assert told(awa, "request_resolved") == 1


def test_one_request_per_issue(site, h):
    report(site, h)
    assert issues.follow(site.pk) == issues.catch_up() == 0
    assert Request.objects.count() == 1


def test_rejected_request_gives_the_issue_back(site, h):
    _, issue = report(site, h)
    site.act(site.head)
    row = Request.objects.get()
    requests.reject(row.pk, expected_version=row.version, reason="Déjà vu")
    assert issues.catch_up() == 0
    housekeeping.resolve(issue.pk, resolution="Fait sur place")
    assert RoomIssue.objects.get().status == "resolu"


def test_issues_reported_while_maintenance_was_off(site, h):
    modules.read_only(site.pk, "maintenance")
    report(site, h)
    assert not Request.objects.exists()
    modules.activate(site.pk, "maintenance")
    assert issues.catch_up() == 1


# Par l'API.


def test_block_by_the_api(api, site, h):  # noqa: F811
    order = room_order(site, h, site.tech)
    book(h, offset=1, nights=1, room_id=h["rooms"][0].pk)
    assert api(site.tech)("post", "order-block-room", order.pk).status_code == 403
    rita = api(site.head)
    found = rita("post", "order-block-room", order.pk)
    assert found.status_code == 200, found.content
    data = found.json()
    assert data["room_block"]["status"] == "conflit" and "RES-" in data["room_block"]["answer"]
    assert rita("get", "board").json()["rooms"][0]["number"] == order.number
    # Le technicien sait que la chambre attend, pas qui y vient.
    seen = api(site.tech)("get", "order", order.pk).json()["room_block"]
    assert (seen["status"], seen["answer"]) == ("conflit", "")
    end = (h["start"] + DAY).isoformat()
    rita = api(site.head)  # Un appel au nom d'une autre personne ferme sa session.
    data = rita("post", "order-block-room", order.pk, body={"end_date": end}).json()
    assert data["room_block"]["status"] == "bloquee"
    assert data["room"] == {
        "number": "101",
        "today": h["start"].isoformat(),
        "occupied": False,
        "do_not_disturb": False,
        "out_of_service": True,
        "back_on": end,
    }
    assert rita("delete", "order-block-room", order.pk).json()["room"]["out_of_service"] is False


def test_technician_sees_the_room_but_not_the_guest(api, site, h):  # noqa: F811
    stays.check_in(book(h, offset=0, nights=2).pk, room_id=h["rooms"][0].pk)
    Stay.objects.update(service_request="ne_pas_deranger")
    room_order(site, h, site.tech)
    found = api(site.tech)("get", "my-work")
    room = found.json()["orders"][0]["room"]
    assert room["occupied"] and room["do_not_disturb"]
    guest = site.tenant.customer.display_name
    assert guest and guest not in found.content.decode()
