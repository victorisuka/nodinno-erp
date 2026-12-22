"""Agences, comptes société, groupes, liste d'attente (sections 6.8, 6.9 et 9 ; P-L9)."""

import datetime
from decimal import Decimal

import pytest
from django.db import DatabaseError, transaction
from django.utils import timezone

from apps.core.context import tenant_context
from apps.core.models import AuditLog, DomainEvent, EventDelivery, Notification
from apps.pms.models import (
    BookingSource,
    Commission,
    Reservation,
    ReservationGroup,
    WaitlistEntry,
)
from apps.pms.services import (
    agencies,
    closing,
    credit,
    folios,
    groups,
    reservations,
    rooms,
    stays,
    waitlist,
)
from apps.socle.services import customers, invoices, payments

from .test_reservations import book, held, prepare, refused

pytestmark = pytest.mark.django_db
D = Decimal
DAY = datetime.timedelta(days=1)


@pytest.fixture
def alpha(tenants):
    tenant = tenants[0]
    with tenant_context(organisation_id=tenant.organisation.id, user_id=tenant.user.id):
        customers.update_sensitive(
            tenant.customer.pk, documents=[{"doc_type": "passeport", "number": "OP-0009"}]
        )
        yield tenant


@pytest.fixture
def h(alpha):
    return prepare(alpha, room_count=4)


@pytest.fixture
def agency(h):
    customer = customers.create(kind="societe", category="agence", company_name="Congo Voyages")
    return agencies.save_agency(customer_id=customer.pk, commission_percent=10)


def source(code):
    return BookingSource.objects.get(code=code)


def from_agency(h, agency, **options):
    return book(h, source_id=source("AGENCE").pk, agent_id=agency.customer_id, **options)


def later(monkeypatch, h, days):
    day = h["start"] + days * DAY
    monkeypatch.setattr(rooms, "today", lambda establishment_id: day)
    monkeypatch.setattr(stays, "local_date", lambda establishment: day)


def leave(h, reservation):
    return stays.check_out(
        reservation.pk, held=held(h), allow_unpaid=True, may_allow=True, reason="Essai"
    )


def stayed(h, agency, monkeypatch, nights=2):
    """Un séjour d'agence terminé, avec un parking qui n'est pas de l'hébergement."""
    reservation = from_agency(h, agency, offset=0, nights=nights)
    stays.check_in(reservation.pk, room_id=h["rooms"][0].pk)
    folios.post_service(
        reservation.pk, label="Parking", quantity=1, unit_price=20, family="services"
    )
    later(monkeypatch, h, nights)
    leave(h, reservation)
    return reservation


# Agences et commissions (9.1, 9.4).


def test_commission_is_due_on_the_invoiced_room_price(h, agency, monkeypatch):
    reservation = stayed(h, agency, monkeypatch)
    row = Commission.objects.get(reservation=reservation)
    # Deux nuits à 80 hors taxe ; ni la TVA ni le parking.
    assert (row.base, row.percent, row.amount, row.status) == (D(160), D(10), D(16), "a_payer")
    assert agencies.sync(reservation) == row  # Rejouable sans effet.
    assert Commission.objects.count() == 1


def test_the_most_precise_rate_wins(h, agency, monkeypatch):
    agencies.save_agency(
        customer_id=agency.customer_id,
        commission_percent=10,
        rates=[
            {"plan_id": h["plan"].pk, "percent": 12},
            {"plan_id": h["plan"].pk, "room_type_id": h["type"].pk, "percent": 15},
        ],
    )
    stayed(h, agency, monkeypatch)
    assert Commission.objects.get().amount == D(24)
    with pytest.raises(DatabaseError), transaction.atomic():
        agency.rates.create(plan=h["plan"], room_type=h["type"], percent=5)


def test_only_an_agency_customer_is_accepted(h):
    refused(
        "CLIENT_PAS_AGENCE",
        agencies.save_agency,
        customer_id=h["tenant"].customer.pk,
        commission_percent=10,
    )


