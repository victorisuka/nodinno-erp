"""Factures de frais et règlements des fournisseurs (Comptabilité 8.3 et 8.4, lot C-L5)."""
# ruff: noqa: F811 — les fixtures viennent de `purchases` et des tests des achats.

import datetime
import hashlib
from decimal import Decimal

import pytest
from django.db import DatabaseError, transaction
from django.urls import reverse

from apps.accounting.models import (
    ExpenseInvoice,
    Journal,
    PaymentLine,
    PaymentOrder,
    ThirdParty,
)
from apps.accounting.services import expenses, payments, periods
from apps.core.context import tenant_context
from apps.core.models import Approval, AuditLog, DomainEvent, Notification
from apps.core.services import domain_events, parameters
from apps.core.services.legal_entities import VersionConflict
from apps.purchasing.models import PurchaseInvoice, SupplierBankAccount
from apps.purchasing.services import bank, credit_facts, invoices
from apps.purchasing.tests.test_invoices import billed, matched, on, step
from apps.purchasing.tests.test_orders import answer, line, sent
from apps.purchasing.tests.test_receipts import received
from apps.purchasing.tests.test_returns import checked, noted, payable
from apps.socle.models import Tax
from apps.socle.services import taxes

from .purchases import buyer, open_amounts, paying, shop, validate_all  # noqa: F401
from .test_documents import balances, deliver
from .test_entries import with_mfa
from .test_ledger import account, as_colleague, colleague, headers, refused

pytestmark = pytest.mark.django_db
D = Decimal
DAY = datetime.timedelta(days=1)
PDF = b"%PDF-1.4"


def due_invoice(tenant, quantity=10, price=40, number="F-1", **options):
    order = sent(tenant, line(tenant.rice, quantity, price))
    received(tenant, order, quantity)
    made = payable(tenant, on(order, quantity, price), number=number, **options)
    deliver()
    return made


def order_of(tenant, *lines, method="virement", journal="BQ", currency="USD", **options):
    return payments.create(
        tenant.ledger.pk,
        tenant.establishment.pk,
        journal_id=Journal.objects.get(code=journal).pk,
        method=method,
        currency=currency,
        planned_on=periods.today(),
        lines=list(lines),
        **options,
    )


def pays(invoice, amount=400, kind="facture", **options):
    return {"kind": kind, "object_id": invoice.pk, "amount": D(str(amount)), **options}


def fresh(order):
    return PaymentOrder.objects.get(pk=order.pk)


def go(tenant, action, order, **options):
    action(tenant.ledger.pk, order.pk, expected_version=fresh(order).version, **options)
    return fresh(order)


def executed(tenant, *lines, method="especes", journal="CA", **options):
    order = order_of(tenant, *lines, method=method, journal=journal, **options)
    go(tenant, payments.submit, order)
    answer(tenant, order)
    return go(tenant, payments.execute, order)


def confirm(tenant, order, **options):
    options.setdefault("paid_on", periods.today())
    return go(tenant, payments.confirm, order, reference="VIR-778", **options)


def with_bank(tenant, days=60):
    """Coordonnées proposées par l'un, validées par l'autre il y a `days` jours."""
    row = bank.propose(tenant.seller.pk, holder="Bralima", bank="Rawbank", account="CD0112345678")
    with as_colleague(tenant, tenant.boss):
        bank.decide(row.pk, accepted=True)
    when = row.created_at - days * DAY
    SupplierBankAccount.objects.filter(pk=row.pk).update(decided_at=when)
    return row


# Factures de frais.


def bill(tenant, number="E-1", net=100, tax=0, **options):
    row = {
        "account_id": account(tenant.ledger, options.pop("expense", "622")).pk,
        "department_id": tenant.ledger.departments.get(code="ADM").pk,
        "net": D(str(net)),
        "tax": options.pop("tax_code", "") if tax else "",
        "tax_amount": D(str(tax)),
        "recoverable": options.pop("recoverable", False),
    }
    data = {
        "supplier_id": tenant.seller.pk,
        "supplier_number": number,
        "label": "Loyer de mars",
        "invoiced_on": periods.today(),
        "due_on": periods.today() + 30 * DAY,
        "currency": "USD",
        "total": D(str(net)) + D(str(tax)),
        "lines": [row],
        **options,
    }
    return expenses.create(tenant.ledger.pk, tenant.establishment.pk, **data)


def again(row):
    return ExpenseInvoice.objects.get(pk=row.pk)


