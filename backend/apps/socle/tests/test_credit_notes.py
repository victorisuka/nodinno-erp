"""Avoirs, contrepassations et remboursements (Socle, sections 5.6 et 6.5, lot L5)."""

import datetime
import uuid
from decimal import Decimal

import pytest
from django.db import DatabaseError, connection, transaction
from django.utils import timezone

from apps.core.context import tenant_context
from apps.core.errors_identity import Refused
from apps.core.models import Membership, Role
from apps.core.services import accounts, files, roles
from apps.socle.models import Invoice, InvoiceLineTax, PaymentOperation
from apps.socle.services import invoices, payments, statements, taxes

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


def line(invoice):
    return invoice.lines.get()


def half(invoice, reason="Nuit non consommée"):
    return invoices.credit(
        invoice.pk, reason=reason, lines=[{"line_id": line(invoice).pk, "quantity": "0.5"}]
    )


def state(obj):
    obj.refresh_from_db()
    return obj.status


def method(tenant, code, kind, **options):
    return payments.add_method(
        establishment_id=tenant.establishment.pk,
        code=code,
        name=code,
        kind=kind,
        currency="USD",
        **options,
    )


def pay(tenant, amount, invoice=None, via=None):
    payment, _ = payments.record(
        establishment_id=tenant.establishment.pk,
        customer_id=tenant.customer.pk,
        method_id=(via or tenant.payment_method).pk,
        amount=amount,
        idempotency_key=str(uuid.uuid4()),
        allocations=[{"invoice_id": invoice.pk}] if invoice else None,
    )
    return payment


def later(monkeypatch, days=2):
    moved = timezone.now() + datetime.timedelta(days=days)
    monkeypatch.setattr(timezone, "now", lambda: moved)


# Avoirs (scénario 15.2 : un avoir partiel, puis un avoir pour le reste).


def test_partial_then_full_credit_cancels_the_invoice(alpha):
    bill = alpha.invoice  # 100 HT + TVA 16 % = 116 USD.
    first = half(bill)
    assert (first.kind, first.status, first.total, first.total_tax) == (
        "avoir",
        "emise",
        D("58.00"),
        D("8.00"),
    )
    assert first.number.startswith("AV-") and first.number.endswith("000001")
    assert first.original_invoice_id == bill.pk
    assert payments.balance_due(Invoice.objects.get(pk=bill.pk)) == D("58.00")
    rest = invoices.credit(bill.pk, reason="Annulation du séjour")
    assert rest.number.endswith("000002") and rest.total == D("58.00")
    assert state(bill) == "annulee"
    refused("AVOIR_IMPOSSIBLE", invoices.credit, bill.pk, reason="encore")


def test_credit_never_exceeds_the_invoice(alpha):
    bill = alpha.invoice
    refused(
        "AVOIR_SUPERIEUR_FACTURE",
        invoices.credit,
        bill.pk,
        reason="x",
        lines=[{"line_id": line(bill).pk, "quantity": 2}],
    )
    refused("MOTIF_OBLIGATOIRE", invoices.credit, bill.pk, reason=" ")
    half(bill)
    refused(
        "AVOIR_SUPERIEUR_FACTURE",
        invoices.credit,
        bill.pk,
        reason="x",
        lines=[{"line_id": line(bill).pk, "quantity": "0.6"}],
    )


def test_three_thirds_add_up_to_the_exact_total(alpha):
    bill = alpha.invoice
    notes = [
        invoices.credit(bill.pk, reason="x", lines=[{"line_id": line(bill).pk, "quantity": q}])
        for q in ("0.3333", "0.3333", "0.3334")
    ]
    assert sum(note.total for note in notes) == D("116.00")
    assert state(bill) == "annulee"


def test_credit_keeps_the_original_tax_rate(alpha):
    tomorrow = alpha.invoice.issue_date + datetime.timedelta(days=1)
    taxes.change_rate(alpha.tax.pk, value=D(20), valid_from=tomorrow)
    note = half(alpha.invoice)
    rate = InvoiceLineTax.objects.get(line__invoice=note).rate
    assert rate == D(16)


