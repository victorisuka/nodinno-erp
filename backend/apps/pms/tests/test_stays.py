"""Séjour : arrivée, changement de chambre, prolongation, départ (section 7 ; lot P-L5)."""

import datetime
from decimal import Decimal

import pytest
from django.db import DatabaseError, transaction
from django.utils import timezone

from apps.core.context import tenant_context
from apps.pms.models import Reservation, Room, StayRoom
from apps.pms.services import planning, rooms, stays, tariffs
from apps.socle.services import customers

from .test_reservations import book, held, prepare, refused

pytestmark = pytest.mark.django_db
D = Decimal
DAY = datetime.timedelta(days=1)


@pytest.fixture
def alpha(tenants):
    tenant = tenants[0]
    with tenant_context(organisation_id=tenant.organisation.id, user_id=tenant.user.id):
        customers.update_sensitive(
            tenant.customer.pk, documents=[{"doc_type": "passeport", "number": "OP-0001"}]
        )
        yield tenant


@pytest.fixture
def h(alpha):
    return prepare(alpha, room_count=3)


def arrive(h, nights=3, room=0, **options):
    reservation = book(h, offset=0, nights=nights)
    return stays.check_in(reservation.pk, room_id=h["rooms"][room].pk, **options)


def leave(h, reservation):
    """Départ autorisé non soldé : le folio et la facture ont leurs propres tests."""
    return stays.check_out(
        reservation.pk, held=held(h), allow_unpaid=True, may_allow=True, reason="Essai"
    )


def later(monkeypatch, h, days):
    """Avance la date d'exploitation et le calendrier de l'hôtel."""
    day = h["start"] + days * DAY
    monkeypatch.setattr(rooms, "today", lambda establishment_id: day)
    monkeypatch.setattr(stays, "local_date", lambda establishment: day)


# Arrivée (7.1, RG-SEJ-01).


def test_check_in_opens_the_stay(h):
    reservation = arrive(h)
    assert (reservation.status, reservation.room_id) == ("arrivee", h["rooms"][0].pk)
    stay = reservation.stay
    assert [(r.room_id, r.start, r.end) for r in stay.rooms.all()] == [
        (h["rooms"][0].pk, h["start"], h["start"] + 3 * DAY)
    ]
    assert [o.primary for o in stay.occupants.all()] == [True]


def test_check_in_conditions(h, alpha):
    future = book(h, offset=2)
    refused("ARRIVEE_HORS_DATE", stays.check_in, future.pk, room_id=h["rooms"][0].pk)
    option = book(h, offset=0, option_expires_at=timezone.now() + DAY)
    refused("ARRIVEE_IMPOSSIBLE", stays.check_in, option.pk, room_id=h["rooms"][0].pk)
    today = book(h, offset=0)
    refused("CHAMBRE_OBLIGATOIRE", stays.check_in, today.pk)
    Room.objects.filter(pk=h["rooms"][1].pk).update(cleanliness="sale")
    refused("CHAMBRE_SALE", stays.check_in, today.pk, room_id=h["rooms"][1].pk)
    assert stays.check_in(today.pk, room_id=h["rooms"][1].pk, accept_dirty=True).status == "arrivee"


def test_identity_is_required_by_default(h):
    stranger = customers.create(kind="personne", first_name="Sans", last_name="Papiers")
    reservation = book(h, offset=0)
    Reservation.objects.filter(pk=reservation.pk).update(customer=stranger)
    refused("IDENTITE_MANQUANTE", stays.check_in, reservation.pk, room_id=h["rooms"][0].pk)


def test_no_arrival_in_a_room_still_occupied(h, monkeypatch):
    leaving = arrive(h, nights=1)
    later(monkeypatch, h, 1)
    # Le client d'hier part aujourd'hui mais n'a pas encore rendu la chambre.
    coming = book(h, offset=1, nights=2)
    error = refused("CHAMBRE_OCCUPEE", stays.check_in, coming.pk, room_id=h["rooms"][0].pk)
    assert leaving.number in str(error.detail)
    leave(h, leaving)
    assert Room.objects.get(pk=h["rooms"][0].pk).cleanliness == "sale"
    stays.check_in(coming.pk, room_id=h["rooms"][0].pk, accept_dirty=True)


# Changement de chambre (7.3, RG-SEJ-04).


def test_room_change_keeps_the_history(h, monkeypatch):
    reservation = arrive(h, nights=3)
    later(monkeypatch, h, 1)
    refused(
        "MOTIF_OBLIGATOIRE",
        stays.change_room,
        reservation.pk,
        room_id=h["rooms"][1].pk,
        reason=" ",
    )
    stays.change_room(reservation.pk, room_id=h["rooms"][1].pk, reason="Climatisation en panne")
    reservation.refresh_from_db()
    history = [(r.room_id, r.start, r.end) for r in reservation.stay.rooms.order_by("start")]
    assert history == [
        (h["rooms"][0].pk, h["start"], h["start"] + DAY),
        (h["rooms"][1].pk, h["start"] + DAY, h["start"] + 3 * DAY),
    ]
    assert Room.objects.get(pk=h["rooms"][0].pk).cleanliness == "sale"
    # L'ancienne chambre se revend dès cette nuit.
    other = book(h, offset=1, nights=2, room_id=h["rooms"][0].pk)
    assert other.room_id == h["rooms"][0].pk
    bars = [
        b
        for b in planning.board(h["eid"], h["start"], 4)["reservations"]
        if b["id"] == reservation.pk
    ]
    assert [b["room_id"] for b in bars] == [h["rooms"][0].pk, h["rooms"][1].pk]


