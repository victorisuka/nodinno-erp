"""Factures : brouillon, émission, figement, numérotation, PDF (Socle, section 5, lot L3)."""

import threading
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from django.conf import settings
from django.db import DatabaseError, connection, connections, transaction

from apps.core.context import tenant_context
from apps.core.errors_identity import Refused
from apps.core.models import Membership, NumberSequence, Role
from apps.core.services import accounts, establishments, files, rights, roles, sequences
from apps.core.services.legal_entities import VersionConflict
from apps.socle.models import ApprovalRequest, Currency, Invoice, InvoiceLine, InvoiceLineTax
from apps.socle.services import customers, invoices, money, taxes

pytestmark = pytest.mark.django_db
D = Decimal


@pytest.fixture
def alpha(tenants):
    tenant = tenants[0]
    with tenant_context(organisation_id=tenant.organisation.id, user_id=tenant.user.id):
        yield tenant


def admin(tenant):
    return rights.for_membership(tenant.membership.pk)


def draft(tenant, *lines, **options):
    lines = lines or (
        {"label": "Nuitée", "quantity": 2, "unit_price": 80, "family": "hebergement"},
    )
    return invoices.create_draft(
        establishment_id=tenant.establishment.pk,
        customer_id=tenant.customer.pk,
        lines=list(lines),
        **options,
    )


def refused(expected, call, *args, **kwargs):
    with pytest.raises(Refused) as error:
        call(*args, **kwargs)
    assert error.value.detail.code == expected


def counter(tenant):
    return NumberSequence.objects.get(establishment=tenant.establishment, document_type="invoice")


# Brouillon (5.2).


def test_draft_has_no_number_and_is_recomputed(alpha):
    invoice = draft(alpha)
    assert (invoice.number, invoice.total_ht, invoice.total) == ("", D("160"), D("185.60"))
    invoices.update_draft(
        invoice.pk,
        expected_version=invoice.version,
        lines=[{"label": "Nuitée", "quantity": 1, "unit_price": 80, "family": "hebergement"}],
    )
    invoice.refresh_from_db()
    assert invoice.total == D("92.80")
    with pytest.raises(VersionConflict):
        invoices.update_draft(invoice.pk, expected_version=1, internal_notes="x")


def test_deleted_draft_consumes_no_number(alpha):
    before = counter(alpha).last_number
    invoices.delete_draft(draft(alpha).pk)
    issued = invoices.issue(draft(alpha).pk, held=admin(alpha))
    assert issued.number_value == before + 1


def test_an_origin_is_invoiced_once(alpha):
    draft(alpha, origin_type="sejour", origin_id="S-1")
    refused("ORIGINE_DEJA_FACTUREE", draft, alpha, origin_type="sejour", origin_id="S-1")


def test_currency_must_be_accepted(alpha):
    money.add_currency(code="EUR", name="Euro")
    refused("DEVISE_NON_ACCEPTEE", draft, alpha, currency="EUR")


# Émission (5.3, 9.1).


def test_issue_numbers_freezes_and_copies(alpha):
    invoice = invoices.issue(draft(alpha).pk, held=admin(alpha))
    year = sequences.fiscal_year(alpha.establishment, invoice.issue_date)
    assert invoice.number == f"FAC-{alpha.establishment.code}-{year}-000002"
    assert invoice.status == "emise"
    assert invoice.due_date == invoice.issue_date + timedelta(days=30)
    assert invoice.customer_snapshot["name"] == alpha.customer.display_name
    assert invoice.legal_snapshot["legal_name"] == alpha.entity.legal_name
    assert Currency.objects.get(code="USD").locked
    # Modifier la fiche client ne change pas la pièce (RG-CLI-05).
    customers.update(alpha.customer.pk, expected_version=alpha.customer.version, last_name="Autre")
    invoice.refresh_from_db()
    assert invoice.customer_snapshot["name"] != "Client Autre"


