"""Pièces reçues d'un utilisateur, communes aux modules : PDF ou photo, 5 Mo au plus."""

from ..errors_identity import Refused
from . import images

MAX_BYTES = 5 * 1024 * 1024
EXTENSIONS = {"application/pdf": ".pdf", "image/jpeg": ".jpg"}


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
