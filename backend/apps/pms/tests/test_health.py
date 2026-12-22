"""Consignes de santé : détail réservé et journalisé, consigne pratique visible (EF-PMS-37)."""

import pytest
from django.db import connection

from apps.core.context import tenant_context
from apps.core.models import AuditLog
from apps.pms.models import HealthNote, HousekeepingTask
from apps.pms.services import confirmations, health, housekeeping, reservations, stays
from apps.socle.services import customers

from .test_guests import headers, identify
from .test_housekeeping import maid
from .test_reservations import book, held, prepare, refused

pytestmark = pytest.mark.django_db
SECRET = "Allergie sévère aux plumes"
CARE = "Literie sans plumes"


@pytest.fixture
def alpha(tenants):
    tenant = tenants[0]
    with tenant_context(organisation_id=tenant.organisation.id, user_id=tenant.user.id):
        yield tenant


@pytest.fixture
def h(alpha):
    return prepare(alpha, room_count=2)


def note(h, customer=None, **options):
    options = {"detail": SECRET, "instruction": CARE, "consent": True, **options}
    return health.add((customer or h["tenant"].customer).pk, **options)


def person(first_name="Awa"):
    return customers.create(kind="personne", first_name=first_name, last_name="Diallo")


def test_the_detail_is_encrypted_and_every_reading_is_logged(h):
    row = note(h)
    with connection.cursor() as cursor:
        cursor.execute("SELECT detail_encrypted FROM pms_healthnote")
        assert "plumes" not in cursor.fetchone()[0]
    assert not AuditLog.objects.filter(action="health_note.view").exists()
    assert health.reveal(row.pk) == SECRET
    assert AuditLog.objects.filter(action="health_note.view").count() == 1
    health.remove(row.pk)
    assert not HealthNote.objects.exists()
    trail = AuditLog.objects.filter(action__startswith="health_note.")
    assert trail.count() == 3
    assert not any("plumes" in str(a.before) + str(a.after) for a in trail)


def test_a_note_needs_a_person_who_agreed(h):
    refused("ACCORD_OBLIGATOIRE", note, h, consent=False)
    refused("DETAIL_OBLIGATOIRE", note, h, detail="  ")
    company = customers.create(kind="societe", company_name="Mines SARL")
    refused("CLIENT_NON_ADMIS", note, h, company)


def test_the_staff_see_what_to_do_but_not_why(h, client):
    note(h)
    reservation = book(h, offset=0, guest_requests="Étage élevé")
    identify(h)
    stays.check_in(reservation.pk, room_id=h["rooms"][0].pk)
    row = next(r for r in housekeeping.board(h["eid"])["rooms"] if r["room"] == h["rooms"][0])
    assert row["requests"] == f"Étage élevé\n{CARE}"
    housekeeping.plan(h["eid"])
    worker = maid()
    HousekeepingTask.objects.update(assignee=worker)
    client.force_login(worker.user)
    seen = client.get("/api/v1/pms/housekeeping/my-tasks", headers=headers(h))
    assert seen.status_code == 200 and CARE in seen.content.decode()
    assert "Allergie" not in seen.content.decode() and "ALPHA" not in seen.content.decode()
    path = f"/api/v1/pms/reservations/{reservation.pk}/health-notes"
    assert client.get(path, headers=headers(h)).status_code == 403


def test_the_notes_of_every_occupant_count_once(h):
    guest = person()
    note(h)
    note(h, guest)
    note(h, guest, instruction="")
    reservation = book(h, offset=0)
    assert health.instructions([reservation])[reservation.pk] == [CARE]
    assert health.of_reservation(reservation).count() == 1  # L'occupant n'est pas encore nommé.
    identify(h)
    customers.update_sensitive(guest.pk, documents=[{"doc_type": "cni", "number": "B-2"}])
    stays.check_in(reservation.pk, room_id=h["rooms"][0].pk, occupant_ids=[guest.pk])
    assert health.instructions([reservation])[reservation.pk] == [CARE]
    assert health.of_reservation(reservation).count() == 3


def test_the_confirmation_says_nothing_about_health(h):
    note(h)
    content = str(confirmations.produce(book(h).pk).content)
    assert CARE not in content and SECRET not in content


def test_the_note_follows_a_merge_and_dies_with_the_identity(h):
    old, keep = person(), person("Awa Marie")
    note(h, old)
    customers.merge(keep.pk, old.pk)
    assert HealthNote.objects.get().customer_id == keep.pk
    reservation = book(h, guest_requests="Sans arachide")
    reservations.set_guest(reservation.pk, keep)
    reservations.cancel(reservation.pk, reason="Voyage annulé", held=held(h))
    customers.anonymise(keep.pk)
    reservation.refresh_from_db()
    assert not HealthNote.objects.exists() and reservation.guest_requests == ""


def test_api(client, h):
    client.force_login(h["tenant"].user)
    options = {"headers": headers(h), "content_type": "application/json"}
    base = "/api/v1/pms"
    path = f"{base}/customers/{h['tenant'].customer.pk}/health-notes"
    assert client.post(path, {"detail": SECRET}, **options).json()["code"] == "ACCORD_OBLIGATOIRE"
    body = {"detail": SECRET, "instruction": CARE, "consent": True}
    made = client.post(path, body, **options)
    assert made.status_code == 201 and "Allergie" not in made.content.decode()
    reservation = book(h)
    shown = client.get(f"{base}/reservations/{reservation.pk}", **options).json()
    assert shown["care_instructions"] == [CARE]
    for listed in (path, f"{base}/reservations/{reservation.pk}/health-notes"):
        reply = client.get(listed, **options)
        assert reply.json()[0]["instruction"] == CARE and "Allergie" not in reply.content.decode()
    one = f"{base}/health-notes/{made.json()['id']}"
    told = client.post(f"{one}/reveal", {}, **options)
    assert told.json() == {"detail": SECRET} and told["Cache-Control"] == "no-store"
    assert client.delete(one, **options).status_code == 204
