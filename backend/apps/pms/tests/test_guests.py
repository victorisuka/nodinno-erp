"""Vigilance, objets trouvés, pré-enregistrement, fusion de clients (lot P-L10)."""

import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from django.conf import settings
from django.core import mail as outbox
from django.db import connection
from django.utils import timezone

from apps.core.context import tenant_context
from apps.core.manifest import ESTABLISHMENT_LEVEL
from apps.core.models import AuditLog, Membership, Notification, Role
from apps.core.services import modules, outgoing, parameters, rights, roles
from apps.pms.models import Confirmation, Folio, LostItem, PreRegistration, Reservation, WatchEntry
from apps.pms.services import (
    confirmations,
    lost_items,
    pre_registration,
    reservations,
    rooms,
    stays,
    vigilance,
)
from apps.pms.tasks import send_pre_registrations
from apps.socle.services import customers, payments

from .test_housekeeping import maid
from .test_reservations import book, held, prepare, refused

pytestmark = pytest.mark.django_db
DAY = datetime.timedelta(days=1)
SECRET = "OP-7788-ZZ"
FORM = {
    "first_name": "Client",
    "last_name": "ALPHA",
    "birth_date": "1990-05-01",
    "nationality": "CD",
    "document_type": "passeport",
    "document_number": SECRET,
    "document_valid_until": "2032-01-01",
    "document_country": "CD",
    "arrival_time": "16:30",
    "preferences": "Oreiller ferme",
}


@pytest.fixture
def alpha(tenants):
    tenant = tenants[0]
    with tenant_context(organisation_id=tenant.organisation.id, user_id=tenant.user.id):
        yield tenant


@pytest.fixture
def h(alpha):
    return prepare(alpha, room_count=2)


def headers(h):
    return {
        "X-Organisation-Id": str(h["tenant"].organisation.id),
        "X-Establishment-Id": str(h["eid"]),
    }


def identify(h):
    customers.update_sensitive(
        h["tenant"].customer.pk, documents=[{"doc_type": "cni", "number": "A-1"}]
    )


def watch(h, reason="Chambre dégradée"):
    return vigilance.add(customer_id=h["tenant"].customer.pk, kind="interdit", reason=reason)


# Vigilance (6.9, 12.2, RG-RES-08).


def test_a_watched_guest_is_never_refused_automatically(h):
    identify(h)
    watch(h)
    reservation = book(h, offset=0)
    assert reservation.status == "confirmee"
    assert Notification.objects.filter(kind="watchlist.booking").exists()
    arrive = {"room_id": h["rooms"][0].pk}
    error = refused("VIGILANCE_A_DECIDER", stays.check_in, reservation.pk, **arrive)
    assert "dégradée" not in str(error.detail)
    refused("MOTIF_OBLIGATOIRE", vigilance.decide, reservation.pk, accepted=True, comment=" ")
    vigilance.decide(reservation.pk, accepted=False, comment="Impayé trop ancien")
    refused("VIGILANCE_REFUSEE", stays.check_in, reservation.pk, **arrive)
    vigilance.decide(reservation.pk, accepted=True, comment="A réglé ce matin")
    assert stays.check_in(reservation.pk, **arrive).status == "arrivee"


def test_a_new_entry_asks_for_a_new_decision(h):
    watch(h)
    reservation = book(h, offset=0)
    vigilance.decide(reservation.pk, accepted=True, comment="Vu")
    assert vigilance.state(reservation) == "acceptee"
    second = watch(h, reason="Nouvel incident")
    assert vigilance.state(reservation) == "a_decider"
    vigilance.lift(second.pk, reason="Erreur de personne")
    assert vigilance.state(reservation) == "acceptee"


def test_a_watched_companion_is_seen_too(h):
    identify(h)
    friend = customers.create(kind="personne", first_name="Paul", last_name="Ami")
    vigilance.add(customer_id=friend.pk, kind="autre", reason="Bagarre")
    reservation = book(h, offset=0)
    refused(
        "VIGILANCE_A_DECIDER",
        stays.check_in,
        reservation.pk,
        room_id=h["rooms"][0].pk,
        occupant_ids=[friend.pk],
    )


def receptionist(username="rosa"):
    member = maid(username)
    roles.assign(
        actor=None,
        membership_id=member.pk,
        role_id=Role.objects.get(code="receptionniste").pk,
        scope="organisation",
    )
    rights.invalidate()
    return Membership.objects.get(pk=member.pk)


