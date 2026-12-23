"""Envoi, préparation, annulations et codes PIN (sections 4.5, 5, 8.5 et 14.5 ; lot V-L3)."""

import datetime
import re
import uuid
from types import SimpleNamespace

import pytest
from django.db import DatabaseError, transaction
from django.urls import reverse
from django.utils import timezone
from rest_framework.exceptions import APIException

from apps.core.context import switch_context, tenant_context
from apps.core.models import AuditLog, DomainEvent, Membership, Notification, Role, User
from apps.core.services import rights
from apps.core.services.legal_entities import VersionConflict
from apps.core.services.roles import assign
from apps.pos.models import (
    Cancellation,
    MenuItem,
    OrderLine,
    OrderLineOption,
    Pin,
    PinAttempt,
    PreparationTicket,
    Station,
    Terminal,
)
from apps.pos.services import menu, orders, pins, preparation, stations, terminals

from .test_menu import category, group, here, item
from .test_orders import add, alpha, begin, boss, waiter  # noqa: F401 (fixture)

pytestmark = pytest.mark.django_db
PASSWORD = "mot-de-passe-de-test"
CHIEF = {"may_cancel": True, "sees_all": True}


def refused(expected, call, *args, **kwargs):
    with pytest.raises(APIException) as error:
        call(*args, **kwargs)
    assert error.value.get_codes() == expected


@pytest.fixture
def kitchen(alpha):  # noqa: F811
    """Un plat en cuisine, une boisson au bar, un article sans préparation."""
    cook, bar = Station.objects.get(name="Cuisine"), Station.objects.get(name="Bar")
    dishes = category(alpha, station_id=cook.pk)
    drinks = category(alpha, name="Boissons", station_id=bar.pk)
    alpha.dish = item(alpha, name="Poulet", category_id=dishes.pk)
    alpha.drink = item(alpha, name="Primus", category_id=drinks.pk, price=3)
    alpha.bread = item(alpha, name="Pain", category_id=dishes.pk, price=1, prepared=False)
    alpha.cook, alpha.bar = cook, bar
    return alpha


def manager(tenant):
    return orders.Actor(user_id=tenant.user.pk, **CHIEF)


def send(order, actor, **options):
    options.setdefault("operation_id", uuid.uuid4())
    options.setdefault("expected_version", orders.orders().get(pk=order.pk).version)
    return preparation.send(order.pk, actor=actor, **options)


def cancel(order, line, actor, **options):
    options.setdefault("reason", "Erreur de saisie")
    options.setdefault("expected_version", orders.orders().get(pk=order.pk).version)
    return preparation.cancel_line(line.pk, actor=actor, **options)


def line_of(order, dish):
    return order.lines.get(item=dish)


# Envoi (5.1).


def test_each_station_gets_one_ticket(kitchen):
    order, actor = begin(kitchen), boss(kitchen)
    for dish in (kitchen.dish, kitchen.drink, kitchen.bread):
        add(order, actor, dish)
    operation = uuid.uuid4()
    first = send(order, actor, operation_id=operation)
    # Le même envoi reçu deux fois, avec la version d'avant : un seul effet (RG-PRE-01).
    again = send(order, actor, operation_id=operation, expected_version=1)
    assert again.version == first.version
    tickets = order.tickets.order_by("number")
    assert [(t.number, t.station.name) for t in tickets] == [(1, "Bar"), (2, "Cuisine")]
    assert line_of(order, kitchen.dish).status == "envoyee"
    bread = line_of(order, kitchen.bread)
    assert (bread.status, bread.ticket_id) == ("servie", None)  # RG-PRE-02.
    refused("RIEN_A_ENVOYER", send, order, actor)
    with pytest.raises(VersionConflict):
        send(order, actor, expected_version=1)
    refused("ELEMENT_UTILISE", stations.set_archived, kitchen.cook.pk, True)


def test_one_course_leaves_while_the_other_waits(kitchen):
    order, actor = begin(kitchen), boss(kitchen)
    add(order, actor, kitchen.dish, course="plat")
    add(order, actor, kitchen.drink, course="dessert")
    add(order, actor, kitchen.drink)
    send(order, actor, courses=["plat", ""])
    statuses = dict(order.lines.values_list("course", "status"))
    assert statuses == {"plat": "envoyee", "": "envoyee", "dessert": "saisie"}
    assert orders.open_in(kitchen.place).get().unsent
    send(order, actor)
    assert list(order.tickets.values_list("number", flat=True).order_by("number")) == [1, 2, 3]


