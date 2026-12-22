"""Confirmation de réservation : document et envoi suivi (6.2, EF-PMS-29)."""

import datetime

import pytest
from django.core import mail as outbox
from django.utils import timezone

from apps.core.context import tenant_context
from apps.core.services import files, outgoing
from apps.pms.models import Confirmation, RatePlan
from apps.pms.services import confirmations, groups, reservations
from apps.pms.tasks import redispatch_confirmations
from apps.socle.models import DocumentTemplate
from apps.socle.services import customers, documents, invoices, payments

from .test_partners import make_group
from .test_reservations import book, held, prepare, refused

pytestmark = pytest.mark.django_db
MINUTE = datetime.timedelta(minutes=1)


@pytest.fixture
def alpha(tenants):
    tenant = tenants[0]
    with tenant_context(organisation_id=tenant.organisation.id, user_id=tenant.user.id):
        yield tenant


@pytest.fixture
def h(alpha):
    return prepare(alpha, room_count=4)


def facts(row):
    return dict(row.content["facts"])


# Le document.


def test_the_document_says_what_was_booked(h):
    RatePlan.objects.filter(pk=h["plan"].pk).update(inclusions=["Petit-déjeuner"])
    row = confirmations.produce(book(h, nights=3, guest_requests="Lit bébé").pk)
    assert files.read(row.document).startswith(b"%PDF")
    said, prices = facts(row), row.content["prices"]
    assert said["Durée"] == "3 nuits" and said["Vos demandes"] == "Lit bébé"
    assert said["Formule"].endswith("Petit-déjeuner")
    assert "Chambre" not in said  # Seul le type est promis (P2).
    assert [(n["price"], n["total"]) for n in prices["nights"]] == [("80.00", "240.00")]
    assert prices["taxes"] == [{"name": "TVA 16 %", "amount": "38.40"}]
    assert prices["total"] == "278.40"
    assert "sans frais jusqu'au" in row.content["terms"][0]


def test_an_option_is_not_confirmed(h):
    option = book(h, option_expires_at=timezone.now() + datetime.timedelta(days=1))
    refused("CONFIRMATION_IMPOSSIBLE", confirmations.produce, option.pk)
    reservations.confirm(option.pk)
    assert confirmations.produce(option.pk)


def test_a_change_makes_the_document_out_of_date(h):
    reservation = book(h)
    row = confirmations.produce(reservation.pk)
    assert confirmations.produce(reservation.pk) == row  # Rien n'a changé : même document.
    reservations.assign_room(reservation.pk, h["rooms"][0].pk)
    row = Confirmation.objects.get(pk=row.pk)
    assert confirmations.is_current(row)  # La chambre n'y figure pas.
    reservation.refresh_from_db()
    reservations.modify(
        reservation.pk,
        expected_version=reservation.version,
        departure=reservation.departure + datetime.timedelta(days=1),
    )
    row = Confirmation.objects.get(pk=row.pk)
    assert not confirmations.is_current(row)
    assert confirmations.produce(reservation.pk) != row


def test_the_deposit_still_to_pay_is_shown(h):
    RatePlan.objects.filter(pk=h["plan"].pk).update(deposit_kind="montant", deposit_value=100)
    reservation = book(h)
    assert confirmations.produce(reservation.pk).content["prices"]["deposit"][0][1] == "100.00"
    payments.record(
        establishment_id=h["eid"],
        customer_id=h["tenant"].customer.pk,
        method_id=h["tenant"].payment_method.pk,
        amount=30,
        idempotency_key="acompte",
        origin_type="reservation",
        origin_id=str(reservation.pk),
    )
    lines = confirmations.produce(reservation.pk).content["prices"]["deposit"]
    assert [value for _label, value in lines] == ["30.00", "70.00"]


def test_a_guest_paid_by_the_group_leader_does_not_see_prices(h):
    group, _ = make_group(h, count=2)
    first, second = group.reservations.order_by("number")
    groups.set_rooming(
        group.pk, [{"reservation_id": first.pk, "first_name": "Awa", "last_name": "Diallo"}]
    )
    row = confirmations.produce(first.pk)
    assert row.content["prices"] is None and "80" not in str(row.content["terms"])
    assert confirmations.produce(second.pk).content["prices"]  # Le responsable les voit.
    assert confirmations.produce(first.pk, show_prices=True).content["prices"]


