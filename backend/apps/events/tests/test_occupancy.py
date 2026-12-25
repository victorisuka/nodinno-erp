"""Ne jamais vendre deux fois une salle (spécifications 8.2 à 8.4 et 17.1)."""

import datetime
import threading

import pytest
from django.db import IntegrityError, connections, transaction
from django.utils import timezone

from apps.core.context import tenant_context
from apps.core.errors_identity import Refused
from apps.core.models import AuditLog, Notification
from apps.core.services import modules
from apps.core.services.legal_entities import VersionConflict
from apps.events.models import Booking, Occupation, Slot
from apps.events.services import bookings, occupancy, options, slots, spaces

from .conftest import DAY, at, prepare

pytestmark = pytest.mark.django_db


def refused(code, call, /, *args, **kwargs):
    with pytest.raises(Refused) as error:
        call(*args, **kwargs)
    assert error.value.detail.code == code
    return str(error.value.detail)


def optioned(house, *lines, **values):
    until = values.pop("until", None)
    second = values.pop("second_rank", False)
    row = house.ask(*lines, **values)
    return options.take(row.pk, expected_version=row.version, until=until, second_rank=second)


def later(monkeypatch, moment):
    monkeypatch.setattr(timezone, "now", lambda: moment)


def kinds(kind):
    return list(Notification.objects.filter(kind=kind))


def test_a_request_blocks_nothing(house):
    house.ask(house.slot(house.a))
    assert not Occupation.objects.filter(is_blocking=True).exists()
    optioned(house, house.slot(house.a))


def test_whole_room_excludes_each_half_and_back(house):
    """M9 et 17.1."""
    optioned(house, house.slot(house.both))
    for half in (house.a, house.b):
        row = house.ask(house.slot(half))
        text = refused("ESPACE_OCCUPE", options.take, row.pk, expected_version=row.version)
        assert "2090-03-08 à 17:00" in text and "Mariage" in text
        row.refresh_from_db()
        assert row.status == "demande"


def test_one_half_excludes_the_whole(house):
    optioned(house, house.slot(house.a))
    row = house.ask(house.slot(house.both))
    refused("ESPACE_OCCUPE", options.take, row.pk, expected_version=row.version)
    optioned(house, house.slot(house.b))


def test_setup_and_teardown_count(house):
    """Montage 60 min, démontage 30 min : 18 h – 23 h occupe 17 h – 23 h 30."""
    optioned(house, house.slot(house.a))
    row = house.ask(house.slot(house.a, 13, 16, teardown_minutes=61))
    refused("ESPACE_OCCUPE", options.take, row.pk, expected_version=row.version)
    optioned(house, house.slot(house.a, 13, 16, teardown_minutes=60))


def test_database_refuses_an_overlap_by_itself(house):
    optioned(house, house.slot(house.a))
    slot = house.ask(house.slot(house.a, 20, 22)).slots.get()
    with pytest.raises(IntegrityError), transaction.atomic():
        slot.occupations.update(is_blocking=True)


def test_all_or_nothing_across_slots(house):
    optioned(house, house.slot(house.b))
    row = house.ask(house.slot(house.a), house.slot(house.b))
    refused("ESPACE_OCCUPE", options.take, row.pk, expected_version=row.version)
    assert not Slot.objects.filter(booking=row, is_blocking=True).exists()


def test_capacity_is_never_waived(house):
    """RG-ESP-02."""
    row = house.ask()
    refused("CAPACITE_DEPASSEE", slots.add, row.pk, **house.slot(house.a, guests=101))
    refused("DISPOSITION_INCONNUE", slots.add, row.pk, **house.slot(house.a, layout="theatre"))
    slots.add(row.pk, **house.slot(house.a, guests=100))


def edit(row, **changes):
    fields = ("title", "type", "customer_id", "starts_on", "ends_on", "expected", "owner_id")
    values = {name: getattr(row, name) for name in fields}
    return bookings.update(row.pk, expected_version=row.version, **{**values, **changes})


