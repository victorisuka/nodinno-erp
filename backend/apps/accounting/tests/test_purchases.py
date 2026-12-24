"""Schémas des achats et du stock (Comptabilité 7.4, lot C-L5)."""
# ruff: noqa: F811 — les fixtures viennent de `purchases` et des tests des achats.

import datetime
from decimal import Decimal

import pytest

from apps.accounting.models import DailyGroup, Entry, RuleVersion, SourceDocument, ThirdParty
from apps.accounting.services import closing_checks, documents, families, periods, rules
from apps.core.models import DomainEvent
from apps.core.services import domain_events
from apps.inventory.models import StockItem, StockMovement
from apps.inventory.services import movements, published
from apps.purchasing.models import PurchaseTax
from apps.purchasing.services import invoices, lists, suppliers
from apps.purchasing.tests.test_direct import bought, drawer, setting, undone
from apps.purchasing.tests.test_invoices import accept, asked, matched, on, step
from apps.purchasing.tests.test_orders import line, sent
from apps.purchasing.tests.test_receipts import received, undo
from apps.purchasing.tests.test_returns import cancel, checked, given, noted, payable
from apps.purchasing.tests.test_suppliers import article, supplier
from apps.socle.models import ExchangeRate
from apps.socle.services import money

from .purchases import (  # noqa: F401
    buyer,
    move,
    open_amounts,
    open_books,
    shop,
    validate_all,
)
from .test_documents import balances, deliver, lines_of
from .test_ledger import refused

pytestmark = pytest.mark.django_db
D = Decimal
PASSING = ("408", "4455", "401")


def vat(rate=16, recoverable=True, name="TVA achats"):
    return lists.create(PurchaseTax, name=name, rate=D(rate), recoverable=recoverable)


def rest(*numbers):
    """Ce qui reste sur les comptes de passage."""
    return {n: amount for n, amount in balances().items() if n in (numbers or PASSING)}


def booked(*expected):
    found = deliver()
    kinds = [d.kind.split(".")[1] for d in found]
    assert [d.status for d in found] == ["comptabilisee"] * len(found)
    assert sorted(kinds) == sorted(expected)
    return {kind: document for kind, document in zip(kinds, found, strict=True)}


# Réception, facture et règlement.


def test_a_receipt_is_an_invoice_to_come(shop):
    order = sent(shop, line(shop.rice, 10, 40, tax_id=vat().pk))
    received(shop, order, 10)
    found = booked("goods_received", "stock_moved")
    entry = found["goods_received"].entry
    assert entry.journal.code == "AC" and "Bralima" in entry.label
    assert sorted(lines_of(found["goods_received"])) == [
        ("408", 0, 464),
        ("4455", 64, 0),
        ("601", 400, 0),
    ]
    assert found["stock_moved"].entry.journal.code == "ST"
    assert lines_of(found["stock_moved"]) == [("31", 400, 0), ("603", 0, 400)]
    # Charge nulle tant que rien n'est consommé.
    assert balances() == {"31": 400, "4455": 64, "408": -464, "601": 400, "603": -400}


def test_an_accepted_price_gap_clears_the_passing_accounts(shop):
    tax = vat()
    order = sent(shop, line(shop.rice, 10, 40, tax_id=tax.pk))
    received(shop, order, 10)
    invoice = matched(shop, on(order, 10, 42, tax_id=tax.pk), total="487.20", total_tax=D("67.20"))
    accept(shop, invoice)
    deliver()
    document = SourceDocument.objects.get(kind="purchasing.supplier_invoice_approved")
    assert sorted(lines_of(document)) == [
        ("401", 0, D("487.20")),
        ("408", 464, 0),
        ("4452", D("67.20"), 0),
        ("4455", 0, 64),
        ("608", 20, 0),
    ]
    assert rest() == {"401": D("-487.20")}
    party = ThirdParty.objects.get(account__number="401")
    assert (party.name, party.source_module) == ("Bralima", "purchasing")
    validate_all(shop)
    assert open_amounts(shop, "408") == set()