def act(tenant, action, row, **options):
    action(tenant.ledger.pk, row.pk, expected_version=again(row).version, **options)
    return again(row)


def submitted(tenant, **options):
    row = bill(tenant, **options)
    expenses.attach(tenant.ledger.pk, row.pk, PDF)
    return act(tenant, expenses.submit, row)


def free(tenant):
    """Sans accord sous 1 000."""
    parameters.update("organisation", values={"accounting.expense_approval_threshold": 1000})


def test_an_expense_is_booked_then_approved_by_another(shop):
    approver = colleague(shop, "directeur")
    row = bill(shop)
    refused("DOCUMENT_OBLIGATOIRE", act, shop, expenses.submit, row)
    expenses.attach(shop.ledger.pk, row.pk, PDF)
    row = act(shop, expenses.submit, row)
    assert row.status == "a_approuver" and row.entry.journal.code == "AC"
    assert balances() == {"622": 100, "401": -100}
    assert Notification.objects.filter(
        membership=approver, kind="expense_invoice.to_approve"
    ).exists()
    refused("AUTO_APPROBATION", act, shop, expenses.approve, row)
    refused("FACTURE_FIGEE", expenses.attach, shop.ledger.pk, row.pk, PDF)
    with pytest.raises(DatabaseError), transaction.atomic():
        ExpenseInvoice.objects.filter(pk=row.pk).update(total=5)
    with as_colleague(shop, approver):
        assert act(shop, expenses.approve, row).status == "a_payer"


def test_a_refused_expense_leaves_nothing(shop):
    row = submitted(shop)
    with as_colleague(shop, colleague(shop, "directeur")):
        refused("MOTIF_OBLIGATOIRE", act, shop, expenses.refuse, row, reason=" ")
        row = act(shop, expenses.refuse, row, reason="Déjà payée")
    assert (row.status, row.reason) == ("annulee", "Déjà payée")
    assert balances() == {}
    validate_all(shop)
    assert open_amounts(shop, "401") == set()
    assert bill(shop).status == "brouillon"  # Le numéro redevient libre.


def test_under_the_threshold_nobody_is_asked(shop):
    free(shop)
    taxes.create_tax(
        code="TVA_ESSAI",
        name="TVA d'essai",
        kind=Tax.Kind.PERCENT,
        mode=Tax.Mode.ADDED,
        value=16,
        families=[],
    )
    options = {"net": 100, "tax": 16, "tax_code": "TVA_ESSAI"}
    assert submitted(shop, recoverable=True, **options).status == "a_payer"
    assert balances() == {"622": 100, "4454": 16, "401": -116}
    submitted(shop, number="E-2", **options)
    assert balances() == {"622": 216, "4454": 16, "401": -232}


def test_an_expense_is_checked(shop):
    refused("TOTAL_DIFFERENT", bill, shop, total=D(99))
    refused("DATE_INVALIDE", bill, shop, invoiced_on=periods.today() + DAY)
    refused("DATE_INVALIDE", bill, shop, due_on=periods.today() - DAY)
    refused("COMPTE_INVALIDE", bill, shop, expense="401")
    refused("TAXE_INCONNUE", bill, shop, tax=5, tax_code="RIEN")
    row = bill(shop)
    refused("FACTURE_EN_DOUBLE", bill, shop, number=" e-1 ")
    with pytest.raises(VersionConflict):
        expenses.submit(shop.ledger.pk, row.pk, expected_version=9)
    expenses.delete(shop.ledger.pk, row.pk)
    assert not ExpenseInvoice.objects.exists()


def test_a_number_is_used_once_between_both_modules(shop):
    order = sent(shop, line(shop.rice))
    billed(shop, on(order, 2, 10), number="F-9")
    refused("FACTURE_EN_DOUBLE", bill, shop, number="F-9")
    bill(shop, number="F-10")
    refused("FACTURE_EN_DOUBLE", billed, shop, on(order, 2, 10), number="F-10")


def test_creditors_come_from_both_modules(shop):
    found = expenses.creditors(shop.ledger, shop.establishment.pk, "bra")
    assert [(row["name"], row["third_party_id"]) for row in found] == [("Bralima", None)]
    bill(shop)
    (row,) = expenses.creditors(shop.ledger, shop.establishment.pk, "bra")
    assert row["third_party_id"] and row["account_number"] == "401"
    listed = f"{row['code']} {row['name']}"
    assert expenses.creditors(shop.ledger, shop.establishment.pk, listed) == [row]


