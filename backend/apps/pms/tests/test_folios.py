"""Folio, charges et facture du séjour par le Socle (spécifications du PMS, section 8 ; P-L6)."""

import datetime
from decimal import Decimal

import pytest
from django.db import DatabaseError, transaction

from apps.core.context import tenant_context
from apps.core.models import Establishment
from apps.core.services import parameters
from apps.pms.models import Charge, Room
from apps.pms.services import folios, rooms, stays
from apps.socle.models import Invoice, Payment
from apps.socle.services import customers, invoices, payments

from .test_reservations import book, held, prepare, refused

pytestmark = pytest.mark.django_db
D = Decimal
DAY = datetime.timedelta(days=1)


@pytest.fixture
def alpha(tenants):
    tenant = tenants[0]
    with tenant_context(organisation_id=tenant.organisation.id, user_id=tenant.user.id):
        customers.update_sensitive(
            tenant.customer.pk, documents=[{"doc_type": "passeport", "number": "OP-0002"}]
        )
        yield tenant


@pytest.fixture
def h(alpha):
    return prepare(alpha, room_count=2)


def arrive(h, nights=2):
    reservation = book(h, offset=0, nights=nights)
    return stays.check_in(reservation.pk, room_id=h["rooms"][0].pk)


def later(monkeypatch, h, days):
    day = h["start"] + days * DAY
    monkeypatch.setattr(rooms, "today", lambda establishment_id: day)
    monkeypatch.setattr(stays, "local_date", lambda establishment: day)


def pay(h, reservation, amount, *, origin="reservation", origin_id=None, key="paiement"):
    payments.record(
        establishment_id=h["eid"],
        customer_id=h["tenant"].customer.pk,
        method_id=h["tenant"].payment_method.pk,
        amount=amount,
        idempotency_key=key,
        origin_type=origin,
        origin_id=str(origin_id or reservation.pk),
    )


def parking(reservation, **options):
    return folios.post_service(
        reservation.pk, label="Parking", quantity=1, unit_price=5, family="services", **options
    )


# Charges (8.1, RG-FOL-02, RG-CLO-02).


def test_check_in_opens_the_main_folio(h):
    stay = arrive(h).stay
    folio = stay.folios.get()
    assert (folio.sequence, folio.payer_id, folio.status) == (
        1,
        stay.reservation.customer_id,
        "ouvert",
    )


def test_nights_are_posted_once_at_the_copied_price(h, monkeypatch):
    reservation = arrive(h, nights=3)
    assert folios.post_due_nights(reservation.pk) == []  # Aucune nuit encore passée.
    later(monkeypatch, h, 2)
    posted = folios.post_due_nights(reservation.pk)
    assert [(c.night_date, c.total) for c in posted] == [
        (h["start"], D("92.80")),
        (h["start"] + DAY, D("92.80")),
    ]
    assert posted[0].label.endswith("chambre 101")
    assert folios.post_due_nights(reservation.pk) == []
    with pytest.raises(DatabaseError), transaction.atomic():
        Charge.objects.create(
            stay=posted[0].stay,
            folio=posted[0].folio,
            operating_date=h["start"],
            kind="nuitee",
            origin="nuit",
            label="doublon",
            family="hebergement",
            quantity=1,
            unit_price=80,
            total_ht=80,
            total=D("92.80"),
            night_date=h["start"],
        )


def test_a_posted_charge_is_immutable(h):
    charge = parking(arrive(h))
    assert (charge.total_ht, charge.total) == (D(5), D("5.80"))
    with pytest.raises(DatabaseError), transaction.atomic():
        Charge.objects.filter(pk=charge.pk).update(total=0)
    with pytest.raises(DatabaseError), transaction.atomic():
        Charge.objects.filter(pk=charge.pk).delete()


def test_negative_amounts_need_a_reason_and_corrections_pair_up(h):
    reservation = arrive(h)
    refused(
        "MOTIF_OBLIGATOIRE",
        folios.post_service,
        reservation.pk,
        label="Geste",
        quantity=1,
        unit_price=-5,
        family="services",
    )
    gesture = folios.post_service(
        reservation.pk,
        label="Geste",
        quantity=1,
        unit_price=-5,
        family="services",
        reason="Attente",
    )
    assert (gesture.kind, gesture.total) == ("ajustement", D("-5.80"))
    charge = parking(reservation)
    refused("MOTIF_OBLIGATOIRE", folios.correct, charge.pk, reason="")
    reversal = folios.correct(charge.pk, reason="Erreur de saisie")
    assert (reversal.reverses_id, reversal.total) == (charge.pk, D("-5.80"))
    refused("CHARGE_ANNULEE", folios.correct, charge.pk, reason="Encore")
    refused("CHARGE_ANNULEE", folios.correct, reversal.pk, reason="Encore")