def test_without_an_account_for_the_gap_the_invoice_waits(buyer):
    buyer.ledger = open_books(buyer, gap=None)
    versions = RuleVersion.objects.filter(rule__kind="purchase_variance")
    assert versions.count() == 4 and not versions.filter(status="publiee").exists()
    order = sent(buyer, line(buyer.rice, 10, 40))
    received(buyer, order, 10)
    accept(buyer, matched(buyer, on(order, 10, 42)))
    deliver()
    waiting = SourceDocument.objects.get(status="en_anomalie")
    assert waiting.code == "REGLE_ABSENTE" and "Écart de prix" in waiting.reason
    assert rest() == {"408": -400}


def test_only_the_open_questions_stay_without_an_account(buyer):
    """Écart de prix et remise : le comptable n'a pas encore tranché, rien n'est inventé."""
    ledger = open_books(buyer, gap=None)
    waiting = rules.many(ledger.pk, "test")
    names = {row["name"].split(" (")[0] for row in waiting if row["message"]}
    assert "Écart de prix d'achat accepté" in names
    assert (
        names & {"Achat reçu, valeur de commande", "Facture fournisseur, part déjà reçue"} == set()
    )


def test_two_deliveries_and_two_invoices_leave_nothing(shop):
    """Des montants qui ne tombent pas juste : chaque part est la différence de deux cumuls."""
    tax = vat(rate=16)
    order = sent(shop, line(shop.rice, 7, "3.33", tax_id=tax.pk))
    received(shop, order, 3)
    received(shop, order, 4)
    for number, quantity, total, due in (("F-1", 5, "19.31", "2.66"), ("F-2", 2, "7.73", "1.07")):
        bill = matched(
            shop,
            on(order, quantity, "3.33", tax_id=tax.pk),
            total=total,
            total_tax=D(due),
            number=number,
        )
        step(invoices.approve, bill)
    deliver()
    assert not SourceDocument.objects.filter(status="en_anomalie").exists()
    assert rest() == {"401": D("-27.04")}
    validate_all(shop)
    assert open_amounts(shop, "408") == set()


def test_a_disputed_gap_waits_for_its_credit(shop):
    tax = vat(rate=10)
    order = sent(shop, line(shop.rice, 10, 40, tax_id=tax.pk))
    received(shop, order, 9)
    invoice = matched(shop, on(order, 10, 40, tax_id=tax.pk), total=440, total_tax=40)
    step(invoices.approve, invoice, credits=asked(invoice, "quantite"))
    deliver()
    # Un sac facturé sans être livré : 44 à recevoir du fournisseur, dont 4 de taxe à rendre.
    assert rest() == {"401": -440, "408": 44, "4455": -4}
    checked(noted(shop, invoice, 44, kind="ecart", total_tax=D(4)))
    deliver()
    assert rest() == {"401": -396}
    assert balances()["4452"] == 36
    validate_all(shop)
    assert open_amounts(shop, "408") == set()


def test_a_goodwill_credit_is_a_discount(shop):
    order = sent(shop, line(shop.rice, 10, 40))
    received(shop, order, 10)
    invoice = payable(shop, on(order, 10, 40))
    checked(noted(shop, invoice, 15))
    deliver()
    assert rest() == {"401": -385}
    assert balances()["758"] == -15


# Retours.


def test_a_return_not_invoiced_undoes_its_receipt(shop):
    tax = vat()
    order = sent(shop, line(shop.rice, 10, 40, tax_id=tax.pk))
    receipt = received(shop, order, 10)
    back = given(shop, receipt, 4)
    deliver()
    assert balances() == {
        "31": 240,
        "601": 240,
        "603": -240,
        "4455": D("38.40"),
        "408": D("-278.40"),
    }
    returned = SourceDocument.objects.get(kind="purchasing.goods_returned")
    assert sorted(lines_of(returned)) == [
        ("408", 0, D("-185.60")),
        ("4455", D("-25.60"), 0),
        ("601", -160, 0),
    ]
    cancel(back)
    deliver()
    assert balances() == {"31": 400, "601": 400, "603": -400, "4455": 64, "408": -464}


