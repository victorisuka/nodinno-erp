"""Ménage : propreté tracée, tâches du jour, contrôle, signalements (section 10 ; P-L7)."""

import datetime

import pytest

from apps.core.context import tenant_context
from apps.core.models import Establishment, Membership, Role, User
from apps.core.services import accounts, parameters, rights, roles
from apps.pms.models import CleanlinessEvent, HousekeepingTask, Room, RoomBlock
from apps.pms.services import availability, housekeeping, rooms, stays
from apps.socle.services import customers

from .test_reservations import book, held, prepare, refused

pytestmark = pytest.mark.django_db
DAY = datetime.timedelta(days=1)


@pytest.fixture
def alpha(tenants):
    tenant = tenants[0]
    with tenant_context(organisation_id=tenant.organisation.id, user_id=tenant.user.id):
        customers.update_sensitive(
            tenant.customer.pk, documents=[{"doc_type": "passeport", "number": "OP-0003"}]
        )
        yield tenant


@pytest.fixture
def h(alpha):
    return prepare(alpha, room_count=3)


def maid(username="awa"):
    """Une femme de chambre : ménage et signalement, rien d'autre (RG-HSK-04)."""
    membership, _ = accounts.create_local_account(
        username=username, first_name="Awa", last_name=username.title()
    )
    Membership.objects.filter(pk=membership.pk).update(status="active")
    # Mot de passe provisoire déjà changé : la personne travaille normalement.
    User.objects.filter(pk=membership.user_id).update(must_change_password=False)
    roles.assign(
        actor=None,
        membership_id=membership.pk,
        role_id=Role.objects.get(code="femme_de_chambre").pk,
        scope="organisation",
    )
    rights.invalidate()
    return Membership.objects.get(pk=membership.pk)


def later(monkeypatch, h, days):
    day = h["start"] + days * DAY
    monkeypatch.setattr(rooms, "today", lambda establishment_id: day)
    monkeypatch.setattr(stays, "local_date", lambda establishment: day)
    return day


def scene(h, monkeypatch):
    """Lendemain : 101 part et reçoit une arrivée, 102 en recouche, 103 libre et sale."""
    first, second, third = h["rooms"]
    leaving = stays.check_in(book(h, offset=0, nights=1).pk, room_id=first.pk)
    book(h, offset=1, nights=2, room_id=first.pk, expected_arrival_time=datetime.time(11))
    stays.check_in(book(h, offset=0, nights=3).pk, room_id=second.pk)
    rooms.set_cleanliness(Room.objects.get(pk=third.pk), "sale")
    day = later(monkeypatch, h, 1)
    return leaving, day


# Propreté tracée (10.1, RG-HSK-01, RG-HSK-03).


def test_every_change_is_traced(h):
    room = Room.objects.get(pk=h["rooms"][0].pk)
    rooms.set_cleanliness(room, "sale", reason="Essai")
    rooms.set_cleanliness(room, "sale")  # Rien ne change : rien n'est tracé.
    event = CleanlinessEvent.objects.get(room=room)
    assert (event.before, event.after, event.reason) == ("inspectee", "sale", "Essai")
    assert event.created_by_id == h["tenant"].user.id


def test_departure_makes_the_room_dirty(h, monkeypatch):
    reservation = stays.check_in(book(h, offset=0, nights=1).pk, room_id=h["rooms"][0].pk)
    later(monkeypatch, h, 1)
    stays.check_out(reservation.pk, held=held(h), allow_unpaid=True, may_allow=True, reason="Essai")
    event = CleanlinessEvent.objects.get(room=h["rooms"][0])
    assert (event.after, event.reason) == ("sale", "Départ")


# Liste du jour (10.2).


def test_daily_list_puts_departures_first(h, monkeypatch):
    _, day = scene(h, monkeypatch)
    tasks = housekeeping.plan(h["eid"], day)
    assert [(t.room.number, t.reason) for t in tasks] == [
        ("101", "depart"),
        ("102", "recouche"),
        ("103", "libre_sale"),
    ]
    assert tasks[0].priority < tasks[1].priority  # Départ suivi d'une arrivée : en tête.
    assert len(housekeeping.plan(h["eid"], day)) == 3  # Aucun doublon.


def test_out_of_service_rooms_are_left_out(h):
    rooms.set_cleanliness(Room.objects.get(pk=h["rooms"][2].pk), "sale")
    rooms.block(h["rooms"][2].pk, reason="Travaux", start_date=h["start"])
    assert housekeeping.plan(h["eid"]) == []


def test_balanced_proposal(h, monkeypatch):
    _, day = scene(h, monkeypatch)
    housekeeping.plan(h["eid"], day)
    first, second = maid("awa"), maid("binta")
    tasks = housekeeping.propose(h["eid"], day, [first.pk, second.pk])
    assert [t.assignee_id for t in tasks].count(first.pk) == 2
    assert [t.assignee_id for t in tasks].count(second.pk) == 1
    refused_member = h["tenant"].membership.pk
    assert refused_member in {m.pk for m in housekeeping.staff(h["eid"])}  # L'administrateur aussi.


# Exécution et contrôle.


