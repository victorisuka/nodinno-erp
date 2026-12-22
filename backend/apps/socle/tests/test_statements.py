"""Relevé de compte client, à l'écran et en PDF (6.3, décision 0038)."""

import datetime
from decimal import Decimal

import pytest
from django.utils import timezone

from apps.socle.services import customers, gift_cards, invoices, money, payments, statements

from .test_payments import alpha, invoice, method, pay, refused  # noqa: F401

pytestmark = pytest.mark.django_db
D = Decimal
DAY = datetime.timedelta(days=1)


def closing(tenant, customer=None):
    """Soldes du relevé, vérifiés contre ceux du compte client."""
    customer = customer or tenant.customer
    rows = statements.accounts(customer.pk, tenant.establishment.pk)
    found = {row["currency"]: row["closing"] for row in rows if row["closing"]}
    account = payments.account(customer.pk, tenant.establishment.pk)["totals"]
    assert found == {t["currency"]: t["net"] for t in account if t["net"]}
    return found


def test_the_statement_follows_the_customer_account(alpha):  # noqa: F811
    assert closing(alpha) == {"USD": D(66)}  # 116 facturés, 50 reçus.
    payments.allocate(alpha.payment.pk, [{"invoice_id": alpha.invoice.pk}])
    assert closing(alpha) == {"USD": D(66)}
    invoices.credit(alpha.invoice.pk, reason="Erreur")
    assert closing(alpha) == {"USD": D(-50)}
    payments.refund(
        alpha.payment.pk, amount=10, reason="x", idempotency_key="r", user_id=alpha.user.pk
    )
    assert closing(alpha) == {"USD": D(-40)}


def test_a_reversed_payment_cancels_out(alpha):  # noqa: F811
    bill = invoice(alpha)
    payment = pay(alpha, 116, allocations=[{"invoice_id": bill.pk}])
    before = closing(alpha)
    payments.reverse(payment.pk, reason="Erreur", idempotency_key="c1")
    assert closing(alpha)["USD"] == before["USD"] + 116


def test_a_company_paying_for_its_employee(alpha):  # noqa: F811
    company = customers.create(kind="societe", company_name="Mines SA")
    employee = customers.create(kind="personne", last_name="Kasongo", company_id=company.pk)
    bill = invoice(alpha, customer=employee)
    payment = pay(alpha, 116, customer=company, allocations=[{"invoice_id": bill.pk}])
    assert closing(alpha, company) == {} and closing(alpha, employee) == {}
    (account,) = statements.accounts(employee.pk, alpha.establishment.pk)
    line = account["lines"][-1]
    assert line["kind"] == "affectation" and line["credit"] == D(116)
    assert line["reference"] == f"{payment.number} > {bill.number}"
    payments.reverse(payment.pk, reason="Erreur", idempotency_key="c2")
    assert closing(alpha, company) == {} and closing(alpha, employee) == {"USD": D(116)}


def test_an_invoice_paid_in_another_currency(alpha):  # noqa: F811
    guest = customers.create(kind="personne", last_name="Mbuyi")
    francs = method(alpha, "MM-CDF", "mobile_money", currency="CDF", needs_validation=False)
    money.add_rate(source="USD", target="CDF", rate=D(2850))
    bill = invoice(alpha, customer=guest)
    pay(alpha, 400000, via=francs, customer=guest, allocations=[{"invoice_id": bill.pk}])
    assert set(closing(alpha, guest)) == {"CDF"}  # Facture soldée ; un crédit en francs reste.


def test_a_gift_card_sale_is_not_a_credit(alpha):  # noqa: F811
    guest = customers.create(kind="personne", last_name="Ilunga")
    gift_cards.sell(
        establishment_id=alpha.establishment.pk,
        method_id=alpha.payment_method.pk,
        amount=30,
        idempotency_key="bon",
        customer_id=guest.pk,
    )
    assert closing(alpha, guest) == {}
    assert statements.accounts(guest.pk, alpha.establishment.pk) == []


def test_a_period_opens_with_the_previous_balance(alpha):  # noqa: F811
    today = timezone.localdate()
    eid, pk = alpha.establishment.pk, alpha.customer.pk
    (later,) = statements.accounts(pk, eid, today + DAY, today + 2 * DAY)
    assert (later["opening"], later["lines"], later["closing"]) == (D(66), [], D(66))
    assert statements.accounts(pk, eid, None, today - DAY) == []
    refused("PERIODE_INVALIDE", statements.accounts, pk, eid, today, today - DAY)


def test_the_document_speaks_the_customer_s_language(alpha):  # noqa: F811
    eid, customer = alpha.establishment.pk, alpha.customer
    made = statements.document(customer.pk, eid)
    assert made["pdf"].startswith(b"%PDF") and made["name"].startswith("releve-")
    assert made["content"]["accounts"][0]["lines"][0]["label"] == "Facture"
    (due,) = made["content"]["dues"]
    assert due["number"] == alpha.invoice.number and due["balance"] == "116.00"
    type(customer).objects.filter(pk=customer.pk).update(language="en")
    english = statements.document(customer.pk, eid)
    assert english["name"].startswith("statement-")
    assert english["content"]["accounts"][0]["lines"][0]["label"] == "Invoice"
    assert statements.document(customer.pk, eid, language="fr")["name"].startswith("releve-")
    # Une période passée ne dit pas ce qui reste dû aujourd'hui.
    past = statements.document(customer.pk, eid, None, timezone.localdate() - 2 * DAY)
    assert past["content"]["dues"] == [] and past["pdf"].startswith(b"%PDF")


def test_names_are_never_read_as_markup(alpha):  # noqa: F811
    guest = customers.create(kind="societe", company_name="A < B & <img src='x'/>")
    invoice(alpha, customer=guest)
    made = statements.document(guest.pk, alpha.establishment.pk)
    assert made["pdf"].startswith(b"%PDF")


def test_the_walk_in_customer_has_no_statement(alpha):  # noqa: F811
    walk_in = customers.walk_in(alpha.establishment.pk)
    refused("RELEVE_IMPOSSIBLE", statements.document, walk_in.pk, alpha.establishment.pk)


def test_api(client, alpha):  # noqa: F811
    client.force_login(alpha.user)
    url = f"/api/v1/socle/customers/{alpha.customer.pk}/statement"
    options = {
        "headers": {
            "X-Organisation-Id": str(alpha.organisation.id),
            "X-Establishment-Id": str(alpha.establishment.pk),
        }
    }
    (account,) = client.get(url, **options).json()
    assert (account["debit"], account["credit"], account["closing"]) == ("116.00", "50.00", "66.00")
    assert [line["kind"] for line in account["lines"]] == ["facture", "encaissement"]
    assert client.get(f"{url}?from=hier", **options).status_code == 400
    document = client.get(f"{url}/pdf?language=en", **options)
    assert (
        document["Content-Type"] == "application/pdf"
        and "statement-" in document["Content-Disposition"]
    )