def test_a_return_already_invoiced_is_settled_by_its_credit(shop):
    order = sent(shop, line(shop.rice, 10, 40))
    receipt = received(shop, order, 10)
    invoice = payable(shop, on(order, 10, 40))
    back = given(shop, receipt, 3)
    deliver()
    assert rest() == {"401": -400, "408": 120}
    checked(noted(shop, invoice, 120, kind="retour", source=back))
    deliver()
    assert rest() == {"401": -280}
    assert balances()["601"] == 280
    validate_all(shop)
    assert open_amounts(shop, "408") == set()


def test_a_reversed_receipt_leaves_nothing(shop):
    order = sent(
        shop,
        line(shop.rice, 2, 10, tax_id=vat(rate=5, recoverable=False).pk),
        fees=[{"kind": "transport", "amount": D(5)}],
    )
    receipt = received(shop, order, 1)
    deliver()
    # Taxe perdue et frais sont dans le coût : 10 + 0,50 + 2,50.
    assert balances() == {"31": 13, "601": 13, "603": -13, "408": -13}
    undo(receipt)
    deliver()
    assert balances() == {}


# Frais d'approche, prestations.


def test_fees_follow_the_goods_then_their_invoice(shop):
    order = sent(
        shop, line(shop.rice, 10, 40), fees=[{"kind": "transport", "amount": D(20), "tax_id": None}]
    )
    received(shop, order, 10)
    deliver()
    assert balances()["601"] == 420 and rest() == {"408": -420}
    charge = {"order_id": order.pk, "fee_kind": "transport", "unit_price": D(20)}
    payable(shop, on(order, 10, 40), charge, total=420)
    deliver()
    assert rest() == {"401": -420}
    assert balances()["601"] == 420


def test_a_service_stops_at_the_expense(shop):
    kitchen = lists.departments(shop.establishment.pk)[0]
    repair = {"label": "Four", "department_id": kitchen.pk, "quantity": D(1)}
    order = sent(shop, {**repair, "unit_price": D(80)})
    received(shop, order, 1)
    booked("goods_received")
    assert balances() == {"605": 80, "408": -80}


# Devises.


def test_the_exchange_gap_appears_with_the_invoice(buyer):
    """La réception garde son taux ; la facture, le sien."""
    buyer.ledger = open_books(buyer, currency="CDF")
    ExchangeRate.objects.all().delete()
    money.add_rate(source="USD", target="CDF", rate=2000, valid_at=moment(-40))
    order = sent(buyer, line(buyer.rice, 10, 40))
    received(buyer, order, 10)
    money.add_rate(source="USD", target="CDF", rate=2100, valid_at=moment(-1))
    payable(buyer, on(order, 10, 40))
    deliver()
    assert not SourceDocument.objects.filter(status="en_anomalie").exists(), [
        d.reason for d in SourceDocument.objects.filter(status="en_anomalie")
    ]
    found = balances()
    assert "408" not in found and found["401"] < 0


def moment(days):
    return datetime.datetime.now(datetime.UTC) + datetime.timedelta(days=days)


# Achat direct.


def test_a_market_purchase_is_paid_by_the_till(shop):
    setting(shop, "direct_purchase_limit", 1000)
    drawer(shop)
    order = bought(shop, from_cash=True)
    deliver()
    assert balances() == {"31": 20, "601": 20, "603": -20, "571": -20}
    paid = SourceDocument.objects.get(kind="cash_movement.recorded")
    assert lines_of(paid) == [("401", 20, 0), ("571", 0, 20)]
    undone(order)
    deliver()
    assert balances() == {}
    validate_all(shop)
    assert open_amounts(shop, "401", "408") == set()


# Stock.


