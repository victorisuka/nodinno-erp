"""Livres fermés d'une entité juridique, connus de tous les modules (décision 0070, K6).

La Comptabilité y dépose le dernier jour fermé ; le Socle et les modules le lisent sans rien
savoir d'elle. Sans Comptabilité, aucune date n'est posée et rien n'est refusé.
"""

from ..errors_identity import Refused
from ..models import LegalEntity


def closed_through(entity_id):
    return LegalEntity.objects.values_list("books_closed_through", flat=True).get(pk=entity_id)


def check(entity_id, day) -> None:
    """Refuse une pièce antidatée dans une période comptable fermée (RG-PRD-06)."""
    limit = closed_through(entity_id)
    if limit is not None and day <= limit:
        raise Refused(
            f"La comptabilité est fermée jusqu'au {limit:%d/%m/%Y} : choisissez une date après.",
            code="PERIODE_FERMEE",
        )


def set_closed_through(entity_id, day) -> None:
    """Réservé à la Comptabilité ; la version de l'entité ne change pas."""
    LegalEntity.objects.filter(pk=entity_id).update(books_closed_through=day)
