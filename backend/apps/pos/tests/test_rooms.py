"""Imputation sur chambre et repas compris (section 7 ; lot V-L6)."""

import uuid
from datetime import timedelta
from decimal import Decimal

import pytest
from django.db import DatabaseError, transaction
from django.urls import reverse

from apps.core.errors_identity import PermissionRefused
from apps.core.models import AuditLog, DomainEvent, Establishment, LegalEntity
from apps.core.services.legal_entities import VersionConflict
from apps.pms.models import Charge, MealUse, RatePlan, Stay
from apps.pms.services import dining, folios, stays
from apps.pms.services import rooms as hotel_rooms
from apps.pms.tests.test_reservations import book, prepare
from apps.pos.models import Bill, Inclusion, Order, RoomCharge, SessionReport
from apps.pos.services import bills, discounts, menu, orders, reports, rooms
from apps.socle.models import Invoice, Payment
from apps.socle.services import cash, customers, money

from .test_bills import ask, boss, pay, served, till  # noqa: F401 (fixture)
from .test_menu import here, refused
from .test_orders import add, alpha, begin, waiter  # noqa: F401 (fixture)
from .test_preparation import cancel, line_of, person, send
from .test_shifts import day, shut

pytestmark = pytest.mark.django_db
D = Decimal
DAY = timedelta(days=1)


@pytest.fixture
def guest(till):  # noqa: F811
    """Un couple installé chambre 101, petit-déjeuner et dîner compris, arrivé hier."""
    customers.update_sensitive(
        till.customer.pk, documents=[{"doc_type": "passeport", "number": "OP-0077"}]
    )
    till.hotel = prepare(till, room_count=2)
    RatePlan.objects.filter(pk=till.hotel["plan"].pk).update(meals=["petit_dejeuner", "diner"])
    till.reservation = stays.check_in(
        book(till.hotel, offset=0, nights=2).pk, room_id=till.hotel["rooms"][0].pk
    )
    till.stay = Stay.objects.get(reservation=till.reservation)
    return till


def morning(tenant, monkeypatch, days=1):
    """Le lendemain de l'arrivée, à l'horloge de l'hôtel."""
    now = tenant.hotel["start"] + days * DAY
    monkeypatch.setattr(hotel_rooms, "clock_day", lambda establishment_id: now)


def charge(bill, tenant, *, actor=None, key=None, stay=None):
    return rooms.charge(
        bill.pk,
        actor=actor or boss(tenant),
        key=key or str(uuid.uuid4()),
        stay_id=(stay or tenant.stay).pk,
    )


def undo(bill, tenant, reason="Mauvaise chambre", **options):
    return rooms.reverse(bill.pk, actor=options.get("actor") or boss(tenant), reason=reason)


def folio_total(tenant):
    return sum((folios.charged(folio) for folio in tenant.stay.folios.all()), D(0))


def breakfast(tenant, **options):
    dish = menu.create_item(
        name="Buffet", category_id=tenant.food.pk, price=10, meal="petit_dejeuner", **here(tenant)
    )
    return dish, served(tenant, (dish, 3), (tenant.drink, 1), **options)


def include(order, tenant, *items, **options):
    version = Order.objects.get(pk=order.pk).version
    return rooms.include(
        order.pk,
        actor=options.get("actor") or boss(tenant),
        expected_version=version,
        stay_id=tenant.stay.pk,
        items=[{"line_id": line.pk, "quantity": n} for line, n in items],
    )


# Imputation (7.1).


def test_a_bill_goes_to_the_folio_line_by_line_and_only_there(guest):
    order = served(guest, (guest.dish, 2), (guest.drink, 1))
    (bill,) = ask(order, guest)
    done = charge(bill, guest, key="k1")
    assert charge(bill, guest, key="k1").pk == done.pk  # Même envoi reçu deux fois.
    refused("ADDITION_DEJA_REGLEE", charge, bill, guest)
    assert (done.status, done.invoice_id, done.charged_to_room) == ("reglee", None, True)
    rows = Charge.objects.filter(origin="pos").order_by("created_at")
    assert [(r.total, r.total_ht, r.family) for r in rows] == [
        (D(25), D("21.55"), "restauration"),
        (D(3), D("2.59"), "restauration"),
    ]
    assert "Poulet (Restaurant, commande 1)" == rows[0].label
    assert rows[0].taxes[0]["code"] == "TVA16"
    assert not Payment.objects.filter(origin_type="pos_bill").exists()
    assert not Invoice.objects.filter(origin_type="pos_bill").exists()
    assert cash.expected(guest.session)["USD"] == 0
    assert Order.objects.get(pk=order.pk).status == "cloturee"
    names = DomainEvent.objects.values_list("kind", flat=True)
    assert "bill.charged_to_room" in names and "bill.settled" not in names


