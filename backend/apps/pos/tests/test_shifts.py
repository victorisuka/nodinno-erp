"""Fin de service, transfert, pourboires et rapports (section 8 ; lot V-L5)."""

import uuid
from contextlib import contextmanager
from dataclasses import replace
from datetime import datetime, timedelta
from decimal import Decimal
from io import BytesIO
from types import SimpleNamespace
from zipfile import ZipFile
from zoneinfo import ZoneInfo

import pytest
from django.db import DatabaseError, transaction
from django.urls import reverse
from django.utils import timezone

from apps.core.context import tenant_context
from apps.core.models import AuditLog, Establishment
from apps.core.services.legal_entities import VersionConflict
from apps.pos.models import Bill, Order, SessionReport
from apps.pos.services import bills, outlets, reports, shifts
from apps.pos.services.clock import today
from apps.socle.models import CashSession, Payment
from apps.socle.services import cash, payments, reconciliation

from .test_bills import ask, boss, pay, send, served, setting, till, way  # noqa: F401 (fixture)
from .test_menu import outlet, register
from .test_orders import add, alpha, begin, waiter  # noqa: F401 (fixture)
from .test_preparation import cancel, line_of, person, refused

pytestmark = pytest.mark.django_db
D = Decimal


@pytest.fixture
def pair(till):  # noqa: F811
    """Deux caisses ouvertes dans la même salle, et une troisième dans un autre lieu."""
    till.max = person(till, "Max", "chef_de_salle")
    till.second = register(till, code="C2")
    till.place = outlets.update(
        till.place.pk,
        expected_version=till.place.version,
        register_ids=[till.drawer.pk, till.second.pk],
    )
    till.other = cash.open(till.second.pk, user_id=till.max.user.pk)
    return till


@contextmanager
def as_max(tenant):
    user_id = tenant.max.user.pk
    with tenant_context(organisation_id=tenant.organisation.pk, user_id=user_id):
        yield replace(boss(tenant), user_id=user_id)


def shut(session, user, validator=None, **counted):
    amounts = {**cash.expected(session), **{k: D(v) for k, v in counted.items()}}
    amounts = {code: amounts[code] for code in cash.expected(session)}
    done = cash.close(session.pk, user_id=user.pk, counted=amounts, reason="Compté deux fois")
    return cash.validate(session.pk, user_id=validator.pk) if validator else done


def collected():
    return Payment.objects.filter(origin_type="pos_bill")


def day(tenant, **options):
    now = today(tenant.establishment.pk)
    return reports.of_days(tenant.establishment.pk, **{"start": now, "end": now, **options})


# Clôture et transfert (8.3).


def test_a_register_never_closes_on_open_orders(pair):
    order = begin(pair)
    close = {"user_id": pair.user.pk}
    refused("COMMANDES_OUVERTES", cash.start_closing, pair.session.pk, **close)
    old = timezone.now() - timedelta(days=3)
    CashSession.objects.filter(pk=pair.session.pk).update(opened_at=old)
    refused("COMMANDES_OUVERTES", cash.start_closing, pair.session.pk, forced=True, **close)
    found = shifts.pending(pair.session, boss(pair))
    assert [row.pk for row in found["orders"]] == [order.pk]
    assert [row.pk for row in found["targets"]] == [pair.other.pk]
    assert shifts.transfer_all(pair.session, actor=boss(pair), session_id=pair.other.pk) == 1
    assert cash.start_closing(pair.session.pk, **close).status == "en_cloture"
    assert Order.objects.get(pk=order.pk).session_id == pair.other.pk


def test_a_transfer_keeps_the_bill_and_moves_the_money(pair):
    order = served(pair, (pair.dish, 2))
    (bill,) = ask(order, pair)
    order = Order.objects.get(pk=order.pk)
    move = {"actor": boss(pair), "session_id": pair.other.pk}
    with pytest.raises(VersionConflict):
        shifts.transfer(order.pk, expected_version=1, **move)
    moved = shifts.transfer(order.pk, expected_version=order.version, **move)
    refused("CAISSE_INCHANGEE", shifts.transfer, order.pk, expected_version=moved.version, **move)
    assert Bill.objects.get(pk=bill.pk).status == "ouverte"
    trace = AuditLog.objects.get(action="order.transfer")
    assert trace.after["session"] == str(pair.other.pk) != trace.before["session"]
    with as_max(pair) as chief:
        assert pay(bill, pair, actor=chief).session_id == pair.other.pk
    assert cash.expected(pair.other)["USD"] == D(25)
    assert cash.expected(pair.session)["USD"] == 0


