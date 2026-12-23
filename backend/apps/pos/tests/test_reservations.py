"""À emporter, service en chambre et réservations de tables (4.2 et 4.7 ; lot V-L8)."""

import uuid
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from django.core import mail
from django.urls import reverse
from django.utils import timezone

from apps.core.errors_identity import PermissionRefused
from apps.core.models import AuditLog, Establishment, Notification
from apps.core.services.legal_entities import VersionConflict
from apps.pos.models import Order, TableReminder, TableReservation
from apps.pos.services import (
    clock,
    floor,
    menu,
    moves,
    orders,
    outlets,
    preparation,
    reservations,
    rooms,
)
from apps.socle.models import SalesFamily

from .test_bills import ask, boss, pay, setting, way
from .test_menu import here
from .test_orders import PLAN, add, alpha, begin, waiter  # noqa: F401 (fixture)
from .test_preparation import kitchen, person, refused, send  # noqa: F401 (fixture)
from .test_rooms import guest, till  # noqa: F401 (fixture)

pytestmark = pytest.mark.django_db
KIN = ZoneInfo("Africa/Kinshasa")
NOON = datetime(2026, 12, 23, 12, 0, tzinfo=KIN)
DAY = NOON.date()


@pytest.fixture
def noon(kitchen, monkeypatch):  # noqa: F811
    """Mercredi 23 décembre 2026, midi à Kinshasa ; `noon.at(...)` change l'heure."""
    Establishment.objects.filter(pk=kitchen.establishment.pk).update(timezone="Africa/Kinshasa")

    def at(moment):
        monkeypatch.setattr(timezone, "now", lambda: moment.astimezone(ZoneInfo("UTC")))

    kitchen.at = at
    at(NOON)
    kitchen.cash = way(kitchen, "ESP", "especes")
    return kitchen


def version(row):
    return type(row).objects.values_list("version", flat=True).get(pk=row.pk)


def takeaway(tenant, **options):
    values = {"mode": "a_emporter", "contact_name": "Awa", "due_time": "12:45", **options}
    return begin(tenant, table_id=None, covers=None, **values)


def book(tenant, **options):
    values = {"day": DAY, "time": "19:30", "covers": 2, "name": "Awa Diop", **options}
    values.setdefault("key", str(uuid.uuid4()))
    return reservations.create(outlet_id=tenant.place.pk, **values, **here(tenant))


def change(action, row, **options):
    return action(row.pk, expected_version=version(row), **options)


def seat(row, tenant, **options):
    values = {"actor": boss(tenant), "may_serve": True, **options}
    return change(reservations.seat, row, **values)


# À emporter (4.7).


def test_a_takeaway_needs_a_name_and_a_time(noon):
    refused("NOM_OBLIGATOIRE", takeaway, noon, contact_name=" ")
    refused("HEURE_OBLIGATOIRE", takeaway, noon, due_time=None)
    refused("TABLE_INCONNUE", begin, noon, mode="a_emporter", contact_name="A", due_time="12:45")
    refused("MODE_INVALIDE", begin, noon, contact_name="Awa")
    order = takeaway(noon, contact_phone="+243 1")
    assert (order.mode, order.room, orders.local_time(order)) == ("a_emporter", "", "12:45")
    assert order.due_at == NOON + timedelta(minutes=45)


def test_the_time_is_the_next_one_on_the_clock_of_the_place(noon):
    place = noon.establishment.pk
    assert clock.upcoming(place, "11:30") == NOON - timedelta(minutes=30)
    assert clock.upcoming(place, "10:30") == NOON + timedelta(hours=22, minutes=30)
    noon.at(NOON.replace(hour=23, minute=50))
    assert clock.upcoming(place, "00:15") == NOON + timedelta(hours=12, minutes=15)