def test_typed_text_is_never_read_as_markup(h):
    """ReportLab suivrait une image vers un fichier du serveur, ou échouerait sur un « < »."""
    trap = '<img src="C:/secret.png"/> <b>3 < 5 & 7'
    guest = customers.create(kind="personne", first_name="Awa", last_name=trap)
    reservation = book(h, guest_requests=trap)
    reservations.set_guest(reservation.pk, guest)
    assert files.read(confirmations.produce(reservation.pk).document).startswith(b"%PDF")
    draft = invoices.create_draft(
        establishment_id=h["eid"],
        customer_id=guest.pk,
        lines=[{"label": trap, "quantity": 1, "unit_price": 10, "family": "services"}],
    )
    issued = invoices.issue(draft.pk, held=held(h))
    assert files.read(invoices.render_pdf(issued.pk).pdf).startswith(b"%PDF")


def test_the_letterhead_falls_back_without_invoice_terms(h):
    establishment = h["tenant"].establishment
    options = {"legal_entity_id": establishment.legal_entity_id, "version": 1}
    DocumentTemplate.objects.create(
        **options,
        doc_type="facture",
        content={"color": "#112233", "conditions": "Payable à 30 jours"},
    )
    found = documents.letterhead(establishment, documents.CONFIRMATION)
    assert found["template"] == {"color": "#112233"}
    DocumentTemplate.objects.create(
        **options, doc_type="confirmation", content={"thanks": "À bientôt"}
    )
    found = documents.letterhead(establishment, documents.CONFIRMATION)
    assert found["template"] == {"thanks": "À bientôt"}


# L'envoi.


def test_the_mail_carries_the_document_once(h):
    reservation = book(h)
    row = confirmations.send(reservation.pk)
    assert confirmations.send(reservation.pk) == row  # Double clic.
    assert confirmations.deliver() == 1
    assert confirmations.deliver() == 0
    (message,) = outbox.outbox
    assert message.to == ["client@alpha.test"] and reservation.number in message.subject
    name, content, kind = message.attachments[0]
    assert (name, kind) == (f"{reservation.number}.pdf", "application/pdf")
    assert content == files.read(row.document)
    row.refresh_from_db()
    assert row.status == "envoye" and row.sent_at
    again = confirmations.send(reservation.pk, email="autre@alpha.test")
    assert again != row and again.document_id == row.document_id  # Chaque envoi garde sa trace.


def test_a_guest_without_address_needs_one(h):
    guest = customers.create(kind="personne", first_name="Awa", last_name="Diallo")
    reservation = book(h)
    reservations.set_guest(reservation.pk, guest)
    refused("EMAIL_OBLIGATOIRE", confirmations.send, reservation.pk)
    assert confirmations.send(reservation.pk, email="awa@example.test").status == "en_attente"


def test_a_failure_is_replayed_then_left_to_a_person(h, monkeypatch, settings):
    row = confirmations.send(book(h).pk)
    settings.EMAIL_BACKEND = "apps.pms.tests.test_confirmations.Broken"
    clock = timezone.now()
    for attempt in range(1, len(outgoing.DELAYS) + 2):
        monkeypatch.setattr(timezone, "now", lambda now=clock: now)
        assert confirmations.deliver() == 0
        row.refresh_from_db()
        assert row.attempts == attempt
        if row.next_attempt_at:
            assert confirmations.deliver() == 0  # Trop tôt : pas d'essai de plus.
            assert Confirmation.objects.get(pk=row.pk).attempts == attempt
            clock = row.next_attempt_at
    assert row.status == "echec"
    settings.EMAIL_BACKEND = "django.core.mail.backends.locmem.EmailBackend"
    confirmations.retry(row.pk)
    assert confirmations.deliver() == 1
    refused("ENVOI_NON_ECHOUE", confirmations.retry, row.pk)


class Broken:
    """Serveur de messagerie en panne."""

    def __init__(self, *args, **kwargs):
        pass

    def send_messages(self, messages):
        raise OSError("connexion refusée")


