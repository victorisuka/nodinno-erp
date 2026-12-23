"""Suivi, relances, historique des prix et rapports (Achats, section 10 ; A-L5)."""
# ruff: noqa: F811 — la fixture `alpha` vient des tests des commandes.

import datetime
import io
import zipfile
from decimal import Decimal
from uuid import uuid4

import pytest
from django.core import mail
from django.urls import reverse

from apps.core.models import AuditLog, Membership, Notification
from apps.core.services import parameters, roles
from apps.inventory.services import movements
from apps.purchasing.models import Department, PurchaseOrderSending, PurchaseTax
from apps.purchasing.services import direct, follow, lists, order_documents, orders, reports

from .test_orders import act, alpha, answer, approved, line, now, ordered, sent  # noqa: F401
from .test_receipts import received, undo
from .test_suppliers import article, colleague, headers, refused, supplier

pytestmark = pytest.mark.django_db
D = Decimal
DAY = datetime.timedelta(days=1)


@pytest.fixture
def after(alpha, monkeypatch):
    """`after(3)` : la journée d'exploitation avance de trois jours."""

    def go(days):
        monkeypatch.setattr(movements, "day_of", lambda *_: alpha.today + days * DAY)

    return go


def report(tenant, start=0, end=0):
    return reports.of_period(
        tenant.establishment.pk, start=tenant.today + start * DAY, end=tenant.today + end * DAY
    )


def board(tenant):
    return follow.board(tenant.establishment.pk)


def numbers(rows):
    return [row["number"] for row in rows]


# Suivi.


def test_an_order_is_late_the_day_after_its_date(alpha, after):
    order = sent(alpha, expected_on=alpha.today)
    assert numbers(board(alpha)["today"]) == [order.number] and board(alpha)["late"] == []
    after(1)
    found = board(alpha)
    assert found["today"] == []
    assert [(row["number"], row["days"]) for row in found["late"]] == [(order.number, 1)]
    act(orders.confirm, order, promised_on=alpha.today + 3 * DAY)
    assert board(alpha)["late"] == []  # La date promise remplace la date prévue.
    after(5)
    received(alpha, order, 1)
    assert [row["received"] for row in board(alpha)["late"]] == ["partielle"]
    received(alpha, order, 1)
    assert board(alpha)["late"] == []


def test_the_board_shows_what_blocks(alpha):
    asked = ordered(alpha)
    act(orders.submit, asked)
    ready = approved(alpha, expected_on=alpha.today + DAY)
    gone = sent(alpha)
    found = board(alpha)
    assert [(row["number"], row["role"], row["late"]) for row in found["to_approve"]] == [
        (now(asked).number, "Direction", False)
    ]
    assert numbers(found["to_send"]) == [ready.number]
    assert numbers(found["undated"]) == [gone.number]
    act(order_documents.send, ready, channel="email")
    assert [row["sending"] for row in board(alpha)["to_send"]] == ["en_attente"]


def test_the_buyer_is_warned_once_for_each_date(alpha, after):
    order = sent(alpha, expected_on=alpha.today)
    assert follow.warn_late() == 0
    after(1)
    assert (follow.warn_late(), follow.warn_late()) == (1, 0)
    told = Notification.objects.get(kind="order.late")
    assert told.membership_id == alpha.membership.pk
    assert told.params["number"] == order.number
    act(orders.confirm, order, promised_on=alpha.today + 2 * DAY)
    assert follow.warn_late() == 0
    after(3)
    assert follow.warn_late() == 1


def test_another_person_is_warned_when_the_buyer_has_left(alpha, after):
    sent(alpha, expected_on=alpha.today)
    roles.create_role(actor=None, name="Envoi", permissions={"purchase_order.send": None})
    from apps.core.models import Role

    other = colleague(alpha, Role.objects.get(name="Envoi").code, name="paul")
    Membership.objects.filter(pk=alpha.membership.pk).update(status="suspended")
    after(1)
    assert follow.warn_late() == 1
    assert Notification.objects.filter(kind="order.late", membership_id=other.pk).exists()