def test_the_last_item_goes_to_one_table_only(kitchen):
    actor = boss(kitchen)
    first, second = begin(kitchen), begin(kitchen, share=True)
    add(first, actor, kitchen.dish)
    add(second, actor, kitchen.dish)
    menu.set_availability(kitchen.dish.pk, sold_out=False, remaining_quantity=1)
    send(first, actor)
    refused("ARTICLE_EPUISE", send, second, actor)
    assert not second.tickets.exists()
    assert DomainEvent.objects.filter(kind="menu_item.sold_out").count() == 1
    # Annulé avant préparation, le plat redevient disponible.
    cancel(first, line_of(first, kitchen.dish), manager(kitchen))
    assert MenuItem.objects.get(pk=kitchen.dish.pk).remaining_quantity == 1
    send(second, actor)


def test_a_sent_line_is_frozen(kitchen):
    options = group(kitchen)
    dish = item(kitchen, name="Steak", category_id=kitchen.dish.category_id)
    menu.update_item(dish.pk, expected_version=dish.version, group_ids=[options.pk])
    order, actor = begin(kitchen), boss(kitchen)
    add(order, actor, dish, option_ids=[options.options.first().pk])
    send(order, actor)
    line = line_of(order, dish)
    refused(
        "LIGNE_DEJA_ENVOYEE", orders.update_line, line.pk, actor=actor, expected_version=3, note="x"
    )
    refused("LIGNE_DEJA_ENVOYEE", orders.remove_line, line.pk, actor=actor, expected_version=3)
    rows, chosen = OrderLine.objects.filter(pk=line.pk), OrderLineOption.objects.filter(line=line)
    for attempt in (
        lambda: rows.update(unit_price=1),
        lambda: rows.update(quantity=5),
        lambda: rows.update(status="saisie"),
        lambda: rows.update(note="x"),
        lambda: rows._raw_delete("default"),
        lambda: chosen.update(price=9),
        lambda: chosen.delete(),
    ):
        with pytest.raises(DatabaseError), transaction.atomic():
            attempt()
    # Le même article saisi après l'envoi forme une nouvelle ligne.
    add(order, actor, dish, option_ids=[options.options.first().pk])
    assert order.lines.count() == 2


# Préparation (5.2).


def test_the_kitchen_moves_a_ticket_and_the_room_sees_it(kitchen):
    order, actor = begin(kitchen), boss(kitchen)
    add(order, actor, kitchen.dish)
    version = send(order, actor).version
    ticket = order.tickets.get()
    assert [t.pk for t in preparation.board(kitchen.establishment.pk, kitchen.cook.pk)] == [
        ticket.pk
    ]
    assert not preparation.board(kitchen.establishment.pk, kitchen.bar.pk)
    preparation.start(ticket.pk)
    preparation.ready(ticket.pk)
    assert orders.open_in(kitchen.place).get().ready
    assert line_of(order, kitchen.dish).status == "prete"
    preparation.start(ticket.pk)  # Geste de trop : retour en préparation.
    assert line_of(order, kitchen.dish).status == "envoyee"
    preparation.ready(ticket.pk)
    # La cuisine ne change pas la version : elle ne gêne pas la saisie en salle.
    assert orders.orders().get(pk=order.pk).version == version
    old = timezone.now() - datetime.timedelta(minutes=16)
    PreparationTicket.objects.update(ready_at=old)
    assert not preparation.board(kitchen.establishment.pk)
    preparation.serve(ticket.pk, actor=actor)
    assert line_of(order, kitchen.dish).status == "servie"
    refused("ENVOI_SERVI", preparation.start, ticket.pk)


# Annulation après l'envoi (4.5).