def test_issued_invoice_is_immutable_for_the_service(alpha):
    invoice = invoices.issue(draft(alpha).pk, held=admin(alpha))
    refused(
        "FACTURE_IMMUABLE",
        invoices.update_draft,
        invoice.pk,
        expected_version=invoice.version,
        lines=[],
    )
    refused("FACTURE_IMMUABLE", invoices.delete_draft, invoice.pk)
    noted = invoices.update_draft(
        invoice.pk, expected_version=invoice.version, internal_notes="Envoyée au client"
    )
    assert noted.internal_notes == "Envoyée au client"


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE socle_invoice SET total = 1 WHERE id = %s",
        "UPDATE socle_invoice SET status = 'brouillon' WHERE id = %s",
        "DELETE FROM socle_invoice WHERE id = %s",
        "UPDATE socle_invoiceline SET unit_price = 1 WHERE invoice_id = %s",
        "DELETE FROM socle_invoicelinetax WHERE line_id IN "
        "(SELECT id FROM socle_invoiceline WHERE invoice_id = %s)",
    ],
)
def test_issued_invoice_is_immutable_for_the_database(alpha, statement):
    with pytest.raises(DatabaseError) as error, transaction.atomic():
        with connection.cursor() as cursor:
            cursor.execute(statement, [alpha.invoice.pk])
    assert "FACTURE_IMMUABLE" in str(error.value)


def test_failed_issue_consumes_no_number(alpha):
    before = counter(alpha).last_number
    cdf = draft(alpha, currency="CDF")
    refused("TAUX_CHANGE_ABSENT", invoices.issue, cdf.pk, held=admin(alpha))
    assert counter(alpha).last_number == before
    money.add_rate(source="USD", target="CDF", rate=D("2850"))
    issued = invoices.issue(cdf.pk, held=admin(alpha))
    assert issued.number_value == before + 1
    assert issued.exchange_rate == (D(1) / D(2850)).quantize(money.WORKING)


def test_empty_or_null_invoice_is_refused(alpha):
    empty = invoices.create_draft(
        establishment_id=alpha.establishment.pk, customer_id=alpha.customer.pk
    )
    refused("FACTURE_VIDE", invoices.issue, empty.pk, held=admin(alpha))
    free = draft(alpha, {"label": "Gratuit", "quantity": 1, "unit_price": 0})
    refused("FACTURE_VIDE", invoices.issue, free.pk, held=admin(alpha))


def test_issued_invoice_keeps_its_tax_rate(alpha):
    tomorrow = alpha.invoice.issue_date + timedelta(days=1)
    taxes.change_rate(alpha.tax.pk, value=D(18), valid_from=tomorrow)
    rates = InvoiceLineTax.objects.filter(line__invoice=alpha.invoice)
    assert {r.rate for r in rates} == {D(16)}


def test_main_currency_is_frozen_after_the_first_invoice(alpha):
    hotel = alpha.establishment
    hotel.refresh_from_db()
    refused(
        "DEVISE_FIGEE",
        establishments.update,
        hotel.pk,
        expected_version=hotel.version,
        main_currency="CDF",
    )


# Antidatage (RG-FAC-08).


def test_backdating_needs_the_right_a_reason_and_the_order(alpha):
    invoice = draft(alpha)
    yesterday = alpha.invoice.issue_date - timedelta(days=1)
    refused(
        "ANTIDATAGE_REFUSE", invoices.issue, invoice.pk, held=admin(alpha), issue_date=yesterday
    )
    refused(
        "MOTIF_OBLIGATOIRE",
        invoices.issue,
        invoice.pk,
        held=admin(alpha),
        issue_date=yesterday,
        may_backdate=True,
    )
    refused(
        "ORDRE_CHRONOLOGIQUE",
        invoices.issue,
        invoice.pk,
        held=admin(alpha),
        issue_date=yesterday,
        may_backdate=True,
        backdate_reason="Oubli de la veille",
    )
    with pytest.raises(Refused):
        invoices.issue(
            invoice.pk, held=admin(alpha), issue_date=alpha.invoice.issue_date + timedelta(days=2)
        )