def test_the_departure_invoice_carries_the_meal(guest):
    (bill,) = ask(served(guest, (guest.dish, 1)), guest)
    charge(bill, guest)
    folio = folios.invoice(guest.stay.folios.get().pk, held=None)
    (line,) = folio.invoice.lines.all()
    assert (line.total, folio.invoice.total) == (D("12.50"), D("12.50"))
    refused("FOLIO_FACTURE", undo, bill, guest)
    assert Bill.objects.get(pk=bill.pk).status == "reglee"


def test_one_part_goes_to_the_room_and_the_other_is_paid(guest):
    order = served(guest, (guest.dish, 2))
    first, second = ask(order, guest, "egale", count=2)
    charge(first, guest)
    assert Order.objects.get(pk=order.pk).status == "ouverte"
    pay(second, guest)
    assert Order.objects.get(pk=order.pk).status == "cloturee"
    assert folio_total(guest) == D("12.50") == cash.expected(guest.session)["USD"]


def test_a_waiter_without_a_register_charges_a_room(guest):
    lea = waiter()
    order = begin(guest, lea)
    add(order, lea, guest.dish)
    order = send(order, lea)
    order = bills.create(order.pk, actor=lea, expected_version=order.version, mode="complete")
    (bill,) = bills.of(order)
    assert charge(bill, guest, actor=lea).session_id == guest.session.pk


def test_what_the_waiter_sees_of_a_stay(guest):
    (found,) = rooms.find(guest.establishment.pk, "101")
    assert set(found) == {
        "stay_id",
        "room",
        "names",
        "arrival",
        "departure",
        "refusal",
        "meals",
    }
    assert found["refusal"] == "" and found["names"] == guest.customer.display_name
    assert rooms.find(guest.establishment.pk, guest.customer.last_name[:4])
    assert rooms.find(guest.establishment.pk, "10") == []  # Un numéro se donne en entier.
    assert rooms.find(guest.establishment.pk, " ") == []


def test_the_stay_is_checked_when_charging(guest, monkeypatch):
    (bill,) = ask(served(guest, (guest.dish, 1)), guest)
    monkeypatch.setattr(stays, "local_date", lambda e: guest.hotel["start"] + DAY)
    stays.check_out(guest.reservation.pk, held=None, allow_unpaid=True, may_allow=True, reason="x")
    refused("SEJOUR_INACTIF", charge, bill, guest)
    assert rooms.find(guest.establishment.pk, "101") == []
    assert Bill.objects.get(pk=bill.pk).status == "ouverte" and not RoomCharge.objects.exists()


def test_a_blocked_stay_and_a_credit_limit(guest):
    (bill,) = ask(served(guest, (guest.dish, 2)), guest)
    set_mode = dining.set_charging
    set_mode(guest.reservation.pk, "bloquee")
    assert rooms.find(guest.establishment.pk, "101")[0]["refusal"] == "IMPUTATION_BLOQUEE"
    refused("IMPUTATION_BLOQUEE", charge, bill, guest)
    set_mode(guest.reservation.pk, "permise")

    company = customers.create(
        kind="societe", category="societe", company_name="Mines", credit_limit=20
    )
    folios.open_folio(guest.stay, payer_id=company.pk, routes=["service"])
    text = refused("PLAFOND_ATTEINT", charge, bill, guest)
    assert not any(figure in text for figure in ("20", "25"))  # Le plafond reste à l'hôtel.
    assert not Charge.objects.filter(origin="pos").exists()  # Rien n'est posté à moitié.

    with pytest.raises(PermissionRefused):
        set_mode(guest.reservation.pk, "au_dela_du_plafond", reason="Accord")
    refused(
        "MOTIF_OBLIGATOIRE", set_mode, guest.reservation.pk, "au_dela_du_plafond", may_exceed=True
    )
    set_mode(guest.reservation.pk, "au_dela_du_plafond", reason="Accord DG", may_exceed=True)
    charge(bill, guest)
    assert AuditLog.objects.get(action="credit.exceeded").after["reason"] == "Accord DG"
    assert Charge.objects.get(origin="pos").folio.payer_id == company.pk


def test_a_stay_in_another_currency(guest):
    money.add_rate(source="USD", target="CDF", rate=2850)
    (bill,) = ask(served(guest, (guest.dish, 1)), guest)
    type(guest.reservation).objects.filter(pk=guest.reservation.pk).update(currency="CDF")
    charge(bill, guest)
    row = Charge.objects.get(origin="pos")
    assert row.total == D(35625)
    assert row.total_ht + D(row.taxes[0]["amount"]) == row.total


