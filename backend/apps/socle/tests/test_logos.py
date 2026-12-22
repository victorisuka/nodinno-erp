"""Logo de l'établissement sur ses documents (décision 0044)."""

import io

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from PIL import Image

from apps.core.context import tenant_context
from apps.core.errors_identity import Refused
from apps.core.models import AuditLog, Establishment
from apps.core.services import files, logos
from apps.socle import pdf
from apps.socle.services import documents, invoices

from .test_invoices import admin, draft

pytestmark = pytest.mark.django_db


def picture(size=(300, 120), kind="PNG", mode="RGB"):
    output = io.BytesIO()
    Image.new(mode, size, "#c2410c").save(output, kind)
    return output.getvalue()


@pytest.fixture
def hotel(tenants):
    tenant = tenants[0]
    with tenant_context(organisation_id=tenant.organisation.id, user_id=tenant.user.id):
        yield tenant.establishment


def images(content: bytes) -> int:
    return content.count(b"/Subtype /Image")


def test_the_logo_is_redrawn_and_replaced(hotel):
    logos.save(hotel.pk, picture((3000, 3000), "JPEG") + b"<script>")
    hotel.refresh_from_db()
    first = hotel.logo
    stored = logos.read(first.pk)
    with Image.open(io.BytesIO(stored)) as image:
        assert (image.format, image.size) == ("PNG", (400, 400))
    assert b"script" not in stored
    logos.save(hotel.pk, picture(mode="RGBA"))
    hotel.refresh_from_db()
    assert hotel.logo_id != first.pk and files.read(first)  # Des factures le désignent.
    logos.remove(hotel.pk)
    hotel.refresh_from_db()
    assert hotel.logo_id is None
    assert AuditLog.objects.filter(action="establishment.logo").count() == 3


@pytest.mark.parametrize("mode, empty", [("RGB", "white"), ("RGBA", (0, 0, 0, 0))])
def test_empty_margins_are_cut(hotel, mode, empty):
    image = Image.new(mode, (300, 300), empty)
    image.paste("#c2410c", (100, 140, 200, 160))
    output = io.BytesIO()
    image.save(output, "PNG")
    logos.save(hotel.pk, output.getvalue())
    hotel.refresh_from_db()
    with Image.open(io.BytesIO(logos.read(hotel.logo_id))) as stored:
        assert stored.size == (100, 20)


def test_what_is_not_a_usable_picture_is_refused(hotel, monkeypatch):
    def refused(code, content):
        with pytest.raises(Refused) as error:
            logos.save(hotel.pk, content)
        assert error.value.detail.code == code

    refused("LOGO_INVALIDE", b"<svg onload='x'/>")
    refused("LOGO_INVALIDE", picture(kind="GIF"))
    refused("LOGO_INVALIDE", picture()[:60])  # Fichier coupé.
    refused("LOGO_TROP_LOURD", b"x" * (logos.MAX_BYTES + 1))
    monkeypatch.setattr("apps.core.services.images.MAX_PIXELS", 100)
    refused("LOGO_TROP_LOURD", picture())
    Establishment.objects.filter(pk=hotel.pk).update(status="ferme")
    refused("LOGO_TROP_LOURD", picture())
    monkeypatch.undo()
    refused("ETABLISSEMENT_FERME", picture())


def test_an_unreadable_logo_does_not_block_a_document(hotel):
    logos.save(hotel.pk, picture())
    hotel.refresh_from_db()
    (files._root() / hotel.logo.path).write_bytes(b"abime")
    assert documents.letterhead(hotel, documents.STATEMENT)["logo"] is None


def test_an_invoice_keeps_the_logo_of_its_issue(tenants):
    tenant = tenants[0]
    with tenant_context(organisation_id=tenant.organisation.id, user_id=tenant.user.id):
        before = invoices.issue(draft(tenant).pk, held=admin(tenant))
        logos.save(tenant.establishment.pk, picture())
        tenant.establishment.refresh_from_db()
        old = str(tenant.establishment.logo_id)
        during = invoices.issue(draft(tenant).pk, held=admin(tenant))
        logos.save(tenant.establishment.pk, picture((90, 200)))
        assert during.legal_snapshot["logo_id"] == old
        assert images(files.read(invoices.render_pdf(during.pk).pdf)) == 1
        assert "logo_id" not in before.legal_snapshot
        assert images(files.read(invoices.render_pdf(before.pk).pdf)) == 0


@pytest.mark.parametrize("size", [(800, 60), (60, 800), (1, 1)])
def test_any_shape_fits_in_its_frame(size):
    image = pdf.picture(picture(size), 100, 40)
    assert image.drawWidth <= 100.01 and image.drawHeight <= 40.01


def test_api_logo(client, tenants):
    tenant = tenants[0]
    client.force_login(tenant.user)
    headers = {"X-Organisation-Id": str(tenant.organisation.id)}
    url = f"/api/v1/establishments/{tenant.establishment.pk}/logo"
    assert client.get(url, headers=headers).status_code == 204
    upload = SimpleUploadedFile("logo.png", picture(), content_type="image/png")
    made = client.post(url, {"file": upload}, headers=headers)
    assert made.status_code == 200 and made.json()["logo_id"], made.content
    shown = client.get(url, headers=headers)
    assert shown["Content-Type"] == "image/png" and shown.content.startswith(b"\x89PNG")
    assert client.delete(url, headers=headers).json()["logo_id"] is None
