"""Achat direct au marché : plafond, reçu, caisse, accord après coup (Achats, 5.6 ; A-L9)."""
# ruff: noqa: F811 — la fixture `alpha` vient des tests des commandes.

import datetime
import json
from decimal import Decimal
from uuid import uuid4

import pytest
from django.db import DatabaseError, transaction
from django.urls import reverse

from apps.core.errors_identity import Refused
from apps.core.models import Approval, AuditLog, StoredFile
from apps.core.services import parameters, roles
from apps.inventory.models import StockLevel, StockMovement
from apps.purchasing.models import Department, PurchaseOrder, PurchaseReceipt, PurchaseTax
from apps.purchasing.services import direct, lists, order_documents, order_facts, orders, receipts
from apps.socle.models import CashMovement
from apps.socle.services import cash

from .test_orders import act, alpha, answer, line, now  # noqa: F401
from .test_receipts import cost, level, picture
from .test_suppliers import article, colleague, headers, refused

pytestmark = pytest.mark.django_db
D = Decimal
DAY = datetime.timedelta(days=1)
PROOF = b"%PDF-1.4 recu"


@pytest.fixture
def market(alpha):
    setting(alpha, "direct_purchase_limit", 100)
    return alpha


def setting(tenant, name, value):
    parameters.update(
        "etablissement", values={f"purchasing.{name}": value}, establishment=tenant.establishment
    )


def bought(tenant, *lines, **options):
    return direct.buy(
        establishment_id=tenant.establishment.pk,
        operation_id=options.pop("operation_id", None) or uuid4(),
        photo=options.pop("photo", PROOF),
        supplier_id=tenant.seller.pk,
        lines=list(lines) or [line(tenant.rice, 2, 10)],
        **options,
    )


def drawer(tenant, currencies=("USD", "CDF")):
    register = cash.add_register(
        establishment_id=tenant.establishment.pk,
        code="C1",
        name="Caisse du restaurant",
        currency=currencies[0],
        currencies=list(currencies),
    )
    return cash.open(register.pk, user_id=tenant.user.id, floats={currencies[0]: D(200)})


def undone(order, reason="Rendu au vendeur"):
    return act(direct.cancel, order, reason=reason)


# Acheter.


def test_the_goods_enter_at_once_and_the_approval_follows(market):
    order = bought(market, receipt_number=" 45 ")
    assert (order.status, order.direct) == ("en_approbation", True)
    receipt = order.receipts.get()
    assert (receipt.status, receipt.delivery_note, receipt.by_buyer) == ("validee", "45", True)
    assert receipt.photo.content_type == "application/pdf"
    # Deux sacs de 25 kg à 10 le sac.
    assert level(market.rice) == 50 and cost(market.rice) == D("0.4")
    assert Approval.objects.get(object_id=order.pk).title.endswith("(achat direct)")
    answer(market, order)
    order = now(order)
    assert order.status == "soldee"
    assert orders.current_of(order).document is None
    # Rien n'est entré une seconde fois, et rien n'est attendu.
    assert level(market.rice) == 50
    assert order_facts.incoming([market.rice.pk]) == {}
    assert AuditLog.objects.filter(action="purchase_order.buy_direct").exists()


def test_it_is_closed_until_a_limit_is_set(alpha):
    refused("ACHAT_DIRECT_FERME", bought, alpha)


def test_the_limit_counts_taxes_and_fees(market):
    tax = lists.create(PurchaseTax, name="Taxe d'essai", rate=10, recoverable=False)
    bought(market, line(market.rice, 1, 100))
    fee = [{"kind": "transport", "amount": D(1)}]
    text = refused("PLAFOND_DEPASSE", bought, market, line(market.rice, 1, 100), fees=fee)
    assert "100" in text
    refused("PLAFOND_DEPASSE", bought, market, line(market.rice, 1, 95, tax_id=tax.pk))
    # Le refus n'a rien laissé derrière lui.
    assert PurchaseOrder.objects.count() == PurchaseReceipt.objects.count() == 1
    assert level(market.rice) == 25