def credit_note(invoice, label):
    line = invoice.lines.filter(label__startswith=label).first()
    note = invoices.credit(
        invoice.pk, reason="Geste", lines=[{"line_id": line.pk, "quantity": line.quantity}]
    )
    event = DomainEvent.objects.filter(kind="credit_note.issued").latest("occurred_at")
    assert EventDelivery.objects.filter(event=event, reader="pms-commissions").exists()
    agencies.on_credit_note(event)
    agencies.on_credit_note(event)  # Livré deux fois : un seul effet.
    return note


def test_a_credit_note_lowers_a_due_commission(h, agency, monkeypatch):
    reservation = stayed(h, agency, monkeypatch)
    credit_note(reservation.stay.folios.get().invoice, "Nuitée")
    row = Commission.objects.get()
    assert (row.amount, row.status) == (D(8), "a_payer")


def test_a_paid_commission_is_frozen_and_adjusted(h, agency, monkeypatch):
    reservation = stayed(h, agency, monkeypatch)
    row = Commission.objects.get()
    agencies.settle([row.pk], settlement="versement", reference="VIR-1")
    refused("COMMISSION_FERMEE", agencies.settle, [row.pk], settlement="versement")
    refused("COMMISSION_FERMEE", agencies.cancel, row.pk, reason="Erreur")
    with pytest.raises(DatabaseError), transaction.atomic():
        Commission.objects.filter(pk=row.pk).update(amount=1)
    credit_note(reservation.stay.folios.get().invoice, "Nuitée")
    adjustment = Commission.objects.get(kind="ajustement")
    assert (adjustment.amount, adjustment.status) == (D(-8), "a_payer")


def test_a_cancelled_commission_does_not_come_back(h, agency, monkeypatch):
    reservation = stayed(h, agency, monkeypatch)
    agencies.cancel(Commission.objects.get().pk, reason="Client direct")
    credit_note(reservation.stay.folios.get().invoice, "Nuitée")
    assert Commission.objects.get().status == "annulee"


@pytest.mark.parametrize(("on_penalty", "expected"), [(False, []), (True, [D(8)])])
def test_commission_on_a_penalty_follows_the_agency(h, agency, on_penalty, expected):
    agencies.save_agency(
        customer_id=agency.customer_id, commission_percent=10, on_penalty=on_penalty
    )
    reservation = from_agency(h, agency, offset=0)
    reservations.no_show(reservation.pk, held=held(h))
    assert [c.amount for c in Commission.objects.all()] == expected


def test_report_by_source(h, agency, monkeypatch):
    book(h, offset=0)
    lost = book(h, offset=1)
    reservations.cancel(lost.pk, reason="x", held=held(h), waive=True, may_waive=True)
    stayed(h, agency, monkeypatch)
    rows = {r["source"]: r for r in agencies.by_source(h["eid"], h["start"], h["start"] + 2 * DAY)}
    sold = rows[source("AGENCE").name]
    assert (sold["agent"], sold["nights"], sold["revenue"]) == ("Congo Voyages", 2, D(160))
    assert (sold["commission_due"], sold["commission_paid"]) == (D(16), D(0))
    direct = rows[source("COMPTOIR").name]
    assert (direct["reservations"], direct["cancelled"], direct["nights"]) == (2, 1, 0)


# Compte société (9.2, RG-AGE-05, RG-FOL-07).


def company(limit):
    return customers.create(
        kind="societe", category="societe", company_name="Mines du Sud", credit_limit=limit
    )


def from_company(h, customer, **options):
    return book(h, source_id=source("SOCIETE").pk, agent_id=customer.pk, **options)


def test_booking_over_the_limit_needs_a_manager(h):
    mines = company(100)
    error = refused("PLAFOND_DEPASSE", from_company, h, mines)
    assert "Mines du Sud" in str(error.detail)
    assert not Reservation.objects.exists()  # Rien n'est resté.
    refused("ACCORD_CREDIT_REFUSE", from_company, h, mines, accept_over_limit=True)
    refused("ACCORD_CREDIT_REFUSE", from_company, h, mines, accept_over_limit=True, may_exceed=True)
    agreed = from_company(
        h, mines, accept_over_limit=True, may_exceed=True, override_reason="Accord du DG"
    )
    assert agreed.status == "confirmee"


