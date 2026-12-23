"""Mode hors ligne : reprise des opérations, conflits, clôture et terminaux (section 9 ; V-L9)."""

import uuid
from datetime import timedelta
from decimal import Decimal

import pytest
from django.db import DatabaseError, transaction
from django.urls import reverse
from django.utils import timezone

from apps.core.context import tenant_context
from apps.core.models import AuditLog, Notification
from apps.pos import pdf
from apps.pos.models import (
    Bill,
    Order,
    OrderLine,
    PreparationTicket,
    SyncOperation,
    TerminalPresence,
)
from apps.pos.services import (
    bills,
    menu,
    orders,
    pins,
    preparation,
    sync,
    terminals,
)
from apps.pos.services.clock import day_of
from apps.socle.models import Invoice, Payment
from apps.socle.services import cash

from .test_bills import ask, boss, pay, setting, till, way  # noqa: F401 (fixture)
from .test_menu import group, here, item
from .test_orders import add, alpha, begin  # noqa: F401 (fixture)
from .test_preparation import kitchen, person, refused, send, tablet  # noqa: F401 (fixture)

pytestmark = pytest.mark.django_db
D = Decimal


@pytest.fixture
def cut(till):  # noqa: F811
    """Un terminal dont la caissière a ouvert la caisse, puis perdu le réseau il y a une heure."""
    type(till.session).objects.filter(pk=till.session.pk).update(
        opened_at=timezone.now() - timedelta(hours=8)
    )
    setting(till, "pos.offline_cash", True)
    till.device = device(till)
    return till


def device(tenant, name="T1"):
    terminal, code = terminals.create(outlet_id=tenant.place.pk, name=name, **here(tenant))
    terminal, _ = terminals.pair(tenant.establishment.pk, code)
    sync.met(terminal, tenant.user.pk)
    return terminal


def step(tenant, kind, ref, ago=60, user=None, **payload):
    return {
        "operation_id": uuid.uuid4(),
        "kind": kind,
        "user_id": (user or tenant.user).pk,
        "entered_at": timezone.now() - timedelta(minutes=ago),
        "order_ref": str(ref),
        "payload": {k: str(v) if isinstance(v, (uuid.UUID, D)) else v for k, v in payload.items()},
    }


def opening(tenant, ref, **options):
    options = {"table_id": tenant.table.pk, "covers": 2, "mode": "sur_place", **options}
    return step(tenant, "ouvrir", ref, **{"session_id": tenant.session.pk, **options})


def line(tenant, ref, dish, price, quantity=1, **options):
    return step(
        tenant, "ligne", ref, item_id=dish.pk, unit_price=price, quantity=quantity, **options
    )


def paying(tenant, ref, total, **options):
    options = {
        "session_id": tenant.session.pk,
        "method_id": tenant.cash.pk,
        "total": total,
        "amount": total,
        "reference": f"P-{str(ref)[:4]}",
        **options,
    }
    return step(tenant, "encaisser", ref, **options)


def meal(tenant, ref, **options):
    return [
        opening(tenant, ref, **options),
        line(tenant, ref, tenant.dish, "12.5", 2),
        step(tenant, "envoyer", ref),
        paying(tenant, ref, "25"),
    ]


def receive(terminal, rows, remaining=0, late=timedelta(0)):
    return sync.receive(
        terminal, sent_at=timezone.now() - late, operations=rows, remaining=remaining
    )


def states(rows):
    return [(op.status, op.refusal_code) for op in rows]


OK = ("appliquee", "")


def paid():
    return Payment.objects.filter(origin_type="pos_bill")


def issued():
    return Invoice.objects.filter(origin_type="pos_bill")


# Reprise (9.3).


def test_a_meal_taken_offline_becomes_an_invoice(cut, monkeypatch):
    ref = uuid.uuid4()
    rows = meal(cut, ref)
    done = receive(cut.device, rows)
    assert states(done) == [OK] * 4
    order = Order.objects.get(idempotency_key=str(ref))
    assert (order.status, order.server_id, order.covers) == ("cloturee", cut.user.pk, 2)
    assert order.opened_at < timezone.now() - timedelta(minutes=59)
    bill = order.bills.get()
    assert bill.settled_at < timezone.now() - timedelta(minutes=59)
    assert bill.invoice.number and bill.invoice.receipt_reference == f"P-{str(ref)[:4]}"
    assert cash.expected(cut.session) == {"USD": D("25.0000")}
    assert not sync.conflicts(cut.establishment.pk)
    # La référence du reçu provisoire se lit sur le ticket.
    seen = []
    monkeypatch.setattr(pdf, "_strip", lambda story, _: seen.append(story) or b"")
    bills.ticket(bill.pk, boss(cut))
    text = " ".join(row.text for row in seen[0] if hasattr(row, "text"))
    assert f"P-{str(ref)[:4]}" in text and bill.invoice.number in text