def test_a_transfer_stays_within_the_outlet_and_open_sessions(pair):
    order = begin(pair)
    options = {"actor": boss(pair), "expected_version": order.version}
    foreign = register(pair, code="C3")
    outlet(pair, "BAR", name="Bar", register_ids=[foreign.pk])
    elsewhere = cash.open(foreign.pk, user_id=waiter().user_id)
    for target in (elsewhere.pk, uuid.uuid4()):
        refused("CAISSE_INCONNUE", shifts.transfer, order.pk, session_id=target, **options)
    cash.start_closing(pair.other.pk, user_id=pair.max.user.pk)
    refused("CAISSE_FERMEE", shifts.transfer, order.pk, session_id=pair.other.pk, **options)
    assert shifts.pending(pair.session, boss(pair))["targets"] == []
    # Une serveuse ne vide pas la caisse d'un autre.
    lea = waiter()
    refused("PERMISSION_REFUSEE", shifts.pending, pair.session, lea)


# Pourboires (RG-ADD-06).


def test_a_cash_tip_is_neither_a_sale_nor_a_credit(till):  # noqa: F811
    (bill,) = ask(served(till, (till.dish, 1)), till)
    settled = pay(bill, till, {"method_id": till.cash.pk, "tip": "2", "tendered": "20"})
    payment = collected().get()
    assert (payment.amount, payment.tip, payment.collected) == (D("12.50"), D(2), D("14.50"))
    assert (settled.invoice.total, payments.available(payment)) == (D("12.50"), 0)
    assert cash.expected(till.session)["USD"] == D("14.50")
    (row,) = bills.money_in(settled)
    assert (row["tip"], D(row["tendered"]), D(row["change"])) == (D(2), D(20), D("5.50"))
    report = day(till)
    assert report["sales"][0]["total"] == "12.50"
    assert [row["amount"] for row in report["tips"]] == ["2.00"]
    assert bills.ticket(settled.pk, boss(till))[0][:4] == b"%PDF"
    with pytest.raises(DatabaseError), transaction.atomic():
        Payment.objects.filter(pk=payment.pk).update(tip=3)
    payments.reverse(payment.pk, reason="Erreur", idempotency_key="x")
    assert cash.expected(till.session)["USD"] == 0
    assert day(till)["tips"] == []


def test_a_card_tip_is_expected_from_the_bank(till):  # noqa: F811
    card = way(till, "TPE", "carte")
    (bill,) = ask(served(till, (till.dish, 1)), till)
    pay(bill, till, {"method_id": card.pk, "tip": "1.50", "reference": "T-1"})
    assert cash.other_methods(till.session)[0]["total"] == D("14.00")
    payment = collected().get()
    line = SimpleNamespace(
        amount=D("14.00"), statement=SimpleNamespace(method=card), date=payment.received_at.date()
    )
    assert [p.collected for p in reconciliation.suggestions(line)] == [line.amount]


def test_a_tip_must_be_a_real_amount(till):  # noqa: F811
    (bill,) = ask(served(till, (till.dish, 1)), till)
    for tip in ("-1", "0.001"):
        refused("MONTANT_INVALIDE", pay, bill, till, {"method_id": till.cash.pk, "tip": tip})
    low = {"method_id": till.cash.pk, "tip": "2", "tendered": "13"}
    refused("MONTANT_REMIS_INSUFFISANT", pay, bill, till, low)
    assert not collected().exists()


# Rapports (8.4).


def test_the_report_adds_up(till):  # noqa: F811
    lea = person(till, "Léa", "serveur").user
    order = served(till, (till.dish, 3), (till.drink, 2), covers=4)
    Order.objects.filter(pk=order.pk).update(server_id=lea.pk)
    cancel(order, line_of(order, till.dish), boss(till), quantity=1, prepared=True)
    first, second = ask(order, till, "egale", count=2)
    done = pay(first, till, {"method_id": till.cash.pk, "tip": "1"})
    pay(second, till)
    bills.refund(done.pk, actor=boss(till), key="r", reason="Plat froid")
    counter = served(till, (till.drink, 1), table_id=None, covers=None)
    (alone,) = ask(counter, till)
    pay(alone, till)
    report = day(till)
    (sale,) = report["sales"]
    assert (sale["total"], sale["refunded"], sale["net"]) == ("34.00", "15.50", "18.50")
    # Deux parts, une seule commande : quatre couverts, pas huit.
    assert (sale["bills"], sale["orders"], sale["covers"]) == (3, 2, 4)
    assert sale["average"] == "17.00"
    assert D(sale["total_ht"]) + sum(D(t["amount"]) for t in sale["taxes"]) == D("34.00")
    for block in ("families", "items", "servers"):
        assert sum(D(row["total"]) for row in sale[block]) == D("34.00")
    assert {row["name"]: row["quantity"] for row in sale["items"]} == {"Poulet": "2", "Primus": "3"}
    served_by = {row["name"]: (row["orders"], row["covers"]) for row in sale["servers"]}
    assert served_by["Léa N"] == (1, 4)
    assert report["payments"] == [
        {"method": "ESP", "currency": "USD", "count": 3, "amount": "34.00", "tips": "1.00"}
    ]
    assert report["tips"] == [{"server": "Léa N", "currency": "USD", "amount": "1.00"}]
    (lost,) = report["cancellations"]
    assert (lost["item"], lost["amount"], lost["prepared"]) == ("Poulet", "12.50", True)
    (back,) = report["refunds"]
    assert (back["amount"], back["given_back"], back["reason"]) == ("15.50", True, "Plat froid")
    assert report["cash"] == [] and report["session"] is None


