"""Pièces, prestataires et coûts d'un ordre (spécifications 4.4, 5.3 ; MT-L5)."""

import datetime
from decimal import Decimal
from uuid import uuid4

import pytest
from django.db import DatabaseError, transaction
from django.utils import timezone

from apps.core.errors_identity import PermissionRefused
from apps.core.models import DomainEvent, EventDelivery, Notification, Role
from apps.core.services import approvals, domain_events, modules, parameters, rights, roles
from apps.inventory.models import StockCount, StockItem, StockMovement
from apps.inventory.services import items, movements, warehouses
from apps.maintenance.models import OrderPart, OrderPurchase
from apps.maintenance.services import costs, orders, parts, slips
from apps.purchasing.models import PurchaseInvoice, PurchaseRequest
from apps.purchasing.services import requests as wants

from .test_api import api  # noqa: F401
from .test_places import refused
from .test_work import give, order_for, told

pytestmark = pytest.mark.django_db
D = Decimal


def stock_in(site, quantity, cost):
    movements.receive(
        establishment_id=site.pk,
        source_type="essai",
        source_id=uuid4(),
        lines=[
            {
                "item_id": site.seal.pk,
                "warehouse": site.depot,
                "quantity": D(quantity),
                "cost": D(cost),
            }
        ],
        business_date=movements.day_of(site.pk),
    )


@pytest.fixture
def shop(site):
    """Un dépôt avec dix joints à 18."""
    modules.subscribe("inventory", starts_on=datetime.date(2020, 1, 1))
    modules.activate(site.pk, "inventory")
    site.depot = warehouses.serving(site.pk)
    site.seal = items.create(establishment_id=site.pk, code="JOINT", name="Joint", unit="piece")
    stock_in(site, 10, 18)
    return site


def rate(site, value):
    parameters.update("etablissement", values={costs.RATE: value}, establishment=place(site))


def place(site):
    return site.tenant.establishment


def running(site, who=None):
    who = who or site.tech
    order = order_for(site, who)
    site.act(who)
    return orders.start(order.pk)


def took(site, order, quantity=1, **values):
    values = {"item_id": site.seal.pk, "warehouse_id": site.depot.pk, **values}
    values.setdefault("operation_id", uuid4())
    return parts.take(order.pk, quantity=D(str(quantity)), **values)


def left(site):
    return items.total(site.seal)


def finished(site, order, minutes=None):
    """Termine et contrôle ; `minutes` : le temps passé, à la place de celui de l'essai."""
    order = orders.finish(order.pk, solution="Fait")
    if minutes is not None:
        time = order.times.get()
        time.started_at = time.ended_at - datetime.timedelta(minutes=minutes)
        time.save()
    site.act(site.head)
    return orders.check(order.pk, expected_version=order.version, accepted=True)


def close(order, **options):
    order.refresh_from_db()
    return orders.close(order.pk, expected_version=order.version, **options)


# Pièces.


def test_a_part_leaves_the_stock_once_and_comes_back(shop):
    """RG-ODT-06."""
    order, once = running(shop), uuid4()
    part = took(shop, order, 3, operation_id=once)
    again = took(shop, order, 3, operation_id=once)
    assert again == part and left(shop) == 7
    assert (part.label, part.warehouse_name, part.unit_cost) == ("Joint", shop.depot.name, 18)
    parts.set_used(order.pk, part.pk, used=D(1))
    parts.set_used(order.pk, part.pk, used=D(1))  # Renvoyé : rien de plus.
    assert left(shop) == 9
    part.refresh_from_db()
    assert (part.used, part.returned) == (1, 2)
    refused("QUANTITE_INVALIDE", parts.set_used, order.pk, part.pk, used=D(2))
    kinds = StockMovement.objects.filter(source_id=part.pk).order_by("created_at")
    assert [(row.kind, row.quantity) for row in kinds] == [("sortie", -3), ("retour", 2)]
    assert all(row.reference == order.number for row in kinds)


