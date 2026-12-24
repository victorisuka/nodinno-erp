"""Disponibilité et réservations (spécifications du PMS, sections 5 et 6, lot P-L3)."""

import datetime
import threading
import uuid
from decimal import Decimal

import pytest
from django.db import DatabaseError, connections, transaction
from django.utils import timezone

from apps.core.context import tenant_context
from apps.core.errors_identity import Refused
from apps.core.models import Establishment
from apps.core.services import parameters, rights
from apps.pms.models import BookingSource, RatePlan, Reservation
from apps.pms.services import availability, reservations, rooms, tariffs
from apps.socle.models import Invoice
from apps.socle.services import invoices, payments

pytestmark = pytest.mark.django_db
D = Decimal
DAY = datetime.timedelta(days=1)


def prepare(tenant, room_count=1):
    """Un type double, `room_count` chambres, le plan RO à 80 dès aujourd'hui."""
    eid = tenant.establishment.pk
    room_type = rooms.create_type(establishment_id=eid, code="DBL", name="Double", max_adults=2)
    created = [
        rooms.create_room(establishment_id=eid, number=str(101 + i), room_type_id=room_type.pk)
        for i in range(room_count)
    ]
    plan = RatePlan.objects.get(establishment_id=eid, code="RO")
    start = rooms.today(eid)
    tariffs.set_rate(
        establishment_id=eid, plan_id=plan.pk, room_type_id=room_type.pk, price=80, valid_from=start
    )
    return {
        "tenant": tenant,
        "eid": eid,
        "type": room_type,
        "rooms": created,
        "plan": plan,
        "start": start,
        "source": BookingSource.objects.get(code="COMPTOIR"),
    }


@pytest.fixture
def alpha(tenants):
    tenant = tenants[0]
    with tenant_context(organisation_id=tenant.organisation.id, user_id=tenant.user.id):
        yield tenant


@pytest.fixture
def h(alpha):
    return prepare(alpha)


def book(h, offset=5, nights=2, key=None, **options):
    arrival = h["start"] + offset * DAY
    reservation, _ = reservations.create(
        establishment_id=h["eid"],
        customer_id=h["tenant"].customer.pk,
        room_type_id=h["type"].pk,
        plan_id=h["plan"].pk,
        source_id=options.pop("source_id", h["source"].pk),
        arrival=arrival,
        departure=arrival + nights * DAY,
        adults=options.pop("adults", 2),
        idempotency_key=key or str(uuid.uuid4()),
        **options,
    )
    return reservation


def refused(expected, call, *args, **kwargs):
    with pytest.raises(Refused) as error:
        call(*args, **kwargs)
    assert error.value.detail.code == expected
    return error.value


def held(h):
    return rights.for_membership(h["tenant"].membership.pk)


# Création (6.1) et prix copié (P6).


def test_create_copies_the_price_per_night(h):
    reservation = book(h)
    assert reservation.number.startswith("RES-") and reservation.status == "confirmee"
    assert [n.total for n in reservation.nights.order_by("date")] == [D("92.80"), D("92.80")]
    assert (reservation.total_ht, reservation.total) == (D(160), D("185.60"))
    assert reservation.policy["penalty_kind"] == "nuits"


def test_same_key_same_reservation(h):
    first = book(h, key="clic")
    assert book(h, key="clic").pk == first.pk
    assert Reservation.objects.count() == 1


def test_a_grid_change_never_touches_a_reservation(h):
    reservation = book(h)
    rate = tariffs.set_rate(
        establishment_id=h["eid"],
        plan_id=h["plan"].pk,
        room_type_id=h["type"].pk,
        price=100,
        valid_from=h["start"] + DAY,
    )
    assert rate.impact == [reservation.number]
    reservation.refresh_from_db()
    assert reservation.total == D("185.60")


def test_source_is_required_with_its_details(h):
    agency = BookingSource.objects.get(code="AGENCE")
    with pytest.raises(Refused) as error:
        reservations.create(
            establishment_id=h["eid"],
            customer_id=h["tenant"].customer.pk,
            room_type_id=h["type"].pk,
            plan_id=h["plan"].pk,
            source_id=agency.pk,
            arrival=h["start"] + DAY,
            departure=h["start"] + 2 * DAY,
            adults=1,
            idempotency_key="k",
        )
    assert error.value.detail.code == "APPORTEUR_OBLIGATOIRE"


# Disponibilité et sur-réservation (5.4, RG-DIS-02, RG-DIS-03).


def test_the_last_room_is_sold_once(h):
    book(h, offset=5, nights=3)
    error = refused("COMPLET", book, h, offset=6, nights=1)
    assert f"{h['start'] + 6 * DAY:%d/%m/%Y}" in str(error.detail)
    # Un départ le jour J ne bloque pas une arrivée le jour J.
    assert book(h, offset=8, nights=1).status == "confirmee"
    assert book(h, offset=3, nights=2).status == "confirmee"


