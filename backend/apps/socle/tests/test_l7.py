"""Événements publiés, fusion de clients, rapprochement et certification (Socle, lot L7)."""

import datetime
import uuid
from decimal import Decimal

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import DatabaseError, connection, transaction
from django.utils import timezone

from apps.core.context import tenant_context
from apps.core.errors_identity import Refused
from apps.core.manifest import Subscription
from apps.core.models import AuditLog, DomainEvent, EventDelivery
from apps.core.services import domain_events, rights
from apps.socle import certification
from apps.socle.models import Customer, Invoice, Payment, StatementLine
from apps.socle.services import customers, gift_cards, invoices, payments, reconciliation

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


def issue(tenant, price=100, customer=None):
    draft = invoices.create_draft(
        establishment_id=tenant.establishment.pk,
        customer_id=(customer or tenant.customer).pk,
        lines=[{"label": "Nuitée", "quantity": 1, "unit_price": price, "family": "hebergement"}],
    )
    return invoices.issue(draft.pk, held=rights.for_membership(tenant.membership.pk))


def pay(tenant, amount, method=None, customer=None, **options):
    payment, _ = payments.record(
        establishment_id=tenant.establishment.pk,
        customer_id=(customer or tenant.customer).pk,
        method_id=(method or tenant.payment_method).pk,
        amount=amount,
        idempotency_key=str(uuid.uuid4()),
        **options,
    )
    return payment


# Événements publiés (S8, 11.3).


def test_an_issued_invoice_publishes_a_complete_event(alpha):
    bill = issue(alpha, price=200)
    event = DomainEvent.objects.filter(
        kind="invoice.issued", payload__invoice_id=str(bill.pk)
    ).get()
    payload = event.payload
    assert (event.producer, event.schema_version) == ("socle", 2)
    assert (payload["number"], payload["total"], payload["total_tax"]) == (
        bill.number,
        "232.00",
        "32.00",
    )
    assert payload["taxes"] == [
        {
            "code": "TVA16",
            "name": payload["taxes"][0]["name"],
            "rate": "16.0000",
            "mode": "ajoutee",
            "amount": "32.00",
        }
    ]
    assert payload["families"] == [{"family": "hebergement", "total_ht": "200.00"}]


def test_no_event_without_the_business_fact(alpha):
    before = DomainEvent.objects.count()
    with pytest.raises(RuntimeError), transaction.atomic():
        customers.create(kind="personne", last_name="Fantôme")
        raise RuntimeError("annulé")
    assert DomainEvent.objects.count() == before


def test_every_socle_fact_publishes_its_event(alpha):
    kinds = set(DomainEvent.objects.values_list("kind", flat=True))
    assert {"customer.created", "invoice.issued", "payment.validated"} <= kinds
    payments.allocate(alpha.payment.pk, [{"invoice_id": alpha.invoice.pk}])
    invoices.credit(alpha.invoice.pk, reason="Erreur")
    card, _ = gift_cards.sell(
        establishment_id=alpha.establishment.pk,
        method_id=alpha.payment_method.pk,
        amount=40,
        idempotency_key="g1",
        customer_id=alpha.customer.pk,
    )
    kinds = set(DomainEvent.objects.values_list("kind", flat=True))
    assert {"payment.allocated", "credit_note.issued", "gift_card.sold"} <= kinds
    sold = DomainEvent.objects.get(kind="gift_card.sold")
    assert card.code not in str(sold.payload)  # Le code est un titre au porteur.


def test_a_published_event_never_changes(alpha):
    event = DomainEvent.objects.first()
    with pytest.raises(DatabaseError) as error, transaction.atomic():
        with connection.cursor() as cursor:
            cursor.execute("UPDATE core_domainevent SET kind = 'x' WHERE id = %s", [event.pk])
    assert "EVENEMENT_IMMUABLE" in str(error.value)


RECEIVED = []
STATE = {"down": False}


def reader(event):
    """Lecteur de test : idempotent par l'identifiant de l'événement."""
    if STATE["down"]:
        raise ConnectionError("Comptabilité indisponible")
    if event.pk not in RECEIVED:
        RECEIVED.append(event.pk)


def test_delivery_is_replayed_until_acknowledged(alpha, monkeypatch):
    from apps.core import catalogue

    RECEIVED.clear()
    domain_events.deliver()  # Les événements de la fixture ont leurs propres lecteurs.
    subscription = Subscription("test.fact", "test-reader", f"{__name__}:reader")
    monkeypatch.setattr(catalogue, "subscriptions", lambda kind: [subscription])
    STATE["down"] = True
    event = domain_events.publish("test.fact", {"n": 1}, producer="test")
    assert domain_events.deliver() == 0
    delivery = EventDelivery.objects.get(event=event)
    assert (delivery.acknowledged_at, delivery.attempts) == (None, 1)
    assert "Comptabilité indisponible" in delivery.last_error
    assert delivery.next_attempt_at > timezone.now()
    STATE["down"] = False
    assert domain_events.deliver() == 0  # Pas encore dû : délai croissant.
    moved = timezone.now() + datetime.timedelta(minutes=5)
    monkeypatch.setattr(timezone, "now", lambda: moved)
    assert domain_events.deliver() == 1
    delivery.refresh_from_db()
    assert delivery.acknowledged_at is not None and RECEIVED == [event.pk]
    assert domain_events.deliver() == 0  # Accusé : plus jamais relivré.
    assert domain_events.backoff(3) == datetime.timedelta(minutes=4)