def test_expected_people_follow_in_slots_within_capacity(house):
    row = house.ask(house.slot(house.a), house.slot(house.b, guests=30))
    refused("CAPACITE_DEPASSEE", edit, row, expected=101)
    row = edit(row, expected=95)
    assert sorted(row.slots.values_list("guests", flat=True)) == [30, 95]


def test_expired_option_frees_the_room_and_keeps_the_file(house, monkeypatch):
    """RG-ESP-03."""
    row = optioned(house, house.slot(house.a))
    lasts = row.option_until - row.option_taken_at
    assert round(lasts / datetime.timedelta(days=1), 3) == 7
    later(monkeypatch, row.option_until - datetime.timedelta(hours=23))
    assert options.follow() == 1 and options.follow() == 0
    (notice,) = kinds("events.option_ending")
    assert notice.params["number"] == row.number
    later(monkeypatch, row.option_until)
    assert options.follow() == 1 and options.follow() == 0
    row.refresh_from_db()
    assert (row.status, row.option_until) == ("demande", None)
    assert not Occupation.objects.filter(is_blocking=True).exists()
    assert len(kinds("events.option_released")) == 1
    assert AuditLog.objects.filter(action="event.option_expired").count() == 1


def test_a_late_task_does_not_refuse_the_next_client(house, monkeypatch):
    first = optioned(house, house.slot(house.a))
    second = house.ask(house.slot(house.a))
    later(monkeypatch, first.option_until)
    options.take(second.pk, expected_version=second.version)
    first.refresh_from_db()
    assert first.status == "demande"


def test_second_rank_moves_up_oldest_first(house):
    first = optioned(house, house.slot(house.both))
    row = house.ask(house.slot(house.a))
    refused("ESPACE_OCCUPE", options.take, row.pk, expected_version=row.version)
    second = options.take(row.pk, expected_version=row.version, second_rank=True)
    third = optioned(house, house.slot(house.a), second_rank=True)
    assert not second.slots.get().is_blocking
    options.release(first.pk, expected_version=first.version)
    assert second.slots.get().is_blocking and not third.slots.get().is_blocking
    (notice,) = kinds("events.option_promoted")
    assert notice.params["number"] == second.number


def test_second_rank_expires_like_another(house, monkeypatch):
    first = optioned(house, house.slot(house.a))
    second = optioned(house, house.slot(house.a), second_rank=True)
    later(monkeypatch, first.option_until + datetime.timedelta(seconds=1))
    options.follow()
    for row in (first, second):
        row.refresh_from_db()
        assert row.status == "demande"
    assert not Occupation.objects.filter(is_blocking=True).exists()


def test_losing_or_moving_frees_the_room(house):
    first = optioned(house, house.slot(house.a))
    second = optioned(house, house.slot(house.a), second_rank=True)
    slot = first.slots.get()
    slots.update(slot.pk, expected_version=slot.version, **house.slot(house.b))
    assert second.slots.get().is_blocking
    third = optioned(house, house.slot(house.a), second_rank=True)
    refused(
        "MOTIF_OBLIGATOIRE", bookings.lose, second.pk, expected_version=second.version, reason=""
    )
    second.refresh_from_db()
    lost = bookings.lose(second.pk, expected_version=second.version, reason="Trop cher")
    assert (lost.status, lost.lost_reason) == ("perdu", "Trop cher")
    assert third.slots.get().is_blocking
    refused("DOSSIER_FERME", slots.add, lost.pk, **house.slot(house.b))
    back = bookings.reopen(lost.pk, expected_version=lost.version)
    assert back.status == "demande" and not back.slots.get().is_blocking


def test_moving_onto_a_taken_slot_changes_nothing(house):
    optioned(house, house.slot(house.b))
    row = optioned(house, house.slot(house.a))
    slot = row.slots.get()
    refused("ESPACE_OCCUPE", slots.update, slot.pk, expected_version=1, **house.slot(house.b))
    slot.refresh_from_db()
    assert slot.space_id == house.a.pk and slot.is_blocking
    assert slot.occupations.get().is_blocking