def test_a_part_comes_back_at_the_cost_it_left(shop):
    order = running(shop)
    part = took(shop, order, 5)
    stock_in(shop, 5, 28)
    assert StockItem.objects.get().average_cost == 23
    parts.set_used(order.pk, part.pk, used=D(0))
    assert StockItem.objects.get().average_cost == D("21.333333")


def test_the_stock_says_no(shop):
    order = running(shop)
    refused("STOCK_INSUFFISANT", took, shop, order, 11)
    assert not OrderPart.objects.exists() and left(shop) == 10
    refused("DEPOT_INCONNU", took, shop, order, warehouse_id=uuid4())
    refused("ARTICLE_INCONNU", took, shop, order, item_id=uuid4())
    refused("QUANTITE_INVALIDE", took, shop, order, 0)
    StockCount.objects.create(
        establishment_id=shop.pk,
        number=1,
        opened_by_id=shop.tech.user_id,
        warehouse=shop.depot,
        status=StockCount.ONGOING[0],
    )
    refused("DEPOT_EN_INVENTAIRE", took, shop, order)


def test_who_takes_and_when(shop):
    order = order_for(shop, shop.tech)
    shop.act(shop.tech)
    refused("ETAT_INCOMPATIBLE", took, shop, order)
    orders.start(order.pk)
    shop.act(shop.other)
    with pytest.raises(PermissionRefused):
        took(shop, order)
    took(shop, order, manager=True)
    # Un geste renvoyé sur un autre ordre ne prend rien.
    once = uuid4()
    took(shop, order, operation_id=once, manager=True)
    other = running(shop, shop.other)
    refused("PIECE_INCONNUE", took, shop, other, operation_id=once)
    assert left(shop) == 8


def test_an_order_with_stock_parts_is_not_cancelled(shop):
    order = running(shop)
    part = took(shop, order, 2)
    orders.pause(order.pk, reason="pause")
    shop.act(shop.head)
    order.refresh_from_db()
    version = {"expected_version": order.version, "reason": "Erreur"}
    refused("PIECES_A_RENDRE", orders.cancel, order.pk, **version)
    parts.set_used(order.pk, part.pk, used=D(0), manager=True)
    assert orders.cancel(order.pk, **version).status == "annule"
    assert left(shop) == 10


def test_a_free_part_without_inventory(site):
    order = running(site)
    assert parts.choices(site.pk) == []
    refused(
        "STOCK_INACTIF",
        parts.take,
        order.pk,
        operation_id=uuid4(),
        quantity=D(1),
        item_id=uuid4(),
        warehouse_id=uuid4(),
    )
    refused("NOM_OBLIGATOIRE", parts.take, order.pk, operation_id=uuid4(), quantity=D(1))
    parts.take(order.pk, operation_id=uuid4(), quantity=D(2), label="Vis", unit_cost=D("0.5"))
    parts.take(order.pk, operation_id=uuid4(), quantity=D(1), label="Colle")
    found = costs.of(order)
    assert (found.parts, found.missing) == (1, ["pieces"])
    part = order.parts.get(label="Colle")
    parts.set_used(order.pk, part.pk, used=D(0))
    assert costs.of(order).missing == []


def test_only_what_is_left_is_offered(shop):
    empty = items.create(establishment_id=shop.pk, code="VIS", name="Vis", unit="piece")
    found = {row["id"]: row["places"] for row in parts.choices(shop.pk)}
    assert found[empty.pk] == []
    assert [(p["name"], p["quantity"]) for p in found[shop.seal.pk]] == [(shop.depot.name, 10)]


# Coûts.