def test_the_minute_task_picks_up_what_a_worker_left(h):
    confirmations.send(book(h).pk)
    assert redispatch_confirmations() == 1


def test_api_produces_sends_and_serves_the_file(client, h):
    tenant = h["tenant"]
    client.force_login(tenant.user)
    headers = {
        "X-Organisation-Id": str(tenant.organisation.id),
        "X-Establishment-Id": str(tenant.establishment.pk),
    }
    reservation = book(h)
    path = f"/api/v1/pms/reservations/{reservation.pk}/confirmations"
    made = client.post(path, {}, content_type="application/json", headers=headers)
    assert made.status_code == 201, made.content
    listed = client.get(path, headers=headers).json()
    assert listed["default_email"] == "client@alpha.test" and listed["rows"][0]["current"]
    served = client.get(f"/api/v1/pms/confirmations/{made.json()['id']}/pdf", headers=headers)
    assert served["Content-Type"] == "application/pdf" and served.content.startswith(b"%PDF")


# Un groupe entier (6.8, décision 0035).


def test_a_group_gets_one_document_and_one_mail(h):
    group, _ = make_group(h, count=3)
    row = confirmations.send_group(group.pk)
    assert confirmations.send_group(group.pk) == row  # Double clic.
    assert confirmations.deliver() == 1
    (message,) = outbox.outbox
    assert message.to == ["client@alpha.test"] and group.number in message.subject
    assert "votre groupe" in message.body
    assert message.attachments[0][0] == f"{group.number}.pdf"
    said, prices = facts(row), row.content["prices"]
    assert (said["Groupe"], said["Chambres"], said["Personnes"]) == (
        "Mission OMS",
        "3",
        "6 adultes",
    )
    (line,) = row.content["rooms"]
    assert (line["count"], line["price"], line["total"]) == (3, "160.00", "480.00")
    assert (prices["total_ht"], prices["total"]) == ("480.00", "556.80")
    assert prices["taxes"] == [{"name": "TVA 16 %", "amount": "76.80"}]
    row.refresh_from_db()
    assert row.status == "envoye" and confirmations.is_current(row)


def test_the_group_document_names_no_occupant_but_follows_the_rooms(h):
    group, _ = make_group(h, count=3)
    row = confirmations.produce_group(group.pk)
    first, second, _third = group.reservations.order_by("number")
    entry = {"reservation_id": first.pk, "first_name": "Awa", "last_name": "Diallo"}
    groups.set_rooming(group.pk, [entry])
    assert confirmations.produce_group(group.pk) == row  # Nommer ne change rien au document.
    groups.cancel_rooms(group.pk, [second.pk], reason="x", held=held(h))
    assert not confirmations.is_current(Confirmation.objects.get(pk=row.pk))
    assert facts(confirmations.produce_group(group.pk))["Chambres"] == "2"


def test_rooms_with_other_dates_have_their_own_line_and_terms(h):
    group, _ = make_group(h, count=2, offset=5)
    line = {"room_type_id": h["type"].pk, "plan_id": h["plan"].pk, "rooms": 1, "adults": 1}
    groups.add_rooms(
        group.pk,
        arrival=h["start"] + datetime.timedelta(days=6),
        departure=h["start"] + datetime.timedelta(days=9),
        lines=[line],
        idempotency_key="autres-dates",
    )
    content = confirmations.produce_group(group.pk).content
    assert [(r["count"], r["price"]) for r in content["rooms"]] == [(2, "160.00"), (1, "240.00")]
    assert dict(content["facts"])["Arrivée"].startswith("du ")
    assert len(content["terms"]) == 3 and "en annuler une" in content["terms"][-1]


def test_a_group_of_payers_hides_prices_and_an_option_is_refused(h):
    group, _ = make_group(h, count=2, billing="occupant")
    row = confirmations.produce_group(group.pk)
    assert row.content["prices"] is None and "80" not in str(row.content["rooms"])
    assert files.read(row.document).startswith(b"%PDF")
    assert confirmations.produce_group(group.pk, show_prices=True).content["prices"]
    until = timezone.now() + datetime.timedelta(days=1)
    option, _ = make_group(h, count=2, key="option", option_expires_at=until)
    refused("CONFIRMATION_IMPOSSIBLE", confirmations.produce_group, option.pk)