def test_option_deadline_is_sensible(house):
    row = house.ask()
    refused("OPTION_SANS_CRENEAU", options.take, row.pk, expected_version=row.version)
    slots.add(row.pk, **house.slot(house.a))
    row.refresh_from_db()
    take = {"expected_version": row.version}
    refused("OPTION_ECHUE", options.take, row.pk, until=datetime.datetime(2020, 1, 1), **take)
    refused("DATES_INVALIDES", options.take, row.pk, until=at(19), **take)
    row = options.take(row.pk, until=at(12), **take)
    with pytest.raises(VersionConflict):
        options.extend(row.pk, expected_version=1, until=at(13))
    row = options.extend(row.pk, expected_version=row.version, until=at(13))
    slot = row.slots.get()
    refused("OPTION_SANS_CRENEAU", slots.remove, slot.pk, expected_version=slot.version)


def test_an_earlier_slot_shortens_the_option(house):
    row = optioned(house, house.slot(house.a), until=at(17))
    slot = row.slots.get()
    slots.update(slot.pk, expected_version=1, **house.slot(house.a, 10, 12))
    row.refresh_from_db()
    slot.refresh_from_db()
    assert row.option_until == slot.starts_at


def test_no_option_on_a_past_slot(house):
    day = datetime.date(2020, 1, 1)
    row = house.ask(house.slot(house.a, starts_at=at(8, day=day), ends_at=at(9, day=day)))
    assert row.starts_on == day  # Le dossier couvre ses créneaux.
    refused("DATE_PASSEE", options.take, row.pk, expected_version=row.version)


def test_past_midnight_stays_on_its_first_day(house):
    """RG-ESP-05."""
    after = at(3, day=DAY + datetime.timedelta(days=1))
    row = house.ask(house.slot(house.a, ends_at=after))
    assert row.slots.get().business_date == DAY
    assert (row.starts_on, row.ends_on) == (DAY, DAY)


# Matériel.


def test_equipment_is_counted_at_the_same_moment(house):
    """RG-ESP-04 : 100 chaises ; 60 de 18 h à 23 h, il en reste 40."""
    chairs = spaces.save_resource(house.pk, name="Chaises", quantity=100)

    def wants(quantity):
        return [{"resource_id": chairs.pk, "quantity": quantity}]

    first = optioned(house, house.slot(house.a, resources=wants(60)))
    row = house.ask(house.slot(house.b, resources=wants(41)))
    text = refused("RESSOURCE_INSUFFISANTE", options.take, row.pk, expected_version=row.version)
    assert "il en reste 40" in text
    optioned(house, house.slot(house.b, resources=wants(40)))
    # Le lendemain matin, tout est rentré.
    day = DAY + datetime.timedelta(days=1)
    morning = house.slot(house.a, starts_at=at(9, day=day), ends_at=at(12, day=day))
    optioned(house, {**morning, "resources": wants(100)})
    # Les deux premiers se suivent sans s'ajouter à celui du lendemain.
    refused(
        "RESSOURCE_INSUFFISANTE",
        spaces.save_resource,
        house.pk,
        resource_id=chairs.pk,
        expected_version=1,
        name="Chaises",
        quantity=99,
    )
    slot = first.slots.get()
    slots.update(slot.pk, expected_version=slot.version, **house.slot(house.a, resources=wants(5)))


# Espaces.


def test_union_holds_only_simple_spaces_of_the_place(house):
    """RG-ESP-06."""
    refused("REUNION_INCOMPLETE", house.room, "X", is_composite=True, part_ids=[house.a.pk])
    refused(
        "COMPOSITION_INVALIDE",
        house.room,
        "X",
        is_composite=True,
        part_ids=[house.a.pk, house.both.pk],
    )
    refused("COMPOSITION_INVALIDE", house.room, "X", part_ids=[house.a.pk])
    refused("CODE_EXISTANT", house.room, "a")