def test_company_folio_is_invoiced_and_left_due(h, monkeypatch):
    mines = company(1000)
    reservation = from_company(h, mines, offset=0, nights=2)
    stays.check_in(reservation.pk, room_id=h["rooms"][0].pk)
    folios.open_folio(reservation.stay, payer_id=mines.pk, routes=["nuitee"])
    later(monkeypatch, h, 2)
    stays.check_out(reservation.pk, held=held(h))  # Sans encaisser ni dérogation.
    invoice = reservation.stay.folios.get(payer=mines).invoice
    assert payments.balance_due(invoice) == D("185.60") and invoice.due_date
    state = credit.situation(mines)
    assert (state["exposure"], state["available"]) == (D("185.60"), D("814.40"))
    assert not any("non soldé" in w for w in closing.checks(h["eid"])["warnings"])


def test_a_started_stay_goes_on_but_manual_charges_ask(h, monkeypatch):
    mines = company(200)
    reservation = from_company(h, mines, offset=0, nights=2)
    stays.check_in(reservation.pk, room_id=h["rooms"][0].pk)
    folio = folios.open_folio(reservation.stay, payer_id=mines.pk, routes=["nuitee", "service"])
    parking = {"label": "Navette", "quantity": 1, "unit_price": 50, "family": "services"}
    folios.post_service(reservation.pk, **parking)
    customers.update(mines.pk, expected_version=mines.version, credit_limit=D(100))
    refused("PLAFOND_DEPASSE", folios.post_service, reservation.pk, **parking)
    assert folio.charges.count() == 1
    later(monkeypatch, h, 1)
    folios.post_due_nights(reservation.pk)  # Une nuitée ne se bloque jamais.
    assert any("Mines du Sud" in w for w in closing.checks(h["eid"])["warnings"])
    later(monkeypatch, h, 2)
    refused("SOLDE_NON_NUL", stays.check_out, reservation.pk, held=held(h))
    leave(h, reservation)


# Groupes (6.8, RG-RES-07).


def make_group(h, count=3, key="groupe", offset=0, **options):
    leader = options.pop("leader_id", h["tenant"].customer.pk)
    return groups.create(
        establishment_id=h["eid"],
        name="Mission OMS",
        leader_id=leader,
        source_id=options.pop("source_id", h["source"].pk),
        arrival=h["start"] + offset * DAY,
        departure=h["start"] + (offset + 2) * DAY,
        lines=[
            {"room_type_id": h["type"].pk, "plan_id": h["plan"].pk, "rooms": count, "adults": 2}
        ],
        idempotency_key=key,
        **options,
    )


def test_a_group_books_every_room_or_none(h):
    refused("COMPLET", make_group, h, count=5)
    assert not Reservation.objects.exists() and not ReservationGroup.objects.exists()
    group, created = make_group(h)
    again, created_again = make_group(h)
    assert (created, created_again, again.pk) == (True, False, group.pk)
    assert group.reservations.count() == 3 and group.number.startswith("GRP-")


def add(h, group, count=1, key="ajout", offset=0, **options):
    line = {"room_type_id": h["type"].pk, "plan_id": h["plan"].pk, "rooms": count, "adults": 2}
    return groups.add_rooms(
        group.pk,
        arrival=h["start"] + offset * DAY,
        departure=h["start"] + (offset + 2) * DAY,
        lines=[line],
        idempotency_key=key,
        **options,
    )


def test_rooms_added_later_follow_the_group(h):
    mines = company(5000)
    source = BookingSource.objects.get(code="SOCIETE")
    group, _ = make_group(h, count=2, source_id=source.pk, agent_id=mines.pk)
    refused("COMPLET", add, h, group, count=3)
    assert group.reservations.count() == 2  # Toutes, ou aucune.
    assert add(h, group)[1] and not add(h, group)[1]  # Double clic : une seule fois.
    assert group.reservations.count() == 3
    added = group.reservations.order_by("number").last()
    assert (added.source_id, added.agent_id, added.status) == (source.pk, mines.pk, "confirmee")
    assert added.customer_id == group.leader_id
    log = AuditLog.objects.get(action="group.add_rooms")
    assert (log.before["rooms"], log.after["rooms"]) == (2, 3)


