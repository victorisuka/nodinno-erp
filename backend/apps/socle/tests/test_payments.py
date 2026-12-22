"""Encaissements, affectations, acomptes et compte client (Socle, section 6, lot L4)."""

import threading
import uuid
from decimal import Decimal

import pytest
from django.db import DatabaseError, connection, connections, transaction

from apps.core.context import tenant_context
from apps.core.errors_identity import Refused
from apps.core.services import rights
from apps.socle.models import Payment, PaymentAllocation
from apps.socle.services import customers, invoices, money, payments, statements

pytestmark = pytest.mark.django_db
D = Decimal


@pytest.fixture
def alpha(tenants):
    tenant = tenants[0]
    with tenant_context(organisation_id=tenant.organisation.id, user_id=tenant.user.id):
        yield tenant


def refused(expected, call, *args, **kwargs):
    with pytest.raises(Refused) as error:
        call(*args, **kwargs)
    assert error.value.detail.code == expected


def method(tenant, code, kind, currency="USD", **options):
    return payments.add_method(
        establishment_id=tenant.establishment.pk,
        code=code,
        name=code,
        kind=kind,
        currency=currency,
        **options,
    )


def pay(tenant, amount, *, via=None, customer=None, key=None, **options):
    payment, _ = payments.record(
        establishment_id=tenant.establishment.pk,
        customer_id=(customer or tenant.customer).pk,
        method_id=(via or tenant.payment_method).pk,
        amount=amount,
        idempotency_key=key or str(uuid.uuid4()),
        **options,
    )
    return payment


def invoice(tenant, price=100, customer=None):
    draft = invoices.create_draft(
        establishment_id=tenant.establishment.pk,
        customer_id=(customer or tenant.customer).pk,
        lines=[{"label": "Nuitée", "quantity": 1, "unit_price": price, "family": "hebergement"}],
    )
    return invoices.issue(draft.pk, held=rights.for_membership(tenant.membership.pk))


def state(obj):
    obj.refresh_from_db()
    return obj.status


# Acompte et affectation (scénario 15.2 : encaisser un acompte, émettre, affecter).


def test_deposit_then_invoice_then_allocation(alpha):
    deposit = pay(alpha, 50, origin_type="reservation", origin_id="R-12")
    assert (deposit.status, payments.available(deposit)) == ("valide", D(50))
    bill = invoice(alpha)  # 116 USD avec la TVA.
    payments.allocate(deposit.pk, [{"invoice_id": bill.pk}])
    assert state(deposit) == "affecte"
    assert state(bill) == "partiellement_reglee"
    assert payments.balance_due(bill) == D("66.00")


def test_mixed_payment_settles_the_invoice(alpha):
    bill = invoice(alpha)
    transfer = method(alpha, "VIR", "virement", needs_validation=False)
    pay(alpha, 16, allocations=[{"invoice_id": bill.pk}])
    pay(alpha, 100, via=transfer, allocations=[{"invoice_id": bill.pk}])
    assert state(bill) == "soldee"
    assert payments.balance_due(bill) == 0


def test_overpayment_stays_a_credit(alpha):
    bill = invoice(alpha)
    payment = pay(alpha, 200, allocations=[{"invoice_id": bill.pk}])
    assert (state(payment), payments.available(payment)) == ("partiellement_affecte", D("84.00"))
    assert state(bill) == "soldee"


def test_one_payment_settles_several_invoices_oldest_first(alpha):
    first, second = invoice(alpha), invoice(alpha, price=50)
    payment = pay(alpha, 200, oldest_first=True)
    # La facture de la fixture (116), puis la première (116) : 200 ne suffit pas pour tout.
    assert state(alpha.invoice) == "soldee"
    assert state(first) == "partiellement_reglee"
    assert state(second) == "emise"
    assert state(payment) == "affecte"


def test_a_company_pays_its_employee_s_invoice(alpha):
    company = customers.create(kind="societe", company_name="Mines SA")
    employee = customers.create(kind="personne", last_name="Kasongo", company_id=company.pk)
    bill = invoice(alpha, customer=employee)
    pay(alpha, 116, customer=company, allocations=[{"invoice_id": bill.pk}])
    assert state(bill) == "soldee"
    stranger = customers.create(kind="personne", last_name="Autre")
    other = invoice(alpha, customer=stranger)
    refused(
        "AFFECTATION_EXCESSIVE",
        pay,
        alpha,
        116,
        customer=company,
        allocations=[{"invoice_id": other.pk}],
    )


# Limites (RG-PAI-02).


