"""Fichiers chiffrés au repos (spécifications CORE, 13.2 ; Socle, décision A6).

Le contenu est chiffré avec la clé des secrets avant d'être écrit ; le chemin ne contient que
des identifiants. Un fichier se lit par l'API de l'objet auquel il est rattaché, avec sa
permission : aucun lien public permanent (RG-DOC-04).
"""

import hashlib
import uuid
from pathlib import Path

from django.conf import settings
from django.db import transaction

from ..context import current
from ..models import StoredFile
from . import mfa


def _root() -> Path:
    return Path(settings.FILE_STORAGE_ROOT)


def store(content: bytes, *, name: str, content_type: str) -> StoredFile:
    organisation_id = current().organisation_id
    relative = Path(str(organisation_id)) / f"{uuid.uuid4()}.bin"
    target = _root() / relative
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(mfa._fernet().encrypt(content))
    return StoredFile.objects.create(
        name=name,
        content_type=content_type,
        size=len(content),
        sha256=hashlib.sha256(content).hexdigest(),
        path=relative.as_posix(),
    )


def read(stored: StoredFile) -> bytes:
    """Contenu clair, vérifié contre son empreinte : un fichier altéré est refusé."""
    content = mfa._fernet().decrypt((_root() / stored.path).read_bytes())
    if hashlib.sha256(content).hexdigest() != stored.sha256:
        raise ValueError("Fichier altéré : empreinte différente.")
    return content


def remove(stored: StoredFile) -> None:
    """Efface la ligne, puis le contenu une fois la transaction validée. Irréversible."""
    target = _root() / stored.path
    stored.delete()
    transaction.on_commit(lambda: target.unlink(missing_ok=True))