def test_archive_and_unavailable(house):
    refused("ELEMENT_UTILISE", spaces.set_status, house.a.pk, expected_version=1, status="archive")
    booked = optioned(house, house.slot(house.both))
    refused(
        "ELEMENT_UTILISE", spaces.set_status, house.both.pk, expected_version=1, status="archive"
    )
    bookings.lose(booked.pk, expected_version=booked.version, reason="Annulé")
    spaces.set_status(house.a.pk, expected_version=1, status="indisponible")
    row = house.ask(house.slot(house.both))
    # La réunion suit sa partie.
    refused("ESPACE_INDISPONIBLE", options.take, row.pk, expected_version=row.version)
    optioned(house, house.slot(house.b))


def test_composition_is_kept_while_slots_are_ahead(house):
    house.ask(house.slot(house.both))
    third = house.room("C")
    values = {"code": "AB", "name": "Grande salle", "part_ids": [house.a.pk, third.pk]}
    refused("ELEMENT_UTILISE", spaces.update, house.both.pk, expected_version=1, **values)


def test_internal_use_blocks_without_a_client(house):
    mine = {"space_id": house.a.pk, "starts_at": at(8), "ends_at": at(20)}
    refused("MOTIF_OBLIGATOIRE", slots.block, house.pk, kind="interne", label=" ", **mine)
    block = slots.block(house.pk, kind="travaux", label="Peinture", **mine)
    row = house.ask(house.slot(house.both))
    text = refused("ESPACE_OCCUPE", options.take, row.pk, expected_version=row.version)
    assert "Peinture" in text
    waiting = options.take(row.pk, expected_version=row.version, second_rank=True)
    slots.unblock(block.pk, expected_version=1)
    assert waiting.slots.get().is_blocking
    with pytest.raises(Slot.DoesNotExist):
        slots.unblock(waiting.slots.get().pk, expected_version=1)


# Solutions de rechange.


def free(house, start, end, **values):
    found = slots.availability(
        house.pk, starts_at=at(start), ends_at=at(end), layout="banquet", guests=80, **values
    )
    return {row["space"].code: row for row in found["spaces"]}


def test_availability_offers_another_hour_and_another_room(house):
    optioned(house, house.slot(house.a))
    rows = free(house, 17, 20)
    assert {code: row["state"] for code, row in rows.items()} == {
        "A": "occupe",
        "B": "libre",
        "AB": "occupe",
    }
    # Trois heures, 60 min de montage, 30 de démontage : avant 17 h, ou après 23 h 30.
    zone = slots.common.zone(house.pk)
    starts = [row["starts_at"].astimezone(zone) for row in rows["A"]["nearest"]]
    assert [(s.day, s.hour, s.minute) for s in starts] == [(8, 13, 30), (9, 0, 30)]
    assert free(house, 17, 20, slot_id=Slot.objects.get().pk)["A"]["state"] == "libre"
    found = slots.availability(
        house.pk, starts_at=at(9), ends_at=at(10), layout="banquet", guests=150
    )
    states = {row["space"].code: row["state"] for row in found["spaces"]}
    assert states == {"A": "trop_petit", "B": "trop_petit", "AB": "libre"}


def test_every_offered_hour_is_really_free(house):
    for start, end in ((8, 10), (12, 14), (18, 23)):
        optioned(house, house.slot(house.a, start, end))
    for row in free(house, 9, 13)["A"]["nearest"]:
        start, end = row["starts_at"], row["ends_at"]
        optioned(house, house.slot(house.a, starts_at=start, ends_at=end))
        bookings.lose(
            (last := Booking.objects.order_by("-number").first()).pk,
            expected_version=last.version,
            reason="essai",
        )