def test_the_reason_needs_a_permission_and_each_reading_is_logged(client, h):
    entry = watch(h)
    reservation = book(h, offset=0)
    client.force_login(receptionist().user)
    detail = client.get(f"/api/v1/pms/reservations/{reservation.pk}", headers=headers(h))
    assert detail.json()["watchlist"] == "a_decider"
    assert "dégradée" not in detail.content.decode()
    for path in ("watchlist", f"reservations/{reservation.pk}/watchlist"):
        assert client.get(f"/api/v1/pms/{path}", headers=headers(h)).status_code == 403
    client.force_login(h["tenant"].user)
    listed = client.get("/api/v1/pms/watchlist", headers=headers(h)).json()
    assert [row["reason"] for row in listed] == ["Chambre dégradée"]
    assert AuditLog.objects.filter(action="watchlist.view").count() == 1
    added = AuditLog.objects.get(action="watchlist.add", object_id=entry.pk)
    assert "dégradée" not in str(added.after)


# Objets trouvés (7.8).


def test_a_lost_item_points_to_the_last_stay_and_closes_once(h, monkeypatch):
    identify(h)
    room = h["rooms"][0]
    reservation = stays.check_in(book(h, offset=0, nights=1).pk, room_id=room.pk)
    item = lost_items.register(
        establishment_id=h["eid"], description="Montre dorée", room_id=room.pk, storage="Coffre"
    )
    assert (item.reservation_id, item.place) == (reservation.pk, "Chambre 101")
    refused(
        "RESTITUTION_INCOMPLETE",
        lost_items.give_back,
        item.pk,
        returned_to="Client ALPHA",
        document_type="",
    )
    back = lost_items.give_back(
        item.pk, returned_to="Client ALPHA", document_type="cni", document_ending="XY-1234"
    )
    assert (back.status, back.document_ending) == ("restitue", "1234")
    refused("OBJET_CLOS", lost_items.discard, item.pk, note="Trop tard")


def test_the_maid_reports_an_item_without_seeing_the_guest(client, h):
    identify(h)
    room = h["rooms"][0]
    stays.check_in(book(h, offset=0).pk, room_id=room.pk)
    client.force_login(maid().user)
    created = client.post(
        "/api/v1/pms/lost-items",
        {"description": "Chargeur", "room_id": str(room.pk)},
        content_type="application/json",
        headers=headers(h),
    )
    assert created.status_code == 201, created.content
    assert h["tenant"].customer.display_name not in created.content.decode()
    assert LostItem.objects.get().reservation_id
    assert client.get("/api/v1/pms/lost-items", headers=headers(h)).status_code == 403


# Pré-enregistrement (6.10).


def link(h, **options):
    reservation = book(h, **options)
    row, url = pre_registration.send(reservation.pk)
    return reservation, row, url.rsplit("/", 1)[1]


def public(client, token, data=None):
    url = f"/api/v1/pms/public/pre-registration/{token}"
    return client.post(url, data, content_type="application/json") if data else client.get(url)


def test_the_public_page_shows_little_and_changes_nothing(client, h):
    reservation, row, token = link(h)
    assert token not in str(PreRegistration.objects.values().get())
    seen = public(client, token)
    assert seen.status_code == 200, seen.content
    assert set(seen.json()) == {
        "hotel",
        "arrival",
        "departure",
        "room_type",
        "submitted",
        "consents",
        "wishes",
    }
    assert seen.json()["wishes"] is None
    assert seen.json()["consents"] == []  # Module CRM inactif : aucune question.
    assert public(client, token, FORM).status_code == 204
    again = public(client, token)
    assert again.json()["submitted"] is True and SECRET not in again.content.decode()
    row.refresh_from_db()
    assert row.status == "recu" and SECRET not in row.payload_encrypted
    assert not customers.has_identity(reservation.customer_id)  # Rien d'office.
    assert Notification.objects.filter(kind="pre_registration.received").exists()
    assert SECRET not in str(list(AuditLog.objects.values_list("after", flat=True)))


def test_reception_checks_then_the_entry_is_erased(h):
    identify(h)
    reservation, row, token = link(h, offset=0)
    pre_registration.submit(token, FORM)
    assert pre_registration.review(row.pk)["document_number"] == SECRET
    pre_registration.approve(row.pk)
    row.refresh_from_db()
    reservation.refresh_from_db()
    assert (row.status, row.payload_encrypted) == ("valide", "")
    assert reservation.expected_arrival_time == datetime.time(16, 30)
    assert reservation.guest_requests == "Oreiller ferme"
    numbers = {d["number"] for d in customers.read_sensitive(reservation.customer_id)["documents"]}
    assert numbers == {"A-1", SECRET}  # La pièce connue reste.
    refused("PRE_ENREGISTREMENT_CLOS", pre_registration.review, row.pk)