def test_allocation_never_exceeds_the_due_nor_the_payment(alpha):
    bill = invoice(alpha)
    refused(
        "AFFECTATION_EXCESSIVE",
        pay,
        alpha,
        200,
        allocations=[{"invoice_id": bill.pk, "amount": 150}],
    )
    payment = pay(alpha, 30)
    refused(
        "AFFECTATION_EXCESSIVE",
        payments.allocate,
        payment.pk,
        [{"invoice_id": bill.pk, "amount": 40}],
    )
    payments.allocate(payment.pk, [{"invoice_id": bill.pk, "amount": 30}])
    refused("AFFECTATION_EXCESSIVE", payments.allocate, payment.pk, [{"invoice_id": bill.pk}])


def test_the_database_refuses_an_excessive_allocation(alpha):
    payment = alpha.payment
    with pytest.raises(DatabaseError) as error, transaction.atomic():
        PaymentAllocation.objects.create(
            payment=payment, invoice=alpha.invoice, amount=60, invoice_amount=60, rate=1
        )
    assert "AFFECTATION_EXCESSIVE" in str(error.value)


@pytest.mark.parametrize(
    "statement",
    [
        "DELETE FROM socle_payment WHERE id = %s",
        "UPDATE socle_payment SET amount = 1 WHERE id = %s",
        "UPDATE socle_payment SET customer_id = customer_id, currency = 'CDF' WHERE id = %s",
    ],
)
def test_a_payment_is_never_deleted_nor_changed(alpha, statement):
    with pytest.raises(DatabaseError) as error, transaction.atomic():
        with connection.cursor() as cursor:
            cursor.execute(statement, [alpha.payment.pk])
    assert "ENCAISSEMENT_IMMUABLE" in str(error.value)


def test_an_allocation_is_never_changed(alpha):
    payments.allocate(alpha.payment.pk, [{"invoice_id": alpha.invoice.pk}])
    with pytest.raises(DatabaseError) as error, transaction.atomic():
        with connection.cursor() as cursor:
            cursor.execute(
                "DELETE FROM socle_paymentallocation WHERE payment_id = %s", [alpha.payment.pk]
            )
    assert "ENCAISSEMENT_IMMUABLE" in str(error.value)


# Moyens et règles d'encaissement.


def test_cash_needs_an_open_cash_session(alpha):
    cash = method(alpha, "ESP", "especes")
    refused("CAISSE_FERMEE", pay, alpha, 10, via=cash)


def test_a_card_number_is_never_recorded(alpha):
    refused("DONNEE_CARTE_INTERDITE", pay, alpha, 10, reference="4111 1111 1111 1111")
    refused("DONNEE_CARTE_INTERDITE", pay, alpha, 10, details={"last4": "411111"})
    refused("DONNEE_CARTE_INTERDITE", pay, alpha, 10, comment="carte 4111111111111111")
    assert pay(alpha, 10, details={"last4": "1111", "terminal": "TPE-2"}).details["last4"] == "1111"


def test_method_rules(alpha):
    capped = method(alpha, "CHQ", "cheque", max_amount=D(100), comment_required=True)
    refused("PLAFOND_MOYEN", pay, alpha, 150, via=capped, comment="x")
    refused("COMMENTAIRE_OBLIGATOIRE", pay, alpha, 50, via=capped)
    refused("MONTANT_INVALIDE", pay, alpha, D("10.005"))
    refused("MONTANT_INVALIDE", pay, alpha, 0)


def test_a_cheque_is_validated_before_being_allocated(alpha):
    cheque = method(alpha, "CHQ", "cheque")
    payment = pay(alpha, 116, via=cheque, reference="CH-001", details={"bank": "Rawbank"})
    assert payment.status == "saisi"
    refused(
        "ENCAISSEMENT_NON_VALIDE", payments.allocate, payment.pk, [{"invoice_id": alpha.invoice.pk}]
    )
    assert (
        payments.account(alpha.customer.pk, alpha.establishment.pk)["credits"][0][0]
        == alpha.payment
    )
    payments.validate(payment.pk, user_id=alpha.user.pk)
    payments.allocate(payment.pk, [{"invoice_id": alpha.invoice.pk}])
    assert state(alpha.invoice) == "soldee"
    refused("DEJA_VALIDE", payments.validate, payment.pk, user_id=alpha.user.pk)


# Devises (RG-DEV-03, RG-PAI-11).


def test_foreign_currency_payment_settles_a_usd_invoice(alpha):
    francs = method(alpha, "MM-CDF", "mobile_money", currency="CDF")
    refused("TAUX_CHANGE_ABSENT", pay, alpha, 100000, via=francs)
    money.add_rate(source="USD", target="CDF", rate=D(2850))
    partial = pay(alpha, 100000, via=francs, allocations=[{"invoice_id": alpha.invoice.pk}])
    assert partial.exchange_rate == (D(1) / D(2850)).quantize(money.WORKING)
    assert payments.paid(alpha.invoice) == D("35.09")
    rest = pay(alpha, 300000, via=francs, allocations=[{"invoice_id": alpha.invoice.pk}])
    assert state(alpha.invoice) == "soldee"
    assert payments.paid(alpha.invoice) == D("116.00")
    # 80,91 USD restants valent 230 594 CDF : le reste demeure un crédit en francs.
    assert payments.available(rest) == D(300000) - rest.allocations.get().amount


