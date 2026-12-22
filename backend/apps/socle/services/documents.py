"""En-tête et modèle de document d'un établissement, pour les modules (section 8)."""

from apps.core.models import LegalEntity

from ..models import DocumentTemplate, Invoice
from . import invoices

CONFIRMATION = "confirmation"


def _latest(entity, doc_type, language):
    rows = DocumentTemplate.objects.filter(legal_entity=entity, doc_type=doc_type)
    for wanted in dict.fromkeys((language, "fr")):
        found = rows.filter(language=wanted).order_by("-version").first()
        if found:
            return found.content
    return None


def letterhead(establishment, doc_type, language="fr") -> dict:
    """Mentions légales de l'entité et modèle publié ; à défaut, la couleur et l'en-tête des
    factures, jamais leurs conditions, qui parlent d'une autre pièce."""
    entity = LegalEntity.objects.get(pk=establishment.legal_entity_id)
    template = _latest(entity, doc_type, language)
    if template is None:
        invoice = _latest(entity, Invoice.Kind.INVOICE, language) or {}
        template = {key: invoice[key] for key in ("header", "color") if invoice.get(key)}
    return {"legal": invoices._snapshot_entity(entity), "template": template}