def test_a_takeaway_may_carry_another_tax(noon):
    SalesFamily.objects.create(code="emporter", name="À emporter")
    menu.update_item(noon.dish.pk, expected_version=1, takeaway_family="emporter")
    away, inside = takeaway(noon), begin(noon)
    for order in (away, inside):
        add(order, boss(noon), noon.dish)
        add(order, boss(noon), noon.drink)
    assert set(away.lines.values_list("sales_family", flat=True)) == {"emporter", "restauration"}
    assert set(inside.lines.values_list("sales_family", flat=True)) == {"restauration"}
    refused(
        "COMMANDES_DIFFERENTES",
        change,
        moves.merge,
        away,
        actor=boss(noon),
        target_id=inside.pk,
    )


def test_the_list_follows_the_order_until_paid_and_handed_over(noon):
    order, late = takeaway(noon), takeaway(noon, due_time="12:15", contact_name="Max")
    begin(noon)  # Une table n'y est pas.

    def progress():
        found = orders.scheduled(noon.establishment.pk)
        return {row.contact_name: row.progress for row in found}

    assert list(progress()) == ["Max", "Awa"]  # Par heure, pas par numéro.
    add(order, boss(noon), noon.dish)
    assert progress()["Awa"] == "a_envoyer"
    refused("RIEN_A_REMETTRE", preparation.hand_over, order.pk, actor=boss(noon))
    send(order, boss(noon))
    assert progress()["Awa"] == "en_preparation"
    refused("PREPARATION_EN_COURS", preparation.hand_over, order.pk, actor=boss(noon))
    (bill,) = ask(order, noon)
    pay(bill, noon)
    assert Order.objects.get(pk=order.pk).status == "cloturee"
    preparation.ready(order.tickets.get().pk)
    assert progress()["Awa"] == "prete"  # Payée, mais encore au comptoir.
    with pytest.raises(PermissionRefused):
        preparation.hand_over(order.pk, actor=waiter())
    preparation.hand_over(order.pk, actor=boss(noon))
    assert progress() == {"Max": "a_envoyer"}
    assert order.tickets.get().status == "servi"
    orders.cancel(late.pk, actor=boss(noon), expected_version=1)
    assert progress() == {}


def test_the_details_change_but_not_the_mode(noon):
    order = takeaway(noon)
    noon.at(NOON + timedelta(hours=3))  # L'heure prévue est passée : elle ne saute pas à demain.
    done = change(orders.update, order, actor=boss(noon), contact_name="Awa D.")
    assert (done.contact_name, done.due_at) == ("Awa D.", order.due_at)
    done = change(orders.update, order, actor=boss(noon), due_time="15:30")
    assert orders.local_time(done) == "15:30"
    refused("NOM_OBLIGATOIRE", change, orders.update, order, actor=boss(noon), contact_name="")
    table = begin(noon)
    refused("MODE_INVALIDE", change, orders.update, table, actor=boss(noon), room="102")


# Service en chambre (4.7).


@pytest.fixture
def alone(noon, monkeypatch):
    """Un restaurant sans hôtel."""
    monkeypatch.setattr(rooms, "hotel", lambda establishment_id: None)
    return noon


def test_room_service_needs_a_hotel_or_its_own_place(alone):
    noon = alone
    options = {"table_id": None, "covers": None, "mode": "en_chambre", "due_time": "12:30"}
    refused("SERVICE_EN_CHAMBRE_ABSENT", begin, noon, room="12", **options)
    outlets.update(noon.place.pk, expected_version=2, kind="service_en_chambre")
    refused("CHAMBRE_OBLIGATOIRE", begin, noon, **options)
    order = begin(noon, room="12", **options)
    assert (order.room, orders.place(order)) == ("12", "Chambre 12")


def test_the_room_exists_in_the_hotel(guest):  # noqa: F811
    options = {"table_id": None, "covers": None, "mode": "en_chambre", "due_time": "12:30"}
    refused("CHAMBRE_INCONNUE", begin, guest, room="999", **options)
    assert begin(guest, room=" 101 ", **options).room == "101"