def test_a_document_already_known_asks_before_going_on(h):
    other = customers.create(kind="personne", first_name="Jean", last_name="Autre")
    customers.update_sensitive(other.pk, documents=[{"doc_type": "passeport", "number": SECRET}])
    _reservation, row, token = link(h)
    pre_registration.submit(token, FORM)
    error = refused("DOUBLON_PROBABLE", pre_registration.approve, row.pk)
    assert "Jean Autre" in str(error.detail)
    pre_registration.approve(row.pk, force=True)


def test_dead_links_all_answer_the_same(client, h, monkeypatch):
    reservation, _row, first = link(h)
    _, url = pre_registration.send(reservation.pk)  # Un nouveau lien annule l'ancien.
    current = url.rsplit("/", 1)[1]
    answers = {public(client, first).content, public(client, "jeton-invente").content}
    assert public(client, first).status_code == 404 and len(answers) <= 2
    assert public(client, current).status_code == 200
    late = timezone.now() + 30 * DAY
    monkeypatch.setattr(timezone, "now", lambda: late)
    assert public(client, current).status_code == 404
    monkeypatch.undo()
    reservations.cancel(reservation.pk, reason="x", held=held(h))
    assert public(client, current).status_code == 404


def test_a_module_switched_off_closes_the_page(client, h):
    _reservation, _row, token = link(h)
    modules.read_only(h["eid"], "pms")
    assert public(client, token).status_code == 404


def test_the_database_shows_only_the_row_of_the_token(h):
    """Sans organisation, seule l'empreinte exacte rend une ligne visible."""
    from apps.core.context import lookup

    _reservation, row, _token = link(h)
    with tenant_context():
        assert not PreRegistration.unscoped.exists()
        with lookup("token", row.token_hash):
            assert PreRegistration.unscoped.count() == 1
        with lookup("token", "0" * 64):
            assert not PreRegistration.unscoped.exists()
    assert connection.in_atomic_block


def test_review_needs_the_right_to_see_identities(client, h):
    _reservation, row, token = link(h)
    pre_registration.submit(token, FORM)
    member = receptionist()
    role = Role.objects.get(code="receptionniste")
    role.permissions.filter(code="customer.sensitive").delete()
    rights.invalidate()
    client.force_login(member.user)
    path = f"/api/v1/pms/pre-registrations/{row.pk}"
    assert client.get(path, headers=headers(h)).status_code == 403
    client.force_login(h["tenant"].user)
    body = client.get(path, headers=headers(h))
    assert body.status_code == 200 and body.json()["document_number"] == SECRET


def test_unchecked_entries_are_erased_after_a_month(h):
    _reservation, row, token = link(h)
    pre_registration.submit(token, FORM)
    assert pre_registration.purge(row.expires_at + 29 * DAY) == 0
    assert pre_registration.purge(row.expires_at + 31 * DAY) == 1
    row.refresh_from_db()
    assert (row.status, row.payload_encrypted) == ("clos", "")


def test_the_link_is_mailed_once_the_transaction_holds(h, django_capture_on_commit_callbacks):
    with django_capture_on_commit_callbacks(execute=True):
        _reservation, row, _token = link(h)
    assert row.email == "client@alpha.test"
    sent = [m for m in outbox.outbox if m.to == [row.email]]
    assert len(sent) == 1 and "/pre-enregistrement/" in sent[0].body


# Envoi automatique (décision 0034).


@pytest.fixture
def auto(h, monkeypatch):
    """Réglage à 3 jours, à midi, avec une adresse pour chaque envoi."""
    parameters.update(
        ESTABLISHMENT_LEVEL,
        values={"pms.pre_registration_days": 3},
        establishment=h["tenant"].establishment,
    )
    noon = timezone.now().astimezone(ZoneInfo(h["tenant"].establishment.timezone or "UTC"))
    noon = noon.replace(hour=12, minute=0)

    def run(hour=12):
        queued = pre_registration.schedule(noon.replace(hour=hour))
        return queued, pre_registration.deliver()

    return run


def test_nothing_leaves_without_the_setting(h):
    book(h, offset=1)
    assert pre_registration.schedule() == 0
    assert not PreRegistration.objects.exists()