def test_a_late_order_is_chased_by_email(alpha, after):
    order = sent(alpha, expected_on=alpha.today)
    refused("COMMANDE_PAS_EN_RETARD", act, order_documents.chase, order, channel="email")
    after(1)
    act(order_documents.chase, order, channel="email", message="C'est urgent.")
    assert order_documents.deliver() == 1
    message = mail.outbox[-1]
    assert order.number in message.subject and "C'est urgent." in message.body
    assert "date de livraison" in message.body and len(message.attachments) == 1
    assert now(order).status == "envoyee"
    assert board(alpha)["late"][0]["reminded_at"] is not None
    # Une relance ne remplace pas l'avis d'annulation.
    act(orders.cancel, order, reason="Trop tard")
    assert orders.notice_due(now(order))


def test_a_delivery_stops_the_waiting_reminder(alpha, after):
    order = sent(alpha, expected_on=alpha.today)
    after(1)
    act(order_documents.chase, order, channel="email")
    act(orders.confirm, order, promised_on=alpha.today + 9 * DAY)
    assert order_documents.deliver() == 0 and mail.outbox == []
    assert PurchaseOrderSending.objects.get(kind="relance").status == "echec"


# Achats.


def test_purchases_add_up_by_supplier_family_and_department(alpha):
    tax = lists.create(PurchaseTax, name="Taxe A", rate=D(10), recoverable=False)
    kitchen = Department.objects.filter(establishment=alpha.establishment).first()
    oil = article(alpha, "HUI")
    order = sent(
        alpha,
        line(alpha.rice, 2, 10, tax_id=tax.pk),
        line(oil, 1, 30),
        {
            "label": "Réparation",
            "quantity": D(1),
            "unit_price": D(50),
            "department_id": kitchen.pk,
        },
    )
    received(alpha, order, 2, 1, 1)
    spent = report(alpha)["purchases"]
    assert spent["total"] == D("102.00")
    assert [(row["name"], row["value"]) for row in spent["suppliers"]] == [
        (alpha.seller.name, D("102.00"))
    ]
    assert [(row["name"], row["value"], row["share"]) for row in spent["departments"]] == [
        (kitchen.name, D("50.00"), D("49.0"))
    ]
    assert sum(row["value"] for row in spent["families"]) == D("52.00")
    assert [(row["code"], row["value"]) for row in spent["items"]] == [
        (oil.code, D("30.00")),
        (alpha.rice.code, D("22.00")),
    ]
    assert report(alpha, 1, 1)["purchases"]["total"] == 0


def test_a_past_month_keeps_its_figures_after_a_reversal(alpha, after, monkeypatch):
    receipt = received(alpha, sent(alpha), 2)
    after(5)
    undo(receipt)
    # Contrepassée le même jour réel : les deux s'annulent.
    assert report(alpha)["purchases"]["total"] == 0
    later = alpha.today + 5 * DAY
    monkeypatch.setattr(reports.sequences, "operating_date", lambda *_: later)
    receipt.refresh_from_db()
    monkeypatch.setattr(
        reports, "_moments", lambda start, end: (receipt.reversed_at, receipt.reversed_at)
    )
    assert report(alpha)["purchases"]["total"] == D("20.00")
    assert report(alpha, 5, 5)["purchases"]["total"] == D("-20.00")
    assert report(alpha, 0, 5)["purchases"]["total"] == 0


def test_open_orders_count_what_is_left(alpha):
    order = sent(alpha, line(alpha.rice, 4, 10, discount_percent=D(50)))
    received(alpha, order, 1)
    row = report(alpha)["open"][0]
    assert (row["number"], row["quantity"], row["unit"]) == (order.number, 3, "Sac")
    assert row["value"] == D("15.00")


# Écarts.


