"""Logo d'un établissement, imprimé sur ses documents (décision 0044)."""

import logging

from cryptography.fernet import InvalidToken
from django.db import transaction

from ..errors_identity import Refused
from ..models import Establishment, StoredFile
from . import audit, files, images

logger = logging.getLogger(__name__)
MAX_BYTES = images.MAX_BYTES
STORED_SIZE = (800, 400)  # Net à l'impression, sans alourdir chaque PDF.


def _change(establishment_id, stored) -> Establishment:
    establishment = Establishment.objects.select_for_update().get(pk=establishment_id)
    if establishment.status == Establishment.Status.CLOSED:
        raise Refused("Un établissement fermé ne se modifie plus.", code="ETABLISSEMENT_FERME")
    before = str(establishment.logo_id) if establishment.logo_id else None
    # L'ancien fichier reste : des factures émises le désignent.
    establishment.logo = stored
    establishment.save(update_fields=["logo", "updated_at"])
    audit.record(
        "establishment.logo",
        establishment,
        before={"logo": before},
        after={"logo": str(stored.pk) if stored else None},
    )
    return establishment


def save(establishment_id, content: bytes) -> Establishment:
    image = images.clean(content, size=STORED_SIZE, trim=True, label="Le logo", code="LOGO")
    with transaction.atomic():
        return _change(
            establishment_id, files.store(image, name="logo.png", content_type="image/png")
        )


def remove(establishment_id) -> Establishment:
    with transaction.atomic():
        return _change(establishment_id, None)


def read(logo_id) -> bytes | None:
    """Un logo illisible n'empêche jamais de produire une facture : le document sort sans lui."""
    stored = StoredFile.objects.filter(pk=logo_id).first() if logo_id else None
    if stored is None:
        return None
    try:
        return files.read(stored)
    except OSError, ValueError, InvalidToken:
        logger.exception("Logo illisible : %s", stored.pk)
        return None