# Plusieurs folios (8.2, RG-FOL-03).


def test_transfer_and_routing_keep_the_stay_total(h, monkeypatch):
    reservation = arrive(h, nights=2)
    stay = reservation.stay
    company = customers.create(kind="societe", company_name="Mines du Sud")
    second = folios.open_folio(stay, payer_id=company.pk, routes=["nuitee"])
    later(monkeypatch, h, 1)
    night = folios.post_due_nights(reservation.pk)[0]
    assert night.folio_id == second.pk  # Routage : les nuitées vont à la société.
    charge = parking(reservation)
    total = sum(c.total for c in stay.charges.all())
    copy = folios.transfer(charge.pk, folio_id=second.pk, reason="Pris en charge")
    assert copy.folio_id == second.pk
    assert sum(c.total for c in stay.charges.all()) == total
    main = stay.folios.get(sequence=1)
    assert folios.charged(main) == D(0)
    assert folios.charged(second) == D("98.60")


# Départ et facture (7.5, 8.4, RG-SEJ-03).


def test_departure_needs_a_settled_folio(h, monkeypatch):
    reservation = arrive(h, nights=2)
    parking(reservation)
    later(monkeypatch, h, 2)
    error = refused("SOLDE_NON_NUL", stays.check_out, reservation.pk, held=held(h))
    assert "folio 1 : 191.40" in str(error.detail)
    pay(h, reservation, D("191.40"))
    stays.check_out(reservation.pk, held=held(h))
    folio = reservation.stay.folios.get()
    invoice = Invoice.objects.get(pk=folio.invoice_id)
    assert (folio.status, invoice.status, invoice.total) == ("facture", "soldee", D("191.40"))
    assert invoice.precomputed and invoice.lines.count() == 3
    night = invoice.lines.get(label__startswith="Nuitée du " + f"{h['start']:%d/%m/%Y}")
    assert [t.amount for t in night.taxes.all()] == [D("12.80")]
    assert Room.objects.get(pk=h["rooms"][0].pk).cleanliness == "sale"


def test_unpaid_departure_needs_a_manager_and_leaves_a_debt(h, monkeypatch):
    reservation = arrive(h, nights=1)
    later(monkeypatch, h, 1)
    refused(
        "DEPART_NON_SOLDE_REFUSE",
        stays.check_out,
        reservation.pk,
        held=held(h),
        allow_unpaid=True,
        reason="Client pressé",
    )
    stays.check_out(
        reservation.pk, held=held(h), allow_unpaid=True, may_allow=True, reason="Client pressé"
    )
    invoice = reservation.stay.folios.get().invoice
    assert payments.balance_due(invoice) == D("92.80")


def test_cancelled_pairs_stay_off_the_invoice(h, monkeypatch):
    reservation = arrive(h, nights=1)
    folios.correct(parking(reservation).pk, reason="Erreur")
    later(monkeypatch, h, 1)
    stays.check_out(reservation.pk, held=held(h), allow_unpaid=True, may_allow=True, reason="Essai")
    invoice = reservation.stay.folios.get().invoice
    assert [line.label for line in invoice.lines.all()] == [
        f"Nuitée du {h['start']:%d/%m/%Y} — chambre 101"
    ]


def test_an_invoiced_folio_is_closed(h):
    reservation = arrive(h)
    charge = parking(reservation)
    first = charge.folio
    pay(h, reservation, D("5.80"), origin="folio", origin_id=first.pk)
    folios.invoice(first.pk, held=held(h))
    first.refresh_from_db()
    assert first.status == "facture" and first.invoice.status == "soldee"
    refused("FOLIO_FACTURE", parking, reservation, folio_id=first.pk)
    refused("FOLIO_FACTURE", folios.correct, charge.pk, reason="Trop tard")
    after = parking(reservation)
    assert after.folio.sequence == 2  # Un nouveau folio au nom du client.