# Idempotence (RG-PAI-10).


def test_same_key_same_payment(alpha):
    first = pay(alpha, 20, key="clic-1")
    again, created = payments.record(
        establishment_id=alpha.establishment.pk,
        customer_id=alpha.customer.pk,
        method_id=alpha.payment_method.pk,
        amount=20,
        idempotency_key="clic-1",
    )
    assert (again.pk, created) == (first.pk, False)
    refused("CLE_IDEMPOTENCE_REUTILISEE", pay, alpha, 25, key="clic-1")
    refused("CLE_IDEMPOTENCE_OBLIGATOIRE", pay, alpha, 25, key=" ")


@pytest.mark.django_db(transaction=True)
def test_simultaneous_sends_create_one_payment(tenants):
    alpha = tenants[0]
    barrier = threading.Barrier(8)
    results, errors = [], []

    def send():
        try:
            barrier.wait()
            with tenant_context(organisation_id=alpha.organisation.id, user_id=alpha.user.id):
                results.append(pay(alpha, 30, key="reseau-coupe").pk)
        except Exception as error:  # noqa: BLE001
            errors.append(error)
        finally:
            connections.close_all()

    threads = [threading.Thread(target=send) for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert errors == []
    assert len(set(results)) == 1
    with tenant_context(organisation_id=alpha.organisation.id):
        assert Payment.objects.filter(idempotency_key="reseau-coupe").count() == 1


# Compte client (E51) et relevé.


def test_customer_account_and_statement(alpha):
    account = payments.account(alpha.customer.pk, alpha.establishment.pk)
    (usd,) = account["totals"]
    assert (usd["credit"], usd["due"], usd["net"]) == (D(50), D(116), D(66))
    payments.allocate(alpha.payment.pk, [{"invoice_id": alpha.invoice.pk}])
    (statement,) = statements.accounts(alpha.customer.pk, alpha.establishment.pk)
    lines = statement["lines"]
    assert [(line["debit"], line["credit"], line["balance"]) for line in lines] == [
        (D(116), 0, D(116)),
        (0, D(50), D(66)),
    ]


def test_anonymisation_waits_for_a_settled_account(alpha):
    refused("ANONYMISATION_BLOQUEE", customers.anonymise, alpha.customer.pk)


# Par l'API.


def headers(tenant, key=None):
    values = {
        "X-Organisation-Id": str(tenant.organisation.id),
        "X-Establishment-Id": str(tenant.establishment.pk),
    }
    if key:
        values["Idempotency-Key"] = key
    return values


def test_api_payment_with_idempotency_and_receipt(client, alpha):
    client.force_login(alpha.user)
    body = {
        "customer_id": str(alpha.customer.pk),
        "method_id": str(alpha.payment_method.pk),
        "amount": "116",
        "details": {"last4": "4242"},
        "allocations": [{"invoice_id": str(alpha.invoice.pk)}],
    }
    url = "/api/v1/socle/payments"
    missing = client.post(url, body, content_type="application/json", headers=headers(alpha))
    assert missing.json()["code"] == "CLE_IDEMPOTENCE_OBLIGATOIRE"
    created = client.post(url, body, content_type="application/json", headers=headers(alpha, "k1"))
    assert created.status_code == 201, created.content
    assert created.json()["allocations"][0]["invoice_amount"] == "116.00"
    replay = client.post(url, body, content_type="application/json", headers=headers(alpha, "k1"))
    assert (replay.status_code, replay.json()["id"]) == (200, created.json()["id"])
    receipt = client.get(f"{url}/{created.json()['id']}/receipt", headers=headers(alpha))
    assert receipt.content.startswith(b"%PDF")
    bill = client.get(f"/api/v1/socle/invoices/{alpha.invoice.pk}", headers=headers(alpha)).json()
    assert (bill["status"], bill["paid"], bill["balance_due"]) == ("soldee", "116.00", "0.00")


def test_api_customer_account(client, alpha):
    client.force_login(alpha.user)
    response = client.get(
        f"/api/v1/socle/customers/{alpha.customer.pk}/account", headers=headers(alpha)
    )
    assert response.json()["totals"] == [
        {"currency": "USD", "credit": "50.00", "due": "116.00", "net": "66.00"}
    ]


def test_receptionist_template_can_take_payments():
    from apps.core import catalogue

    assert "payment.create" in dict(catalogue.TEMPLATES)["receptionniste"][1]