# Remises et approbation (RG-FAC-02, A4).


def receptionist(tenant, name="rec"):
    membership, _ = accounts.create_local_account(username=name, first_name=name, last_name="R")
    Membership.objects.filter(pk=membership.pk).update(status="active")
    roles.assign(
        actor=None,
        membership_id=membership.pk,
        role_id=Role.objects.get(code="receptionniste").pk,
        scope="etablissements",
        establishment_ids=[tenant.establishment.pk],
    )
    return membership


def test_discount_above_cap_needs_another_person_s_approval(alpha):
    membership = receptionist(alpha)
    held = rights.for_membership(membership.pk)
    invoice = draft(
        alpha, {"label": "Nuitée", "quantity": 1, "unit_price": 100, "discount_percent": 10}
    )
    refused("REMISE_AU_DELA_PLAFOND", invoices.issue, invoice.pk, held=held)
    request = invoices.request_approval(invoice.pk, user_id=membership.user_id, held=held)
    assert request.value == D("10.00")
    refused(
        "SEPARATION_DES_TACHES",
        invoices.decide,
        request.pk,
        user_id=membership.user_id,
        held=held,
        approve=True,
    )
    invoices.decide(request.pk, user_id=alpha.user.pk, held=admin(alpha), approve=True)
    assert invoices.issue(invoice.pk, held=held).status == "emise"


def test_approval_covers_only_the_requested_discount(alpha):
    membership = receptionist(alpha, "rec2")
    held = rights.for_membership(membership.pk)
    invoice = draft(alpha, {"label": "X", "quantity": 1, "unit_price": 100, "discount_percent": 5})
    request = invoices.request_approval(invoice.pk, user_id=membership.user_id, held=held)
    invoices.decide(request.pk, user_id=alpha.user.pk, held=admin(alpha), approve=True)
    invoices.update_draft(
        invoice.pk,
        expected_version=Invoice.objects.get(pk=invoice.pk).version,
        lines=[{"label": "X", "quantity": 1, "unit_price": 100, "discount_percent": 20}],
    )
    refused("REMISE_AU_DELA_PLAFOND", invoices.issue, invoice.pk, held=held)
    assert ApprovalRequest.objects.filter(status="approuvee").count() == 1


# PDF et fichiers (8.2, RG-DOC-01).


def test_pdf_is_stored_encrypted_and_never_rendered_twice(alpha):
    stored = alpha.invoice.pdf
    content = files.read(stored)
    assert content.startswith(b"%PDF")
    on_disk = (Path(settings.FILE_STORAGE_ROOT) / stored.path).read_bytes()
    assert not on_disk.startswith(b"%PDF")
    assert invoices.render_pdf(alpha.invoice.pk).pdf_id == stored.pk


def test_tampered_file_is_refused(alpha):
    stored = alpha.invoice.pdf
    path = Path(settings.FILE_STORAGE_ROOT) / stored.path
    from apps.core.services import mfa

    path.write_bytes(mfa._fernet().encrypt(b"%PDF faux"))
    with pytest.raises(ValueError):
        files.read(stored)


def test_continuity_report_shows_no_gap(alpha):
    for _ in range(3):
        invoices.issue(draft(alpha).pk, held=admin(alpha))
    report = invoices.continuity(alpha.establishment.pk)
    assert report[0]["count"] == 4 and report[0]["missing"] == []


# Par l'API.


def headers(tenant):
    return {
        "X-Organisation-Id": str(tenant.organisation.id),
        "X-Establishment-Id": str(tenant.establishment.pk),
    }


def test_api_flow_and_pdf(client, alpha):
    client.force_login(alpha.user)
    body = {
        "customer_id": str(alpha.customer.pk),
        "lines": [
            {"label": "Dîner", "quantity": "2", "unit_price": "15", "family": "restauration"}
        ],
    }
    created = client.post(
        "/api/v1/socle/invoices", body, content_type="application/json", headers=headers(alpha)
    )
    assert created.status_code == 201, created.content
    invoice_id = created.json()["id"]
    issued = client.post(
        f"/api/v1/socle/invoices/{invoice_id}/issue",
        {},
        content_type="application/json",
        headers=headers(alpha),
    )
    assert issued.json()["status"] == "emise"
    pdf = client.get(f"/api/v1/socle/invoices/{alpha.invoice.pk}/pdf", headers=headers(alpha))
    assert pdf["Content-Type"] == "application/pdf" and pdf.content.startswith(b"%PDF")


