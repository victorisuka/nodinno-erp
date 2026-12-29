"""Questions d'accord posées par le PMS : pré-enregistrement et fiche à signer (5.2, 10.1).

Le PMS appelle ces deux sources sans connaître le CRM ; module inactif, elles se taisent.
"""

from apps.core.errors_identity import Refused
from apps.socle.services import languages

from ..models import Decision, Method
from . import consents, contacts, links

PURPOSES = {
    "offres": ("Offres et nouveautés", "Offers and news"),
    "anniversaire": ("Anniversaire", "Birthday"),
    "satisfaction": ("Questionnaire de satisfaction", "Satisfaction survey"),
}
CHANNELS = {
    "email": ("E-mail", "Email"),
    "sms": ("SMS", "SMS"),
    "messagerie": ("Messagerie", "Messaging"),
    "appel": ("Appel", "Call"),
}


def _asked(customer, establishment, language, hide) -> list[dict]:
    try:
        customer = contacts.reachable(customer.pk)
    except Refused:
        return []
    if not links.collecting(customer, establishment):
        return []
    return consents.questions(customer, establishment, language, hide=hide)


class Online:
    """Pré-enregistrement : le client répond lui-même, contacts masqués."""

    HIDE = (Decision.GRANTED, consents.OPPOSED)

    @classmethod
    def questions(cls, customer, establishment, language) -> list[dict]:
        rows = _asked(customer, establishment, language, cls.HIDE)
        for row in rows:
            for choice in row["choices"]:
                choice["label"] = contacts.masked(choice.pop("value"))
                del choice["state"]
        return rows

    @classmethod
    def record(cls, customer, establishment, answers) -> None:
        """Une réponse dont le texte ou le contact a changé entre-temps est laissée de côté : la
        fiche du client part quand même, et l'absence d'accord vaut refus."""
        allowed = {
            (row["text_id"], choice["contact_id"], choice["channel"])
            for language in languages.CHOICES
            for row in _asked(customer, establishment, language, cls.HIDE)
            for choice in row["choices"]
        }
        kept = [a for a in answers if (a["text_id"], a["contact_id"], a["channel"]) in allowed]
        if kept:
            consents.record(
                customer.pk,
                establishment_id=establishment.pk,
                answers=kept,
                method=Method.ONLINE,
            )


def printed(customer, establishment) -> list[dict]:
    """Cases de la fiche d'enregistrement, toujours vides, avec le texte publié."""
    language = languages.of(customer, establishment)
    english = language == languages.ENGLISH
    rows = _asked(customer, establishment, language, (Decision.GRANTED, consents.OPPOSED))
    return [
        {
            "title": PURPOSES[row["purpose"]][english],
            "body": row["body"],
            "choices": [
                f"{CHANNELS[choice['channel']][english]} {choice['value']}"
                for choice in row["choices"]
            ],
        }
        for row in rows
    ]
