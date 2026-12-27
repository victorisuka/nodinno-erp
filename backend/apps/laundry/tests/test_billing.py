"""Facture du prestataire rapprochée de ses lots clos (6.3), et routes des lots."""

import datetime
from decimal import Decimal
from uuid import uuid4

import pytest
from django.utils import timezone

from apps.core.models import Establishment
from apps.core.services import modules
from apps.laundry.models import Batch
from apps.laundry.services import batches, billing, places
from apps.purchasing.models import PurchaseInvoice
from apps.purchasing.tests.test_suppliers import supplier

from .test_api import api  # noqa: F401
from .test_batches import back, draft, sent, tomorrow
from .test_linen import refused

pytestmark = pytest.mark.django_db


@pytest.fixture
def shop(site):
    """Le même établissement, avec les Achats et un prestataire qui facture à la pièce."""
    for module in ("inventory", "purchasing"):
        modules.subscribe(module, starts_on=datetime.date(2020, 1, 1))
        modules.activate(site.pk, module)
    site.seller = supplier(site.tenant, name="Kivu Clean")
    site.outside = places.create(
        site.pk,
        name="Kivu",
        state="en_lavage",
        provider_id=site.seller.pk,
        price_basis="piece",
        unit_price=Decimal("0.5"),
    )
    return site


def invoice(site, amount, *, seller=None, number="F-1", status="bonne_a_payer"):
    currency = Establishment.objects.get(pk=site.pk).main_currency
    today = timezone.localdate()
    row = PurchaseInvoice.objects.create(
        establishment_id=site.pk,
        supplier=seller or site.seller,
        supplier_number=number,
        currency=currency,
        base_currency=currency,
        exchange_rate=1,
        invoiced_on=today,
        due_on=today,
        total=amount,
        total_tax=0,
        status="saisie",
    )
    row.lines.create(
        position=1, label="Lavage", quantity=1, unit_price=amount, total_ht=amount, total_tax=0
    )
    PurchaseInvoice.objects.filter(pk=row.pk).update(status=status)
    return row


def washed(site, linen, quantity):
    batch = sent(site, linen, quantity, to_place_id=site.outside.pk)
    back(site, batch, clean=quantity)
    return batches.close(batch.pk, expected_version=3)


def test_an_invoice_is_compared_to_its_batches(shop):
    linen = shop.linen()
    first, second = washed(shop, linen, 10), washed(shop, linen, 20)
    assert billing.providers(shop.pk) == [
        {"id": shop.seller.pk, "name": "Kivu Clean", "waiting": 2}
    ]
    bill = invoice(shop, 18)
    invoice(shop, 5, number="F-2", status="saisie")
    other = invoice(shop, 9, seller=supplier(shop.tenant, name="Autre"), number="F-3")
    found = billing.of(shop.pk, shop.seller.pk)
    assert [r["number"] for r in found["invoices"]] == ["F-1"]
    assert found["invoices"][0]["gap"] is None
    ids = [first.pk, second.pk]
    refused("FACTURE_INCONNUE", billing.match, shop.pk, invoice_id=other.pk, batch_ids=ids)
    refused("LOT_INCONNU", billing.match, shop.pk, invoice_id=bill.pk, batch_ids=[uuid4()])
    billing.match(shop.pk, invoice_id=bill.pk, batch_ids=ids)
    found = billing.of(shop.pk, shop.seller.pk)
    row = found["invoices"][0]
    assert (row["expected"], row["gap"], found["batches"]) == (15, 3, [])
    refused("LOT_DEJA_FACTURE", billing.match, shop.pk, invoice_id=bill.pk, batch_ids=ids)
    assert Batch.objects.get(pk=first.pk).invoice_label == "Kivu Clean, facture F-1"
    billing.unmatch(first.pk)
    refused("LOT_NON_FACTURE", billing.unmatch, first.pk)
    assert [r["number"] for r in billing.of(shop.pk, shop.seller.pk)["batches"]] == [first.number]


def test_only_closed_provider_batches_are_billed(shop):
    linen = shop.linen()
    going = sent(shop, linen, 5, to_place_id=shop.outside.pk)
    inside = sent(shop, linen, 5)
    back(shop, inside, clean=5)
    batches.close(inside.pk, expected_version=3)
    bill = invoice(shop, 18)
    for batch in (going, inside):
        refused("LOT_INCONNU", billing.match, shop.pk, invoice_id=bill.pk, batch_ids=[batch.pk])