def test_the_database_caps_credit_notes(alpha):
    note = half(alpha.invoice)
    with pytest.raises(DatabaseError) as error, transaction.atomic():
        with connection.cursor() as cursor:
            cursor.execute(
                "INSERT INTO socle_invoice (id, organisation_id, kind, status, number, "
                "number_value, series_period, legal_entity_id, establishment_id, customer_id, "
                "currency, main_currency, exchange_rate, language, backdate_reason, reason, "
                "origin_type, origin_id, original_invoice_id, total_ht, total_tax, total, "
                "customer_snapshot, legal_snapshot, certification_status, certification_id, "
                "pdf_status, internal_notes, version, created_at, updated_at) "
                "SELECT gen_random_uuid(), organisation_id, 'avoir', 'brouillon', '', NULL, '', "
                "legal_entity_id, establishment_id, customer_id, currency, main_currency, "
                "exchange_rate, language, '', 'x', '', '', original_invoice_id, 100, 0, 100, "
                "'{}', '{}', certification_status, '', 'aucun', '', 1, now(), now() "
                "FROM socle_invoice WHERE id = %s RETURNING id",
                [note.pk],
            )
            draft_id = cursor.fetchone()[0]
            cursor.execute("UPDATE socle_invoice SET status = 'emise' WHERE id = %s", [draft_id])
    assert "AVOIR_SUPERIEUR_FACTURE" in str(error.value)


def test_credit_note_pdf_is_stored(alpha):
    note = invoices.render_pdf(half(alpha.invoice).pk)
    assert note.pdf_status == "pret"
    assert files.read(note.pdf).startswith(b"%PDF")


# Avoir sur une facture déjà réglée (workflow 9.2).


def test_credit_on_a_paid_invoice_becomes_a_customer_credit(alpha):
    payment = pay(alpha, 116, alpha.invoice)
    assert state(alpha.invoice) == "soldee"
    half(alpha.invoice)
    assert state(alpha.invoice) == "soldee"
    payment.refresh_from_db()
    assert (payment.status, payments.available(payment)) == ("partiellement_affecte", D(58))
    invoices.credit(alpha.invoice.pk, reason="Séjour annulé")
    assert state(alpha.invoice) == "annulee"
    payment.refresh_from_db()
    assert (payment.status, payments.available(payment)) == ("valide", D(116))


def test_credit_on_a_partly_paid_invoice_lowers_the_due(alpha):
    payments.allocate(alpha.payment.pk, [{"invoice_id": alpha.invoice.pk}])  # 50 sur 116.
    half(alpha.invoice)
    bill = Invoice.objects.get(pk=alpha.invoice.pk)
    assert (bill.status, payments.balance_due(bill)) == ("partiellement_reglee", D("8.00"))
    assert payments.available(alpha.payment) == 0
    pay(alpha, 8, bill)
    assert state(bill) == "soldee"


# Contrepassation (section 6.5, RG-PAI-08).


def test_same_day_reversal_reopens_the_invoice(alpha):
    payment = pay(alpha, 116, alpha.invoice)
    refused("MOTIF_OBLIGATOIRE", payments.reverse, payment.pk, reason="", idempotency_key="r1")
    payments.reverse(payment.pk, reason="Saisie en double", idempotency_key="r1")
    assert state(payment) == "contrepasse"
    assert state(alpha.invoice) == "emise"
    assert payments.balance_due(alpha.invoice) == D(116)
    assert payments.available(payment) == 0
    again = payments.reverse(payment.pk, reason="Saisie en double", idempotency_key="r1")
    assert PaymentOperation.objects.filter(payment=payment).count() == 1
    assert again.kind == "contrepassation"
    refused("DEJA_CONTREPASSE", payments.reverse, payment.pk, reason="x", idempotency_key="r2")