# Règlements.


def test_reception_gap_and_payment_clear_every_passing_account(paying):
    """La suite de la recette du lot : de la réception au règlement, avec un écart de prix."""
    from apps.purchasing.tests.test_invoices import accept

    order = sent(paying, line(paying.rice, 10, 40))
    received(paying, order, 10)
    invoice = accept(paying, matched(paying, on(order, 10, 42)))
    deliver()
    (row,) = payments.payables(paying.ledger, paying.establishment.pk)
    assert (row.kind, row.amount, row.problem) == ("facture", 420, "")
    made = confirm(paying, executed(paying, pays(invoice, 420)))
    assert made.status == "confirme" and made.entry.journal.code == "CA"
    assert balances() == {"31": 400, "601": 400, "603": -400, "608": 20, "571": -420}
    invoice = PurchaseInvoice.objects.get(pk=invoice.pk)
    assert (invoice.status, invoice.paid_amount, invoice.payment_reference) == (
        "payee",
        420,
        "VIR-778",
    )
    # L'événement qui arrive ensuite ne compte pas deux fois.
    domain_events.deliver()
    assert PurchaseInvoice.objects.get(pk=invoice.pk).paid_amount == 420
    assert payments.payables(paying.ledger, paying.establishment.pk) == []
    validate_all(paying)
    assert open_amounts(paying, "401", "408") == set()


def test_who_prepares_does_not_approve(paying):
    order = order_of(paying, pays(due_invoice(paying)), method="especes", journal="CA")
    with as_colleague(paying, paying.boss):
        go(paying, payments.submit, order)
    refused("AUTO_APPROBATION", answer, paying, order)
    assert Approval.objects.get(object_id=order.pk).amount == 400


def test_who_created_the_supplier_does_not_approve(paying):
    type(paying.seller).objects.filter(pk=paying.seller.pk).update(created_by=paying.boss.user_id)
    order = order_of(paying, pays(due_invoice(paying)), method="especes", journal="CA")
    go(paying, payments.submit, order)
    refused("AUTO_APPROBATION", answer, paying, order)


def test_an_invoice_is_in_one_order_only(paying):
    invoice = due_invoice(paying)
    refused("MONTANT_TROP_GRAND", order_of, paying, pays(invoice, 401))
    first = order_of(paying, pays(invoice, 100))
    refused("FACTURE_NON_PAYABLE", order_of, paying, pays(invoice, 100))
    with pytest.raises(DatabaseError), transaction.atomic():
        PaymentLine(
            order=first,
            position=9,
            kind="facture",
            third_party=first.lines.get().third_party,
            object_id=invoice.pk,
            amount=1,
        ).save()
    (row,) = payments.payables(paying.ledger, paying.establishment.pk)
    assert (row.problem, row.order) == ("dans_un_ordre", first.number)
    go(paying, payments.cancel, first, reason="Erreur")
    assert order_of(paying, pays(invoice, 100)).status == "brouillon"


def test_a_partial_payment_leaves_the_rest(paying):
    invoice = due_invoice(paying)
    confirm(paying, executed(paying, pays(invoice, 150)))
    invoice = PurchaseInvoice.objects.get(pk=invoice.pk)
    assert (invoice.status, invoice.paid_amount) == ("bonne_a_payer", 150)
    assert credit_facts.balance(invoice).due == 250
    confirm(paying, executed(paying, pays(invoice, 250)))
    assert PurchaseInvoice.objects.get(pk=invoice.pk).status == "payee"
    assert balances().get("401") is None


def test_only_a_booked_invoice_is_payable(paying):
    order = sent(paying, line(paying.rice, 10, 40))
    received(paying, order, 10)
    invoice = payable(paying, on(order, 10, 40))
    (row,) = payments.payables(paying.ledger, paying.establishment.pk)
    assert row.problem == "non_comptabilisee"
    refused("FACTURE_NON_PAYABLE", order_of, paying, pays(invoice))


def test_an_invoice_in_the_books_is_not_paid_by_hand(paying):
    invoice = due_invoice(paying)
    options = {"paid_on": periods.today(), "method": "virement", "reference": "X"}
    refused("REGLEMENT_COMPTABLE", step, invoices.record_payment, invoice, **options)