def test_cancelling_a_sent_line_needs_the_right_and_a_reason(kitchen):
    server = waiter()
    order = begin(kitchen, server)
    add(order, server, kitchen.dish, quantity=3)
    add(order, server, kitchen.drink)
    refused("LIGNE_NON_ENVOYEE", cancel, order, line_of(order, kitchen.dish), server)
    send(order, server)
    line = line_of(order, kitchen.dish)
    refused("ACCORD_REQUIS", cancel, order, line, server)
    refused("ACCORD_REQUIS", orders.cancel, order.pk, actor=server, expected_version=4, reason="x")
    refused("MOTIF_OBLIGATOIRE", cancel, order, line, manager(kitchen), reason=" ")
    refused("QUANTITE_INVALIDE", cancel, order, line, manager(kitchen), quantity=4)

    cancel(order, line, server, quantity=1, approver_id=kitchen.user.pk)
    line.refresh_from_db()
    assert (line.quantity, line.active_quantity, line.status) == (3, 2, "envoyee")
    assert str(orders.summary(order)["total"]) == "28.00"
    entry = Cancellation.objects.get()
    assert (entry.requested_by_id, entry.approved_by_id) == (server.user_id, kitchen.user.pk)
    assert not entry.prepared
    traced = AuditLog.objects.get(action="order_line.cancel").after
    assert (traced["quantity"], traced["approved_by"]) == (2, str(kitchen.user.pk))

    # Le poste voit l'annulation jusqu'à ce qu'il la lise, même si une autre arrive.
    ticket = line.ticket
    preparation.ready(ticket.pk)
    cancel(order, line, manager(kitchen))
    late = Cancellation.objects.exclude(pk=entry.pk).get()
    assert late.prepared  # Déjà prêt : une perte, même non déclarée.
    assert late.approved_by_id is None
    ticket.refresh_from_db()
    assert ticket.status == "annule"
    preparation.acknowledge(ticket.pk, [entry.pk])
    assert ticket.pk in [t.pk for t in preparation.board(kitchen.establishment.pk)]
    preparation.acknowledge(ticket.pk, [late.pk])
    assert ticket.pk not in [t.pk for t in preparation.board(kitchen.establishment.pk)]
    refused("LIGNE_ANNULEE", cancel, order, line, manager(kitchen))

    # Dernière ligne annulée : la commande l'est aussi.
    done = cancel(order, line_of(order, kitchen.drink), manager(kitchen), reason="Client parti")
    assert (done.status, done.cancel_reason) == ("annulee", "Client parti")
    assert str(orders.summary(done)["total"]) == "0.00"
    assert DomainEvent.objects.filter(kind="order_line.cancelled").count() == 3


def test_a_cancellation_never_changes(kitchen):
    order, actor = begin(kitchen), manager(kitchen)
    add(order, actor, kitchen.dish)
    add(order, actor, kitchen.drink)
    send(order, actor)
    done = orders.cancel(order.pk, actor=actor, expected_version=4, reason="Client parti")
    assert done.status == "annulee"
    assert set(order.lines.values_list("status", flat=True)) == {"annulee"}
    rows = Cancellation.objects.all()
    assert rows.count() == 2
    for attempt in (lambda: rows.update(reason="y"), lambda: rows.delete()):
        with pytest.raises(DatabaseError), transaction.atomic():
            attempt()


def test_the_database_refuses_a_foreign_ticket(kitchen, tenants):
    order, actor = begin(kitchen), boss(kitchen)
    add(order, actor, kitchen.dish)
    send(order, actor)
    ticket = order.tickets.get()
    beta = tenants[1]
    with tenant_context(organisation_id=beta.organisation.id, user_id=beta.user.id):
        assert not PreparationTicket.objects.filter(pk=ticket.pk).exists()
        assert not Pin.objects.exists()


# Codes PIN (8.5).


def person(tenant, first_name, role):
    user = User.objects.create_user(
        password=PASSWORD, first_name=first_name, last_name="N", status="actif"
    )
    membership = Membership.objects.create(user=user, status="active")
    assign(
        actor=None,
        membership_id=membership.pk,
        role_id=Role.objects.get(template_code=role).pk,
        scope="etablissements",
        establishment_ids=[tenant.establishment.pk],
    )
    return SimpleNamespace(user=user, membership=membership)


@pytest.fixture
def tablet(kitchen):
    """Tablette déclarée, ouverte avec un compte de serveur ; Léa sert, Max est chef de salle."""
    terminal, code = terminals.create(outlet_id=kitchen.place.pk, name="T1", **here(kitchen))
    kitchen.terminal, kitchen.key = terminals.pair(kitchen.establishment.pk, code)
    kitchen.shared = person(kitchen, "Tablette", "serveur")
    kitchen.lea = person(kitchen, "Léa", "serveur")
    kitchen.max = person(kitchen, "Max", "chef_de_salle")
    kitchen.lea.pin = define(kitchen.lea, "2580")
    kitchen.max.pin = define(kitchen.max, "9173")
    return kitchen


def define(who, code):
    return pins.define(who.membership, user=who.user, password=PASSWORD, code=code)