def test_rooms_added_to_an_option_share_its_deadline(h):
    limit = timezone.now() + 2 * DAY
    group, _ = make_group(h, count=1, option_expires_at=limit)
    add(h, group)
    assert [(r.status, r.option_expires_at) for r in group.reservations.all()] == [
        ("option", limit)
    ] * 2
    for reservation in group.reservations.all():
        reservations.confirm(reservation.pk)
    add(h, group, key="autre")
    assert group.reservations.filter(status="confirmee").count() == 3


def test_adding_in_steps_does_not_get_around_the_credit_limit(h):
    mines = company(500)  # Deux chambres passent (371.20), trois non (556.80).
    group, _ = make_group(h, count=1, leader_id=mines.pk)
    add(h, group)
    refused("PLAFOND_DEPASSE", add, h, group, key="trop")
    assert group.reservations.count() == 2
    accord = {"accept_over_limit": True, "may_exceed": True, "override_reason": "Accord"}
    assert add(h, group, key="trop", **accord)[1]


def test_a_finished_group_takes_no_more_rooms(h, monkeypatch):
    group, _ = make_group(h, count=1)
    monkeypatch.setattr(groups, "MAX_ROOMS", 1)
    refused("GROUPE_INVALIDE", add, h, group)
    groups.cancel_rooms(
        group.pk,
        [group.reservations.get().pk],
        reason="x",
        held=held(h),
        waive=True,
        may_waive=True,
    )
    refused("GROUPE_TERMINE", add, h, group)


def test_partial_cancellation_penalises_only_the_removed_rooms(h):
    group, _ = make_group(h)
    first, second, third = group.reservations.order_by("number")
    stranger = book(h, offset=0)
    refused("HORS_GROUPE", groups.cancel_rooms, group.pk, [stranger.pk], reason="x", held=held(h))
    groups.cancel_rooms(group.pk, [first.pk], reason="Un absent", held=held(h))
    first.refresh_from_db()
    assert (first.status, first.penalty) == ("annulee", D(80))
    assert {r.status for r in group.reservations.exclude(pk=first.pk)} == {"confirmee"}


def test_rooming_list_names_the_guests_without_duplicates(h):
    group, _ = make_group(h)
    first, second, _third = group.reservations.order_by("number")
    names = [
        {"reservation_id": first.pk, "first_name": "Awa", "last_name": "Diallo"},
        {"reservation_id": second.pk, "customer_id": h["tenant"].customer.pk},
    ]
    groups.set_rooming(group.pk, names)
    first.refresh_from_db()
    guest = first.customer_id
    groups.set_rooming(group.pk, names)
    first.refresh_from_db()
    assert first.customer.display_name == "Awa Diallo" and first.customer_id == guest


def test_batch_arrival_reports_each_room(h):
    group, _ = make_group(h)
    first, second, _third = group.reservations.order_by("number")
    groups.set_rooming(
        group.pk, [{"reservation_id": first.pk, "first_name": "Awa", "last_name": "Diallo"}]
    )
    results = groups.check_in_batch(
        group.pk, [{"reservation_id": first.pk}, {"reservation_id": second.pk}]
    )
    assert [(r["done"], r["code"]) for r in results] == [(False, "IDENTITE_MANQUANTE"), (True, "")]
    first.refresh_from_db()
    assert first.status == "confirmee"