@pytest.mark.parametrize(
    ("start", "end", "expected"),
    [
        ((10, 0), (12, 0), []),
        ((7, 0), (9, 0), ["hors_horaires"]),
        ((20, 0), (23, 30), ["bruit"]),
        ((22, 0), (25, 0), ["bruit"]),
        ((20, 0), (27, 0), ["hors_horaires", "bruit"]),
        # Minuit et demi : la nuit d'avant, encore ouverte.
        ((0, 30), (1, 30), []),
    ],
)
def test_opening_hours_warn_without_refusing(house, start, end, expected):
    space = house.room(
        "T", opens_at=datetime.time(8), closes_at=datetime.time(2), quiet_from=datetime.time(23)
    )
    midnight = slots.common.aware(house.pk, at(0))
    moments = [midnight + datetime.timedelta(hours=h, minutes=m) for h, m in (start, end)]
    assert slots.warnings(space, *moments) == expected


# Dossier et module.


def test_owner_and_client_are_real(house):
    stranger = house.person("max", "serveur")
    refused("RESPONSABLE_INCONNU", house.ask, owner_id=stranger.user_id)
    walk_in = bookings.customers.walk_in(house.pk)
    real, house.client = house.client, walk_in
    refused("CLIENT_INVALIDE", house.ask)
    house.client = real


def test_dates_cannot_leave_a_slot_out(house):
    row = house.ask(house.slot(house.a))
    day = DAY + datetime.timedelta(days=2)
    refused("CRENEAU_HORS_DATES", edit, row, starts_on=day, ends_on=day)


def test_an_option_keeps_the_module_on(house):
    row = optioned(house, house.slot(house.a))
    modules.read_only(house.pk, "events")
    with pytest.raises(Refused) as error:
        modules.deactivate(house.pk, "events")
    assert row.number in str(error.value.detail)
    # En lecture seule, une option s'échoit toujours : elle ne bloque pas la sortie.
    Booking.objects.filter(pk=row.pk).update(option_until=timezone.now())
    options.follow()
    modules.deactivate(house.pk, "events")


def test_merged_client_brings_their_events(house):
    other = bookings.customers.create(
        kind="personne", first_name="Aline", last_name="Kabeya", force=True
    )
    row = house.ask()
    bookings.customers.merge(other.pk, house.client.pk)
    row.refresh_from_db()
    assert row.customer_id == other.pk
    with pytest.raises(Refused):
        bookings.customers.anonymise(other.pk)
    bookings.lose(row.pk, expected_version=row.version, reason="Reporté")
    bookings.customers.anonymise(other.pk)
    row.refresh_from_db()
    assert row.title == "Événement"


# Concurrence (17.1 : 50 réservations simultanées du même créneau).


@pytest.mark.django_db(transaction=True)
def test_fifty_simultaneous_options_on_one_room(tenants):
    tenant = tenants[0]
    ids = {"organisation_id": tenant.organisation.id, "user_id": tenant.user.id}
    with tenant_context(**ids):
        house = prepare(tenant)
        # La grande salle et ses moitiés, mélangées : une seule combinaison possible à la fois.
        rooms = [house.both if i % 2 else house.a for i in range(50)]
        asked = [house.ask(house.slot(room)).pk for room in rooms]
    results = []
    gate = threading.Barrier(10)

    def attempt(mine):
        try:
            gate.wait()
            for pk in mine:
                try:
                    with tenant_context(**ids):
                        row = Booking.objects.get(pk=pk)
                        options.take(pk, expected_version=row.version)
                    results.append("ok")
                except Refused as error:
                    results.append(error.detail.code)
        except Exception as error:  # noqa: BLE001
            results.append(repr(error))
        finally:
            connections.close_all()

    threads = [threading.Thread(target=attempt, args=(asked[i::10],)) for i in range(10)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert results.count("ok") == 1, results
    assert results.count("ESPACE_OCCUPE") == 49, results


def test_peak_does_not_add_what_follows(house):
    chairs = spaces.save_resource(house.pk, name="Chaises", quantity=10)
    wants = [{"resource_id": chairs.pk, "quantity": 6}]
    optioned(house, house.slot(house.a, 8, 10, resources=wants))
    optioned(house, house.slot(house.b, 14, 16, resources=wants))
    whole = [slots.common.aware(house.pk, at(h)) for h in (6, 20)]
    assert occupancy.peak(chairs, *whole) == 6