def test_a_place_keeps_its_provider_without_purchasing(shop):
    suppliers_here = {"name": "Kivu", "state": "en_lavage", "provider_id": shop.seller.pk}
    modules.read_only(shop.pk, "purchasing")
    modules.deactivate(shop.pk, "purchasing")
    row = places.update(shop.outside.pk, expected_version=1, **suppliers_here)
    assert (row.provider_name, row.price_basis) == ("Kivu Clean", "")
    refused("ACHATS_INACTIF", billing.of, shop.pk, shop.seller.pk)


def test_batch_routes(api, shop):  # noqa: F811
    linen = shop.linen(replacement_cost="8")
    shop.move(linen, 12, shop.dirty)
    body = {
        "from_place_id": str(shop.dirty.pk),
        "to_place_id": str(shop.outside.pk),
        "due_at": tomorrow().isoformat(),
        "weight": "4.5",
        "lines": [{"linen_type_id": str(linen.pk), "quantity": 12}],
    }
    made = api(shop.keeper, "post", "batches", body)
    assert made.status_code == 201, made.content
    batch = made.json()
    path = f"batches/{batch['id']}"
    assert (batch["status"], batch["carrier"], batch["outside"]) == (
        "a_envoyer",
        "Kivu Clean",
        False,
    )
    edited = api(shop.keeper, "put", path, {**body, "version": 1, "note": "Fragile"}).json()
    gone = api(shop.keeper, "post", f"{path}/send", {"version": edited["version"]}).json()
    assert (gone["status"], gone["expected_cost"], gone["late"]) == ("envoye", "6.00", False)
    line = gone["lines"][0]["id"]
    returned = {
        "version": gone["version"],
        "clean_place_id": str(shop.clean.pk),
        "lines": [{"line_id": line, "clean": 10, "rewash": 0, "damaged": 0, "missing": 2}],
    }
    seen = api(shop.keeper, "post", f"{path}/receive", returned).json()
    assert (seen["to_claim"], len(seen["obstacles"])) == (2, 1)
    settled = {
        "gesture_id": str(uuid4()),
        "line_id": line,
        "outcome": "rendu",
        "quantity": 2,
        "clean_place_id": str(shop.clean.pk),
    }
    seen = api(shop.keeper, "post", f"{path}/settle", settled).json()
    assert seen["obstacles"] == []
    closed = api(shop.keeper, "post", f"{path}/close", {"version": seen["version"]}).json()
    assert (closed["status"], closed["closed_by"]) == ("clos", "lino T")
    slip = api(shop.keeper, "get", f"{path}/slip")
    assert (slip["Content-Type"], slip.content[:4]) == ("application/pdf", b"%PDF")
    assert api(shop.keeper, "get", "batches?ongoing=true").json()["count"] == 0
    assert api(shop.keeper, "get", "batches?status=clos").json()["results"][0]["pieces"] == 12
    # Le linger ne voit pas les factures ; la gouvernante ne voit que celles du prestataire.
    bill = invoice(shop, 6)
    assert api(shop.keeper, "get", "batches/billing/providers").status_code == 403
    assert api(shop.head, "get", "batches/billing/providers").json()[0]["waiting"] == 1
    matched = api(
        shop.head,
        "post",
        "batches/billing",
        {
            "provider_id": str(shop.seller.pk),
            "invoice_id": str(bill.pk),
            "batch_ids": [batch["id"]],
        },
    )
    assert matched.json()["invoices"][0]["gap"] == "0.00", matched.content
    seen = api(shop.head, "post", f"{path}/unbill", {}).json()
    assert seen["invoice"] is None


def test_places_and_providers_routes(api, shop):  # noqa: F811
    assert api(shop.boss, "get", "providers").status_code == 403
    listed = {r["name"]: r for r in api(shop.keeper, "get", "places").json()}
    assert (listed["Kivu"]["provider_name"], listed["Kivu"]["unit_price"]) == ("Kivu Clean", "0.5")
    assert listed["Buanderie"]["price_basis"] is None
    assert api(shop.keeper, "post", "batches", {}).status_code == 400
    batch = draft(shop, (shop.linen(), 3))
    cancelled = api(shop.keeper, "post", f"batches/{batch.pk}/cancel", {"reason": "Doublon"})
    assert cancelled.json()["reason"] == "Doublon"