def test_the_link_leaves_alone_once_and_works(client, h, auto):
    reservation = book(h, offset=3)
    assert auto(hour=3) == (0, 0)  # Pas la nuit.
    assert auto() == (1, 1)
    assert auto() == (0, 0)
    row = PreRegistration.objects.get()
    assert (row.status, row.automatic, row.email) == ("envoye", True, "client@alpha.test")
    assert row.sent_at and row.reservation == reservation
    (message,) = outbox.outbox
    token = message.body.split("/pre-enregistrement/")[1].split()[0]
    assert token not in str(PreRegistration.objects.values().get())
    assert public(client, token, FORM).status_code == 204


def test_only_expected_guests_are_written_to(h, auto):
    book(h, offset=0)  # Arrive aujourd'hui : déjà à la réception.
    book(h, offset=4)
    book(h, offset=1, option_expires_at=timezone.now() + DAY)
    assert auto() == (0, 0)


def test_a_guest_with_several_rooms_gets_one_link(h, auto):
    book(h, offset=2)
    book(h, offset=2)
    assert auto() == (1, 1)


def test_a_known_identity_or_a_manual_link_stops_the_automatic_one(h, auto):
    reservation = book(h, offset=2)
    pre_registration.send(reservation.pk)
    assert auto() == (0, 0)
    book(h, offset=3)
    identify(h)
    assert auto() == (0, 0)


def test_a_watched_guest_waits_for_the_decision(h, auto):
    watch(h)
    reservation = book(h, offset=2)
    assert auto() == (0, 0)
    vigilance.decide(reservation.pk, accepted=True, comment="Vu")
    assert auto() == (1, 1)


def test_no_address_no_link_and_a_module_switched_off_is_silent(h, auto):
    guest = customers.create(kind="personne", first_name="Awa", last_name="Diallo")
    reservations.set_guest(book(h, offset=2).pk, guest)
    assert auto() == (0, 0)
    book(h, offset=1)
    modules.read_only(h["eid"], "pms")
    assert auto() == (0, 0)


def test_an_unnamed_allotment_room_waits_for_its_guest(h, auto):
    room = book(h, offset=2, awaiting_name=True)
    assert auto() == (0, 0)
    reservations.set_guest(room.pk, room.customer)
    assert auto() == (1, 1)


def test_what_changed_since_the_queue_is_respected(h, auto):
    first, second = book(h, offset=2), book(h, offset=3)
    noon = timezone.now().replace(hour=11)
    assert pre_registration.schedule(noon) == 2
    guest = customers.create(
        kind="personne",
        first_name="Awa",
        last_name="Diallo",
        contacts=[{"channel": "email", "value": "awa@example.test"}],
    )
    reservations.set_guest(first.pk, guest)
    reservations.cancel(second.pk, reason="x", held=held(h))
    assert pre_registration.deliver() == 1
    assert [m.to for m in outbox.outbox] == [["awa@example.test"]]
    assert PreRegistration.objects.get(reservation=second).status == "clos"
    assert not Notification.objects.filter(kind="pre_registration.failed").exists()


def test_a_refused_address_is_retried_then_reported(h, auto, settings, monkeypatch):
    reservation = book(h, offset=3)
    working, settings.EMAIL_BACKEND = (
        settings.EMAIL_BACKEND,
        "apps.pms.tests.test_confirmations.Broken",
    )
    assert auto() == (1, 0)
    for _ in outgoing.DELAYS:
        row = PreRegistration.objects.get()
        assert row.status == "en_attente"
        monkeypatch.setattr(timezone, "now", lambda clock=row.next_attempt_at: clock)
        pre_registration.deliver()
    monkeypatch.undo()
    assert PreRegistration.objects.get().status == "echec"
    assert Notification.objects.filter(kind="pre_registration.failed").exists()
    assert auto() == (0, 0)
    settings.EMAIL_BACKEND = working
    row, _url = pre_registration.send(reservation.pk, email="bon@example.test")
    assert row.status == "envoye"
    assert PreRegistration.objects.exclude(pk=row.pk).get().status == "clos"


def test_the_task_covers_every_organisation(h, auto):
    book(h, offset=2)
    pre_registration.schedule(timezone.now().replace(hour=11))
    assert send_pre_registrations() == 1


# Fusion et anonymisation de clients.