def test_fifty_operations_sent_twice_have_fifty_effects(cut):
    """RG-HLI-05 et 15.1."""
    rows = []
    for _ in range(12):
        rows += meal(cut, uuid.uuid4(), table_id=None, covers=None, mode="comptoir")
    ref = uuid.uuid4()
    rows += [opening(cut, ref), line(cut, ref, cut.drink, 3)]
    assert len(rows) == 50
    first, second = receive(cut.device, rows), receive(cut.device, rows)
    assert [op.pk for op in first] == [op.pk for op in second]
    assert states(first) == [OK] * 50
    counts = (SyncOperation, 50), (Order, 13), (OrderLine, 13)
    for model, count in counts:
        assert model.objects.count() == count
    assert (paid().count(), issued().count()) == (12, 12)
    assert cash.expected(cut.session) == {"USD": D(300)}


def test_three_terminals_keep_the_numbering_continuous(cut):
    others = [cut.device, device(cut, "T2"), device(cut, "T3")]
    for _ in range(2):
        for terminal in others:
            assert states(receive(terminal, meal(cut, uuid.uuid4())))[-1] == OK
    values = sorted(issued().values_list("number_value", flat=True))
    assert values == list(range(values[0], values[0] + 6))
    numbers = sorted(Order.objects.values_list("number", flat=True))
    assert numbers == [1, 2, 3, 4, 5, 6]


def test_a_wrong_device_clock_is_corrected(cut):
    """L'appareil retarde de deux jours : seul compte le temps écoulé depuis la saisie."""
    ref, wrong = uuid.uuid4(), timedelta(days=2)
    row = opening(cut, ref)
    row["entered_at"] -= wrong
    assert states(receive(cut.device, [row], late=wrong)) == [OK]
    order = Order.objects.get()
    assert abs(order.opened_at - (timezone.now() - timedelta(minutes=60))) < timedelta(minutes=1)


def test_an_online_order_continues_offline(cut):
    """Les gestes restés sans réponse et renvoyés hors ligne ne comptent qu'une fois (14.3)."""
    order = begin(cut)
    tap = uuid.uuid4()
    add(order, boss(cut), cut.dish, operation_id=tap)
    again = line(cut, order.pk, cut.dish, "12.5")
    again["operation_id"] = tap
    rows = [again, line(cut, order.pk, cut.drink, 3), step(cut, "envoyer", order.pk)]
    done = receive(cut.device, [*rows, paying(cut, order.pk, "15.5")])
    assert states(done) == [OK] * 4
    assert Order.objects.get().bills.get(status="reglee").total == D("15.5")


def test_a_payment_already_taken_online_counts_once(cut):
    order = begin(cut)
    add(order, boss(cut), cut.dish)
    send(order, boss(cut))
    (bill,) = ask(order, cut)
    pay(bill, cut, key="panneau-1")
    (op,) = receive(cut.device, [paying(cut, order.pk, "12.5", key="panneau-1")])
    assert (op.status, op.bill_id) == ("appliquee", bill.pk)
    assert paid().count() == 1


def test_change_and_tip_follow_the_terminal(cut):
    ref = uuid.uuid4()
    rows = meal(cut, ref)
    rows[-1] = paying(cut, ref, "25", tip="2", tendered="30")
    assert states(receive(cut.device, rows)) == [OK] * 4
    row = paid().get()
    assert (row.amount, row.tip, row.details["change"]) == (D(25), D(2), "3.00")


def test_a_set_menu_keeps_the_price_and_dishes_of_the_terminal(cut):
    side = item(cut, name="Frites", category_id=cut.food.pk, price=4)
    formula = item(
        cut,
        name="Midi",
        category_id=cut.food.pk,
        price=15,
        is_menu=True,
        steps=[
            {"name": "Plat", "course": "plat", "choices": [{"item_id": cut.dish.pk}]},
            {"name": "Extra", "course": "", "choices": [{"item_id": side.pk, "supplement": 1}]},
        ],
    )
    # La carte change pendant la coupure : le menu vendu reste celui du terminal.
    menu.update_item(formula.pk, expected_version=formula.version, price=18)
    ref = uuid.uuid4()
    choices = [
        {"item_id": str(cut.dish.pk), "course": "plat", "supplement": "0"},
        {"item_id": str(side.pk), "course": "", "supplement": "1"},
    ]
    done = receive(
        cut.device,
        [
            opening(cut, ref),
            step(cut, "menu", ref, item_id=formula.pk, price="15", quantity=2, choices=choices),
        ],
    )
    assert states(done) == [OK] * 2
    assert orders.summary(done[1].order)["total"] == D(32)
    assert done[1].notices == [{"kind": "prix_different", "detail": "Midi : 15.00 USD / 18.00 USD"}]