def test_what_was_not_paid_shows_with_its_reason(till):  # noqa: F811
    (gone,) = ask(served(till, (till.dish, 1)), till)
    pay(gone, till, {"method_id": till.cash.pk, "amount": 10}, reason="Client parti")
    (row,) = day(till)["unpaid"]
    assert (row["amount"], row["reason"]) == ("2.50", "Client parti")


def test_a_validated_report_never_moves(pair):
    (bill,) = ask(served(pair, (pair.dish, 1)), pair)
    pay(bill, pair, {"method_id": pair.cash.pk, "tip": "1"})
    refused("SESSION_NON_FERMEE", reports.of_session, pair.session)
    closed = shut(pair.session, pair.user, USD="12.50")
    early = reports.of_session(closed)
    (drawer,) = [row for row in early["cash"] if row["currency"] == "USD"]
    assert (drawer["expected"], drawer["counted"], drawer["difference"]) == (
        "13.50",
        "12.50",
        "-1.00",
    )
    assert early["session"]["validated_at"] is None and not SessionReport.objects.exists()
    valid = cash.validate(closed.pk, user_id=str(pair.max.user.pk))
    kept = reports.of_session(valid)
    assert kept["session"]["validated_by"] == "Max N"
    # Un avoir le lendemain va dans la caisse de celui qui rembourse, pas dans ce rapport.
    cash.move(pair.other, "depot", D(50), "USD", reason="Monnaie")
    with as_max(pair) as chief:
        bills.refund(bill.pk, actor=chief, key="r", reason="Erreur")
    assert reports.of_session(valid) == kept and kept["refunds"] == []
    shut(pair.other, pair.max.user, pair.user)
    late = reports.of_session(CashSession.objects.get(pk=pair.other.pk))
    assert [row["amount"] for row in late["refunds"]] == ["12.50"]
    with pytest.raises(DatabaseError), transaction.atomic():
        SessionReport.objects.update(content={})


def test_a_session_without_sales_keeps_no_report(pair):
    shut(pair.other, pair.max.user, pair.user)
    assert not SessionReport.objects.exists()


def test_a_service_is_the_one_of_the_opening(till):  # noqa: F811
    services = [
        {"name": "Déjeuner", "start": "12:00", "end": "15:00"},
        {"name": "Nuit", "start": "22:00", "end": "02:00"},
    ]
    place = outlets.update(till.place.pk, expected_version=till.place.version, services=services)
    zone = ZoneInfo(
        Establishment.objects.get(pk=till.establishment.pk).timezone or "Africa/Kinshasa"
    )
    for hour, dish in ((14, till.dish), (1, till.drink), (15, till.drink)):
        order = served(till, (dish, 1), table_id=None, covers=None)
        at = datetime(2026, 6, 1, hour, 0, tzinfo=zone)
        Order.objects.filter(pk=order.pk).update(opened_at=at)
        (bill,) = ask(order, till)
        pay(bill, till)

    def total(**options):
        return day(till, **options)["sales"][0]["total"]

    assert total(outlet_id=place.pk, service="Déjeuner") == "12.50"
    assert total(outlet_id=place.pk, service="Nuit") == "3.00"
    assert total(outlet_id=place.pk) == total() == "18.50"
    refused("SERVICE_SANS_LIEU", day, till, service="Nuit")
    refused("SERVICE_INCONNU", day, till, outlet_id=place.pk, service="Brunch")
    now = today(till.establishment.pk)
    refused("PERIODE_TROP_LONGUE", day, till, start=now - timedelta(days=31))
    assert day(till, start=now - timedelta(days=1), end=now - timedelta(days=1))["sales"] == []