def test_the_proof_is_required_and_checked(market):
    files = StoredFile.objects.count()
    refused("RECU_OBLIGATOIRE", bought, market, photo=b"")
    refused("DOCUMENT_INVALIDE", bought, market, photo=b"MZ")
    refused("DATE_INVALIDE", bought, market, bought_on=market.today + DAY)
    assert not PurchaseOrder.objects.exists() and StoredFile.objects.count() == files


def test_the_same_sending_buys_once(market):
    drawer(market)
    key = uuid4()
    first = bought(market, operation_id=key, from_cash=True)
    assert bought(market, operation_id=key, from_cash=True).pk == first.pk
    assert level(market.rice) == 50
    assert CashMovement.objects.filter(kind="depense").count() == 1


def test_bought_by_the_kilo_whatever_the_pack(market):
    order = bought(market, line(market.rice, "3.4", 2, by_stock_unit=True))
    bought_line = orders.open_of(order).lines.get()
    assert (bought_line.unit, bought_line.factor) == ("", 1)
    assert level(market.rice) == D("3.4") and cost(market.rice) == 2


def test_a_free_line_and_a_fee(market):
    kitchen = Department.objects.first()
    order = bought(
        market,
        line(market.rice, 1, 10),
        {"label": "Taxi", "department_id": kitchen.pk, "quantity": D(1), "unit_price": D(5)},
        fees=[{"kind": "manutention", "amount": D(5)}],
    )
    assert orders.open_of(order).total == 20
    # Les frais vont au stock, pas à la course.
    assert StockMovement.objects.count() == 1 and cost(market.rice) == D("0.6")
    refused("COMMANDE_INCOMPLETE", bought, market, {**line(market.rice), "stock_item_id": None})


def test_dates_are_asked_like_at_any_receipt(market):
    milk = article(market, "Lait", tracks_expiry=True)
    files = StoredFile.objects.count()
    refused("PEREMPTION_OBLIGATOIRE", bought, market, line(milk, 1, 5))
    soon = line(milk, 1, 5, expires_on=market.today + DAY, lot="L1")
    refused("PEREMPTION_PROCHE", bought, market, soon)
    # Un refus tardif ne garde pas le fichier.
    assert StoredFile.objects.count() == files
    bought(market, soon, confirm_expiry=True)
    assert StockLevel.objects.get(item=milk).quantity == 1


# Caisse.


def test_the_money_leaves_the_buyer_s_own_drawer(market):
    refused("CAISSE_FERMEE", bought, market, from_cash=True)
    assert not PurchaseOrder.objects.exists()
    session = drawer(market)
    order = bought(market, from_cash=True)
    spent = CashMovement.objects.get(kind="depense")
    assert (spent.amount, spent.currency, spent.reference) == (-20, market.main, order.number)
    assert cash.expected(session)[market.main] == 180
    assert direct.payment(order) == {"register": "Caisse du restaurant", "returned": False}
    # Réglé autrement : la caisse ne bouge pas.
    other = bought(market)
    assert direct.payment(other) is None and cash.expected(session)[market.main] == 180


def test_the_drawer_must_hold_the_currency(market):
    drawer(market, currencies=("CDF",))
    refused("DEVISE_NON_ACCEPTEE", bought, market, from_cash=True)
    assert level(market.rice) == 0


# Après le refus.


def test_a_refusal_keeps_the_goods_and_comes_back_to_the_buyer(market):
    order = bought(market)
    answer(market, order, "refuse", "Trop cher")
    assert now(order).status == "brouillon" and level(market.rice) == 50
    refused("ACHAT_DIRECT", act, orders.update, order, lines=[line(market.rice, 1, 1)])
    refused("COMMANDE_FIGEE", orders.delete, order.pk)
    refused("ACHAT_DIRECT", act, orders.cancel, order, reason="x")
    act(orders.submit, order)
    answer(market, order)
    assert now(order).status == "soldee" and level(market.rice) == 50


