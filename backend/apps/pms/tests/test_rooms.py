"""Parc de chambres (spécifications du PMS, section 3, lot P-L1)."""

import datetime

import pytest
from django.db import DatabaseError, transaction

from apps.core.context import tenant_context
from apps.core.errors_identity import Refused
from apps.core.models import AuditLog
from apps.pms.models import Amenity, Room, RoomBlock, RoomTypePeriod
from apps.pms.services import rooms

pytestmark = pytest.mark.django_db
DAY = datetime.timedelta(days=1)


@pytest.fixture
def alpha(tenants):
    tenant = tenants[0]
    with tenant_context(organisation_id=tenant.organisation.id, user_id=tenant.user.id):
        yield tenant


def refused(expected, call, *args, **kwargs):
    with pytest.raises(Refused) as error:
        call(*args, **kwargs)
    assert error.value.detail.code == expected


def double(tenant, code="DBL"):
    return rooms.create_type(
        establishment_id=tenant.establishment.pk,
        code=code,
        name="Chambre double",
        max_adults=2,
        max_children=1,
        beds=[{"count": 1, "size": "double"}],
        amenities=["clim", "WIFI"],
    )


def room(tenant, number="101", room_type=None, **options):
    return rooms.create_room(
        establishment_id=tenant.establishment.pk,
        number=number,
        room_type_id=(room_type or double(tenant)).pk,
        **options,
    )


# Types (3.1).


def test_activation_brings_an_amenity_catalogue(alpha):
    assert Amenity.objects.filter(code="CLIM").exists()


def test_room_type_rules(alpha):
    room_type = double(alpha)
    assert (room_type.max_occupancy, room_type.amenities) == (3, ["CLIM", "WIFI"])
    refused("CODE_EXISTANT", double, alpha)
    refused(
        "EQUIPEMENT_INCONNU", rooms.update_type, room_type.pk, expected_version=1, amenities=["SPA"]
    )
    refused(
        "CAPACITE_INVALIDE", rooms.update_type, room_type.pk, expected_version=1, max_occupancy=5
    )
    edited = rooms.update_type(room_type.pk, expected_version=1, name="Double supérieure")
    assert (edited.name, edited.version) == ("Double supérieure", 2)


def test_a_used_type_is_archived_not_deleted(alpha):
    first = room(alpha)
    room_type = first.room_type
    refused("TYPE_UTILISE", rooms.set_type_archived, room_type.pk, True)
    rooms.set_room_archived(first.pk, True)
    assert rooms.set_type_archived(room_type.pk, True).status == "archive"
    refused(
        "TYPE_ARCHIVE",
        rooms.create_room,
        establishment_id=alpha.establishment.pk,
        number="102",
        room_type_id=room_type.pk,
    )
    refused("TYPE_ARCHIVE", rooms.set_room_archived, first.pk, False)


# Chambres (3.2) et types datés (RG-PAR-02).


def test_room_number_is_unique_in_the_establishment(alpha):
    first = room(alpha)
    refused("NUMERO_EXISTANT", room, alpha, number="101", room_type=first.room_type)
    second = room(alpha, number="102", room_type=first.room_type, floor="1", building="A")
    refused("NUMERO_EXISTANT", rooms.update_room, second.pk, expected_version=1, number="101")
    assert rooms.sellable(first.room_type) == 2


def test_type_change_is_dated_and_never_rewrites_the_past(alpha):
    first = room(alpha)
    suite = double(alpha, code="STE")
    day = rooms.today(alpha.establishment.pk)
    refused(
        "DATE_PASSEE", rooms.change_type, first.pk, room_type_id=suite.pk, effective_from=day - DAY
    )
    rooms.change_type(
        first.pk, room_type_id=suite.pk, effective_from=day + 10 * DAY, reason="Rénovée"
    )
    first.refresh_from_db()
    assert first.room_type.code == "DBL"  # Le changement n'est pas encore arrivé.
    assert rooms.type_on(first, day + 9 * DAY).code == "DBL"
    assert rooms.type_on(first, day + 10 * DAY).code == "STE"
    assert RoomTypePeriod.objects.filter(room=first).count() == 2