@pytest.mark.parametrize(
    ("billing", "expected"),
    [
        ("responsable", [("leader", [])]),
        ("occupant", [("guest", [])]),
        ("mixte", [("leader", ["nuitee"]), ("guest", ["supplement", "service", "ajustement"])]),
    ],
)
def test_group_billing_opens_the_right_folios(h, billing, expected):
    group, _ = make_group(h, count=1, billing=billing)
    reservation = group.reservations.get()
    guest = customers.create(kind="personne", first_name="Awa", last_name="Diallo")
    customers.update_sensitive(guest.pk, documents=[{"doc_type": "cni", "number": "A1"}])
    groups.set_rooming(group.pk, [{"reservation_id": reservation.pk, "customer_id": guest.pk}])
    groups.check_in_batch(group.pk, [{"reservation_id": reservation.pk}])
    names = {group.leader_id: "leader", guest.pk: "guest"}
    opened = reservation.stay.folios.order_by("sequence")
    assert [(names[f.payer_id], f.routes) for f in opened] == expected


def test_a_deposit_settles_only_the_folio_of_who_paid(h, monkeypatch):
    group, _ = make_group(h, count=1, billing="occupant")
    reservation = group.reservations.get()
    payments.record(
        establishment_id=h["eid"],
        customer_id=group.leader_id,
        method_id=h["tenant"].payment_method.pk,
        amount=50,
        idempotency_key="acompte-responsable",
        origin_type="reservation",
        origin_id=str(reservation.pk),
    )
    guest = customers.create(kind="personne", first_name="Awa", last_name="Diallo")
    customers.update_sensitive(guest.pk, documents=[{"doc_type": "cni", "number": "A1"}])
    groups.set_rooming(group.pk, [{"reservation_id": reservation.pk, "customer_id": guest.pk}])
    groups.check_in_batch(group.pk, [{"reservation_id": reservation.pk}])
    later(monkeypatch, h, 2)
    leave(h, reservation)  # Le Socle refuserait de régler la facture d'un tiers.
    invoice = reservation.stay.folios.get().invoice
    assert payments.balance_due(invoice) == D("185.60")


# Rattacher une réservation déjà faite, ou la retirer (décision 0043).


def test_an_existing_booking_joins_the_group_as_it_is(h):
    group, _ = make_group(h, count=1)
    alone = book(h, offset=7, nights=1)
    guest = customers.create(kind="personne", first_name="Awa", last_name="Diallo")
    alone = reservations.set_guest(alone.pk, guest)
    before = (alone.total, alone.arrival, alone.customer_id, alone.source_id, alone.policy)
    groups.attach(group.pk, alone.pk)
    groups.attach(group.pk, alone.pk)  # Double envoi.
    alone.refresh_from_db()
    assert alone.group_id == group.pk and group.reservations.count() == 2
    after = (alone.total, alone.arrival, alone.customer_id, alone.source_id, alone.policy)
    assert before == after
    assert credit.debtor(alone).pk == group.leader_id
    assert AuditLog.objects.filter(action="group.attach").count() == 1
    log = AuditLog.objects.get(action="reservation.group")
    assert (log.before["group"], log.after["group"]) == (None, group.number)


def test_the_attached_room_is_billed_like_the_group(h):
    group, _ = make_group(h, count=1)
    alone = book(h, offset=0)
    guest = customers.create(kind="personne", first_name="Awa", last_name="Diallo")
    customers.update_sensitive(guest.pk, documents=[{"doc_type": "cni", "number": "A1"}])
    reservations.set_guest(alone.pk, guest)
    groups.attach(group.pk, alone.pk)
    stays.check_in(alone.pk, room_id=h["rooms"][0].pk)
    assert [f.payer_id for f in alone.stay.folios.all()] == [group.leader_id]
    # Le séjour a commencé : ses folios sont ouverts au nom du responsable.
    refused("RESERVATION_FERMEE", groups.detach, group.pk, [alone.pk])


def test_what_cannot_join_a_group(h):
    group, _ = make_group(h, count=1)
    other, _ = make_group(h, count=1, key="autre")
    refused("DEJA_EN_GROUPE", groups.attach, group.pk, other.reservations.get().pk)
    cancelled = book(h)
    reservations.cancel(cancelled.pk, reason="x", held=held(h))
    refused("RESERVATION_FERMEE", groups.attach, group.pk, cancelled.pk)
    francs = book(h)
    Reservation.objects.filter(pk=francs.pk).update(currency="CDF")
    refused("DEVISE_DIFFERENTE", groups.attach, group.pk, francs.pk)
    reservations.cancel(other.reservations.get().pk, reason="x", held=held(h))
    refused("GROUPE_TERMINE", groups.attach, other.pk, francs.pk)
    assert not AuditLog.objects.filter(action="group.attach").exists()