def test_gaps_name_what_was_refused_missing_or_too_much(alpha):
    oil = article(alpha, "HUI")
    order = sent(alpha, line(alpha.rice, 4, 10), line(oil, 2, 5))
    parameters.update(
        "etablissement",
        values={"purchasing.receipt_tolerance_percent": 50},
        establishment=alpha.establishment,
    )
    received(
        alpha,
        order,
        {"delivered": 3, "refused": 1, "refusal_reason": "casse"},
        3,
    )
    kinds = {row["kind"]: row for row in report(alpha)["gaps"]}
    assert set(kinds) == {"refuse", "surplus"}  # Le reste peut encore arriver.
    assert (kinds["refuse"]["reason"], kinds["refuse"]["value"]) == ("casse", D("10.00"))
    assert (kinds["surplus"]["quantity"], kinds["surplus"]["value"]) == (1, D("5.00"))
    act(orders.close, order, reason="Rupture chez lui")
    missing = next(row for row in report(alpha)["gaps"] if row["kind"] == "manquant")
    assert (missing["quantity"], missing["note"]) == (2, "Rupture chez lui")


# Prix.


def test_price_changes_start_from_the_last_price_before(alpha, after):
    received(alpha, sent(alpha, line(alpha.rice, 1, 100)), 1)
    after(2)
    received(alpha, sent(alpha, line(alpha.rice, 1, 110)), 1)
    received(alpha, sent(alpha, line(alpha.rice, 1, 125)), 1)
    row = report(alpha, 1, 2)["prices"][0]
    # 25 kg par sac : 4, puis 4,40, puis 5 le kilo.
    assert (row["from_price"], row["to_price"], row["change"]) == (4, 5, D("25.0"))
    assert (row["lowest"], row["highest"], row["purchases"]) == (D("4.4"), 5, 2)
    assert report(alpha, 0, 1)["prices"] == []  # Un seul prix ne se compare pas.


def test_history_compares_sellers_by_stock_unit(alpha):
    other = supplier(alpha, name="Marsavco")
    received(alpha, sent(alpha, line(alpha.rice, 1, 100)), 1)
    received(alpha, sent(alpha, line(alpha.rice, 3, 120)), 3)
    wrong = received(alpha, sent(alpha, line(alpha.rice, 1, 999)), 1)
    received(alpha, sent(alpha, line(alpha.rice, 1, 90), supplier_id=other.pk), 1)
    undo(wrong)  # Elle quitte l'historique.
    found = reports.price_history(alpha.establishment.pk, alpha.rice.pk)
    assert [row["main_price"] for row in found["prices"]] == [4, D("4.8"), D("3.6")]
    assert [(row["supplier"], row["last_price"]) for row in found["suppliers"]] == [
        ("Marsavco", D("3.6")),
        (alpha.seller.name, D("4.8")),
    ]
    assert found["suppliers"][1]["average_price"] == D("4.6")
    assert [item.pk for item in found["items"]] == [alpha.rice.pk]


# Fournisseurs.


def test_punctuality_keeps_the_first_date(alpha, after):
    late = sent(alpha)
    act(orders.confirm, late, promised_on=alpha.today + DAY)
    act(orders.confirm, late, promised_on=alpha.today + 5 * DAY)
    good = sent(alpha, expected_on=alpha.today + DAY)  # Sans réponse : la date prévue.
    after(1)
    received(alpha, good, 2)
    assert report(alpha, 0, 9)["suppliers"][0]["due"] == 0  # La date n'est pas passée.
    after(4)
    received(alpha, late, 2)
    row = report(alpha, 0, 9)["suppliers"][0]
    assert (row["due"], row["on_time"], row["punctuality"]) == (2, 1, D("50.0"))


def test_conformity_weighs_by_value(alpha):
    oil = article(alpha, "HUI")
    order = sent(alpha, line(alpha.rice, 1, 90), line(oil, 1, 10))
    received(alpha, order, {"delivered": 1, "refused": 1, "refusal_reason": "qualite"}, 1)
    row = report(alpha)["suppliers"][0]
    assert (row["conformity"], row["punctuality"], row["deliveries"]) == (D("10.0"), None, 1)


# Approbations.