def test_time_supplements(h):
    reservation = arrive(h)
    refused(
        "SUPPLEMENT_NON_PARAMETRE", folios.post_time_supplement, reservation.pk, "early_check_in"
    )
    establishment = Establishment.objects.get(pk=h["eid"])
    parameters.update(
        "etablissement", values={"pms.early_check_in_percent": 50}, establishment=establishment
    )
    charge = folios.post_time_supplement(reservation.pk, "early_check_in")
    assert (charge.label, charge.total_ht, charge.total) == ("Arrivée anticipée", D(40), D("46.40"))
    refused("CHARGE_DEJA_POSTEE", folios.post_time_supplement, reservation.pk, "early_check_in")


def test_precomputed_drafts_are_not_edited(h):
    draft = invoices.create_from_lines(
        establishment_id=h["eid"],
        customer_id=h["tenant"].customer.pk,
        currency="USD",
        lines=[
            {
                "label": "Nuitée",
                "quantity": 1,
                "unit_price": 80,
                "family": "hebergement",
                "total_ht": 80,
                "total": "92.80",
                "taxes": [{"code": "TVA16", "name": "TVA", "rate": "16", "amount": "12.80"}],
            }
        ],
        origin_type="folio",
        origin_id="essai",
    )
    assert (draft.total_ht, draft.total_tax, draft.total) == (D(80), D("12.80"), D("92.80"))
    refused(
        "FACTURE_PRECALCULEE",
        invoices.update_draft,
        draft.pk,
        expected_version=draft.version,
        lines=[],
    )


def test_api_folios(client, h):
    tenant = h["tenant"]
    client.force_login(tenant.user)
    headers = {
        "X-Organisation-Id": str(tenant.organisation.id),
        "X-Establishment-Id": str(tenant.establishment.pk),
    }
    reservation = arrive(h)
    response = client.post(
        f"/api/v1/pms/reservations/{reservation.pk}/charges",
        {"label": "Minibar", "quantity": 2, "unit_price": "3.00", "family": "boissons"},
        content_type="application/json",
        headers=headers,
    )
    assert response.status_code == 200, response.content
    folio = response.json()[0]
    assert (folio["charged"], folio["balance"], folio["charges"][0]["total"]) == (
        "6.96",
        "6.96",
        "6.96",
    )
    today = client.get("/api/v1/pms/today", headers=headers).json()
    assert today["in_house"][0]["balance"] == "6.96"


def test_pending_nights_show_on_the_night_folio(h):
    reservation = arrive(h, nights=2)
    parking(reservation)
    rows = folios.summary(reservation.stay)
    assert (rows[0]["balance"], rows[0]["pending"]) == (D("5.80"), D("185.60"))


def test_labels_written_by_the_software_are_translated():
    """Une facture en anglais garde le libellé du folio, suivi de sa traduction (0036)."""
    label = "Nuitée du 05/01/2027 — chambre 101"
    assert folios._label(label, "fr") == label
    assert folios._label(label, "en") == f"{label} / Night of 5 Jan 2027, room 101"
    assert folios._label("Départ tardif", "en") == "Départ tardif / Late check-out"
    assert folios._label("Annulation : Départ tardif", "en").endswith(
        "Cancellation: Late check-out"
    )
    assert folios._label("Massage", "en") == "Massage"


def test_an_english_guest_leaves_with_a_bilingual_invoice(h, monkeypatch):
    customer = h["tenant"].customer
    type(customer).objects.filter(pk=customer.pk).update(language="en")
    reservation = arrive(h, nights=1)
    later(monkeypatch, h, 1)
    pay(h, reservation, D("92.80"))
    stays.check_out(reservation.pk, held=held(h))
    invoice = reservation.stay.folios.get().invoice
    (line,) = invoice.lines.all()
    assert invoice.language == "en" and invoice.total == D("92.80")
    assert line.label.startswith("Nuitée du ") and " / Night of " in line.label
    charge = Charge.objects.get(folio__stay=reservation.stay)
    assert "Night" not in charge.label  # Le folio, lui, reste en français.
    receipt = payments.receipt(Payment.objects.get(origin_id=str(reservation.pk)).pk)
    assert receipt.receipt_id