def test_the_tray_adds_itself_when_it_can(alone):
    noon = alone
    tray = menu.create_item(
        name="Plateau", category_id=noon.dish.category_id, price=2, prepared=False, **here(noon)
    )
    place = noon.place.pk
    open_price = menu.create_item(
        name="Divers", category_id=noon.dish.category_id, open_price=True, **here(noon)
    )
    edit = outlets.update
    refused("SUPPLEMENT_INVALIDE", edit, place, expected_version=2, tray_item_id=open_price.pk)
    edit(place, expected_version=2, kind="service_en_chambre", tray_item_id=tray.pk)
    refused("ELEMENT_UTILISE", menu.set_item_archived, tray.pk, True)
    options = {"table_id": None, "covers": None, "mode": "en_chambre", "due_time": "12:30"}
    order = begin(noon, room="12", **options)
    assert [(line.name, line.quantity) for line in order.lines.all()] == [("Plateau", 1)]
    assert not takeaway(noon).lines.exists()
    menu.set_availability(tray.pk, sold_out=True)
    assert not begin(noon, room="13", **options).lines.exists()


# Réservations de tables (4.2).


def test_a_booking_warns_and_a_manager_may_insist(noon):
    first = book(noon, table_id=noon.table.pk, covers=4)
    assert (first.ends_at - first.starts_at, first.forced) == (timedelta(hours=2), False)
    refused("TABLE_RESERVEE", book, noon, table_id=noon.table.pk, time="21:00")
    refused("TABLE_TROP_PETITE", book, noon, table_id=noon.table.pk, time="12:30", covers=5)
    with pytest.raises(PermissionRefused):
        book(noon, table_id=noon.table.pk, time="21:00", force=True)
    second = book(noon, table_id=noon.table.pk, time="21:00", force=True, may_override=True)
    assert second.forced
    # Juste après, sans table, ou une fois l'autre annulée : rien à redire.
    assert not book(noon, table_id=noon.table.pk, time="17:30").forced
    book(noon, time="21:00", covers=30)
    change(reservations.cancel, first, reason="Empêchement")
    assert not change(reservations.update, second, time="20:00").forced
    refused("RESERVATION_FERMEE", change, reservations.update, first, covers=3)
    refused("HEURE_PASSEE", book, noon, time="11:00")
    refused("NOM_OBLIGATOIRE", book, noon, name=" ")
    refused("TABLE_INCONNUE", book, noon, table_id=uuid.uuid4())
    entry = AuditLog.objects.filter(action="table_reservation.create").first()
    assert "Awa" not in str(entry.after)


def test_the_same_booking_sent_twice_counts_once(noon):
    assert book(noon, key="k").pk == book(noon, key="k").pk
    assert TableReservation.objects.count() == 1


def test_a_known_customer_fills_the_form(noon):
    row = book(noon, customer_id=noon.customer.pk, name="")
    assert (row.name, row.email) == (noon.customer.display_name, "client@alpha.test")
    assert reservations.anonymisation_blockers(noon.customer) == ["table réservée"]
    change(reservations.cancel, row)
    assert reservations.anonymisation_blockers(noon.customer) == []
    reservations.anonymised(noon.customer)
    row.refresh_from_db()
    assert (row.name, row.phone, row.email) == ("Client anonymisé", "", "")


def test_the_plan_shows_the_table_when_the_time_comes(noon):
    book(noon, table_id=noon.table.pk)
    assert reservations.announced(noon.place) == []
    noon.at(NOON.replace(hour=19, minute=1))
    assert [row.name for row in reservations.announced(noon.place)] == ["Awa Diop"]
    noon.at(NOON.replace(hour=20))  # En retard : la table reste promise.
    assert reservations.announced(noon.place)
    noon.at(NOON.replace(hour=22))
    assert reservations.announced(noon.place) == []