# Restaurant rattaché (7.3).


def test_only_a_hotel_of_the_same_company_is_offered(guest):
    here_ = guest.establishment
    assert rooms.hotel(here_.pk).pk == here_.pk
    annex = Establishment.objects.create(
        code="ANX", name="Annexe", legal_entity_id=here_.legal_entity_id, parent=here_
    )
    assert rooms.hotel(annex.pk).pk == here_.pk
    other = LegalEntity.objects.get(pk=here_.legal_entity_id)
    other.pk, other.code, other._state.adding = uuid.uuid4(), "AUTRE", True
    other.save()
    Establishment.objects.filter(pk=annex.pk).update(legal_entity=other)
    assert rooms.hotel(annex.pk) is None
    refused("HOTEL_ABSENT", rooms.find, annex.pk, "101")


# Annulation (7.4).


def test_a_reversed_charge_is_payable_again(guest):
    order = served(guest, (guest.dish, 2))
    (bill,) = ask(order, guest)
    charge(bill, guest)
    with pytest.raises(PermissionRefused):
        undo(bill, guest, actor=boss(guest, may_refund=False))
    refused("MOTIF_OBLIGATOIRE", undo, bill, guest, reason=" ")
    order = undo(bill, guest)
    assert folio_total(guest) == 0 and order.status == "ouverte"
    refused("IMPUTATION_ABSENTE", undo, bill, guest)
    (again,) = bills.of(order)
    assert (again.status, again.total) == ("ouverte", D(25)) and again.pk != bill.pk
    assert pay(again, guest).invoice.total == D(25)
    assert Order.objects.get(pk=order.pk).status == "cloturee"
    # Rien ne change après coup, dans la base non plus.
    for row, change in (
        (Bill.objects.filter(pk=bill.pk), {"status": "reglee"}),
        (RoomCharge.objects.all(), {"room": "999"}),
    ):
        with pytest.raises(DatabaseError), transaction.atomic():
            row.update(**change)


def test_a_reversal_follows_a_transferred_charge(guest):
    (bill,) = ask(served(guest, (guest.dish, 1)), guest)
    charge(bill, guest)
    other = folios.open_folio(guest.stay, payer_id=guest.customer.pk)
    row = Charge.objects.get(origin="pos")
    moved = folios.transfer(row.pk, folio_id=other.pk, reason="Autre folio")
    refused("CHARGE_DU_POINT_DE_VENTE", folios.correct, moved.pk, reason="x")
    undo(bill, guest)
    assert [folios.charged(f) for f in guest.stay.folios.all()] == [0, 0]


def test_a_closed_register_hands_the_reversal_to_an_open_one(guest):
    (bill,) = ask(served(guest, (guest.dish, 1)), guest)
    charge(bill, guest)
    chief = person(guest, "Max", "chef_de_salle")
    shut(guest.session, guest.user, chief.user)
    refused("AUCUNE_CAISSE_OUVERTE", undo, bill, guest)
    assert folio_total(guest) == D("12.50")
    later = cash.open(guest.drawer.pk, user_id=guest.user.pk)
    order = undo(bill, guest)
    assert order.session_id == later.pk
    frozen = SessionReport.objects.get(session=guest.session).content
    assert frozen["sales"][0]["total"] == "12.50" and len(frozen["rooms"]) == 1
    (row,) = bills.of(order)
    pay(row, guest)
    shut(later, guest.user)
    report = reports.of_session(cash.CashSession.objects.get(pk=later.pk))
    (sale,) = report["sales"]
    assert (sale["total"], sale["room_reversed"], sale["net"]) == ("12.50", "12.50", "0.00")
    (line,) = report["rooms"]
    assert (line["amount"], line["reversed"]) == ("-12.50", True)


# Repas compris (7.5).