def test_every_right_and_format_through_the_api(client, pair):
    (bill,) = ask(served(pair, (pair.dish, 1)), pair)
    pay(bill, pair)
    order = begin(pair)
    boss_of_room, cashier = pair.max, person(pair, "Eva", "caissier")

    def call(method, name, body=None, args=(), user=None, **query):
        client.force_login((user or pair).user)
        response = getattr(client, method)(
            reverse(name, args=args) if not query else f"{reverse(name, args=args)}?{query['q']}",
            body,
            content_type="application/json",
            headers={
                "X-Organisation-Id": str(pair.organisation.pk),
                "X-Establishment-Id": str(pair.establishment.pk),
            },
        )
        kind = response["Content-Type"]
        return response.status_code, response.json() if "json" in kind else response.content

    status, found = call("get", "pos-session-orders", args=[pair.session.pk])
    assert (status, found["orders"][0]["id"]) == (200, str(order.pk))
    assert found["targets"] == [
        {"id": str(pair.other.pk), "register_name": pair.second.name, "cashier": "Max N"}
    ]
    body = {"session_id": str(pair.other.pk), "version": order.version}
    assert call("post", "pos-order-transfer", body, [order.pk])[1]["id"] == str(order.pk)
    body = {"session_id": str(pair.session.pk)}
    moved = call("post", "pos-session-transfer", body, [pair.other.pk], boss_of_room)
    assert moved == (200, {"count": 1})

    status, shown = call("get", "pos-report-days", user=boss_of_room)
    assert (status, shown["sales"][0]["total"]) == (200, "12.50")
    assert call("get", "pos-report-days", user=cashier)[0] == 403
    assert call("get", "pos-report-days", q="from=2026-02-02&to=2026-02-01")[0] == 400
    assert call("get", "pos-report-days-pdf")[1][:4] == b"%PDF"
    book = ZipFile(BytesIO(call("get", "pos-report-days-export")[1]))
    assert len([n for n in book.namelist() if n.startswith("xl/worksheets/sheet")]) == 14
    assert AuditLog.objects.filter(action="pos_report.export").exists()

    shifts.transfer_all(pair.session, actor=boss(pair), session_id=pair.other.pk)
    args = [pair.session.pk]
    assert call("get", "pos-report-session", args=args)[0] == 409
    shut(pair.session, pair.user)
    _, index = call("get", "pos-report-index")
    assert [row["id"] for row in index["sessions"]] == [str(args[0])]
    assert index["outlets"][0]["name"] == pair.place.name
    assert call("get", "pos-report-session", args=args, user=boss_of_room)[0] == 200
    # Le caissier n'ouvre que le rapport de sa propre caisse.
    assert call("get", "pos-report-session", args=args, user=cashier)[0] == 404
    assert call("get", "pos-report-session-pdf", args=args)[1][:4] == b"%PDF"
    assert call("get", "pos-report-session-export", args=args)[1][:2] == b"PK"


# Offert aux ressources humaines (spécifications RH, 4.2 et 7.4).


def test_the_tips_still_kept(till):  # noqa: F811
    from apps.pos.services import staffing

    (first,) = ask(served(till, (till.dish, 1)), till)
    pay(first, till, {"method_id": till.cash.pk, "tip": "2"})
    eid, now = till.establishment.pk, today(till.establishment.pk)
    (tip,) = staffing.tips(eid, outlet_id=till.place.pk, first=now, last=now)
    assert (tip.amount, tip.currency, tip.server, tip.day) == (D(2), "USD", "Test ALPHA", now)
    assert tip.payment_id == collected().get().pk
    assert staffing.tips(eid, outlet_id=uuid.uuid4()) == []
    assert staffing.tips(eid, last=now - timedelta(days=1)) == []
    assert staffing.taken_back([tip.payment_id]) == set()
    payments.reverse(tip.payment_id, reason="Erreur", idempotency_key="x")
    assert staffing.tips(eid) == []
    assert staffing.taken_back([tip.payment_id]) == {tip.payment_id}


def test_the_usual_covers_of_a_day(till):  # noqa: F811
    from apps.pos.services import staffing

    eid, now = till.establishment.pk, today(till.establishment.pk)
    week = timedelta(days=7)
    for weeks, covers in ((1, 10), (2, 21), (5, 90)):
        order = begin(till, covers=covers)
        add(order, boss(till), till.dish)
        pay(ask(send(order, boss(till)), till)[0], till)
        Order.objects.filter(pk=order.pk).update(business_date=now - weeks * week)
    assert staffing.served(eid, now - week, now) == {now - week: 10}
    found = staffing.expected(eid, now, now + week)
    # Deux des quatre mêmes jours passés ont servi ; le cinquième est trop ancien.
    assert found[now] == {"reserved": 0, "average": D("15.5")} == found[now + week]
    assert found[now + timedelta(days=1)]["average"] is None