def test_template_versions_and_preview(client, alpha):
    client.force_login(alpha.user)
    body = {"legal_entity_id": str(alpha.entity.pk), "content": {"thanks": "Merci !"}}
    for expected in (1, 2):
        created = client.post(
            "/api/v1/socle/document-templates",
            body,
            content_type="application/json",
            headers=headers(alpha),
        )
        assert created.json()["version"] == expected
    preview = client.post(
        "/api/v1/socle/document-templates/preview",
        body,
        content_type="application/json",
        headers=headers(alpha),
    )
    assert preview.content.startswith(b"%PDF")
    issued = invoices.issue(draft(alpha).pk, held=admin(alpha))
    assert issued.template_version == 2


def test_an_english_invoice_keeps_the_french_and_the_french_template(alpha):
    """Sans modèle anglais, le modèle français sert : les coordonnées bancaires restent."""
    from apps.socle.models import DocumentTemplate

    options = {"legal_entity_id": alpha.entity.pk, "doc_type": "facture"}
    DocumentTemplate.objects.create(**options, version=1, content={"bank_details": "Compte 1"})
    type(alpha.customer).objects.filter(pk=alpha.customer.pk).update(language="Anglais")
    first = invoices.issue(draft(alpha).pk, held=admin(alpha))
    assert (first.language, first.template_version, first.template_language) == ("en", 1, "fr")
    assert files.read(invoices.render_pdf(first.pk).pdf).startswith(b"%PDF")
    DocumentTemplate.objects.create(**options, language="en", version=1, content={})
    second = invoices.issue(draft(alpha).pk, held=admin(alpha))
    assert second.template_language == "en"


def test_an_english_document_shows_both_languages(alpha, monkeypatch):
    from apps.socle import pdf

    seen = []
    real = pdf.Paragraph
    monkeypatch.setattr(
        pdf, "Paragraph", lambda text, style: seen.append(text) or real(text, style)
    )
    invoice = invoices.issue(draft(alpha).pk, held=admin(alpha))
    pdf.render_invoice(invoice, {})
    assert "INVOICE" not in str(seen)
    seen.clear()
    invoice.language = "en"
    pdf.render_invoice(invoice, {})
    assert "FACTURE / INVOICE" in str(seen) and "Émise le" in str(seen) and "Issued on" in str(seen)


# Concurrence (15.1 : émissions simultanées, numéros consécutifs, aucun trou).


@pytest.mark.django_db(transaction=True)
def test_simultaneous_issues_get_consecutive_numbers(tenants):
    alpha = tenants[0]
    with tenant_context(organisation_id=alpha.organisation.id, user_id=alpha.user.id):
        ids = [draft(alpha).pk for _ in range(20)]
        held = admin(alpha)
    barrier = threading.Barrier(len(ids))
    errors = []

    def emit(invoice_id):
        try:
            barrier.wait()
            with tenant_context(organisation_id=alpha.organisation.id, user_id=alpha.user.id):
                invoices.issue(invoice_id, held=held)
        except Exception as error:  # noqa: BLE001
            errors.append(error)
        finally:
            connections.close_all()

    threads = [threading.Thread(target=emit, args=(i,)) for i in ids]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert errors == []
    with tenant_context(organisation_id=alpha.organisation.id):
        values = sorted(Invoice.objects.filter(pk__in=ids).values_list("number_value", flat=True))
        assert values == list(range(2, 22))
        assert invoices.continuity(alpha.establishment.pk)[0]["missing"] == []
    assert InvoiceLine.objects.count() == 0  # Hors contexte : rien n'est visible.