def test_included_meals_cost_nothing_and_run_out(guest, monkeypatch):
    morning(guest, monkeypatch)
    dish, order = breakfast(guest)
    line, drink = line_of(order, dish), line_of(order, guest.drink)
    refused("ARTICLE_NON_COMPRIS", include, order, guest, (drink, 1))
    refused("REPAS_DEJA_PRIS", include, order, guest, (line, 3))
    assert not Inclusion.objects.exists()
    order = include(order, guest, (line, 2))
    shown = orders.summary(order)
    assert shown["total"] == D(13)  # Le troisième buffet et la boisson.
    (bill,) = ask(order, guest)
    assert [(r.label, r.quantity, r.total) for r in bill.lines.all()] == [
        ("Buffet", 1, D(10)),
        ("Primus", 1, D(3)),
    ]
    assert rooms.find(guest.establishment.pk, "101")[0]["meals"] == [
        {"meal": "petit_dejeuner", "total": 2, "left": 0},
        {"meal": "diner", "total": 2, "left": 2},
    ]
    refused("LIGNE_COMPRISE", cancel, order, line, boss(guest), quantity=2)
    pay(bill, guest)
    assert Order.objects.get(pk=order.pk).status == "cloturee"
    report = day(guest)
    assert report["sales"][0]["total"] == "13.00"
    (row,) = report["included"]
    assert (row["quantity"], row["value"]) == (2, "20.00")
    # La base refuse aussi un second repas pour la même personne.
    with pytest.raises(DatabaseError), transaction.atomic():
        use = MealUse.objects.first()
        MealUse.objects.create(stay=use.stay, day=use.day, meal=use.meal, person=use.person)


def test_withdrawing_gives_the_meal_back(guest, monkeypatch):
    morning(guest, monkeypatch)
    dish, order = breakfast(guest)
    order = include(order, guest, (line_of(order, dish), 2))
    row = Inclusion.objects.get()
    with pytest.raises(VersionConflict):
        rooms.withdraw(row.pk, actor=boss(guest), expected_version=1)
    order = rooms.withdraw(row.pk, actor=boss(guest), expected_version=order.version)
    assert orders.summary(order)["total"] == D(33)
    assert dining.rights(guest.stay)[0]["left"] == 2
    order = include(order, guest, (line_of(order, dish), 1))
    orders.cancel(order.pk, actor=boss(guest), expected_version=order.version, reason="Parti")
    assert dining.rights(guest.stay)[0]["left"] == 2


def test_an_order_with_only_included_meals_is_finished_without_money(guest, monkeypatch):
    morning(guest, monkeypatch)
    dish = menu.create_item(
        name="Buffet", category_id=guest.food.pk, price=10, meal="petit_dejeuner", **here(guest)
    )
    order = served(guest, (dish, 2))
    refused(
        "RESTE_A_PAYER", bills.finish, order.pk, actor=boss(guest), expected_version=order.version
    )
    order = include(order, guest, (line_of(order, dish), 2))
    refused("RIEN_A_PAYER", ask, order, guest)
    done = bills.finish(order.pk, actor=boss(guest), expected_version=order.version)
    assert done.status == "cloturee" and not Bill.objects.exists()


def test_meals_follow_the_nights(guest):
    def meals(days):
        return [r["meal"] for r in dining.rights(guest.stay, guest.hotel["start"] + days * DAY)]

    assert [meals(n) for n in range(4)] == [
        ["diner"],  # Le jour de l'arrivée.
        ["petit_dejeuner", "diner"],
        ["petit_dejeuner"],  # Le matin du départ.
        [],
    ]


def test_a_stay_keeps_the_meals_of_its_confirmation(guest):
    assert guest.reservation.policy["meals"] == ["petit_dejeuner", "diner"]
    RatePlan.objects.filter(pk=guest.hotel["plan"].pk).update(meals=[])
    stay = Stay.objects.get(pk=guest.stay.pk)
    assert dining.rights(stay, guest.hotel["start"] + DAY)


# Rapport et documents (8.4).


def test_the_report_keeps_room_charges_out_of_the_money(guest):
    first, second = ask(served(guest, (guest.dish, 2)), guest, "egale", count=2)
    charge(first, guest)
    pay(second, guest)
    report = day(guest)
    (sale,) = report["sales"]
    assert (sale["total"], sale["net"]) == ("25.00", "25.00")
    assert [(p["method"], p["amount"]) for p in report["payments"]] == [("ESP", "12.50")]
    assert [(r["room"], r["amount"]) for r in report["rooms"]] == [("101", "12.50")]
    undo(first, guest)
    report = day(guest)
    assert report["sales"][0]["net"] == "12.50"
    assert [r["amount"] for r in report["rooms"]] == ["12.50", "-12.50"]
    content, _ = reports.document(guest.establishment.pk, report)
    assert content.startswith(b"%PDF")
    assert reports.workbook(guest.establishment.pk, report)["content"]


def test_a_report_frozen_before_this_lot_still_opens(guest):
    chief = person(guest, "Max", "chef_de_salle")
    session = shut(guest.session, guest.user, chief.user)
    content = {"sales": [{"currency": "USD", "total": "5.00"}], "payments": []}
    SessionReport.objects.create(session=session, content=content)
    report = reports.of_session(session)
    assert (report["rooms"], report["included"]) == ([], [])
    assert report["sales"][0]["room_reversed"] == "0"