# Écarts signalés, rien n'est perdu (9.3).


def test_sold_out_archived_and_repriced_dishes_are_kept(cut):
    cooking = group(cut, options=[{"name": "Fromage", "price": 1}])
    menu.set_availability(cut.dish.pk, sold_out=True)
    menu.set_item_archived(cut.drink.pk, True)
    option = cooking.options.get()
    ref = uuid.uuid4()
    done = receive(
        cut.device,
        [
            opening(cut, ref),
            line(cut, ref, cut.dish, "11", options={str(option.pk): "2"}),
            line(cut, ref, cut.drink, 3),
            step(cut, "envoyer", ref),
        ],
    )
    assert states(done) == [OK] * 4
    assert [n["kind"] for n in done[1].notices] == ["article_epuise", "prix_different"] + [
        "prix_different"
    ]
    assert [n["kind"] for n in done[2].notices] == ["article_archive"]
    assert orders.summary(done[1].order)["total"] == D(16)


def test_a_table_taken_meanwhile_keeps_both_orders(cut):
    begin(cut)
    done = receive(cut.device, [opening(cut, uuid.uuid4())])
    assert (done[0].status, done[0].notices) == (
        "appliquee",
        [{"kind": "table_occupee", "detail": "1"}],
    )
    assert Order.objects.filter(status="ouverte", table=cut.table).count() == 2
    (op,) = sync.conflicts(cut.establishment.pk)
    sync.resolve(op.pk, user_id=cut.user.pk, action="acquitter")
    assert not sync.conflicts(cut.establishment.pk)
    refused("CONFLIT_TRAITE", sync.resolve, op.pk, user_id=cut.user.pk, action="acquitter")


def test_a_suspended_account_keeps_its_sale_and_is_reported(cut):
    lea = person(cut, "Léa", "chef_de_salle")
    sync.met(cut.device, lea.user.pk)
    lea.membership.status = "suspended"
    lea.membership.save()
    (op,) = receive(cut.device, [opening(cut, uuid.uuid4(), user=lea.user)])
    assert (op.status, op.order.server_id) == ("appliquee", lea.user.pk)
    assert op.notices == [{"kind": "compte_suspendu", "detail": "Léa N"}]


def test_someone_who_never_used_the_terminal_is_blocked(cut):
    stranger = person(cut, "Max", "chef_de_salle")
    (op,) = receive(cut.device, [opening(cut, uuid.uuid4(), user=stranger.user)])
    assert states([op]) == [("bloquee", "PERSONNE_INCONNUE")]
    assert op.author_id is None and not Order.objects.exists()


def test_a_closed_register_moves_the_money_to_the_open_day(cut):
    """La caisse a été fermée avant la reprise : la recette va sur la caisse ouverte, en retard."""
    old, ref = cut.session, uuid.uuid4()
    rows = meal(cut, ref)
    cash.start_closing(old.pk, user_id=cut.user.pk)
    cash.close(old.pk, user_id=cut.user.pk, counted={"USD": 0})
    blocked = receive(cut.device, rows)
    assert states(blocked) == [
        ("bloquee", "AUCUNE_CAISSE_OUVERTE"),
        *[("bloquee", "OPERATION_PRECEDENTE")] * 3,
    ]
    assert not Order.objects.exists()
    fresh = cash.open(cut.drawer.pk, user_id=cut.user.pk)
    # Rien n'est à ressaisir : la commande entière se rejoue dans l'ordre.
    op = sync.resolve(blocked[0].pk, user_id=cut.user.pk, action="rejouer")
    assert op.status == "appliquee"
    today = day_of(cut.establishment.pk)
    assert op.notices == [{"kind": "en_retard", "detail": f"{today:%d/%m/%Y}"}]
    bill = Bill.objects.get()
    assert (bill.session_id, bill.business_date) == (fresh.pk, today)
    assert cash.expected(fresh) == {"USD": D(25)}