def test_a_group_deposit_adds_what_each_room_still_owes(h):
    group, _ = make_group(h, count=2)
    due = h["start"] + datetime.timedelta(days=1)
    group.reservations.update(deposit_due="50.00", deposit_due_date=due)
    first = group.reservations.order_by("number").first()
    payments.record(
        establishment_id=h["eid"],
        customer_id=group.leader_id,
        method_id=h["tenant"].payment_method.pk,
        amount="70.00",
        idempotency_key="acompte-groupe",
        origin_type="reservation",
        origin_id=str(first.pk),
    )
    deposit = confirmations.produce_group(group.pk).content["prices"]["deposit"]
    assert deposit == [
        ["Acomptes reçus", "70.00"],
        [f"Acomptes à verser avant le {due:%d/%m/%Y}", "50.00"],
    ]


def test_api_confirms_a_group(client, h):
    tenant = h["tenant"]
    client.force_login(tenant.user)
    headers = {
        "X-Organisation-Id": str(tenant.organisation.id),
        "X-Establishment-Id": str(tenant.establishment.pk),
    }
    group, _ = make_group(h, count=2)
    path = f"/api/v1/pms/groups/{group.pk}/confirmations"
    made = client.post(path, {"send": True}, content_type="application/json", headers=headers)
    assert made.status_code == 201, made.content
    listed = client.get(path, headers=headers).json()
    assert listed["default_prices"] is True and listed["rows"][0]["current"]
    served = client.get(f"/api/v1/pms/confirmations/{made.json()['id']}/pdf", headers=headers)
    assert served.content.startswith(b"%PDF")


def test_erasing_the_leader_erases_the_group_document(h):
    group, _ = make_group(h, count=1)
    confirmations.produce_group(group.pk)
    confirmations.forget(group.leader)
    assert not Confirmation.objects.exists()


# En anglais (décision 0036).


def english(h):
    customer = h["tenant"].customer
    type(customer).objects.filter(pk=customer.pk).update(language="en")


def test_an_english_guest_gets_an_english_document_and_mail(h):
    english(h)
    RatePlan.objects.filter(pk=h["plan"].pk).update(inclusions=["Petit-déjeuner"])
    row = confirmations.send(book(h, nights=3, guest_requests="Late arrival").pk)
    said, content = facts(row), row.content
    assert content["language"] == "en" and said["Length of stay"] == "3 nights"
    assert said["Rate"] == "Room only, Breakfast" and said["Guests"] == "2 adults"
    assert said["Departure"].endswith("before 12:00")
    assert content["prices"]["taxes"][0]["name"] == "VAT (TVA) 16 %"
    assert "Free cancellation until" in content["terms"][0]
    assert not any(word in str(content["facts"]) for word in ("Arrivée", "nuit", "adulte"))
    assert files.read(row.document).startswith(b"%PDF")
    assert confirmations.deliver() == 1
    (message,) = outbox.outbox
    assert "confirmation of your booking" in message.subject and "Dear" in message.body
    assert "Bonjour" not in message.body
    assert confirmations.is_current(Confirmation.objects.get(pk=row.pk))


def test_the_reception_can_choose_the_language(h):
    reservation = book(h)
    french = confirmations.produce(reservation.pk)
    assert "language" not in french.content  # Les anciens documents restent à jour.
    row = confirmations.produce(reservation.pk, language="en")
    assert row != french and row.content["language"] == "en"
    assert confirmations.is_current(french) and confirmations.is_current(row)


def test_names_given_by_the_hotel_win(h):
    type(h["type"]).objects.filter(pk=h["type"].pk).update(translations={"en": "Double room"})
    RatePlan.objects.filter(pk=h["plan"].pk).update(translations={"en": "Bed and breakfast"})
    said = facts(confirmations.produce(book(h).pk, language="en"))
    assert (said["Room"], said["Rate"]) == ("Double room", "Bed and breakfast")


def test_an_english_group_document(h):
    english(h)
    group, _ = make_group(h, count=2)
    row = confirmations.send_group(group.pk)
    assert facts(row)["Rooms"] == "2" and "each room" in row.content["terms"][-1]
    assert confirmations.deliver() == 1 and "your group" in outbox.outbox[0].subject