def test_the_slip_is_signed_and_nothing_else_is_offered(guest):
    (bill,) = ask(served(guest, (guest.dish, 1)), guest)
    charge(bill, guest)
    content, name = bills.ticket(bill.pk, boss(guest))
    assert content.startswith(b"%PDF") and name == "Chambre-1.pdf"
    bills.ticket(bill.pk, boss(guest))  # Un duplicata se fait aussi.
    refused("ADDITION_SUR_CHAMBRE", bills.refund, bill.pk, actor=boss(guest), key="r", reason="x")
    assert [b.pk for b in bills.search(guest.establishment.pk, boss(guest), query="101")] == [
        bill.pk
    ]


# API.


def test_every_right_through_the_api(client, guest, monkeypatch):
    morning(guest, monkeypatch)
    dish, order = breakfast(guest)
    waiter_, chief = person(guest, "Léa", "serveur"), person(guest, "Max", "chef_de_salle")

    def call(method, name, body=None, args=(), user=None, query=""):
        client.force_login((user or guest).user)
        response = getattr(client, method)(
            reverse(name, args=args) + query,
            body,
            content_type="application/json",
            headers={
                "X-Organisation-Id": str(guest.organisation.pk),
                "X-Establishment-Id": str(guest.establishment.pk),
                "Idempotency-Key": "api",
            },
        )
        return response.status_code, response.json()

    _, shown = call("get", "pos-order", args=[order.pk])
    assert shown["hotel_name"] == guest.establishment.name
    line = next(row for row in shown["lines"] if row["meal"] == "petit_dejeuner")
    status, (stay,) = call("get", "pos-stay-list", user=waiter_, query="?q=101")
    assert status == 200 and stay["meals"][0]["left"] == 2
    chief_ = {"user": chief}
    body = {
        "version": shown["version"],
        "stay_id": stay["stay_id"],
        "items": [{"line_id": line["id"], "quantity": 2}],
    }
    status, shown = call("post", "pos-order-inclusions", body, [order.pk], **chief_)
    assert (status, shown["total"]) == (200, "13.00")
    (row,) = next(x for x in shown["lines"] if x["id"] == line["id"])["inclusions"]
    assert (row["quantity"], row["room"]) == (2, "101")
    body = {"version": shown["version"]}
    status, shown = call("post", "pos-inclusion-withdraw", body, [row["id"]], **chief_)
    assert (status, shown["total"]) == (200, "33.00")
    assert call("post", "pos-order-finish", {"version": shown["version"]}, [order.pk])[0] == 409
    (bill,) = ask(order, guest)
    body = {"stay_id": stay["stay_id"]}
    status, done = call("post", "pos-bill-charge-to-room", body, [bill.pk], **chief_)
    assert status == 200 and done["room_charge"]["room"] == "101"
    (listed,) = call("get", "pos-bill-list")[1]
    assert (listed["room"], listed["status"]) == ("101", "reglee")
    body = {"reason": "Erreur"}
    # Mettre sur la chambre, oui ; défaire, c'est un responsable (14.1).
    assert call("post", "pos-bill-reverse-room-charge", body, [bill.pk], **chief_)[0] == 403
    status, shown = call("post", "pos-bill-reverse-room-charge", body, [bill.pk])
    assert (status, shown["bills"][0]["status"]) == (200, "ouverte")

    where = [guest.reservation.pk]
    assert call("get", "pms-room-charges", args=where)[1]["mode"] == "permise"
    assert call("put", "pms-room-charges", {"mode": "bloquee"}, where)[1]["mode"] == "bloquee"
    assert call("get", "pos-stay-list", query="?q=101")[1][0]["refusal"] == "IMPUTATION_BLOQUEE"


def test_a_discounted_part_goes_to_the_room_at_its_reduced_price(guest):
    """La chambre porte le net, et l'annulation rend la part avec sa remise (V-L7)."""
    order = served(guest, (guest.dish, 2), (guest.drink, 1))
    (bill,) = ask(order, guest)
    chief = boss(guest, discount_cap=None)
    version = Order.objects.get(pk=order.pk).version
    discounts.discount_bill(
        bill.pk, actor=chief, expected_version=version, percent=D(10), reason="Client fidèle"
    )
    bill = order.bills.get(status="ouverte")
    charge(bill, guest)
    assert folio_total(guest) == bill.total == D("25.20")
    undo(bill, guest)
    assert folio_total(guest) == 0
    again = order.bills.get(status="ouverte")
    assert (again.total, again.discount) == (D("25.20"), D("2.80"))
    assert again.discount_reason == "Client fidèle"