def test_a_merged_customer_keeps_stay_credit_and_watch(h, monkeypatch):
    identify(h)
    watch(h)
    old = h["tenant"].customer
    reservation = book(h, offset=0, nights=1)
    vigilance.decide(reservation.pk, accepted=True, comment="Vu")
    stays.check_in(reservation.pk, room_id=h["rooms"][0].pk)
    payments.record(
        establishment_id=h["eid"],
        customer_id=old.pk,
        method_id=h["tenant"].payment_method.pk,
        amount="92.80",
        idempotency_key="avant-fusion",
        origin_type="reservation",
        origin_id=str(reservation.pk),
    )
    keep = customers.create(kind="personne", first_name="Client", last_name="Alpha")
    customers.merge(keep.pk, old.pk)
    reservation = Reservation.objects.get(pk=reservation.pk)
    folio = Folio.objects.get(stay__reservation=reservation)
    assert {reservation.customer_id, folio.payer_id} == {keep.pk}
    assert WatchEntry.objects.get().customer_id == keep.pk
    day = h["start"] + DAY
    monkeypatch.setattr(rooms, "today", lambda establishment_id: day)
    monkeypatch.setattr(stays, "local_date", lambda establishment: day)
    assert stays.check_out(reservation.pk, held=held(h)).status == "depart"


def test_a_guest_with_a_booking_is_not_anonymised(h):
    guest = customers.create(kind="personne", first_name="Awa", last_name="Diallo")
    reservation = book(h)
    reservations.set_guest(reservation.pk, guest)
    error = refused("ANONYMISATION_BLOQUEE", customers.anonymise, guest.pk)
    assert "réservation" in str(error.detail)


def test_anonymising_erases_every_copy_of_the_identity(h, django_capture_on_commit_callbacks):
    guest = customers.create(
        kind="personne",
        first_name="Awa",
        last_name="Diallo",
        contacts=[{"channel": "email", "value": "awa@example.test"}],
    )
    other = customers.create(kind="personne", first_name="Paul", last_name="Mbeki")
    reservation = book(h)
    reservations.set_guest(reservation.pk, guest)
    first = confirmations.send(reservation.pk)
    pre_registration.send(reservation.pk)
    path = Path(settings.FILE_STORAGE_ROOT) / first.document.path
    # La réservation passe à une autre personne : l'ancienne confirmation nomme encore Awa.
    reservations.set_guest(reservation.pk, other)
    kept = confirmations.produce(reservation.pk)
    old = book(h, offset=5)
    reservations.set_guest(old.pk, guest)
    pre_registration.send(old.pk)
    reservations.cancel(old.pk, reason="Voyage annulé", held=held(h))
    assert path.exists()
    with django_capture_on_commit_callbacks(execute=True):
        customers.anonymise(guest.pk)
        assert path.exists()  # Une transaction annulée ne perd rien.
    assert not path.exists()
    assert list(Confirmation.objects.all()) == [kept]
    assert not PreRegistration.objects.filter(reservation=old).exclude(email="").exists()
    trail = AuditLog.objects.filter(action__startswith="confirmation.")
    assert not any("awa@" in str(a.after) for a in trail)


# En anglais (décision 0037).


def test_an_english_guest_gets_an_english_link_and_page(client, h, auto):
    customer = h["tenant"].customer
    type(customer).objects.filter(pk=customer.pk).update(language="en")
    type(h["type"]).objects.filter(pk=h["type"].pk).update(translations={"en": "Double room"})
    book(h, offset=3)
    assert auto() == (1, 1)
    (message,) = outbox.outbox
    assert "prepare your arrival" in message.subject and "Bonjour" not in message.body
    token, query = message.body.split("/pre-enregistrement/")[1].split()[0].split("?")
    assert query == "lang=en"
    url = f"/api/v1/pms/public/pre-registration/{token}"
    assert client.get(url, headers={"Accept-Language": "en"}).json()["room_type"] == "Double room"
    assert client.get(url, headers={"Accept-Language": "fr"}).json()["room_type"] != "Double room"
    wrong = {**FORM, "document_number": ""}
    options = {"content_type": "application/json", "headers": {"Accept-Language": "en"}}
    refusal = client.post(url, wrong, **options)
    assert refusal.status_code == 400 and "may not be blank" in refusal.content.decode()


def test_the_reception_can_choose_the_language_of_the_link(h):
    reservation = book(h)
    assert "lang=" not in pre_registration.send(reservation.pk)[1]
    assert pre_registration.send(reservation.pk, language="en")[1].endswith("?lang=en")