def test_a_room_is_never_assigned_twice(h):
    room = h["rooms"][0]
    book(h, room_id=room.pk)
    h2 = {**h}
    rooms.create_room(establishment_id=h["eid"], number="102", room_type_id=h["type"].pk)
    refused("CHAMBRE_INDISPONIBLE", book, h2, offset=6, room_id=room.pk)
    other = book(h2, offset=6)
    with pytest.raises(DatabaseError), transaction.atomic():
        Reservation.objects.filter(pk=other.pk).update(room=room)


def test_out_of_service_rooms_leave_the_sale(h):
    room = h["rooms"][0]
    rooms.block(
        room.pk, reason="Fuite", start_date=h["start"] + 5 * DAY, end_date=h["start"] + 6 * DAY
    )
    refused("COMPLET", book, h, offset=5, nights=1)
    reservation = book(h, offset=10, room_id=room.pk)
    refused(
        "RESERVATIONS_EN_CONFLIT",
        rooms.block,
        room.pk,
        reason="Peinture",
        start_date=h["start"] + 9 * DAY,
    )
    refused("CHAMBRE_UTILISEE", rooms.set_room_archived, room.pk, True)
    assert availability.occupying().filter(pk=reservation.pk).exists()


def test_controlled_overbooking(h):
    book(h, offset=5)
    establishment = Establishment.objects.get(pk=h["eid"])
    parameters.update(
        "etablissement", values={"pms.overbooking_rooms": 1}, establishment=establishment
    )
    refused("COMPLET", book, h, offset=5)  # Sans la permission.
    extra = book(h, offset=5, may_overbook=True)
    assert extra.overbooked and extra.room_id is None
    refused("COMPLET", book, h, offset=5, may_overbook=True)  # Au-delà du plafond.


# Options (6.5, RG-DIS-05).


def test_an_expired_option_frees_its_nights_at_once(h, monkeypatch):
    option = book(h, option_expires_at=timezone.now() + datetime.timedelta(hours=2))
    assert option.status == "option"
    refused("COMPLET", book, h)
    moved = timezone.now() + datetime.timedelta(hours=3)
    monkeypatch.setattr(timezone, "now", lambda: moved)
    assert book(h).status == "confirmee"  # Avant même que la tâche passe.
    assert reservations.expire_options() == 1
    option.refresh_from_db()
    assert (option.status, option.cancel_reason) == ("annulee", "Option échue")


def test_confirm_an_option(h):
    option = book(h, option_expires_at=timezone.now() + DAY)
    confirmed = reservations.confirm(option.pk)
    assert (confirmed.status, confirmed.policy["plan"]) == ("confirmee", "RO")
    refused("SUPPRESSION_IMPOSSIBLE", reservations.delete_option, confirmed.pk)


def test_only_an_option_is_deleted(h):
    option = book(h, option_expires_at=timezone.now() + DAY)
    reservations.delete_option(option.pk)
    assert not Reservation.objects.filter(pk=option.pk).exists()


# Restrictions (RG-TAR-05).


def test_restriction_needs_a_manager_s_override(h):
    tariffs.add_restriction(
        establishment_id=h["eid"],
        start_date=h["start"] + 5 * DAY,
        end_date=h["start"] + 5 * DAY,
        min_stay=3,
    )
    refused("RESTRICTION_VIOLEE", book, h)
    refused("RESTRICTION_VIOLEE", book, h, may_override=True)  # Sans motif.
    reservation = book(h, may_override=True, override_reason="Client fidèle")
    assert reservation.override_reason == "Client fidèle"


# Modification (6.3).


def test_extending_keeps_the_old_price_of_old_nights(h):
    reservation = book(h)
    tariffs.set_rate(
        establishment_id=h["eid"],
        plan_id=h["plan"].pk,
        room_type_id=h["type"].pk,
        price=100,
        valid_from=h["start"] + DAY,
    )
    preview = reservations.modify(
        reservation.pk,
        expected_version=1,
        departure=reservation.departure + DAY,
        preview=True,
    )
    assert (preview["old_total"], preview["new_total"]) == (D("185.60"), D("301.60"))
    reservation.refresh_from_db()
    assert reservation.departure == h["start"] + 7 * DAY  # L'aperçu n'a rien changé.
    reservations.modify(reservation.pk, expected_version=1, departure=reservation.departure + DAY)
    reservation.refresh_from_db()
    assert [n.total for n in reservation.nights.order_by("date")] == [
        D("92.80"),
        D("92.80"),
        D("116.00"),
    ]


# Annulation et non-présentation (6.6, 6.7).


def test_free_cancellation_before_the_deadline(h):
    reservation = book(h)
    cancelled = reservations.cancel(reservation.pk, reason="Changement de plans", held=held(h))
    assert (cancelled.status, cancelled.penalty) == ("annulee", D(0))
    assert book(h).status == "confirmee"  # Les nuits sont libérées.


