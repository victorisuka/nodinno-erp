"""Rapports du stock : valeur, consommation, rotation, pertes et écarts (EF-INV-11)."""

import datetime
import io
import uuid
import zipfile
from decimal import Decimal

import pytest
from django.urls import reverse

from apps.core.models import AuditLog
from apps.inventory.models import StockMovement
from apps.inventory.services import counts, movements, reports

from .test_stock import alpha, article, buy, here, move  # noqa: F401 (fixture)

pytestmark = pytest.mark.django_db
D = Decimal
MONTH = {"start": datetime.date(2026, 3, 1), "end": datetime.date(2026, 3, 10)}


@pytest.fixture
def on(monkeypatch):
    """`on(3, 5)` : les mouvements qui suivent sont du 5 mars."""

    def go(month, day):
        date = datetime.date(2026, month, day)
        monkeypatch.setattr(movements, "day_of", lambda *_: date)

    return go


def sell(tenant, item, quantity, source=None):
    return movements.settle(
        source_type="order_line",
        source_id=source or uuid.uuid4(),
        wanted={item.pk: (None, D(quantity))},
        reason="Commande n° 1",
        **here(tenant),
    )


@pytest.fixture
def story(alpha, on):  # noqa: F811
    """Riz : 10 à 2 en février ; en mars, 10 à 4, puis ventes, sortie, perte et inventaire."""
    alpha.rice = article(alpha, family="Épicerie")
    alpha.beer = article(alpha, "PRI", "Primus", "piece", family="Boissons")
    on(2, 20)
    buy(alpha, alpha.rice, 10, 2)
    buy(alpha, alpha.beer, 12, 1)
    on(3, 2)
    buy(alpha, alpha.rice, 10, 4)  # Coût moyen : 3.
    line = uuid.uuid4()
    sell(alpha, alpha.rice, 5, line)
    sell(alpha, alpha.rice, 4, line)  # Un kilo rendu.
    on(3, 4)
    move(alpha, "sortie", (alpha.rice, 2))
    move(alpha, "perte", (alpha.rice, 1), reason="Sac percé")
    move(alpha, "transfert", (alpha.rice, 3), target_id=alpha.kitchen.pk)
    count = counts.open_count(warehouse_id=alpha.store.pk, **here(alpha))
    counts.save_lines(count.pk, [{"item_id": alpha.rice.pk, "counted": D(9), "note": ""}])
    counts.validate(count.pk, expected_version=counts.submit(count.pk).version)
    on(3, 15)  # Après la période demandée.
    buy(alpha, alpha.rice, 100, 50)
    return alpha


def report(tenant, **options):
    return reports.of_period(tenant.establishment.pk, **{**MONTH, **options})


def line(content, item):
    return next(row for row in content["items"] if row["item_id"] == item.pk)


def test_each_flow_has_its_quantity_and_its_value(story):
    row = line(report(story), story.rice)
    quantities = [row[key] for key in ("opening", *reports.FLOWS, "closing")]
    assert quantities == [D(10), D(10), D(-6), D(-1), D(-1), D(0), D(12)]
    assert [row[key] for key in reports.VALUES] == [
        D("20.00"),
        D("40.00"),
        D("-18.00"),
        D("-3.00"),
        D("-3.00"),
        D("0.00"),
        D("36.00"),
    ]


def test_a_past_day_keeps_the_value_it_had(story):
    """L'achat du 15 mars, à 50, ne change pas la valeur du 10."""
    before = report(story, start=datetime.date(2026, 2, 1), end=datetime.date(2026, 2, 28))
    assert before["totals"]["closing_value"] == D("32.00")
    assert report(story)["totals"]["closing_value"] == D("48.00")
    today = report(story, end=datetime.date(2026, 3, 31))
    assert today["totals"]["closing_value"] == D("5048.00")


def test_opening_and_flows_lead_to_the_closing_value(story):
    for content in (report(story), report(story, warehouse_id=story.store.pk)):
        for block in (content["totals"], *content["families"]):
            flows = sum(block[f"{name}_value"] for name in reports.FLOWS)
            assert block["opening_value"] + flows + block["other_value"] == block["closing_value"]
            assert block["other_value"] == 0
    assert [row["name"] for row in report(story)["families"]] == ["Boissons", "Épicerie"]


