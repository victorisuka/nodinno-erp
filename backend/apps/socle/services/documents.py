"""En-tête et modèle de document d'un établissement, pour les modules (section 8)."""

from apps.core.models import LegalEntity
from apps.core.services import logos

from ..models import DocumentTemplate, Invoice
from . import invoices

CONFIRMATION = "confirmation"
REMINDER = "relance"
REGISTRATION = "fiche_enregistrement"
STATEMENT = "releve"
GIFT_CARD = "bon_cadeau"
PURCHASE_ORDER = "bon_commande"
EVENT_QUOTE = "devis"  # Le contrat d'un événement suit le même modèle.
GOODS_RECEIPT = "bon_reception"  # Document interne, comme le rapport de caisse.
SUPPLIER_RETURN = "bon_retour"  # Interne aussi : aucun prix n'y figure.
CASH_REPORT = "rapport_caisse"  # Document interne : pas de modèle, seulement la couleur.
MODULE_TYPES = [
    (CONFIRMATION, "Confirmation de réservation"),
    (REMINDER, "Relance"),
    (REGISTRATION, "Fiche d'enregistrement"),
    (STATEMENT, "Relevé de compte"),
    (GIFT_CARD, "Bon cadeau"),
    (PURCHASE_ORDER, "Bon de commande"),
    (EVENT_QUOTE, "Devis et contrat d'événement"),
]


def _latest(entity, doc_type, language):
    rows = DocumentTemplate.objects.filter(legal_entity=entity, doc_type=doc_type)
    for wanted in dict.fromkeys((language, "fr")):
        found = rows.filter(language=wanted).order_by("-version").first()
        if found:
            return found.content
    return None


def letterhead(establishment, doc_type, language="fr", *, fallback=("header", "color")) -> dict:
    """Mentions légales de l'entité, logo et modèle publié ; à défaut, seulement ces champs du
    modèle des factures, jamais leurs conditions, qui parlent d'une autre pièce."""
    entity = LegalEntity.objects.get(pk=establishment.legal_entity_id)
    template = _latest(entity, doc_type, language)
    if template is None:
        invoice = _latest(entity, Invoice.Kind.INVOICE, language) or {}
        template = {key: invoice[key] for key in fallback if invoice.get(key)}
    return {
        "legal": invoices._snapshot_entity(entity),
        "template": template,
        "logo": logos.read(establishment.logo_id),
    }