def test_upgrade_is_offered_or_charged(h):
    suite = rooms.create_type(establishment_id=h["eid"], code="STE", name="Suite", max_adults=2)
    room = rooms.create_room(establishment_id=h["eid"], number="301", room_type_id=suite.pk)
    tariffs.set_rate(
        establishment_id=h["eid"],
        plan_id=h["plan"].pk,
        room_type_id=suite.pk,
        price=150,
        valid_from=h["start"],
    )
    reservation = arrive(h, nights=2)
    offered = stays.change_room(reservation.pk, room_id=room.pk, reason="Geste", preview=True)
    assert offered["new_total"] == offered["old_total"] == D("185.60")
    charged = stays.change_room(
        reservation.pk, room_id=room.pk, reason="Surclassement", charge_difference=True
    )
    assert charged["new_total"] == D("348.00")
    reservation.refresh_from_db()
    assert (reservation.room_type_id, reservation.room_id) == (suite.pk, room.pk)


# Prolongation et départ anticipé (7.4, RG-SEJ-06).


def test_extension_prices_only_the_added_nights(h):
    reservation = arrive(h, nights=2)
    tariffs.set_rate(
        establishment_id=h["eid"],
        plan_id=h["plan"].pk,
        room_type_id=h["type"].pk,
        price=100,
        valid_from=h["start"] + DAY,
    )
    result = stays.change_departure(reservation.pk, departure=h["start"] + 3 * DAY)
    assert (result["old_total"], result["new_total"]) == (D("185.60"), D("301.60"))
    reservation.refresh_from_db()
    assert reservation.stay.rooms.get().end == h["start"] + 3 * DAY


def test_extension_needs_the_room_free(h):
    reservation = arrive(h, nights=2)
    book(h, offset=2, nights=2, room_id=h["rooms"][0].pk)
    refused(
        "CHAMBRE_INDISPONIBLE",
        stays.change_departure,
        reservation.pk,
        departure=h["start"] + 3 * DAY,
    )


def test_early_departure_drops_the_unused_nights(h, monkeypatch):
    reservation = arrive(h, nights=4)
    later(monkeypatch, h, 2)
    leave(h, reservation)
    reservation.refresh_from_db()
    assert (reservation.status, reservation.departure) == ("depart", h["start"] + 2 * DAY)
    assert reservation.nights.count() == 2 and reservation.total == D("185.60")
    assert reservation.stay.rooms.get().end == h["start"] + 2 * DAY
    assert reservation.stay.checked_out_at is not None


def test_overstay_must_be_extended_first(h, monkeypatch):
    reservation = arrive(h, nights=1)
    later(monkeypatch, h, 2)
    refused("DEPART_DEPASSE", leave, h, reservation)


def test_same_day_departure_keeps_one_night(h):
    reservation = arrive(h, nights=3)
    leave(h, reservation)
    reservation.refresh_from_db()
    assert (reservation.departure, reservation.nights.count()) == (h["start"] + DAY, 1)


# Base de données (RG-SEJ-02).


def test_a_room_never_holds_two_stays_the_same_night(h):
    first = arrive(h, nights=2)
    second = arrive(h, nights=2, room=1)
    with pytest.raises(DatabaseError), transaction.atomic():
        StayRoom.objects.filter(stay__reservation=second).update(room_id=first.room_id)


# Listes du jour (7.6) et API.


def test_day_lists(h, monkeypatch):
    staying = arrive(h, nights=1)
    expected = book(h, offset=0, nights=2)
    later(monkeypatch, h, 1)
    lists = stays.day_lists(h["eid"])
    assert [r.number for r in lists["departures"]] == [staying.number]
    assert [r.number for r in lists["in_house"]] == [staying.number]
    assert [r.number for r in lists["no_shows"]] == [expected.number]


def test_api_check_in_and_out(client, h):
    tenant = h["tenant"]
    client.force_login(tenant.user)
    headers = {
        "X-Organisation-Id": str(tenant.organisation.id),
        "X-Establishment-Id": str(tenant.establishment.pk),
    }
    reservation = book(h, offset=0, nights=1)
    today = client.get("/api/v1/pms/today", headers=headers).json()
    assert [r["number"] for r in today["arrivals"]] == [reservation.number]
    response = client.post(
        f"/api/v1/pms/reservations/{reservation.pk}/check-in",
        {"room_id": str(h["rooms"][0].pk)},
        content_type="application/json",
        headers=headers,
    )
    assert response.status_code == 200, response.content
    body = response.json()
    assert body["status"] == "arrivee"
    assert body["stay"]["rooms"][0]["room_number"] == "101"
    out = client.post(
        f"/api/v1/pms/reservations/{reservation.pk}/check-out",
        {"allow_unpaid": True, "reason": "Essai"},
        content_type="application/json",
        headers=headers,
    )
    assert out.json()["status"] == "depart"