def test_rotation_and_what_does_not_move(story):
    content = report(story)
    rice, beer = line(content, story.rice), line(content, story.beer)
    assert rice["rotation"] == D("0.6")  # 18 consommés pour un stock moyen de 28.
    assert (rice["coverage"], rice["idle"]) == (20, False)  # 6 en 10 jours, il en reste 12.
    assert (beer["rotation"], beer["coverage"], beer["idle"]) == (D("0.0"), None, True)


def test_one_warehouse_counts_its_transfers(story):
    content = report(story, warehouse_id=story.kitchen.pk)
    (row,) = content["items"]
    assert (row["opening"], row["transfers"], row["closing"]) == (0, D(3), D(3))
    assert (content["warehouse"], row["closing_value"]) == ("Cuisine", D("9.00"))
    assert content["losses"] == []


def test_losses_and_gaps_are_detailed(story):
    content = report(story)
    (loss,), (gap,) = content["losses"], content["gaps"]
    assert (loss["name"], loss["quantity"], loss["value"]) == ("Riz", D(-1), D("-3.00"))
    assert (loss["reason"], bool(loss["by"])) == ("Sac percé", True)
    assert (gap["warehouse"], gap["quantity"], gap["value"]) == ("Réserve", D(-1), D("-3.00"))


def test_a_corrected_loss_disappears_from_the_total(story, on):
    on(3, 6)
    movements.reverse(StockMovement.objects.get(kind="perte").pk, reason="Erreur")
    row = line(report(story), story.rice)
    assert (row["losses"], row["losses_value"]) == (D(0), D("0.00"))


def test_stock_without_cost_and_sales_without_stock_are_shown(alpha, on):  # noqa: F811
    on(3, 2)
    oil = article(alpha, "HUI", "Huile", "l")
    count = counts.open_count(warehouse_id=alpha.store.pk, **here(alpha))
    counts.save_lines(count.pk, [{"item_id": oil.pk, "counted": D(3), "note": ""}])
    counts.validate(count.pk, expected_version=counts.submit(count.pk).version)
    content = report(alpha)
    assert content["totals"]["without_cost"] == 1
    assert content["gaps"][0]["value"] is None
    sell(alpha, oil, 5)
    assert line(report(alpha), oil)["missing"] == D(2)
    buy(alpha, oil, 1, 2)
    totals = report(alpha)["totals"]
    assert (totals["closing_value"], totals["other_value"]) == (D("2.00"), D("0.00"))


def test_report_and_export_over_http(story, client):
    client.force_login(story.user)
    headers = {
        "X-Organisation-Id": str(story.organisation.pk),
        "X-Establishment-Id": str(story.establishment.pk),
    }
    asked = {"from": "2026-03-01", "to": "2026-03-10"}
    url = reverse("inventory-report")
    answer = client.get(url, asked, headers=headers)
    assert answer.status_code == 200, answer.content
    body = answer.json()
    assert body["totals"]["closing_value"] == "48.00"
    assert body["items"][1]["rotation"] == "0.6"
    assert [row["name"] for row in body["warehouses"]] == ["Cuisine", "Réserve"]
    wrong = client.get(url, {"from": "2026-03-10", "to": "2026-03-01"}, headers=headers)
    assert wrong.status_code == 400
    unknown = client.get(url, {**asked, "warehouse": uuid.uuid4()}, headers=headers)
    assert unknown.status_code == 404
    file = client.get(reverse("inventory-report-export"), asked, headers=headers)
    assert file.status_code == 200
    with zipfile.ZipFile(io.BytesIO(file.content)) as archive:
        book = archive.read("xl/workbook.xml").decode()
        quantities = archive.read("xl/worksheets/sheet3.xml").decode()
        losses = archive.read("xl/worksheets/sheet5.xml").decode()
    assert "Valeur par famille" in book
    assert "Sac percé" in losses
    assert "pièce" in quantities
    assert AuditLog.objects.filter(action="stock_report.export").exists()