def test_seating_opens_the_order(noon):
    row = book(noon, covers=3)
    refused("TABLE_OBLIGATOIRE", seat, row, noon)
    done = seat(row, noon, table_id=noon.table.pk)
    assert (done.status, done.table_id) == ("installee", noon.table.pk)
    assert (done.order.covers, done.order.table_id) == (3, noon.table.pk)
    refused("RESERVATION_FERMEE", seat, row, noon)
    # Ouverte par erreur : les clients sont de nouveau attendus.
    orders.cancel(done.order_id, actor=boss(noon), expected_version=1)
    row.refresh_from_db()
    assert (row.status, row.order_id) == ("a_venir", None)
    again = seat(row, noon)
    assert again.order_id != done.order_id
    other = book(noon, table_id=noon.table.pk, time="13:00")
    refused("TABLE_OCCUPEE", seat, other, noon)


def test_the_front_desk_gives_the_table_to_a_waiter(noon):
    lea = person(noon, "Léa", "serveur")
    row = book(noon, table_id=noon.table.pk)
    refused("SERVEUR_A_CHOISIR", seat, row, noon, may_serve=False)
    refused("SERVEUR_INCONNU", seat, row, noon, server_id=uuid.uuid4())
    done = seat(row, noon, may_serve=False, server_id=lea.user.pk)
    assert done.order.server_id == lea.user.pk
    received = Notification.objects.filter(membership=lea.membership, kind="order.received")
    assert received.count() == 1


def test_a_no_show_waits_for_the_time(noon):
    row = book(noon)
    refused("TROP_TOT", change, reservations.no_show, row)
    noon.at(NOON.replace(hour=20))
    with pytest.raises(VersionConflict):
        reservations.no_show(row.pk, expected_version=9)
    assert change(reservations.no_show, row).status == "non_venue"


def test_the_calendar_counts_what_is_expected(noon):
    book(noon, time="23:45", covers=2)  # 22 h 45 à Greenwich : encore le 23.
    book(noon, day=DAY + timedelta(days=1), time="00:15", covers=4)
    change(reservations.cancel, book(noon, covers=9))
    rows = reservations.calendar(noon.establishment.pk, DAY, DAY + timedelta(days=6))
    assert [(row["day"], row["count"], row["covers"]) for row in rows] == [
        (DAY, 1, 2),
        (DAY + timedelta(days=1), 1, 4),
    ]
    assert len(reservations.of_day(noon.establishment.pk, DAY)) == 2
    refused(
        "PERIODE_INVALIDE",
        reservations.calendar,
        noon.establishment.pk,
        DAY,
        DAY - timedelta(days=1),
    )


def test_an_expected_table_stays_on_the_plan(noon):
    book(noon, table_id=noon.table.pk)
    empty = [{"name": "Terrasse", "tables": []}]
    refused("TABLE_RESERVEE", floor.save, noon.place.pk, expected_version=2, areas=empty)
    refused("ELEMENT_UTILISE", outlets.set_archived, noon.place.pk, True)


# Rappel (4.2).


def test_one_reminder_per_announced_time(noon):
    TableReservation.objects.all().delete()
    row = book(noon, email="awa@x.test")
    book(noon, time="13:00", email="tout@suite.test")  # Prise à l'instant : pas de rappel.
    book(noon)  # Sans adresse.
    TableReservation.objects.filter(pk=row.pk).update(created_at=NOON - timedelta(days=1))
    assert reservations.remind() == 0
    noon.at(NOON.replace(hour=16, minute=31))
    assert (reservations.remind(), reservations.remind()) == (1, 0)
    (message,) = mail.outbox
    assert message.to == ["awa@x.test"]
    assert "23/12/2026 à 19:30" in message.body
    # Repoussée au lendemain : un nouveau rappel, à la nouvelle heure.
    change(reservations.update, row, day=DAY + timedelta(days=1))
    assert reservations.remind() == 0
    noon.at(NOON.replace(hour=17) + timedelta(days=1))
    assert reservations.remind() == 1
    assert TableReminder.objects.filter(reservation=row).count() == 2


