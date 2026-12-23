"""Contrats et attestations d'un fournisseur, avec leur date d'expiration (3.1)."""

import datetime

from django.db import transaction
from django.utils import timezone

from apps.core.errors_identity import Refused
from apps.core.services import audit, files, images, notifications

from ..models import Supplier, SupplierDocument
from . import common

MAX_BYTES = 5 * 1024 * 1024
WARN_DAYS = 30


def checked(content) -> tuple[bytes, str, str]:
    """Pièce venue de l'extérieur : (contenu sûr, type, extension)."""
    if len(content) > MAX_BYTES:
        raise Refused("Le document ne dépasse pas 5 Mo.", code="DOCUMENT_TROP_LOURD")
    if content.startswith(b"%PDF-"):
        return content, "application/pdf", "pdf"
    try:  # Une photo est redessinée : ni métadonnées, ni contenu caché.
        image = images.clean(content, size=(2400, 2400), kind="JPEG", code="DOCUMENT")
    except Refused as error:
        if error.detail.code == "DOCUMENT_TROP_LOURD":
            raise
        raise Refused(
            "Choisissez un fichier PDF ou une photo JPEG ou PNG.", code="DOCUMENT_INVALIDE"
        ) from error
    return image, "image/jpeg", "jpg"


def add(supplier_id, *, name, content, expires_on=None) -> SupplierDocument:
    name = name.strip()
    if not name:
        raise Refused("Donnez un nom au document.", code="NOM_OBLIGATOIRE")
    body, content_type, extension = checked(content)
    with transaction.atomic():
        supplier = common.locked(Supplier, supplier_id)
        stored = files.store(body, name=f"{name}.{extension}", content_type=content_type)
        row = SupplierDocument.objects.create(
            supplier=supplier, name=name, file=stored, expires_on=expires_on
        )
        audit.record("supplier.add_document", supplier, after={"name": name})
        common.changed()
    return row


def remove(document_id) -> None:
    with transaction.atomic():
        row = SupplierDocument.objects.select_related("supplier", "file").get(pk=document_id)
        audit.record("supplier.remove_document", row.supplier, before={"name": row.name})
        stored = row.file
        row.delete()
        files.remove(stored)
        common.changed()


def remind(today=None) -> int:
    """Une fois par document, un mois avant son expiration."""
    today = today or timezone.localdate()
    due = SupplierDocument.objects.filter(
        reminded_on=None,
        expires_on__lte=today + datetime.timedelta(days=WARN_DAYS),
        supplier__status__in=(Supplier.Status.ACTIVE, Supplier.Status.BLOCKED),
    ).select_related("supplier")
    count = 0
    for row in due:
        told = set()
        for establishment_id in row.supplier.places.values_list("establishment_id", flat=True):
            for member in notifications.holders("supplier.edit", establishment_id):
                if member.pk not in told:
                    told.add(member.pk)
                    notifications.notify(
                        member.pk,
                        "supplier.document_expiring",
                        name=row.supplier.name,
                        document=row.name,
                        date=row.expires_on.isoformat(),
                    )
        row.reminded_on = today
        row.save()
        count += 1
    return count