def test_late_cancellation_bills_the_penalty_and_uses_the_deposit(h, monkeypatch):
    reservation = book(h, offset=2)
    payments.record(
        establishment_id=h["eid"],
        customer_id=h["tenant"].customer.pk,
        method_id=h["tenant"].payment_method.pk,
        amount=50,
        idempotency_key="acompte",
        origin_type=reservations.DEPOSIT_ORIGIN,
        origin_id=str(reservation.pk),
    )
    assert reservations.deposit_paid(reservation) == D(50)
    late = reservations.deadline(reservation) + datetime.timedelta(minutes=5)
    monkeypatch.setattr(timezone, "now", lambda: late)
    refused(
        "DEROGATION_REFUSEE",
        reservations.cancel,
        reservation.pk,
        reason="x",
        held=held(h),
        waive=True,
    )
    cancelled = reservations.cancel(reservation.pk, reason="Imprévu", held=held(h))
    assert cancelled.penalty == D(80)  # Une nuit hors taxe, règle du plan.
    invoice = Invoice.objects.get(pk=cancelled.penalty_invoice_id)
    assert (invoice.total, invoice.status) == (D("92.80"), "partiellement_reglee")
    assert payments.balance_due(invoice) == D("42.80")


@pytest.mark.parametrize(("language", "ending"), [("", ""), ("en", " / Cancellation fee")])
def test_penalty_label_follows_the_payer_language(h, monkeypatch, language, ending):
    customer = h["tenant"].customer
    type(customer).objects.filter(pk=customer.pk).update(language=language)
    seen = {}
    draft = invoices.create_draft
    monkeypatch.setattr(
        invoices, "create_draft", lambda **values: seen.update(values) or draft(**values)
    )
    reservation = book(h)
    reservations._charge_penalty(reservation, D(10), held(h), reservations.CANCELLATION_FEE)
    assert seen["lines"][0]["label"] == f"Pénalité d'annulation {reservation.number}{ending}"


def test_no_show_on_the_arrival_day(h, monkeypatch):
    reservation = book(h, offset=1)
    refused("NON_PRESENTEE_IMPOSSIBLE", reservations.no_show, reservation.pk, held=held(h))
    monkeypatch.setattr(rooms, "today", lambda establishment_id: h["start"] + DAY)
    monkeypatch.setattr(timezone, "now", lambda: reservations.deadline(reservation) + DAY)
    shown = reservations.no_show(reservation.pk, held=held(h), waive=True, may_waive=True)
    assert (shown.status, shown.penalty) == ("non_presentee", D(0))


# Concurrence (16.4 : 20 réservations simultanées du dernier type libre).


@pytest.mark.django_db(transaction=True)
def test_twenty_simultaneous_bookings_of_the_last_room(tenants):
    tenant = tenants[0]
    with tenant_context(organisation_id=tenant.organisation.id, user_id=tenant.user.id):
        h = prepare(tenant)
    barrier = threading.Barrier(20)
    outcomes = []

    def attempt(index):
        try:
            barrier.wait()
            with tenant_context(organisation_id=tenant.organisation.id, user_id=tenant.user.id):
                book(h, key=f"simultane-{index}")
                outcomes.append("ok")
        except Refused as error:
            outcomes.append(error.detail.code)
        except Exception as error:  # noqa: BLE001
            outcomes.append(type(error).__name__)
        finally:
            connections.close_all()

    threads = [threading.Thread(target=attempt, args=(i,)) for i in range(20)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert outcomes.count("ok") == 1
    assert outcomes.count("COMPLET") == 19


# Par l'API.


def test_api_search_and_book(client, h):
    tenant = h["tenant"]
    client.force_login(tenant.user)
    headers = {
        "X-Organisation-Id": str(tenant.organisation.id),
        "X-Establishment-Id": str(tenant.establishment.pk),
    }
    arrival = h["start"] + 5 * DAY
    found = client.get(
        f"/api/v1/pms/availability?arrival={arrival}&departure={arrival + 2 * DAY}&adults=2",
        headers=headers,
    ).json()
    assert (found[0]["free"], found[0]["offers"][0]["total"]) == (1, "185.60")
    body = {
        "customer_id": str(tenant.customer.pk),
        "room_type_id": str(h["type"].pk),
        "plan_id": str(h["plan"].pk),
        "source_id": str(h["source"].pk),
        "arrival": str(arrival),
        "departure": str(arrival + 2 * DAY),
        "adults": 2,
    }
    created = client.post(
        "/api/v1/pms/reservations",
        body,
        content_type="application/json",
        headers={**headers, "Idempotency-Key": "api-1"},
    )
    assert created.status_code == 201, created.content
    again = client.post(
        "/api/v1/pms/reservations",
        body,
        content_type="application/json",
        headers={**headers, "Idempotency-Key": "api-1"},
    )
    assert (again.status_code, again.json()["id"]) == (200, created.json()["id"])


def test_expected_income_is_what_remains_to_pay(h):
    """Pour la prévision de trésorerie : les options et les séjours passés n'y sont pas."""
    reservation = book(h)
    start, end = h["start"], h["start"] + 30 * DAY
    assert reservations.expected_income(h["eid"], start, end) == [
        (reservation.arrival, reservation.currency, reservation.total)
    ]
    assert reservations.expected_income(h["eid"], start, start) == []