def test_a_pin_needs_the_password_and_some_care(tablet):
    refused("PIN_INVALIDE", define, tablet.lea, "123")
    refused("PIN_INVALIDE", define, tablet.lea, "12a4")
    for simple in ("0000", "1234", "8765"):
        refused("PIN_TROP_SIMPLE", define, tablet.lea, simple)
    refused(
        "IDENTIFIANTS_INVALIDES",
        pins.define,
        tablet.lea.membership,
        user=tablet.lea.user,
        password="faux",
        code="2468",
    )
    # Mot entier : ces quatre chiffres peuvent tomber dans un identifiant ou une empreinte.
    for rows in (Pin.objects.values(), AuditLog.objects.values()):
        assert not re.search(r"\b2580\b", str(list(rows)))


def test_five_failures_block_the_pin_on_that_terminal(tablet):
    for _ in range(4):
        refused("PIN_INCORRECT", pins.verify, tablet.terminal, tablet.lea.pin.pk, "1111")
    refused("PIN_BLOQUE", pins.verify, tablet.terminal, tablet.lea.pin.pk, "1111")
    refused("PIN_BLOQUE", pins.verify, tablet.terminal, tablet.lea.pin.pk, "2580")
    # Un responsable est prévenu ; les autres personnes ne sont pas gênées.
    alert = Notification.objects.get(membership=tablet.max.membership, kind="pin.locked")
    assert (alert.params["name"], alert.params["terminal"]) == ("Léa N", "T1")
    assert pins.verify(tablet.terminal, tablet.max.pin.pk, "9173")
    PinAttempt.objects.update(locked_until=timezone.now())
    assert pins.verify(tablet.terminal, tablet.lea.pin.pk, "2580")
    refused("PIN_INCORRECT", pins.verify, tablet.terminal, uuid.uuid4(), "2580")


def test_a_server_session_ends_with_its_cause(tablet):
    def open_session():
        _, token = pins.login(tablet.terminal, tablet.lea.pin.pk, "2580")
        return Terminal.objects.get(pk=tablet.terminal.pk), token

    terminal, token = open_session()
    assert pins.acting(terminal, token).pk == tablet.lea.pin.pk
    refused("SERVEUR_VERROUILLE", pins.acting, terminal, "autre")
    held = pins.rights_of(tablet.max.pin)
    assert held.has("order.create", tablet.establishment.pk)
    assert not held.has("customer.create", tablet.establishment.pk)
    assert rights.for_membership(tablet.max.membership.pk).has("customer.create")

    def ended():
        refused(
            "SERVEUR_VERROUILLE",
            pins.acting,
            Terminal.objects.get(pk=tablet.terminal.pk),
            token,
        )

    Membership.objects.filter(pk=tablet.lea.membership.pk).update(status="suspendue")
    ended()
    Membership.objects.filter(pk=tablet.lea.membership.pk).update(status="active")
    Terminal.objects.update(server_since=timezone.now() - datetime.timedelta(hours=13))
    ended()
    _, token = open_session()
    tablet.lea.pin = define(tablet.lea, "7410")
    ended()
    _, token = pins.login(tablet.terminal, tablet.lea.pin.pk, "7410")
    terminals.lock(tablet.terminal)
    ended()