def test_cancelling_takes_the_stock_out_and_the_money_back(market):
    session = drawer(market)
    order = bought(market, from_cash=True)
    refused("MOTIF_REQUIS", undone, order, " ")
    assert undone(order).status == "annulee"
    assert level(market.rice) == 0 and order.receipts.get().status == "contrepassee"
    assert cash.expected(session)[market.main] == 200
    assert direct.payment(order)["returned"] is True
    assert Approval.objects.get(object_id=order.pk).status == "annulee"
    refused("COMMANDE_FIGEE", undone, order)


@pytest.mark.parametrize("outcome", ["approuve", "refuse"])
def test_it_is_cancelled_after_the_answer_too(market, outcome):
    order = bought(market)
    answer(market, order, outcome, "vu")
    assert undone(order).status == "annulee" and level(market.rice) == 0


def test_a_closed_drawer_does_not_move(market):
    session = drawer(market)
    order = bought(market, from_cash=True)
    cash.start_closing(session.pk, user_id=market.user.id)
    undone(order)
    assert direct.payment(order)["returned"] is False
    assert not CashMovement.objects.filter(kind="contrepassation").exists()


def test_the_receipt_alone_is_not_reversed(market):
    order = bought(market)
    receipt = order.receipts.get()
    refused(
        "ACHAT_DIRECT", receipts.reverse, receipt.pk, expected_version=receipt.version, reason="x"
    )
    refused("ACHAT_DIRECT", order_documents.document, order)
    with pytest.raises(DatabaseError), transaction.atomic():
        receipt.lines.update(accepted=1, delivered=1)
    normal = orders.create(establishment_id=market.establishment.pk, supplier_id=market.seller.pk)
    with pytest.raises(Refused):
        undone(normal)


# Par l'API.


def body(tenant, **options):
    return {
        "operation_id": str(uuid4()),
        "supplier_id": str(tenant.seller.pk),
        "lines": [{"stock_item_id": str(tenant.rice.pk), "quantity": "2", "unit_price": "10"}],
        **options,
    }


def post(client, tenant, content, **options):
    data = {"content": json.dumps(content), "file": picture(), **options}
    return client.post(reverse("purchasing-direct-list"), data, headers=headers(tenant))


def test_the_whole_path_by_the_api(market, client):
    client.force_login(market.user)
    head = headers(market)
    drawer(market)
    setup = client.get(reverse("purchasing-order-setup"), headers=head).json()
    assert (setup["direct_limit"], setup["cash_register"]) == (100, "Caisse du restaurant")
    made = post(client, market, body(market, from_cash=True))
    assert made.status_code == 201, made.content
    found = made.json()
    assert (found["direct"], found["received"]) == (True, "complete")
    assert found["cash"] == {"register": "Caisse du restaurant", "returned": False}
    photo = client.get(reverse("purchasing-direct-photo", args=[found["id"]]), headers=head)
    assert photo["Content-Type"] == "image/jpeg" and "attachment" in photo["Content-Disposition"]
    receipt = client.get(
        reverse("purchasing-receipt", args=[found["receipts"][0]["id"]]), headers=head
    ).json()
    assert receipt["direct"] is True
    gone = client.post(
        reverse("purchasing-direct-cancel", args=[found["id"]]),
        {"version": found["version"], "reason": "Rendu"},
        content_type="application/json",
        headers=head,
    ).json()
    assert (gone["status"], gone["cash"]["returned"]) == ("annulee", True)


def test_a_bad_content_is_explained(market, client):
    client.force_login(market.user)
    assert post(client, market, "x").status_code == 400
    missing = body(market)
    del missing["lines"][0]["unit_price"]
    answered = post(client, market, missing)
    assert answered.status_code == 400 and not PurchaseOrder.objects.exists()


def test_each_gesture_asks_for_its_right(market, client):
    roles.create_role(
        actor=None,
        name="Marché",
        permissions={"purchase_order.buy_direct": None, "supplier_price.view": None},
    )
    member = colleague(market, "marche", name="awa")
    client.force_login(member.user)
    made = post(client, market, body(market))
    assert made.status_code == 201, made.content
    denied = client.post(
        reverse("purchasing-direct-cancel", args=[made.json()["id"]]),
        {"version": 1, "reason": "x"},
        content_type="application/json",
        headers=headers(market),
    )
    assert denied.status_code == 403