def test_reversal_is_for_the_same_day_only(alpha, monkeypatch):
    payment = pay(alpha, 10)
    later(monkeypatch)
    refused(
        "CONTREPASSATION_IMPOSSIBLE",
        payments.reverse,
        payment.pk,
        reason="Erreur",
        idempotency_key="r3",
    )


def test_an_unpaid_cheque_reopens_a_settled_invoice(alpha, monkeypatch):
    cheque = method(alpha, "CHQ", "cheque", needs_validation=False)
    payment = pay(alpha, 116, alpha.invoice, via=cheque)
    assert state(alpha.invoice) == "soldee"
    later(monkeypatch, days=10)
    refused(
        "CONTREPASSATION_IMPOSSIBLE",
        payments.reverse,
        alpha.payment.pk,
        reason="Impayé",
        unpaid_cheque=True,
        idempotency_key="r4",
    )
    payments.reverse(payment.pk, reason="Chèque impayé", unpaid_cheque=True, idempotency_key="r5")
    assert state(alpha.invoice) == "emise"


# Remboursement (workflow 9.4, RG-PAI-06).


def other_manager(tenant):
    membership, _ = accounts.create_local_account(username="dir", first_name="D", last_name="R")
    Membership.objects.filter(pk=membership.pk).update(status="active")
    roles.assign(
        actor=None,
        membership_id=membership.pk,
        role_id=Role.objects.get(code="directeur").pk,
        scope="organisation",
    )
    return membership


def test_refund_below_the_threshold(alpha):
    payment = alpha.payment  # Acompte de 50 USD, seuil de 100.
    operation = payments.refund(
        payment.pk, amount=20, reason="Annulation", idempotency_key="rb1", user_id=alpha.user.pk
    )
    assert operation.kind == "remboursement"
    payment.refresh_from_db()
    assert (payment.status, payments.available(payment)) == ("partiellement_affecte", D(30))
    same = payments.refund(
        payment.pk, amount=20, reason="Annulation", idempotency_key="rb1", user_id=alpha.user.pk
    )
    assert same.pk == operation.pk
    refused(
        "REMBOURSEMENT_EXCESSIF",
        payments.refund,
        payment.pk,
        amount=31,
        reason="x",
        idempotency_key="rb2",
        user_id=alpha.user.pk,
    )
    payments.refund(
        payment.pk, amount=30, reason="Solde", idempotency_key="rb3", user_id=alpha.user.pk
    )
    assert state(payment) == "rembourse"
    refused(
        "CONTREPASSATION_IMPOSSIBLE",
        payments.reverse,
        payment.pk,
        reason="x",
        idempotency_key="rb4",
    )


def test_allocated_money_is_not_refunded_without_a_credit_note(alpha):
    payment = pay(alpha, 116, alpha.invoice)
    refused(
        "REMBOURSEMENT_EXCESSIF",
        payments.refund,
        payment.pk,
        amount=10,
        reason="x",
        idempotency_key="rb5",
        user_id=alpha.user.pk,
    )
    invoices.credit(alpha.invoice.pk, reason="Séjour annulé")
    operation = payments.refund(
        payment.pk, amount=90, reason="Séjour annulé", idempotency_key="rb6", user_id=alpha.user.pk
    )
    assert (operation.kind, operation.amount) == ("remboursement", D(90))


