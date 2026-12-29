"""SMS d'un établissement : son nom, son numéro pour STOP, le prix, et le texte exact (7.4)."""

import re
from collections import Counter
from decimal import Decimal

from apps.core.errors_identity import Refused
from apps.core.services import parameters, sms
from apps.socle.models import Customer
from apps.socle.services import history, languages
from apps.socle.services.languages import say

SENDER, STOP_NUMBER, PRICE = "crm.sms_sender", "crm.sms_stop_number", "crm.sms_price"
# Un nom d'expéditeur : onze lettres ou chiffres au plus, sans accent (norme GSM 03.40).
NAME = re.compile(r"(?=.*[A-Za-z])[A-Za-z0-9 ]{3,11}")
# De quoi compter un lien avant qu'il n'existe : un jeton fait 43 caractères.
FAKE = "x" * 43


def sender(establishment_id) -> str:
    return parameters.get(SENDER, establishment_id).strip()


def ready(establishment_id) -> str:
    """Le nom d'expéditeur, prêt à servir ; sinon, la raison."""
    if not sms.ready():
        raise Refused(
            "Les SMS ne sont pas ouverts : aucun prestataire n'est encore réglé.", code="SMS_FERME"
        )
    name = sender(establishment_id)
    if not NAME.fullmatch(name):
        raise Refused(
            "Réglez d'abord le nom d'expéditeur des SMS : 3 à 11 lettres ou chiffres, sans accent.",
            code="EXPEDITEUR_NON_VERIFIE",
        )
    return name


def stop(establishment_id, language, url) -> str:
    """STOP par réponse si un numéro la reçoit ; sinon, le lien personnel."""
    number = parameters.get(STOP_NUMBER, establishment_id).strip()
    if number:
        return say(language, f"STOP au {number}", f"STOP to {number}")
    return f"STOP : {url}" if language == languages.FRENCH else f"STOP: {url}"


def price(establishment_id) -> Decimal | None:
    """Zéro : prix inconnu. Un coût ne s'invente pas."""
    return parameters.get(PRICE, establishment_id) or None


def cost(parts, unit) -> dict:
    return {
        "cost": str(unit * parts) if unit else None,
        "currency": history.base_currency() if unit else "",
    }


def estimate(customer_ids, establishment, written) -> dict:
    """SMS facturés pour ces personnes, et le cas le plus long. `written(langue, prénom)` : le texte
    tel qu'il partirait ; seul le prénom change la longueur d'une personne à l'autre."""
    seen, total, worst = Counter(), 0, None
    rows = Customer.objects.filter(pk__in=customer_ids).only("first_name", "language")
    for customer in rows.iterator(chunk_size=2000):
        seen[(languages.of(customer, establishment), customer.first_name)] += 1
    for (language, first_name), people in seen.items():
        text = written(language, first_name)
        found = sms.size(text)
        total += found.parts * people
        if worst is None or (found.parts, found.characters) > (worst[0].parts, worst[0].characters):
            worst = found, text
    unit = price(establishment.pk)
    return {
        "parts": total,
        "longest": worst[0].parts if worst else 0,
        "culprits": worst[0].culprits if worst else "",
        "example": worst[1] if worst else "",
        **cost(total, unit),
        "price": str(unit) if unit else None,
    }