def test_cleaning_then_inspection(h, monkeypatch):
    _, day = scene(h, monkeypatch)
    tasks = {t.room.number: t for t in housekeeping.plan(h["eid"], day)}
    awa = maid()
    housekeeping.assign(tasks["103"].pk, awa.pk)
    refused("TACHE_AUTRE", housekeeping.start, tasks["103"].pk, membership_id=None)
    housekeeping.start(tasks["103"].pk, membership_id=awa.pk)
    housekeeping.finish(tasks["103"].pk, membership_id=awa.pk)
    room = Room.objects.get(number="103")
    assert room.cleanliness == "propre"
    refused("MOTIF_OBLIGATOIRE", housekeeping.inspect, room.pk, passed=False)
    housekeeping.inspect(room.pk, passed=False, reason="Poussière sous le lit")
    room.refresh_from_db()
    task = HousekeepingTask.objects.get(pk=tasks["103"].pk)
    assert (room.cleanliness, task.status) == ("sale", "a_faire")
    housekeeping.finish(task.pk, membership_id=awa.pk)
    housekeeping.inspect(room.pk, passed=True)
    room.refresh_from_db()
    assert room.cleanliness == "inspectee"


def test_do_not_disturb(h, monkeypatch):
    _, day = scene(h, monkeypatch)
    tasks = {t.room.number: t for t in housekeeping.plan(h["eid"], day)}
    housekeeping.set_service(h["rooms"][1].pk, "ne_pas_deranger")
    refused(
        "NE_PAS_DERANGER",
        housekeeping.start,
        tasks["102"].pk,
        membership_id=None,
        may_manage=True,
    )


def test_without_inspection_clean_is_ready(h, monkeypatch):
    room = Room.objects.get(pk=h["rooms"][0].pk)
    rooms.set_cleanliness(room, "propre")
    book(h, offset=0, nights=1, room_id=room.pk)
    assert [t.room.number for t in housekeeping.plan(h["eid"])] == ["101"]
    parameters.update(
        "etablissement",
        values={"pms.inspection_required": False},
        establishment=Establishment.objects.get(pk=h["eid"]),
    )
    HousekeepingTask.objects.all().delete()
    assert housekeeping.plan(h["eid"]) == []


# Signalements (10.3, RG-HSK-05).


def test_issue_stays_in_the_pms_and_can_block_the_room(h):
    room = h["rooms"][0]
    simple = housekeeping.report(room.pk, description="Ampoule grillée")
    assert (simple.status, simple.block_id) == ("ouvert", None)
    refused(
        "DEROGATION_REFUSEE",
        housekeeping.report,
        room.pk,
        description="Fuite au plafond",
        blocking=True,
    )
    blocking = housekeeping.report(
        room.pk, description="Fuite au plafond", blocking=True, may_block=True
    )
    assert RoomBlock.objects.get(pk=blocking.block_id).reason == "Panne : Fuite au plafond"
    assert room.pk not in {
        r.pk for r in availability.free_rooms(h["type"], h["start"], h["start"] + DAY)
    }
    housekeeping.resolve(blocking.pk, resolution="Plafond réparé", user_id=h["tenant"].user.id)
    assert room.pk in {
        r.pk for r in availability.free_rooms(h["type"], h["start"], h["start"] + DAY)
    }
    assert Room.objects.get(pk=room.pk).cleanliness == "sale"
    refused("DEJA_REGLE", housekeeping.resolve, blocking.pk)


# Par l'API, avec les droits de la femme de chambre (RG-HSK-04).


def test_maid_sees_her_tasks_but_no_guest_data(client, h, monkeypatch):
    leaving, day = scene(h, monkeypatch)
    awa = maid()
    tasks = housekeeping.plan(h["eid"], day)
    housekeeping.propose(h["eid"], day, [awa.pk])
    client.force_login(awa.user)
    headers = {
        "X-Organisation-Id": str(h["tenant"].organisation.id),
        "X-Establishment-Id": str(h["eid"]),
    }
    mine = client.get("/api/v1/pms/housekeeping/my-tasks", headers=headers)
    assert mine.status_code == 200, mine.content
    body = mine.json()
    assert [t["room_number"] for t in body] == ["101", "102", "103"]
    assert "customer" not in str(body).lower() and h["tenant"].customer.display_name not in str(
        body
    )
    started = client.post(f"/api/v1/pms/housekeeping/tasks/{tasks[2].pk}/start", headers=headers)
    assert started.json()["status"] == "en_cours"
    for forbidden in (
        f"/api/v1/pms/reservations/{leaving.pk}/folios",
        f"/api/v1/pms/reservations/{leaving.pk}",
        "/api/v1/pms/housekeeping/board",
    ):
        assert client.get(forbidden, headers=headers).status_code == 403, forbidden


# Prévisions offertes aux ressources humaines (spécifications RH, 4.2).


def test_the_movements_of_each_day(h):
    from apps.pms.services import forecasts, reservations

    book(h, offset=0, nights=2)
    book(h, offset=1, nights=2)
    gone = book(h, offset=0, nights=2)
    reservations.cancel(gone.pk, reason="Essai", held=held(h))
    found = forecasts.movements(h["eid"], h["start"], h["start"] + 3 * DAY)
    assert [tuple(d.values()) for d in found.values()] == [
        (1, 0, 0),
        (1, 0, 1),
        (0, 1, 1),
        (0, 1, 0),
    ]


def test_the_rooms_already_done(h, monkeypatch):
    from apps.pms.services import forecasts

    _, day = scene(h, monkeypatch)
    HousekeepingTask.objects.create(
        establishment_id=h["eid"], room=h["rooms"][0], day=day, reason="depart", status="terminee"
    )
    HousekeepingTask.objects.create(
        establishment_id=h["eid"], room=h["rooms"][1], day=day, reason="recouche"
    )
    assert forecasts.cleaned(h["eid"], day, day) == {"depart": 1}
    assert forecasts.cleaned(h["eid"], day - DAY, day - DAY) == {}