def test_the_example_of_the_specification(shop):
    """1 h 30 à 6, une pièce à 18 et un prestataire à 40 : 67."""
    rate(shop, "6")
    order = running(shop)
    took(shop, order)
    order = finished(shop, order, 90)
    costs.add_expense(order.pk, amount=D(40), label="Frigoriste")
    found = costs.of(order)
    assert (found.labour, found.parts, found.provider, found.total) == (9, 18, 40, 67)
    assert found.missing == [] and not found.final
    order = close(order)
    assert (order.total_cost, order.hourly_rate, order.worked_minutes) == (67, 6, 90)
    event = DomainEvent.objects.get(kind="maintenance.work_order_closed")
    assert event.schema_version == 2
    assert D(event.payload["costs"]["total"]) == 67 and event.payload["costs"]["missing"] == []
    # RG-MPR-04 : un nouveau taux ne change pas le passé.
    rate(shop, "12")
    order.refresh_from_db()
    found = costs.of(order)
    assert (found.hourly_rate, found.total, found.final) == (6, 67, True)


def test_no_rate_no_labour_cost(site):
    """Décision N8 : sans taux, le temps passé reste sans prix."""
    order = close(finished(site, running(site), 90))
    assert (order.labour_cost, order.hourly_rate, order.total_cost) == (None, None, 0)
    assert order.cost_missing == ["main_d_oeuvre"]


@pytest.mark.parametrize("value", ["-1", "1,5", "abc", "1.23456", "٣", "9999999", 6, None])
def test_the_rate_is_a_plain_number(site, value):
    if value is None:
        rate(site, "6.50")
        assert costs.rate(site.pk) == D("6.50")
        rate(site, "")
        assert costs.rate(site.pk) is None
        return
    refused("PARAMETRE_INVALIDE", rate, site, value)


def test_a_closed_order_keeps_its_parts_and_costs(shop):
    order = running(shop)
    part = took(shop, order)
    order = finished(shop, order)
    row = costs.add_expense(order.pk, amount=D(5), label="Transport")
    order = close(order)
    refused("ORDRE_FERME", took, shop, order, manager=True)
    refused("ORDRE_FERME", parts.set_used, order.pk, part.pk, used=D(0), manager=True)
    refused("ORDRE_FERME", costs.add_expense, order.pk, amount=D(5), label="x")
    refused("ORDRE_FERME", costs.remove_expense, order.pk, row.pk)
    for kept in (part, row):
        with pytest.raises(DatabaseError), transaction.atomic():
            kept.save()


def test_provider_amounts(site):
    order = order_for(site)
    order = orders.plan(
        order.pk,
        expected_version=order.version,
        assignee_kind="prestataire",
        provider_name="Froid Service",
    )
    assert costs.of(order).missing == ["prestataire"]
    refused("NOM_OBLIGATOIRE", costs.add_expense, order.pk, amount=D(5))
    refused("ACHATS_INACTIF", costs.add_expense, order.pk, amount=D(5), invoice_id=uuid4())
    row = costs.add_expense(order.pk, amount=D(0), label="Sous garantie")
    found = costs.of(order)
    assert (found.provider, found.missing) == (0, [])
    costs.remove_expense(order.pk, row.pk)
    assert costs.of(order).provider is None


def test_a_big_repair_is_shown_to_the_accountant(site):
    chief = site.person("clement", "chef_comptable")
    order = finished(site, running(site))
    order = close(order, to_capitalise=True)
    assert order.to_capitalise and told(chief) == []  # Comptabilité absente : rien à montrer.
    modules.subscribe("accounting", starts_on=datetime.date(2020, 1, 1))
    modules.activate(site.pk, "accounting")
    costs.tell_accountant(order)
    assert told(chief) == ["maintenance.to_capitalise"]


# Achats.


@pytest.fixture
def buyer(shop):
    modules.subscribe("purchasing", starts_on=datetime.date(2020, 1, 1))
    modules.activate(shop.pk, "purchasing")
    shop.boss = shop.person("diane", "directeur")
    roles.create_role(actor=None, name="Accord", permissions={"purchase_order.approve": None})
    accord = Role.objects.get(name="Accord")
    shop.tenant.boss = shop.person("lea", accord.code)
    approvals.set_policy(
        "purchase_order",
        None,
        [{"up_to": None, "steps": [accord.pk]}],
        version=0,
        actor=rights.for_membership(shop.tenant.membership.pk),
    )
    shop.department = parts.departments(shop.pk)[0]["id"]
    return shop