# Fusion de clients (workflow 9.6, RG-CLI-06, RG-CLI-08).


def test_merge_moves_pieces_and_keeps_frozen_names(alpha):
    keep = alpha.customer
    drop = customers.create(
        kind="personne",
        first_name="Hélène",
        last_name="Kahindo-Bis",
        notes="Préfère la chambre 12",
        contacts=[{"channel": "email", "value": "helene@example.test", "is_primary": True}],
        force=True,
    )
    bill = issue(alpha, customer=drop)
    payment = pay(alpha, 10, customer=drop)
    snapshot = bill.customer_snapshot
    kept = customers.merge(keep.pk, drop.pk, choices={"last_name": "drop"})
    drop.refresh_from_db()
    assert (drop.status, drop.merged_into_id) == ("fusionne", keep.pk)
    assert kept.last_name == "Kahindo-Bis" and kept.notes == "Préfère la chambre 12"
    bill.refresh_from_db()
    assert (bill.customer_id, bill.customer_snapshot) == (keep.pk, snapshot)
    assert Payment.objects.get(pk=payment.pk).customer_id == keep.pk
    assert customers.resolve(drop.pk).pk == keep.pk
    assert keep.contacts.filter(value="helene@example.test").exists()
    trace = AuditLog.objects.filter(action="customer.merge").get()
    assert trace.after["merged_number"] == drop.number
    assert DomainEvent.objects.filter(kind="customer.merged").exists()
    refused("FUSION_IMPOSSIBLE", customers.merge, keep.pk, drop.pk)


def test_merge_refusals(alpha):
    refused("FUSION_IMPOSSIBLE", customers.merge, alpha.customer.pk, alpha.customer.pk)
    walk_in = customers.walk_in(alpha.establishment.pk)
    refused("FUSION_IMPOSSIBLE", customers.merge, alpha.customer.pk, walk_in.pk)
    company = customers.create(kind="societe", company_name="Mines SA")
    refused("FUSION_IMPOSSIBLE", customers.merge, alpha.customer.pk, company.pk)


def test_the_database_only_moves_pieces_to_the_merged_into_customer(alpha):
    other = customers.create(kind="personne", last_name="Autre")
    with pytest.raises(DatabaseError) as error, transaction.atomic():
        Invoice.objects.filter(pk=alpha.invoice.pk).update(customer=other)
    assert "FACTURE_IMMUABLE" in str(error.value)
    with pytest.raises(DatabaseError), transaction.atomic():
        Payment.objects.filter(pk=alpha.payment.pk).update(customer=other)


def test_duplicate_pairs_are_suggested(alpha):
    phone = alpha.customer.contacts.filter(channel="telephone").first()
    twin = customers.create(
        kind="personne",
        last_name="Jumeau",
        contacts=[{"channel": phone.channel, "value": phone.value, "is_primary": True}]
        if phone
        else [{"channel": "email", "value": "jumeau@example.test", "is_primary": True}],
        force=True,
    )
    if phone is None:
        customers.create(
            kind="personne",
            last_name="Jumelle",
            contacts=[{"channel": "email", "value": "jumeau@example.test", "is_primary": True}],
            force=True,
        )
    pairs = customers.duplicate_pairs()
    assert any(twin in (p["first"], p["second"]) for p in pairs)


# Rapprochement (6.5, EF-SOC-11).


@pytest.fixture
def transfer(alpha):
    return payments.add_method(
        establishment_id=alpha.establishment.pk,
        code="VIR",
        name="Virement",
        kind="virement",
        currency="USD",
        needs_validation=False,
    )


CSV = (
    "Date;Montant;Référence;Libellé\n"
    "02/12/2026;150,00;VIR-001;Société Mines\n"
    "03/12/2026;99,50;VIR-002;Client\n"
    "04/12/2026;20;;Frais inconnus\n"
).encode()