def test_approvals_report_answers_and_splits(alpha):
    from apps.core.services import approvals, rights

    approved(alpha)
    back = ordered(alpha)
    act(orders.submit, back)
    answer(alpha, back, "refuse", "Trop cher")
    found = report(alpha)["approvals"]
    assert (found["asked"], found["approved"], found["refused"]) == (2, 1, 1)
    assert found["average_hours"] == 0 and found["split"] == 0
    row = next(r for r in found["rows"] if r["status"] == "refusee")
    assert row["comment"] == "Trop cher" and row["answered_by"] != [""]
    # Deux commandes de 20 : au-delà de 30, il faudrait un autre rôle.
    roles.create_role(actor=None, name="Siège", permissions={"purchase_order.approve": None})
    from apps.core.models import Role

    approvals.set_policy(
        "purchase_order",
        None,
        [
            {"up_to": D(30), "steps": [alpha.direction.pk]},
            {"up_to": None, "steps": [Role.objects.get(name="Siège").pk]},
        ],
        version=1,
        actor=rights.for_membership(alpha.membership.pk),
    )
    approved(alpha)
    assert report(alpha)["approvals"]["split"] >= 1


def test_a_direct_purchase_counts_as_a_purchase_but_not_as_a_promise(alpha, after):
    parameters.update(
        "etablissement",
        values={"purchasing.direct_purchase_limit": 100},
        establishment=alpha.establishment,
    )
    order = direct.buy(
        establishment_id=alpha.establishment.pk,
        operation_id=uuid4(),
        photo=b"%PDF-1.4 recu",
        supplier_id=alpha.seller.pk,
        lines=[line(alpha.rice, 2, 10)],
    )
    answer(alpha, order)
    after(3)
    found = report(alpha, 0, 3)
    assert found["purchases"]["total"] == D("20.00")
    assert found["suppliers"][0]["due"] == 0 and found["gaps"] == []


# Routes.


def test_the_screens_by_the_api(alpha, client, after):
    client.force_login(alpha.user)
    head = headers(alpha)
    order = sent(alpha, expected_on=alpha.today)
    after(1)
    shown = client.get(reverse("purchasing-order", args=[order.pk]), headers=head).json()
    assert shown["chasable"] is True
    made = client.post(
        reverse("purchasing-order-chase", args=[order.pk]),
        {"version": shown["version"], "channel": "telephone"},
        content_type="application/json",
        headers=head,
    )
    assert made.status_code == 200, made.content
    assert made.json()["versions"][0]["sendings"][0]["kind"] == "relance"
    late = client.get(reverse("purchasing-board"), headers=head).json()["late"]
    assert late[0]["days"] == 1 and late[0]["reminded_at"]
    received(alpha, order, {"delivered": 2, "refused": 1, "refusal_reason": "casse"})
    found = client.get(reverse("purchasing-report"), headers=head).json()
    assert found["purchases"]["total"] == "10.00" and found["gaps"][0]["quantity"] == "1.000000"
    prices = client.get(
        reverse("purchasing-price-history"), {"item": str(alpha.rice.pk)}, headers=head
    ).json()
    assert prices["prices"][0]["main_price"] == "0.400000"
    file = client.get(reverse("purchasing-report-export"), headers=head)
    book = zipfile.ZipFile(io.BytesIO(file.content))
    names = book.read("xl/workbook.xml").decode()
    assert "Achats par fournisseur" in names and "Approbations" in names
    assert AuditLog.objects.filter(action="purchase_report.export").count() == 1


def test_reports_need_their_own_right(alpha, client):
    roles.create_role(actor=None, name="Suivi", permissions={"purchase_order.view": None})
    from apps.core.models import Role

    member = colleague(alpha, Role.objects.get(name="Suivi").code, name="luc")
    client.force_login(member.user)
    head = headers(alpha)
    assert client.get(reverse("purchasing-board"), headers=head).status_code == 200
    for name in ("purchasing-report", "purchasing-report-export", "purchasing-price-history"):
        assert client.get(reverse(name), headers=head).status_code == 403