def test_each_cause_of_the_stock_has_its_rule(shop):
    move(shop, "entree", 10, price=3)
    move(shop, "sortie", 4)
    move(shop, "perte", 1, reason="Sac percé")
    booked("stock_moved", "stock_moved", "stock_moved")
    assert balances() == {"31": 15, "603": -15}
    labels = set(Entry.objects.filter(journal__code="ST").values_list("label", flat=True))
    assert any(label.startswith("Perte de stock") for label in labels)
    today = movements.day_of(shop.establishment.pk)
    assert closing_checks._stock_gap(shop.ledger, [shop.establishment], today) == ""


def test_what_sales_take_out_is_grouped_by_day(shop, monkeypatch):
    move(shop, "entree", 10, price=3)
    deliver()
    row = StockMovement.objects.first()
    row.quantity, row.kind = D(-2), StockMovement.Kind.SALE
    published.moved([row], automatic=True)
    published.moved([row], automatic=True)
    assert [d.status for d in deliver()] == ["en_attente"] * 2
    tomorrow = row.business_date + datetime.timedelta(days=1)
    monkeypatch.setattr(documents.sequences, "operating_date", lambda place: tomorrow)
    assert documents.group_due(shop.ledger.pk) == 1
    group = DailyGroup.objects.get()
    assert (group.kind, group.count, group.total) == ("stocks", 2, 12)
    assert group.entry.label.startswith("Sorties de stock des ventes")


# Natures.


def test_a_family_without_a_nature_waits_for_it(shop):
    salt = article(shop, "SEL", family="Boissons fortes")
    move(shop, "entree", 10, item=salt, price=1)
    (document,) = deliver()
    assert document.code == "FAMILLE_SANS_NATURE" and "Boissons fortes" in document.reason
    assert families.listing(shop.ledger)[0]["name"] == "Boissons fortes"
    families.save(shop.ledger.pk, [{"name": "BOISSONS FORTES", "nature": "matieres"}])
    assert documents.replay(shop.ledger.pk, SourceDocument.objects.all())["booked"] == 1
    assert balances() == {"32": 10, "603": -10}
    twice = [{"name": "a", "nature": "matieres"}, {"name": "A", "nature": "matieres"}]
    refused("DOUBLON", families.save, shop.ledger.pk, twice)


def test_a_rule_of_purchases_takes_a_nature(shop):
    options = {"kind": "goods_received", "lines": []}
    refused("CONDITION_INVALIDE", rules.create, shop.ledger.pk, family="hebergement", **options)
    refused("CODE_EXISTANT", rules.create, shop.ledger.pk, family="matieres", **options)


def test_an_older_event_is_an_anomaly(shop):
    domain_events.publish(
        "purchasing.goods_received",
        {
            "establishment_id": str(shop.establishment.pk),
            "receipt_id": str(shop.rice.pk),
            "received_on": periods.today().isoformat(),
        },
        producer="purchasing",
    )
    (document,) = deliver()
    assert (document.code, document.object_id) == ("CONTENU_INCOMPLET", shop.rice.pk)


def test_two_suppliers_merged_share_their_account(shop):
    other = supplier(shop, name="Brasserie du fleuve")
    for seller, number in ((shop.seller, "F-1"), (other, "F-2")):
        order = sent(shop, line(shop.rice, 1, 40), supplier_id=seller.pk)
        received(shop, order, 1)
        payable(shop, on(order, 1, 40), number=number, supplier_id=seller.pk)
    deliver()
    suppliers.merge(shop.seller.pk, other.pk)
    drop = ThirdParty.objects.get(source_id=other.pk)
    assert drop.merged_into.source_id == shop.seller.pk and drop.status == "archive"


def test_events_carry_what_the_books_need(shop):
    """Rien de l'accord ne se relit dans les tables des achats."""
    order = sent(shop, line(shop.rice, 10, 40))
    received(shop, order, 10)
    event = DomainEvent.objects.get(kind="purchasing.goods_received")
    assert event.schema_version == 2
    assert event.payload["lines"] == [
        {"family": "Épicerie", "stocked": True, "net": "400.00", "tax": "0"}
    ]
    assert StockItem.objects.get(pk=shop.rice.pk).family == "Épicerie"