def test_refund_above_the_threshold_needs_another_manager(alpha):
    payment = pay(alpha, 300)
    request = payments.refund(
        payment.pk,
        amount=250,
        reason="Geste commercial",
        reference="VIR-778",
        idempotency_key="rb7",
        user_id=alpha.user.pk,
    )
    assert request.status == "en_attente" and request.value == D(250)
    assert payments.available(payment) == D(300)
    refused(
        "SEPARATION_DES_TACHES",
        payments.decide_refund,
        request.pk,
        user_id=alpha.user.pk,
        approve=True,
    )
    manager = other_manager(alpha)
    decided, operation = payments.decide_refund(request.pk, user_id=manager.user_id, approve=True)
    assert (decided.status, operation.amount, operation.reference) == (
        "approuvee",
        D(250),
        "VIR-778",
    )
    assert operation.approval_id == request.pk
    assert payments.available(payment) == D(50)
    refused(
        "DEMANDE_TRAITEE",
        payments.decide_refund,
        request.pk,
        user_id=manager.user_id,
        approve=True,
    )


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE socle_paymentoperation SET amount = 1 WHERE payment_id = %s",
        "DELETE FROM socle_paymentoperation WHERE payment_id = %s",
    ],
)
def test_an_operation_never_changes(alpha, statement):
    payments.refund(
        alpha.payment.pk, amount=5, reason="x", idempotency_key="rb8", user_id=alpha.user.pk
    )
    with pytest.raises(DatabaseError) as error, transaction.atomic():
        with connection.cursor() as cursor:
            cursor.execute(statement, [alpha.payment.pk])
    assert "ENCAISSEMENT_IMMUABLE" in str(error.value)


def test_the_database_refuses_an_excessive_refund(alpha):
    with pytest.raises(DatabaseError) as error, transaction.atomic():
        PaymentOperation.objects.create(
            payment=alpha.payment, kind="remboursement", amount=60, reason="x", idempotency_key="z"
        )
    assert "REMBOURSEMENT_EXCESSIF" in str(error.value)


# Relevé et compte client.


def test_statement_shows_credit_notes_and_refunds(alpha):
    half(alpha.invoice)
    payments.refund(
        alpha.payment.pk, amount=10, reason="x", idempotency_key="rb9", user_id=alpha.user.pk
    )
    (statement,) = statements.accounts(alpha.customer.pk, alpha.establishment.pk)
    lines = statement["lines"]
    moves = [(line["debit"], line["credit"]) for line in lines]
    assert (D(116), 0) in moves and (0, D("58.00")) in moves and (D(10), 0) in moves
    # 116 dû − 58 crédités − 50 encaissés + 10 remboursés = 18.
    assert lines[-1]["balance"] == D(18)


# Par l'API.


def headers(tenant, key=None):
    values = {
        "X-Organisation-Id": str(tenant.organisation.id),
        "X-Establishment-Id": str(tenant.establishment.pk),
    }
    if key:
        values["Idempotency-Key"] = key
    return values


def test_api_credit_note_and_refund_request(client, alpha):
    client.force_login(alpha.user)
    url = f"/api/v1/socle/invoices/{alpha.invoice.pk}"
    body = {
        "reason": "Nuit offerte",
        "lines": [{"line_id": str(line(alpha.invoice).pk), "quantity": "1"}],
    }
    created = client.post(
        f"{url}/credit-notes", body, content_type="application/json", headers=headers(alpha)
    )
    assert created.status_code == 201, created.content
    assert (created.json()["kind"], created.json()["original_number"]) == (
        "avoir",
        alpha.invoice.number,
    )
    bill = client.get(url, headers=headers(alpha)).json()
    assert (bill["status"], bill["credited"]) == ("annulee", "116.00")
    assert bill["lines"][0]["credited_quantity"] == "1.0000"
    payment = pay(alpha, 500)
    refund = client.post(
        f"/api/v1/socle/payments/{payment.pk}/refund",
        {"amount": "400", "reason": "Annulation"},
        content_type="application/json",
        headers=headers(alpha, "api-rb"),
    )
    assert refund.status_code == 202, refund.content
    pending = client.get("/api/v1/socle/refund-requests", headers=headers(alpha)).json()
    assert pending[0]["amount"] == "400.00"
    own = client.post(
        f"/api/v1/socle/refund-requests/{pending[0]['id']}/approve",
        {},
        content_type="application/json",
        headers=headers(alpha),
    )
    assert own.json()["code"] == "SEPARATION_DES_TACHES"


def test_accountant_template_credits_and_refunds():
    from apps.core import catalogue

    granted = dict(catalogue.TEMPLATES)["comptable"][1]
    assert {"credit_note.create", "payment.reverse", "payment.refund"} <= set(granted)
