"""Changement de table, fusion, déplacement de lignes et changement de serveur (V-L7)."""

import threading

import pytest
from django.db import connections
from django.urls import reverse

from apps.core.context import tenant_context
from apps.core.errors_identity import PermissionRefused
from apps.core.models import AuditLog, Notification
from apps.core.services.legal_entities import VersionConflict
from apps.pos.services import discounts, moves, orders, preparation
from apps.socle.services import cash

from .test_bills import ask, boss, pay, way
from .test_menu import activate, outlet, register
from .test_orders import add, alpha, begin  # noqa: F401 (fixture)
from .test_preparation import kitchen, line_of, person, refused, send  # noqa: F401 (fixture)
from .test_set_menus import compose, lunch  # noqa: F401 (fixture)

pytestmark = pytest.mark.django_db


def now(order):
    return orders.orders().get(pk=order.pk)


def do(action, order, tenant, **options):
    options.setdefault("actor", boss(tenant))
    options.setdefault("expected_version", now(order).version)
    return action(order.pk, **options)


def total(order):
    return orders.summary(now(order))["total"]


@pytest.fixture
def two(kitchen):  # noqa: F811
    """Deux tables servies : 2 couverts et 3 couverts."""
    kitchen.cash = way(kitchen, "ESP", "especes")
    tables = list(kitchen.place.tables.order_by("number"))
    kitchen.first, kitchen.second = tables[:2]
    kitchen.a = begin(kitchen, table_id=kitchen.first.pk, covers=2)
    kitchen.b = begin(kitchen, table_id=kitchen.second.pk, covers=3)
    for order in (kitchen.a, kitchen.b):
        add(order, boss(kitchen), kitchen.dish, guest=1)
        add(order, boss(kitchen), kitchen.drink, quantity=2)
        send(order, boss(kitchen))
    return kitchen


def test_a_table_changes_and_the_kitchen_is_told(two):
    refused("TABLE_OCCUPEE", do, moves.change_table, two.a, two, table_id=two.second.pk)
    refused("TABLE_INCHANGEE", do, moves.change_table, two.a, two, table_id=two.first.pk)
    orders.cancel(two.b.pk, actor=boss(two), expected_version=now(two.b).version, reason="Départ")
    before = total(two.a)
    done = do(moves.change_table, two.a, two, table_id=two.second.pk)
    assert (done.table_id, total(two.a)) == (two.second.pk, before)
    assert set(two.a.tickets.values_list("moved_from", flat=True)) == {f"Table {two.first.number}"}
    ticket = two.a.tickets.first()
    preparation.acknowledge(ticket.pk, [], moved_from="Table inconnue")
    ticket.refresh_from_db()
    assert ticket.moved_from  # Un avis plus récent que celui affiché reste.
    preparation.acknowledge(ticket.pk, [], moved_from=ticket.moved_from)
    ticket.refresh_from_db()
    assert ticket.moved_from == ""
    # La première table est libre.
    begin(two, table_id=two.first.pk, covers=1)


def test_merging_brings_everything(two):
    a, b, bill = now(two.a), now(two.b), ask(two.a, two)[0]
    whole = total(two.a) + total(two.b)
    done = do(moves.merge, two.a, two, target_id=two.b.pk)
    assert (done.pk, done.covers, total(done)) == (b.pk, 5, whole)
    a.refresh_from_db()
    bill.refresh_from_db()
    assert (a.status, a.merged_into_id, bill.status) == ("fusionnee", b.pk, "annulee")
    assert not a.lines.exists() and not a.tickets.exists()
    # Le premier convive de la table qui arrive devient le quatrième.
    assert sorted(g for g in done.lines.values_list("guest", flat=True) if g) == [1, 4]
    assert list(done.tickets.order_by("number").values_list("number", flat=True)) == [1, 2, 3, 4]
    assert AuditLog.objects.filter(action="order.merge").exists()
    pay(ask(done, two)[0], two)
    assert now(done).status == "cloturee"


def test_a_settled_part_forbids_merging_not_moving(two):
    dish = line_of(two.a, two.dish)
    first, _ = ask(two.a, two, "article", parts=[[{"line_id": dish.pk, "quantity": 1}]])
    pay(first, two)
    code = "COMMANDE_PARTIELLEMENT_REGLEE"
    refused(code, do, moves.merge, two.a, two, target_id=two.b.pk)
    refused(code, do, moves.merge, two.b, two, target_id=two.a.pk)
    drink = line_of(two.a, two.drink)
    refused(
        "LIGNE_REGLEE", do, moves.move_lines, two.a, two, target_id=two.b.pk, line_ids=[dish.pk]
    )
    # Le reste part ailleurs : tout ce qui demeure est payé, la commande se clôture.
    do(moves.move_lines, two.a, two, target_id=two.b.pk, line_ids=[drink.pk])
    assert now(two.a).status == "cloturee"
    assert two.b.lines.count() == 3


