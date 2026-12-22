"""Logo d'un établissement, imprimé sur ses documents (décision 0044)."""

import io
import logging

from cryptography.fernet import InvalidToken
from django.db import transaction
from PIL import Image, ImageChops, ImageOps, UnidentifiedImageError

from ..errors_identity import Refused
from ..models import Establishment, StoredFile
from . import audit, files

logger = logging.getLogger(__name__)
MAX_BYTES = 2 * 1024 * 1024
MAX_PIXELS = 25_000_000  # Une petite image très compressée pourrait sinon remplir la mémoire.
STORED_SIZE = (800, 400)  # Net à l'impression, sans alourdir chaque PDF.


def _trim(image):
    """Sans ses marges transparentes ou blanches, qui feraient paraître le logo petit et décalé."""
    if image.mode == "RGBA":
        box = image.getchannel("A").getbbox()
    else:
        gap = ImageChops.difference(image, Image.new("RGB", image.size, "white")).convert("L")
        box = gap.point(lambda value: 255 if value > 12 else 0).getbbox()
    return image.crop(box) if box else image


def _clean(content: bytes) -> bytes:
    """Image redessinée en PNG : ni métadonnées, ni contenu caché du fichier d'origine."""
    if len(content) > MAX_BYTES:
        raise Refused("Le logo ne dépasse pas 2 Mo.", code="LOGO_TROP_LOURD")
    try:
        with Image.open(io.BytesIO(content), formats=["PNG", "JPEG"]) as image:
            if image.width * image.height > MAX_PIXELS:
                raise Refused("Cette image est trop grande.", code="LOGO_TROP_LOURD")
            image = ImageOps.exif_transpose(image)
            clear = "A" in image.getbands() or "transparency" in image.info
            image = image.convert("RGBA" if clear else "RGB")
            image = _trim(image)
            image.thumbnail(STORED_SIZE)
            image.info.clear()
            output = io.BytesIO()
            image.save(output, "PNG", optimize=True)
    except (UnidentifiedImageError, OSError, SyntaxError, ValueError) as error:
        raise Refused("Choisissez une image PNG ou JPEG.", code="LOGO_INVALIDE") from error
    return output.getvalue()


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
    image = _clean(content)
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