def test_no_reminder_when_cancelled_or_switched_off(noon):
    row = book(noon, email="awa@x.test")
    TableReservation.objects.update(created_at=NOON - timedelta(days=1))
    noon.at(NOON.replace(hour=17))
    setting(noon, "pos.reservation_reminder_hours", 0)
    assert reservations.remind() == 0 and not TableReminder.objects.exists()
    setting(noon, "pos.reservation_reminder_hours", 3)
    reservations._queue_reminders(noon.establishment.pk)
    change(reservations.cancel, row)
    assert reservations.remind() == 0
    assert TableReminder.objects.get().status == "echec" and not mail.outbox


# Routes et droits.


def test_through_the_api(client, noon):
    desk = person(noon, "Accueil", "receptionniste")
    lea = person(noon, "Léa", "serveur")
    noon.at(NOON)

    def call(who, method, name, body=None, pk=None, query=""):
        client.force_login(who.user)
        headers = {
            "X-Organisation-Id": str(noon.organisation.id),
            "X-Establishment-Id": str(noon.establishment.pk),
            "Idempotency-Key": str(uuid.uuid4()),
        }
        url = reverse(name, args=[pk] if pk else []) + query
        return getattr(client, method)(url, body, content_type="application/json", headers=headers)

    body = {
        "outlet_id": str(noon.place.pk),
        "table_id": str(noon.table.pk),
        "day": "2026-12-23",
        "time": "12:20",
        "covers": 2,
        "name": "Awa",
        "phone": "+243 81",
    }
    assert call(lea, "post", "pos-reservation-list", body).status_code == 403
    made = call(desk, "post", "pos-reservation-list", body)
    assert made.status_code == 201, made.content
    assert (made.json()["time"], made.json()["end_time"]) == ("12:20", "14:20")
    again = call(desk, "post", "pos-reservation-list", {**body, "force": True})
    assert again.status_code == 403
    listed = call(desk, "get", "pos-reservation-list", query="?day=2026-12-23").json()
    assert [row["name"] for row in listed] == ["Awa"]
    found = call(
        desk, "get", "pos-reservation-calendar", query="?from=2026-12-21&to=2026-12-27"
    ).json()
    assert found == [{"day": "2026-12-23", "count": 1, "covers": 2}]
    setup = call(desk, "get", "pos-reservation-setup").json()
    assert (setup["may_serve"], setup["may_override"], setup["today"]) == (
        False,
        False,
        "2026-12-23",
    )
    assert {row["name"] for row in setup["servers"]} >= {"Léa N"}
    pk = made.json()["id"]
    assert call(desk, "post", "pos-reservation-seat", {"version": 1}, pk).status_code == 409
    # Le serveur voit la réservation sur le plan et installe lui-même les clients.
    service = call(lea, "get", "pos-service", pk=noon.place.pk).json()
    assert [(r["name"], r["time"]) for r in service["reservations"]] == [("Awa", "12:20")]
    assert service["now"] == "12:00"
    assert service["room_service"] is True  # L'hôtel est ici même.
    done = call(lea, "post", "pos-reservation-seat", {"version": 1}, pk)
    assert done.status_code == 200, done.content
    assert done.json()["status"] == "installee"

    cook = person(noon, "Chef", "cuisine")
    assert call(cook, "post", "pos-reservation-seat", {"version": 1}, pk).status_code == 403
    order = call(
        lea,
        "post",
        "pos-order-list",
        {
            "outlet_id": str(noon.place.pk),
            "mode": "a_emporter",
            "contact_name": "Max",
            "contact_phone": "+243 99",
            "due_time": "12:50",
        },
    )
    assert order.status_code == 201, order.content
    assert (order.json()["due_day"], order.json()["due_time"]) == ("2026-12-23", "12:50")
    other = person(noon, "Paul", "serveur")
    (row,) = call(other, "get", "pos-scheduled-orders").json()["orders"]
    assert (row["contact_name"], row["contact_phone"], row["accessible"]) == ("Max", "", False)
    (row,) = call(lea, "get", "pos-scheduled-orders").json()["orders"]
    assert row["contact_phone"] == "+243 99"