# Ce qui attend une décision.


def test_a_different_amount_waits_for_a_manager(cut):
    order = begin(cut)
    add(order, boss(cut), cut.dish)
    send(order, boss(cut))
    # Un autre terminal a ajouté une boisson pendant que celui-ci encaissait.
    add(order, boss(cut), cut.drink)
    send(order, boss(cut))
    (op,) = receive(cut.device, [paying(cut, order.pk, "12.5")])
    assert op.refusal_code == "MONTANT_DIFFERENT"
    assert "12.50 USD" in op.refusal_message and "15.50 USD" in op.refusal_message
    assert not paid().exists() and not issued().exists()
    alert = Notification.objects.filter(kind="sync.conflicts")
    assert alert.exists()
    again = sync.resolve(op.pk, user_id=cut.user.pk, action="rejouer")
    assert again.status == "bloquee"
    resolve = {"user_id": cut.user.pk, "action": "ecarter"}
    refused("MOTIF_OBLIGATOIRE", sync.resolve, op.pk, **resolve)
    done = sync.resolve(op.pk, reason="Réencaissé au comptoir", **resolve)
    assert (done.status, done.resolved_by_id) == ("ecartee", cut.user.pk)
    trace = AuditLog.objects.filter(action="sync_operation.resolve").order_by("created_at").last()
    assert trace.after["reason"] == "Réencaissé au comptoir"
    with pytest.raises(DatabaseError), transaction.atomic():
        SyncOperation.objects.filter(pk=op.pk).update(status="appliquee")


def test_an_order_closed_elsewhere_refuses_new_dishes(cut):
    order = begin(cut)
    add(order, boss(cut), cut.dish)
    send(order, boss(cut))
    (bill,) = ask(order, cut)
    pay(bill, cut)
    done = receive(cut.device, [line(cut, order.pk, cut.drink, 3), step(cut, "envoyer", order.pk)])
    assert [op.refusal_code for op in done] == ["COMMANDE_FERMEE", "OPERATION_PRECEDENTE"]
    assert len(sync.conflicts(cut.establishment.pk)) == 2


def test_unreadable_or_unknown_operations_never_stop_the_queue(cut):
    ref = uuid.uuid4()
    done = receive(
        cut.device,
        [
            line(cut, "nulle part", cut.dish, 1),
            line(cut, uuid.uuid4(), cut.dish, "-1"),
            step(cut, "ouvrir", uuid.uuid4(), session_id="x", mode="sur_place"),
            opening(cut, uuid.uuid4(), session_id=uuid.uuid4()),
            opening(cut, ref),
        ],
    )
    codes = [op.refusal_code for op in done]
    assert codes == [
        "COMMANDE_INCONNUE",
        "OPERATION_INVALIDE",
        "OPERATION_INVALIDE",
        "CAISSE_INCONNUE",
        "",
    ]
    assert Order.objects.count() == 1


def test_only_cash_of_ones_own_register(cut):
    card = way(cut, "CARTE2", "carte")
    ref = uuid.uuid4()
    rows = [*meal(cut, ref)[:3], paying(cut, ref, "25", method_id=card.pk)]
    assert receive(cut.device, rows)[-1].refusal_code == "MOYEN_INTERDIT"
    lea = person(cut, "Léa", "caissier")
    sync.met(cut.device, lea.user.pk)
    order = begin(cut, table_id=None, covers=None)
    add(order, boss(cut), cut.dish)
    send(order, boss(cut))
    (op,) = receive(cut.device, [paying(cut, order.pk, "12.5", user=lea.user)])
    assert op.refusal_code == "CAISSE_INCONNUE"


def test_cash_taken_while_forbidden_is_kept_and_reported(cut):
    setting(cut, "pos.offline_cash", False)
    done = receive(cut.device, meal(cut, uuid.uuid4()))
    assert done[-1].notices == [{"kind": "encaissement_interdit", "detail": ""}]
    assert paid().count() == 1


def test_a_late_send_never_goes_below_zero_and_is_marked(kitchen):  # noqa: F811
    kitchen.device = device(kitchen)
    menu.set_availability(kitchen.dish.pk, sold_out=False, remaining_quantity=1)
    ref = uuid.uuid4()
    type(kitchen.session).objects.update(opened_at=timezone.now() - timedelta(hours=8))
    rows = [
        opening(kitchen, ref),
        line(kitchen, ref, kitchen.dish, "12.5", 3),
        step(kitchen, "envoyer", ref),
        step(kitchen, "envoyer", ref),  # Plus rien à envoyer : sans effet, sans conflit.
    ]
    assert states(receive(kitchen.device, rows)) == [OK] * 4
    kitchen.dish.refresh_from_db()
    assert kitchen.dish.remaining_quantity == 0
    ticket = PreparationTicket.objects.get()
    assert ticket.offline and ticket.status == "envoye"
    assert ticket.sent_at < timezone.now() - timedelta(minutes=59)
    assert list(preparation.board(kitchen.establishment.pk)) == [ticket]