def ask_for(site, order, **options):
    options.setdefault("operation_id", uuid4())
    options.setdefault("lines", [{"item_id": site.seal.pk, "quantity": D(4)}])
    return parts.ask(
        order.pk, department_id=site.department, needed_on=timezone.localdate(), **options
    )


def test_a_missing_part_is_asked_to_purchasing(buyer):
    order, once = running(buyer), uuid4()
    ask_for(buyer, order, operation_id=once)
    ask_for(buyer, order, operation_id=once)
    request = PurchaseRequest.objects.get()
    assert (request.status, request.requested_by_id) == ("soumise", buyer.tech.user_id)
    assert order.number in request.note
    row = OrderPurchase.objects.get()
    assert (row.number, row.label) == (request.number, "Joint")
    assert parts.statuses(buyer.pk, [row]) == {request.pk: "soumise"}
    refused(
        "DEMANDE_INCOMPLETE",
        ask_for,
        buyer,
        order,
        lines=[{"label": "", "quantity": D(1)}],
    )
    assert PurchaseRequest.objects.count() == 1


def test_the_worker_knows_when_the_part_is_there(buyer):
    """14.4 : le demandeur est déjà prévenu par les Achats, l'exécutant par l'ordre."""
    from apps.purchasing.tests import test_requests as desk
    from apps.purchasing.tests.test_suppliers import supplier

    order = running(buyer)
    buyer.act(buyer.head)
    ask_for(buyer, order, manager=True)
    request = PurchaseRequest.objects.get()
    buyer.act(buyer.tenant.membership)
    desk.do(wants.approve, request)
    buyer.tenant.seller = supplier(buyer.tenant)
    (made,) = desk.converted(buyer.tenant, request)
    made = desk.granted(buyer.tenant, made)
    domain_events.deliver()
    Notification.objects.all().delete()
    desk.receive(desk.now(made), 4)
    domain_events.deliver()
    domain_events.deliver()
    assert not EventDelivery.objects.exclude(last_error="").values_list("last_error", flat=True)
    assert told(buyer.tech) == ["maintenance.part_arrived"]
    assert told(buyer.head) == []
    assert OrderPurchase.objects.get().arrived_at is not None


def bill(site, amount=100, tax=16, recoverable=False, number="F-1", status="bonne_a_payer"):
    from apps.purchasing.tests.test_suppliers import supplier

    seller = supplier(site.tenant, name=f"Froid {number}")
    row = PurchaseInvoice.objects.create(
        establishment_id=site.pk,
        supplier=seller,
        supplier_number=number,
        currency=place(site).main_currency,
        base_currency=place(site).main_currency,
        exchange_rate=1,
        invoiced_on=timezone.localdate(),
        due_on=timezone.localdate(),
        total=amount + tax,
        total_tax=tax,
        status="saisie",
    )
    row.lines.create(
        position=1,
        label="Dépannage",
        quantity=1,
        unit_price=amount,
        total_ht=amount,
        total_tax=tax,
        tax_recoverable=recoverable,
    )
    PurchaseInvoice.objects.filter(pk=row.pk).update(status=status)
    return row


def test_an_invoice_is_shared_but_never_exceeded(buyer):
    """5.3 : la facture des Achats donne le coût, hors taxe récupérable."""
    buyer.act(buyer.head)
    full, net = bill(buyer), bill(buyer, recoverable=True, number="F-2")
    bill(buyer, number="F-3", status="saisie")
    assert {r["number"]: r["amount"] for r in costs.invoices(buyer.pk)} == {"F-1": 116, "F-2": 100}
    first, second = order_for(buyer), order_for(buyer)
    costs.add_expense(first.pk, amount=D(66), invoice_id=full.pk)
    refused("FACTURE_DEJA_PRISE", costs.add_expense, first.pk, amount=D(1), invoice_id=full.pk)
    refused("MONTANT_INVALIDE", costs.add_expense, second.pk, amount=D(51), invoice_id=full.pk)
    row = costs.add_expense(second.pk, amount=D(50), invoice_id=full.pk)
    assert row.label == "Froid F-1, facture F-1"
    assert [r["left"] for r in costs.invoices(buyer.pk, "F-1")] == [0]
    refused("FACTURE_INCONNUE", costs.add_expense, first.pk, amount=D(1), invoice_id=uuid4())
    costs.add_expense(first.pk, amount=D(100), invoice_id=net.pk)
    assert costs.of(first).provider == 166