def test_attaching_does_not_get_around_the_credit_limit(h):
    mines = company(300)  # Une chambre passe (185.60), deux non (371.20).
    group, _ = make_group(h, count=1, leader_id=mines.pk)
    alone = book(h)
    refused("PLAFOND_DEPASSE", groups.attach, group.pk, alone.pk)
    alone.refresh_from_db()
    assert alone.group_id is None
    accept = {"accept_over_limit": True, "override_reason": "Accord du directeur"}
    refused("ACCORD_CREDIT_REFUSE", groups.attach, group.pk, alone.pk, **accept)
    groups.attach(group.pk, alone.pk, may_exceed=True, **accept)
    # Chacun paie pour soi : le plafond du responsable n'est pas en jeu.
    apart, _ = make_group(h, count=1, key="b", leader_id=mines.pk, billing="occupant")
    groups.attach(apart.pk, book(h).pk)


def test_a_room_leaves_the_group_without_being_cancelled(h):
    group, _ = make_group(h, count=2)
    first, second = group.reservations.order_by("number")
    refused("DERNIERE_CHAMBRE", groups.detach, group.pk, [first.pk, second.pk])
    refused("HORS_GROUPE", groups.detach, group.pk, [book(h, offset=9).pk])
    groups.detach(group.pk, [first.pk])
    first.refresh_from_db()
    assert (first.group_id, first.status, first.total) == (None, "confirmee", D("185.6000"))
    refused("DERNIERE_CHAMBRE", groups.detach, group.pk, [second.pk])
    groups.attach(group.pk, first.pk)  # Erreur corrigée.
    assert group.reservations.count() == 2


def test_a_company_room_leaving_the_group_counts_for_its_company(h):
    mines = company(200)
    group, _ = make_group(h, count=1)
    room = from_company(h, mines)
    groups.attach(group.pk, room.pk)
    customers.update(mines.pk, expected_version=mines.version, credit_limit=D(100))
    refused("PLAFOND_DEPASSE", groups.detach, group.pk, [room.pk])
    room.refresh_from_db()
    assert room.group_id == group.pk


def test_api_attach_and_detach(client, h):
    tenant = h["tenant"]
    client.force_login(tenant.user)
    options = {
        "content_type": "application/json",
        "headers": {
            "X-Organisation-Id": str(tenant.organisation.id),
            "X-Establishment-Id": str(tenant.establishment.pk),
        },
    }
    group, _ = make_group(h, count=1)
    alone = book(h)
    listed = client.get("/api/v1/pms/reservations?ungrouped=true", **options).json()["results"]
    assert [r["id"] for r in listed] == [str(alone.pk)]
    url = f"/api/v1/pms/groups/{group.pk}"
    made = client.post(f"{url}/attach", {"reservation_id": str(alone.pk)}, **options)
    assert made.status_code == 200 and made.json()["rooms"] == 2, made.content
    made = client.post(f"{url}/detach", {"reservation_ids": [str(alone.pk)]}, **options)
    assert made.status_code == 200 and made.json()["rooms"] == 1


def test_group_credit_is_checked_on_the_total(h):
    mines = company(500)  # Une chambre passe (185.60), trois non (556.80).
    options = {"leader_id": mines.pk, "billing": "responsable"}
    refused("PLAFOND_DEPASSE", make_group, h, **options)
    assert make_group(h, count=2, **options)[1]


# Liste d'attente (6.9).


def wait(h, offset=0, nights=2):
    return waitlist.add(
        establishment_id=h["eid"],
        customer_id=h["tenant"].customer.pk,
        room_type_id=h["type"].pk,
        arrival=h["start"] + offset * DAY,
        departure=h["start"] + (offset + nights) * DAY,
        adults=2,
    )


def alerts_sent():
    return Notification.objects.filter(kind="waitlist.available").count()