def test_a_ticket_is_split_when_part_of_it_stays(two):
    add(two.a, boss(two), two.dish)
    add(two.a, boss(two), two.dish, note="Sans sel")
    send(two.a, boss(two))
    plain, salted = two.a.lines.filter(item=two.dish, guest=None).order_by("note")
    refused(
        "TOUTES_LES_LIGNES",
        do,
        moves.move_lines,
        two.a,
        two,
        target_id=two.b.pk,
        line_ids=list(two.a.lines.values_list("pk", flat=True)),
    )
    before = total(two.a) + total(two.b)
    do(moves.move_lines, two.a, two, target_id=two.b.pk, line_ids=[salted.pk])
    plain.refresh_from_db()
    salted.refresh_from_db()
    assert plain.ticket.order_id == two.a.pk and plain.ticket.moved_from == ""
    assert salted.ticket.order_id == two.b.pk
    assert salted.ticket.moved_from == f"Table {two.first.number}"
    assert salted.ticket.sent_at == plain.ticket.sent_at
    assert total(two.a) + total(two.b) == before
    preparation.start(salted.ticket_id)


def test_a_menu_moves_whole_and_a_discount_follows(lunch):  # noqa: F811
    tables = list(lunch.place.tables.order_by("number"))
    a = begin(lunch, table_id=tables[0].pk, covers=2)
    b = begin(lunch, table_id=tables[1].pk, covers=2)
    compose(a, lunch, lunch.dish, lunch.drink)
    add(a, boss(lunch), lunch.bread)
    add(a, boss(lunch), lunch.fish)
    fish = line_of(a, lunch.fish)
    discounts.offer(
        fish.pk,
        actor=boss(lunch, may_offer=True),
        expected_version=now(a).version,
        reason="Geste",
    )
    part = line_of(a, lunch.drink)
    do(moves.move_lines, a, lunch, target_id=b.pk, line_ids=[part.pk, fish.pk])
    assert set(b.lines.values_list("item__name", flat=True)) == {"Poulet", "Primus", "Capitaine"}
    assert b.menus.count() == 1 and not a.menus.exists()
    assert (total(a), total(b)) == (1, 20)


def test_the_server_changes_and_is_told(two):
    lea = person(two, "Léa", "serveur")
    cook = person(two, "Jo", "cuisine")
    names = [row["name"] for row in moves.servers(now(two.a))]
    assert "Léa N" in names and "Jo N" not in names
    refused("SERVEUR_INCONNU", do, moves.change_server, two.a, two, server_id=cook.user.pk)
    do(moves.change_server, two.a, two, server_id=lea.user.pk)
    assert now(two.a).server_id == lea.user.pk
    assert two.a.lines.first().created_by_id == two.user.pk
    assert Notification.objects.filter(membership=lea.membership, kind="order.received").exists()
    # Une serveuse ne touche pas à la commande d'un autre.
    with pytest.raises(PermissionRefused):
        do(
            moves.change_table,
            two.b,
            two,
            actor=orders.Actor(user_id=lea.user.pk),
            table_id=two.first.pk,
        )


def test_an_old_version_moves_nothing(two):
    with pytest.raises(VersionConflict):
        do(moves.merge, two.a, two, target_id=two.b.pk, expected_version=1)
    assert now(two.a).status == "ouverte"


def test_a_waiter_without_the_right_is_refused(two, client):
    cook = person(two, "Jo", "cuisine")
    client.force_login(cook.user)
    answer = client.post(
        reverse("pos-order-merge", args=[two.a.pk]),
        {"version": now(two.a).version, "target_id": str(two.b.pk)},
        content_type="application/json",
        headers={
            "X-Organisation-Id": str(two.organisation.pk),
            "X-Establishment-Id": str(two.establishment.pk),
        },
    )
    assert answer.status_code == 403


@pytest.mark.django_db(transaction=True)
def test_two_crossed_merges_do_not_block_each_other(tenants):
    """A vers B et B vers A au même instant : un seul geste réussit."""
    tenant = tenants[0]
    ids = {"organisation_id": tenant.organisation.pk, "user_id": tenant.user.pk}
    with tenant_context(**ids):
        activate(tenant)
        drawer = register(tenant)
        tenant.place = outlet(tenant, register_ids=[drawer.pk])
        cash.open(drawer.pk, user_id=tenant.user.pk)
        a, b = (
            orders.open_order(
                outlet_id=tenant.place.pk,
                actor=boss(tenant),
                key=k,
                establishment_id=tenant.establishment.pk,
            )
            for k in "ab"
        )
    start, results = threading.Barrier(2), []

    def go(source, target):
        try:
            with tenant_context(**ids):
                start.wait()
                moves.merge(source, actor=boss(tenant), expected_version=1, target_id=target)
            results.append("ok")
        except Exception as error:  # noqa: BLE001
            results.append(repr(error))
        finally:
            connections.close_all()

    threads = [threading.Thread(target=go, args=pair) for pair in ((a.pk, b.pk), (b.pk, a.pk))]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert results.count("ok") == 1, results