def test_a_credit_after_the_payment_is_deducted_next_time(paying):
    invoice = due_invoice(paying)
    confirm(paying, executed(paying, pays(invoice)))
    checked(noted(paying, invoice, 30))
    deliver()
    other = due_invoice(paying, number="F-2")
    found = {
        row.kind: row.amount for row in payments.payables(paying.ledger, invoice.establishment_id)
    }
    assert found == {"avoir": 30, "facture": 400}
    refused("MONTANT_INVALIDE", order_of, paying, pays(invoice, 30, kind="avoir"))
    confirm(paying, executed(paying, pays(other), pays(invoice, 30, kind="avoir")))
    assert balances()["571"] == -770 and "401" not in balances()
    invoice = PurchaseInvoice.objects.get(pk=invoice.pk)
    assert (invoice.status, invoice.paid_amount) == ("payee", 370)
    assert payments.payables(paying.ledger, invoice.establishment_id) == []


def test_an_advance_is_paid_then_deducted(paying):
    advance = {"kind": "avance", "supplier_id": paying.seller.pk, "amount": D(100), "number": "BC"}
    confirm(paying, executed(paying, advance))
    assert balances() == {"4091": 100, "571": -100}
    invoice = due_invoice(paying)
    paid = PaymentLine.objects.get()
    taken = {"kind": "deduction", "object_id": paid.pk, "amount": D(100)}
    order = confirm(paying, executed(paying, pays(invoice), taken))
    assert "4091" not in balances() and "401" not in balances()
    assert balances()["571"] == -400
    source = PaymentOrder.objects.get(pk=paid.order_id)
    refused("AVANCE_UTILISEE", go, paying, payments.reverse, source, reason="Erreur")
    go(paying, payments.reverse, order, reason="Chèque sans provision")
    assert balances()["4091"] == 100 and balances()["401"] == -400
    assert PurchaseInvoice.objects.get(pk=invoice.pk).status == "bonne_a_payer"
    kinds = DomainEvent.objects.filter(kind="accounting.supplier_payment_reversed")
    assert kinds.count() == 2


def test_a_withholding_is_due_to_the_state(paying):
    free(paying)
    row = submitted(paying, number="L-1", net=1000)
    confirm(paying, executed(paying, pays(row, 1000, kind="frais", withheld=D(200))))
    assert balances() == {"622": 1000, "447": -200, "571": -800}
    row = again(row)
    assert (row.status, row.paid_amount) == ("payee", 1000)
    refused("FACTURE_FIGEE", act, paying, expenses.cancel, row, reason="x")


def test_a_transfer_needs_validated_bank_details(paying):
    invoice = due_invoice(paying)
    order = order_of(paying, pays(invoice))
    refused("COORDONNEES_NON_VALIDEES", go, paying, payments.submit, order)
    with_bank(paying, days=5)
    go(paying, payments.submit, order)
    assert "moins de 30 jours" in Approval.objects.get(object_id=order.pk).title


def test_the_transfer_file_is_taken_once(paying):
    invoice = due_invoice(paying)
    with_bank(paying)
    order = executed(paying, pays(invoice), method="virement", journal="BQ")
    content, name = payments.take_file(paying.ledger.pk, order.pk)
    text = content.decode("utf-8-sig")
    assert "CD0112345678" in text and "400.00" in text and name.endswith(".csv")
    assert fresh(order).file_hash == hashlib.sha256(content).hexdigest()
    refused("FICHIER_DEJA_TELECHARGE", payments.take_file, paying.ledger.pk, order.pk)
    assert AuditLog.objects.filter(action="supplier.view_bank").exists()
    assert "CD0112345678" not in str(list(AuditLog.objects.values_list("after", flat=True)))


def test_a_line_refused_by_the_bank_frees_its_invoice(paying):
    first, second = due_invoice(paying), due_invoice(paying, number="F-2")
    order = executed(paying, pays(first), pays(second))
    refused(
        "REFERENCE_OBLIGATOIRE",
        go,
        paying,
        payments.confirm,
        order,
        reference=" ",
        paid_on=periods.today(),
    )
    refused("DATE_INVALIDE", confirm, paying, order, paid_on=periods.today() + DAY)
    line_ = order.lines.get(object_id=second.pk)
    confirm(paying, order, rejected=[line_.pk])
    assert balances()["571"] == -400
    (row,) = payments.payables(paying.ledger, paying.establishment.pk)
    assert (row.object_id, row.problem) == (second.pk, "")


def test_what_changed_since_is_checked_again(paying):
    invoice = due_invoice(paying)
    order = order_of(paying, pays(invoice), method="especes", journal="CA")
    checked(noted(paying, invoice, 30))
    refused("MONTANT_TROP_GRAND", go, paying, payments.submit, order)
    refused("ORDRE_FIGE", go, paying, payments.execute, order)