def test_waitlist_alerts_once_per_release_then_converts(h):
    refused("DISPONIBLE", wait, h)
    group, _ = make_group(h, count=4)
    entry = wait(h)
    first, second, *_ = group.reservations.order_by("number")
    options = {"reason": "x", "held": held(h), "waive": True, "may_waive": True}
    reservations.cancel(first.pk, **options)
    sent = alerts_sent()
    assert sent >= 1
    reservations.cancel(second.pk, **options)
    assert alerts_sent() == sent  # Toujours libre : pas de seconde alerte.
    book(h, offset=0)
    book(h, offset=0)  # De nouveau complet.
    entry.refresh_from_db()
    assert entry.alerted_at is None
    refused(
        "COMPLET",
        waitlist.convert,
        entry.pk,
        plan_id=h["plan"].pk,
        source_id=h["source"].pk,
        idempotency_key="attente",
    )
    third = group.reservations.order_by("number")[2]
    reservations.cancel(third.pk, **options)
    assert alerts_sent() == 2 * sent
    call = {"plan_id": h["plan"].pk, "source_id": h["source"].pk, "idempotency_key": "attente"}
    converted = waitlist.convert(entry.pk, **call)
    assert waitlist.convert(entry.pk, **call).pk == converted.pk
    entry.refresh_from_db()
    assert (entry.status, converted.status) == ("convertie", "confirmee")
    refused("ATTENTE_FERMEE", waitlist.withdraw, entry.pk)


def test_a_room_back_in_service_alerts_the_waitlist(h):
    block = rooms.block(h["rooms"][3].pk, reason="Fuite", start_date=h["start"])
    make_group(h, count=3)
    wait(h)
    assert alerts_sent() == 0
    rooms.release(block.pk, user_id=h["tenant"].user.id)
    assert alerts_sent() >= 1


# Par l'API.


def test_api_group_and_waitlist(client, h):
    tenant = h["tenant"]
    client.force_login(tenant.user)
    headers = {
        "X-Organisation-Id": str(tenant.organisation.id),
        "X-Establishment-Id": str(tenant.establishment.pk),
    }

    def post(path, body, key=None):
        extra = {**headers, **({"Idempotency-Key": key} if key else {})}
        return client.post(
            f"/api/v1/pms/{path}", body, content_type="application/json", headers=extra
        )

    stay = {"arrival": str(h["start"]), "departure": str(h["start"] + 2 * DAY)}
    line = {"room_type_id": str(h["type"].pk), "plan_id": str(h["plan"].pk), "adults": 2}
    created = post(
        "groups",
        {
            "name": "Mission OMS",
            "leader_id": str(tenant.customer.pk),
            "billing": "responsable",
            "source_id": str(h["source"].pk),
            "lines": [{**line, "rooms": 4}],
            **stay,
        },
        key="api-groupe",
    )
    assert created.status_code == 201, created.content
    body = created.json()
    assert (body["rooms"], body["total"]) == (4, "742.40")
    later = {
        "arrival": str(h["start"] + 2 * DAY),
        "departure": str(h["start"] + 3 * DAY),
        "lines": [{**line, "rooms": 2}],
    }
    path = f"groups/{body['id']}/rooms"
    assert post(path, later).json()["code"] == "CLE_IDEMPOTENCE_OBLIGATOIRE"
    added = post(path, later, key="api-ajout")
    assert (added.status_code, added.json()["rooms"]) == (201, 6)
    assert added.json()["departure"] == later["departure"]
    assert post(path, later, key="api-ajout").status_code == 200
    waiting = post(
        "waitlist",
        {
            "customer_id": str(tenant.customer.pk),
            "room_type_id": str(h["type"].pk),
            "adults": 2,
            **stay,
        },
    )
    assert waiting.status_code == 201, waiting.content
    assert client.get("/api/v1/pms/waitlist", headers=headers).json()[0]["free"] == 0
    accounts = client.get("/api/v1/pms/company-accounts", headers=headers)
    assert accounts.status_code == 200
    assert WaitlistEntry.objects.count() == 1
