"""Fiche d'enregistrement à signer (7.1)."""

import datetime

import pytest

from apps.core.context import tenant_context
from apps.core.models import AuditLog, Role, StoredFile
from apps.core.services import rights
from apps.pms import pdf
from apps.pms.services import registration, reservations, stays
from apps.socle.services import customers, documents

from .test_guests import receptionist
from .test_health import headers
from .test_reservations import book, held, prepare, refused

pytestmark = pytest.mark.django_db
NUMBER = "OP-7788"


@pytest.fixture
def alpha(tenants):
    tenant = tenants[0]
    with tenant_context(organisation_id=tenant.organisation.id, user_id=tenant.user.id):
        customers.update_sensitive(
            tenant.customer.pk,
            birth_date=datetime.date(1985, 3, 9),
            nationality="cd",
            documents=[{"doc_type": "passeport", "number": NUMBER, "country": "cd"}],
        )
        yield tenant


@pytest.fixture
def h(alpha):
    return prepare(alpha, room_count=2)


def said(reservation, sensitive=True):
    reservation.refresh_from_db()
    return registration.content_of(reservation, sensitive=sensitive)


def test_the_card_gathers_what_is_known(h):
    reservation = book(h, offset=0, nights=2, adults=2)
    content = said(reservation)
    assert content["stay"]["nights"] == 2 and content["stay"]["room"] == ""
    assert content["guest"]["birth_date"] == "09/03/1985"
    assert content["guest"]["nationality"] == "CD"
    assert content["guest"]["document"]["type"] == "Passeport"
    assert content["guest"]["document"]["number"] == NUMBER
    assert content["companions"] == [] and content["blank_companions"] == 1
    assert "price" not in str(content) and str(reservation.total) not in str(content)


def test_after_arrival_the_room_and_the_companions_are_named(h):
    other = customers.create(kind="personne", last_name="Mbuyi", first_name="Aline", force=True)
    reservation = book(h, offset=0, adults=2)
    stays.check_in(reservation.pk, room_id=h["rooms"][0].pk, occupant_ids=[other.pk])
    content = said(type(reservation).objects.get(pk=reservation.pk))
    assert content["stay"]["room"] == "101" and content["stay"]["arrival_time"]
    assert [p["last_name"] for p in content["companions"]] == ["Mbuyi"]
    assert content["blank_companions"] == 0


def test_an_expired_document_is_not_printed(h):
    yesterday = datetime.date.today() - datetime.timedelta(days=2)
    customers.update_sensitive(
        h["tenant"].customer.pk,
        documents=[{"doc_type": "cni", "number": "X1", "valid_until": yesterday}],
    )
    assert said(book(h))["guest"]["document"] == {}


def test_a_company_or_the_walk_in_customer_names_nobody(h):
    company = customers.create(kind="societe", company_name="Kivu Mines", force=True)
    walk_in = customers.walk_in(h["eid"])
    reservation = book(h)
    for customer, name in ((company, "Kivu Mines"), (walk_in, "")):
        type(reservation).objects.filter(pk=reservation.pk).update(customer=customer)
        guest = said(type(reservation).objects.get(pk=reservation.pk))["guest"]
        assert guest == {"company": name, "document": {}}


def test_printing_is_logged_and_nothing_is_kept(h):
    files = StoredFile.objects.count()
    name, content = registration.produce(book(h).pk, sensitive=True)
    assert name.startswith("fiche-") and content.startswith(b"%PDF")
    assert StoredFile.objects.count() == files
    log = AuditLog.objects.get(action="registration_card.print")
    assert log.after == {"identity": True}
    assert AuditLog.objects.filter(action="customer.sensitive_view").exists()
    assert not AuditLog.objects.filter(after__icontains=NUMBER).exists()


def test_a_cancelled_reservation_has_no_card(h):
    reservation = book(h)
    reservations.cancel(reservation.pk, reason="Essai", held=held(h))
    refused("FICHE_IMPOSSIBLE", registration.produce, reservation.pk, sensitive=True)


def test_typed_text_is_never_read_as_markup(h):
    customers.create(kind="personne", last_name="<b", force=True)
    content = said(book(h))
    content["guest"]["last_name"] = content["guest"]["address"] = '<img src="x"/> & <b'
    letterhead = documents.letterhead(h["tenant"].establishment, documents.REGISTRATION)
    letterhead["template"] = {"conditions": "a < b\n" * 200, "footer": "<i", "header": "&"}
    assert pdf.render_registration(content, letterhead).startswith(b"%PDF")


def test_api_leaves_the_identity_blank_without_the_right(client, h):
    client.force_login(h["tenant"].user)
    options = {"headers": headers(h), "content_type": "application/json"}
    path = f"/api/v1/pms/reservations/{book(h).pk}/registration-card"
    reply = client.post(path, {}, **options)
    assert reply["Content-Type"] == "application/pdf" and reply["Cache-Control"] == "no-store"
    client.force_login(receptionist().user)
    role = Role.objects.get(code="receptionniste")
    role.permissions.filter(code="customer.sensitive").delete()
    rights.invalidate()
    assert client.post(path, {}, **options).status_code == 200
    logs = AuditLog.objects.filter(action="registration_card.print").order_by("created_at")
    assert [log.after["identity"] for log in logs] == [True, False]
    role.permissions.filter(code="stay.check_in").delete()
    rights.invalidate()
    assert client.post(path, {}, **options).status_code == 403