def test_import_points_matching_lines(alpha, transfer):
    first = pay(alpha, 150, transfer, reference="VIR-001")
    second = pay(alpha, 100, transfer, reference="VIR-002")
    statement = reconciliation.import_statement(
        establishment_id=alpha.establishment.pk,
        method_id=transfer.pk,
        name="releve.csv",
        content=CSV,
    )
    lines = list(statement.lines.order_by("position"))
    assert [(line.status, line.payment_id) for line in lines] == [
        ("pointe", first.pk),
        ("non_pointe", None),
        ("non_pointe", None),
    ]
    assert lines[1].amount == D("99.50")
    assert reconciliation.suggestions(lines[1])[0] == second
    line = reconciliation.match(lines[1].pk, second.pk, user_id=alpha.user.pk)
    assert (line.status, line.difference) == ("ecart", D("-0.5"))
    refused("DEJA_POINTE", reconciliation.match, lines[1].pk, first.pk, user_id=alpha.user.pk)
    refused(
        "RAPPROCHEMENT_IMPOSSIBLE",
        reconciliation.match,
        lines[2].pk,
        first.pk,
        user_id=alpha.user.pk,
    )
    assert reconciliation.unmatch(lines[1].pk, user_id=alpha.user.pk).status == "non_pointe"


def test_statement_rules(alpha, transfer):
    refused(
        "RELEVE_INVALIDE",
        reconciliation.import_statement,
        establishment_id=alpha.establishment.pk,
        method_id=transfer.pk,
        name="x.csv",
        content=b"colonne;autre\n1;2\n",
    )
    refused(
        "RELEVE_INVALIDE",
        reconciliation.import_statement,
        establishment_id=alpha.establishment.pk,
        method_id=transfer.pk,
        name="x.csv",
        content=b"date;montant\n32/13/2026;5\n",
    )
    statement = reconciliation.import_statement(
        establishment_id=alpha.establishment.pk, method_id=transfer.pk, name="r.csv", content=CSV
    )
    with pytest.raises(DatabaseError) as error, transaction.atomic():
        StatementLine.objects.filter(statement=statement).update(amount=1)
    assert "RELEVE_IMMUABLE" in str(error.value)


# Certification (RG-FAC-13).


@pytest.fixture
def certified(settings):
    settings.SOCLE_CERTIFICATION_ADAPTER = "apps.socle.certification.SimulatedAdapter"
    yield
    certification.SimulatedAdapter.FAILING_TOTAL = None


def test_certification_before_the_invoice_leaves(alpha, certified, client):
    bill = issue(alpha)
    assert bill.certification_status == "en_attente"
    client.force_login(alpha.user)
    headers = {
        "X-Organisation-Id": str(alpha.organisation.id),
        "X-Establishment-Id": str(alpha.establishment.pk),
    }
    pdf = client.get(f"/api/v1/socle/invoices/{bill.pk}/pdf", headers=headers)
    assert pdf.json()["code"] == "FACTURE_NON_CERTIFIEE"
    bill = invoices.certify(bill.pk)
    assert (bill.certification_status, bill.certification_id) == ("certifiee", f"SIM-{bill.number}")
    bill = invoices.render_pdf(bill.pk)
    from apps.core.services import files

    assert files.read(bill.pdf).startswith(b"%PDF")


def test_failed_certification_is_signalled_and_retried(alpha, certified):
    certification.SimulatedAdapter.FAILING_TOTAL = D("116.00")
    bill = issue(alpha)
    with pytest.raises(ConnectionError):
        invoices.certify(bill.pk)
    invoices.certification_failed(bill.pk)
    bill.refresh_from_db()
    assert bill.certification_status == "echec"
    certification.SimulatedAdapter.FAILING_TOTAL = None
    bill = invoices.retry_certification(bill.pk)
    assert bill.certification_status == "en_attente"
    assert invoices.certify(bill.pk).certification_status == "certifiee"
    refused("ACTION_REFUSEE", invoices.retry_certification, bill.pk)


def test_without_adapter_no_certification(alpha):
    assert certification.enabled() is False
    assert issue(alpha).certification_status == "non_requise"


# Par l'API.


def headers(tenant):
    return {
        "X-Organisation-Id": str(tenant.organisation.id),
        "X-Establishment-Id": str(tenant.establishment.pk),
    }


def test_api_statement_import_and_events(client, alpha, transfer):
    client.force_login(alpha.user)
    pay(alpha, 150, transfer, reference="VIR-001")
    upload = SimpleUploadedFile("releve.csv", CSV, content_type="text/csv")
    response = client.post(
        "/api/v1/socle/bank-statements",
        {"method_id": str(transfer.pk), "file": upload},
        headers=headers(alpha),
    )
    assert response.status_code == 201, response.content
    assert response.json()["counts"] == {"non_pointe": 2, "pointe": 1, "ecart": 0}
    events = client.get("/api/v1/events?kind=invoice", headers=headers(alpha)).json()
    assert events["results"][0]["kind"] == "invoice.issued"


def test_api_merge(client, alpha):
    client.force_login(alpha.user)
    drop = customers.create(kind="personne", last_name="Double", force=True)
    response = client.post(
        "/api/v1/socle/customers/merge",
        {"keep_id": str(alpha.customer.pk), "drop_id": str(drop.pk), "choices": {"notes": "drop"}},
        content_type="application/json",
        headers=headers(alpha),
    )
    assert response.status_code == 200, response.content
    assert Customer.objects.get(pk=drop.pk).status == "fusionne"