# Routes.


def test_costs_are_hidden_from_the_technician(api, shop):  # noqa: F811
    order = running(shop)
    theo = api(shop.tech)
    options = theo("get", "part-options").json()
    assert options["items"][0]["places"][0]["quantity"] == "10.000000"
    assert options["departments"] == [] and "cost" not in str(options)
    body = {
        "operation_id": str(uuid4()),
        "item_id": str(shop.seal.pk),
        "warehouse_id": str(shop.depot.pk),
        "quantity": "2",
    }
    sent = theo("post", "order-parts", order.pk, body=body)
    assert sent.status_code == 201, sent.content
    (part,) = sent.json()["parts"]
    assert part["in_stock"] and "cost" not in str(part)
    back = theo("put", "order-part", order.pk, part["id"], body={"used": "1"}).json()
    assert D(back["parts"][0]["used"]) == 1
    assert theo("get", "order-costs", order.pk).status_code == 403
    assert theo("post", "order-expenses", order.pk, body={"amount": "1"}).status_code == 403
    assert theo("get", "reports", start="2026-01-01", end="2026-01-31").status_code == 403
    assert theo("get", "provider-invoices").status_code == 403
    rita = api(shop.head)
    added = rita("post", "order-expenses", order.pk, body={"amount": "40", "label": "Froid"})
    assert added.status_code == 201, added.content
    found = rita("get", "order-costs", order.pk).json()
    assert (found["parts"], found["provider"], found["total"]) == ("18.00", "40.00", "58.00")
    expense = found["expenses"][0]["id"]
    assert rita("delete", "order-expense", order.pk, expense).status_code == 200
    assert rita("get", "provider-invoices").json() == []


def test_a_part_request_needs_its_own_right(api, shop):  # noqa: F811
    roles.create_role(actor=None, name="Aide", permissions={"work_order.execute": None})
    helper = shop.person("hugo", Role.objects.get(name="Aide").code)
    order = running(shop, helper)
    body = {
        "operation_id": str(uuid4()),
        "department_id": str(uuid4()),
        "needed_on": "2030-01-01",
        "lines": [{"label": "Vis", "quantity": "1"}],
    }
    assert api(helper)("post", "order-part-requests", order.pk, body=body).status_code == 403
    sent = api(shop.head)("post", "order-part-requests", order.pk, body=body)
    assert sent.json()["code"] == "ACHATS_INACTIF"


def test_the_provider_slip(api, site):  # noqa: F811
    order = order_for(site, equipment_id=site.machine(brand="A & B").pk, safety="Couper <avant>")
    rita = api(site.head)
    assert rita("get", "order-slip", order.pk).json()["code"] == "PAS_DE_PRESTATAIRE"
    order = orders.plan(
        order.pk,
        expected_version=order.version,
        assignee_kind="prestataire",
        provider_name="Froid Service",
    )
    slip = rita("get", "order-slip", order.pk)
    assert slip["Content-Type"] == "application/pdf" and slip.content[:4] == b"%PDF"
    assert slips.render(order)["name"] == f"{order.number}.pdf"
    given = give(site, order_for(site), site.tech)
    assert api(site.tech)("get", "order-slip", given.pk).status_code == 403


def test_the_purchase_value_is_for_those_who_edit(api, site):  # noqa: F811
    item = site.machine(purchase_value=D(1200))
    assert api(site.head)("get", "equipment", item.pk).json()["purchase_value"] == "1200.00"
    assert api(site.tech)("get", "equipment", item.pk).json()["purchase_value"] is None