# Caisse et terminal (RG-SRV-05 et RG-HLI-06).


def test_a_register_waits_for_the_queue_of_its_terminals(cut):
    order = begin(cut)
    receive(cut.device, [], remaining=3)
    close = {"user_id": cut.user.pk}
    refused("SYNCHRONISATION_REQUISE", cash.start_closing, cut.session.pk, **close)
    (op,) = receive(cut.device, [paying(cut, order.pk, "4")], remaining=0)
    refused("SYNCHRONISATION_REQUISE", cash.start_closing, cut.session.pk, **close)
    sync.resolve(op.pk, user_id=cut.user.pk, action="ecarter", reason="Erreur")
    refused("COMMANDES_OUVERTES", cash.start_closing, cut.session.pk, **close)


def test_a_terminal_with_a_queue_is_only_removed_with_a_reason(cut):
    receive(cut.device, [], remaining=2)
    refused("FILE_NON_VIDE", terminals.revoke, cut.device.pk)
    assert terminals.revoke(cut.device.pk, reason="Tablette volée").status == "revoque"
    trace = AuditLog.objects.get(action="terminal.abandon_queue")
    assert trace.after == {"operations": 2, "reason": "Tablette volée"}
    cash.start_closing(cut.session.pk, user_id=cut.user.pk)


# Routes et droits.


def test_the_device_gets_what_it_needs_and_no_customer(tablet, client):  # noqa: F811
    tablet.cash = way(tablet, "ESP", "especes")
    way(tablet, "CARTE2", "carte")
    _, token = pins.login(tablet.terminal, tablet.max.pin.pk, "9173")
    client.force_login(tablet.shared.user)
    headers = {
        "X-Organisation-Id": str(tablet.organisation.pk),
        "X-Establishment-Id": str(tablet.establishment.pk),
        "X-Terminal-Key": tablet.key,
    }

    def call(method, name, body=None, **extra):
        response = getattr(client, method)(
            reverse(f"pos-sync-{name}"),
            data=body,
            content_type="application/json",
            headers={**headers, **extra},
        )
        return response.status_code, response.json()

    status, body = call("get", "bootstrap", **{"X-Server-Token": token})
    assert status == 200
    assert (body["person_id"], body["max_hours"]) == (str(tablet.max.user.pk), 12)
    assert body["cash"] is None  # Interdit par défaut, et Max n'a pas de caisse.
    assert body["service"]["reservations"] == []
    assert [row["name"] for row in body["menu"]["items"]]
    with tenant_context(organisation_id=tablet.organisation.pk, user_id=tablet.user.pk):
        assert TerminalPresence.objects.filter(user=tablet.max.user).exists()
        type(tablet.session).objects.update(opened_at=timezone.now() - timedelta(hours=8))
        row = opening(tablet, uuid.uuid4(), user=tablet.max.user)
    row = {**row, "operation_id": str(row["operation_id"]), "user_id": str(row["user_id"])}
    row["entered_at"] = row["entered_at"].isoformat()
    sent = {"sent_at": timezone.now().isoformat(), "remaining": 0, "operations": [row]}
    # Le compte de la tablette suffit pour envoyer ; la commande reste celle de Max.
    status, done = call("post", "operations", sent)
    assert (status, done[0]["status"]) == (200, "appliquee")
    status, error = call("get", "conflicts")
    assert (status, error["code"]) == (403, "PERMISSION_REFUSEE")
    client.force_login(tablet.max.user)
    status, rows = call("get", "conflicts")
    assert (status, rows) == (200, [])


def test_the_drawer_is_offered_only_where_it_is_allowed(cut):
    found = sync.drawer(cut.device, cut.user.pk)
    assert [row["name"] for row in found["methods"]] == ["ESP"]
    setting(cut, "pos.prices_include_tax", False)
    assert sync.drawer(cut.device, cut.user.pk) is None
    setting(cut, "pos.prices_include_tax", True)
    setting(cut, "pos.offline_cash", False)
    assert sync.drawer(cut.device, cut.user.pk) is None