def test_the_database_refuses_two_types_on_the_same_night(alpha):
    first = room(alpha)
    day = rooms.today(alpha.establishment.pk)
    with pytest.raises(DatabaseError), transaction.atomic():
        RoomTypePeriod.objects.create(room=first, room_type=first.room_type, valid_from=day + DAY)


def test_connecting_rooms(alpha):
    first = room(alpha)
    second = room(alpha, number="102", room_type=first.room_type)
    rooms.connect(second.pk, first.pk)
    rooms.connect(first.pk, second.pk)  # Déjà liées : rien ne change.
    assert [r.number for r in rooms.connected(first)] == ["102"]
    refused("LIEN_INVALIDE", rooms.connect, first.pk, first.pk)
    rooms.disconnect(first.pk, second.pk)
    assert rooms.connected(first) == []


# Mise hors service (3.3, RG-PAR-05).


def test_block_then_release(alpha):
    first = room(alpha)
    day = rooms.today(alpha.establishment.pk)
    refused("MOTIF_OBLIGATOIRE", rooms.block, first.pk, reason=" ", start_date=day)
    refused("DATE_PASSEE", rooms.block, first.pk, reason="Fuite", start_date=day - DAY)
    blocked = rooms.block(first.pk, reason="Fuite", start_date=day - DAY + DAY)
    assert rooms.blocked_on(first, day + 30 * DAY) == blocked  # Fin ouverte.
    refused("DEJA_HORS_SERVICE", rooms.block, first.pk, reason="Peinture", start_date=day + 5 * DAY)
    rooms.release(blocked.pk, user_id=alpha.user.pk)
    # Pas encore commencée : la mise hors service disparaît.
    assert not RoomBlock.objects.filter(pk=blocked.pk).exists()


def test_release_of_a_running_block_leaves_the_room_dirty(alpha, monkeypatch):
    first = room(alpha)
    day = rooms.today(alpha.establishment.pk)
    blocked = rooms.block(first.pk, reason="Climatisation", start_date=day, end_date=day + 7 * DAY)
    monkeypatch.setattr(rooms, "today", lambda establishment_id: day + 2 * DAY)
    released = rooms.release(blocked.pk, user_id=alpha.user.pk)
    blocked.refresh_from_db()
    assert (blocked.end_date, blocked.released_by_id) == (day + 2 * DAY, alpha.user.pk)
    assert released.cleanliness == Room.Cleanliness.DIRTY
    assert AuditLog.objects.filter(action="room.release").exists()


def test_conflicts_from_other_lots_block_the_blocking(alpha, monkeypatch):
    first = room(alpha)
    monkeypatch.setattr(rooms, "BLOCK_CONFLICTS", [lambda r, s, e: ["réservation R-1 du 3 au 5"]])
    refused(
        "RESERVATIONS_EN_CONFLIT",
        rooms.block,
        first.pk,
        reason="Travaux",
        start_date=rooms.today(alpha.establishment.pk),
    )


# Par l'API.


def headers(tenant):
    return {
        "X-Organisation-Id": str(tenant.organisation.id),
        "X-Establishment-Id": str(tenant.establishment.pk),
    }


def test_api_park(client, alpha):
    client.force_login(alpha.user)
    created = client.post(
        "/api/v1/pms/room-types",
        {
            "code": "dbl",
            "name": "Double",
            "max_adults": 2,
            "beds": [{"count": 1, "size": "double"}],
        },
        content_type="application/json",
        headers=headers(alpha),
    )
    assert created.status_code == 201, created.content
    for number in ("201", "101", "102"):
        response = client.post(
            "/api/v1/pms/rooms",
            {"number": number, "room_type_id": created.json()["id"], "floor": number[0]},
            content_type="application/json",
            headers=headers(alpha),
        )
        assert response.status_code == 201, response.content
    listing = client.get("/api/v1/pms/rooms", headers=headers(alpha)).json()
    assert [r["number"] for r in listing] == ["101", "102", "201"]
    types = client.get("/api/v1/pms/room-types", headers=headers(alpha)).json()
    assert types[0]["sellable"] == 3