def test_a_shift_through_the_api(client, tablet):
    """Léa se connecte par PIN, envoie, se fait refuser, puis Max donne son accord."""
    client.force_login(tablet.shared.user)
    base = {
        "X-Organisation-Id": str(tablet.organisation.id),
        "X-Establishment-Id": str(tablet.establishment.pk),
        "X-Terminal-Key": tablet.key,
    }

    def call(method, name, body=None, args=(), **extra):
        response = getattr(client, method)(
            reverse(f"pos-{name}", args=args),
            data=body,
            content_type="application/json",
            headers={**base, **extra},
        )
        content = response.json() if response.content else None
        return response.status_code, content

    _, screen = call("get", "terminal-servers")
    assert [(p["name"], p["approves"]) for p in screen["servers"]] == [
        ("Léa N", False),
        ("Max N", True),
    ]
    assert screen["lock_seconds"] == 60
    lea, chief = str(tablet.lea.pin.pk), str(tablet.max.pin.pk)
    status, error = call("post", "terminal-pin-login", {"pin_id": lea, "pin": "1111"})
    assert (status, error["code"]) == (409, "PIN_INCORRECT")
    assert PinAttempt.objects.get(pin=tablet.lea.pin).failed_count == 1  # Gardé malgré le refus.
    status, session = call("post", "terminal-pin-login", {"pin_id": lea, "pin": "2580"})
    assert (status, session["cancels_alone"]) == (200, False)
    as_lea = {"X-Server-Token": session["token"]}

    body = {"outlet_id": str(tablet.place.pk), "table_id": str(tablet.table.pk), "covers": 2}
    _, order = call("post", "order-list", body, **{"Idempotency-Key": "k", **as_lea})
    assert order["server_name"] == "Léa N"
    opened = AuditLog.objects.get(action="order.open")
    assert opened.actor_id == tablet.lea.user.pk
    # Le compte de la tablette, serveur lui aussi, ne voit pas la commande de Léa.
    assert call("get", "order", args=[order["id"]])[0] == 403
    tap = {"operation_id": str(uuid.uuid4()), "item_id": str(tablet.dish.pk), "quantity": 2}
    _, order = call("post", "line-list", tap, [order["id"]], **as_lea)
    sending = {"version": order["version"], "operation_id": str(uuid.uuid4())}
    status, order = call("post", "order-send", sending, [order["id"]], **as_lea)
    assert (status, order["tickets"][0]["station_name"]) == (200, "Cuisine")

    line = order["lines"][0]["id"]
    wanted = {"version": order["version"], "quantity": 1, "reason": "Client parti"}
    status, error = call("post", "line-cancel", wanted, [line], **as_lea)
    assert (status, error["code"]) == (403, "ACCORD_REQUIS")
    for approval, code in (
        ({"pin_id": chief, "pin": "0001"}, "PIN_INCORRECT"),
        ({"pin_id": lea, "pin": "2580"}, "PERMISSION_REFUSEE"),
    ):
        _, error = call("post", "line-cancel", {**wanted, "approval": approval}, [line], **as_lea)
        assert error["code"] == code
    approval = {"pin_id": chief, "pin": "9173"}
    status, order = call("post", "line-cancel", {**wanted, "approval": approval}, [line], **as_lea)
    entry = order["lines"][0]["cancellations"][0]
    assert (status, order["total"]) == (200, "12.50")
    assert (entry["requested_by_name"], entry["approved_by_name"]) == ("Léa N", "Max N")

    # Le PIN n'ouvre ni les réglages, ni un autre PIN ; un appareil non déclaré n'ouvre rien.
    _, chief_session = call("post", "terminal-pin-login", {"pin_id": chief, "pin": "9173"})
    as_chief = {"X-Server-Token": chief_session["token"]}
    assert call("get", "order", args=[order["id"]], **as_chief)[0] == 200
    assert call("get", "terminal-list", **as_chief)[0] == 403
    mine = {"password": PASSWORD, "pin": "4826"}
    assert call("put", "pin-mine", mine, **as_chief)[0] == 403
    assert call("get", "service", args=[body["outlet_id"]], **as_lea)[1]["code"] == (
        "SERVEUR_VERROUILLE"
    )
    status, error = call(
        "get", "service", args=[body["outlet_id"]], **{**as_chief, "X-Terminal-Key": ""}
    )
    assert (status, error["code"]) == (409, "TERMINAL_REQUIS")
    assert call("post", "terminal-lock")[0] == 204
    assert call("get", "order", args=[order["id"]], **as_chief)[0] == 403

    # Son propre code se choisit avec le mot de passe du compte connecté.
    switch_context(organisation_id=tablet.organisation.id, user_id=tablet.user.pk)
    assert call("put", "pin-mine", {**mine, "password": "faux"})[0] == 400
    assert User.objects.get(pk=tablet.shared.user.pk).failed_attempts == 1
    status, saved = call("put", "pin-mine", mine)
    assert status == 200 and saved["set_at"]

    # La cuisine ne voit aucun prix.
    cook = person(tablet, "Jo", "cuisine")
    client.force_login(cook.user)
    status, board = call("get", "ticket-list")
    assert (status, board[0]["lines"][0]["quantity"]) == (200, 1)
    assert board[0]["lines"][0]["unread"][0]["reason"] == "Client parti"
    assert "price" not in str(board) and "amount" not in str(board)
    ticket = board[0]["id"]
    assert call("post", "ticket-start", {}, [ticket])[0] == 204
    assert call("post", "ticket-ready", {}, [ticket])[0] == 204
    seen = {"cancellation_ids": [board[0]["lines"][0]["unread"][0]["id"]]}
    assert call("post", "ticket-acknowledge", seen, [ticket])[0] == 204
    assert [s["name"] for s in call("get", "preparation-stations")[1]] == ["Bar", "Cuisine"]
    assert call("get", "order", args=[order["id"]])[0] == 403