def test_an_order_is_frozen_once_submitted(paying):
    order = order_of(paying, pays(due_invoice(paying)), method="especes", journal="CA")
    go(paying, payments.submit, order)
    for call in (
        lambda: PaymentOrder.objects.filter(pk=order.pk).update(currency="CDF"),
        lambda: PaymentLine.objects.filter(order=order).update(amount=5),
        lambda: PaymentLine.objects.filter(order=order).delete(),
    ):
        with pytest.raises(DatabaseError), transaction.atomic():
            call()
    answer(paying, order, outcome="renvoye", comment="Attendre")
    assert fresh(order).status == "brouillon"
    refused("JOURNAL_INVALIDE", order_of, paying, pays(order), method="especes", journal="BQ")


# Par les routes.


def test_the_whole_path_through_the_routes(client, paying, settings, tmp_path):
    settings.FILE_STORAGE_ROOT = tmp_path
    invoice = due_invoice(paying)
    member = colleague(paying, "comptable")
    options = {"headers": headers(paying), "content_type": "application/json"}
    client.force_login(with_mfa(paying, member))

    def send(name, body=None, pk=None, verb="post", expected=200):
        answer_ = getattr(client, verb)(
            reverse(f"accounting-{name}", args=[pk] if pk else []), body, **options
        )
        assert answer_.status_code == expected, answer_.content
        return answer_.json() if answer_.content else None

    found = send("payable-list", verb="get")
    assert [row["amount"] for row in found["payables"]] == ["400.00"]
    journal = next(row for row in found["journals"] if row["code"] == "CA")
    assert journal["methods"] == ["especes"]
    body = {
        "journal_id": journal["id"],
        "method": "especes",
        "currency": "USD",
        "planned_on": found["today"],
        "lines": [{"kind": "facture", "object_id": str(invoice.pk), "amount": "400"}],
    }
    order = send("payment-order-list", body, expected=201)
    assert (order["total"], order["suppliers"]) == ("400.00", ["Bralima"])
    order = send("payment-order-submit", {"version": order["version"]}, order["id"])
    with tenant_context(organisation_id=paying.organisation.id, user_id=paying.user.id):
        answer(paying, PaymentOrder.objects.get())
    order = send("payment-order", pk=order["id"], verb="get")
    order = send("payment-order-execute", {"version": order["version"]}, order["id"])
    order = send(
        "payment-order-confirm",
        {"version": order["version"], "paid_on": found["today"], "reference": "REÇU 4"},
        order["id"],
    )
    assert order["status"] == "confirme" and order["entry_id"]
    page = send("payment-order-list", verb="get")
    assert page["count"] == 1
    setup = send("expense-setup", verb="get")
    assert setup["currency"] == "USD"
    creditor = send("creditor-list", verb="get")[0]
    expense = send(
        "expense-list",
        {
            "third_party_id": creditor["third_party_id"],
            "supplier_number": "EAU-3",
            "label": "Eau",
            "invoiced_on": found["today"],
            "due_on": found["today"],
            "currency": "USD",
            "total": "12.5",
            "lines": [
                {
                    "account_id": str(account(paying.ledger, "605").pk),
                    "department_id": str(paying.ledger.departments.get(code="ENE").pk),
                    "net": "12.5",
                }
            ],
        },
        expected=201,
    )
    assert (expense["total"], expense["mine"], expense["has_file"]) == ("12.50", True, False)
    assert send("expense-list", verb="get")["count"] == 1
    # Le comptable ne publie pas les natures : le chef comptable s'en charge.
    families = {"families": [{"name": "Vin", "nature": "marchandises"}]}
    send("stock-family-list", families, verb="put", expected=403)


def test_executing_asks_for_double_authentication(client, paying):
    order = order_of(paying, pays(due_invoice(paying)), method="especes", journal="CA")
    member = colleague(paying, "comptable")
    client.force_login(member.user)
    answer_ = client.post(
        reverse("accounting-payment-order-execute", args=[order.pk]),
        {"version": 1},
        headers=headers(paying),
        content_type="application/json",
    )
    assert answer_.status_code == 403


def test_the_supplier_account_is_created_once(paying):
    due_invoice(paying)
    due_invoice(paying, number="F-2")
    bill(paying)
    assert ThirdParty.objects.count() == 1
