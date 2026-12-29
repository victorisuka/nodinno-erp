"""Questions d'accord posées par le PMS : pré-enregistrement et fiche à signer (5.2, 10.1).

Le PMS appelle ces deux sources sans connaître le CRM ; module inactif, elles se taisent.
"""

from apps.core.errors_identity import Refused
from apps.socle.models import Customer
from apps.socle.services import languages

from ..models import Decision, Method
from . import birthdays, consents, contacts, links, tastes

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


class Wishes:
    """Pré-enregistrement : le client choisit ses préférences et donne son anniversaire."""

    @staticmethod
    def questions(customer, establishment, language) -> dict | None:
        try:
            customer = tastes.subject(customer.pk)
        except Refused:
            return None
        if not links.collecting(customer, establishment):
            return None
        english = language == languages.ENGLISH
        return {
            # Rien de ce qui ne se demande pas : le client seul peut en parler (RG-PRE-02).
            "preferences": [
                {
                    "code": taste.code,
                    "family": taste.family,
                    "label": taste.label_en if english else taste.label,
                }
                for taste in tastes.catalogue().values()
                if taste.status == tastes.Status.ACTIVE and not taste.client_only
            ],
            "birthday": customer.kind == Customer.Kind.PERSON,
        }

    @classmethod
    def record(cls, customer, establishment, codes, birthday) -> None:
        """Une valeur retirée entre-temps est laissée de côté : la fiche part quand même."""
        asked = cls.questions(customer, establishment, languages.FRENCH)
        if asked is None:
            return
        offered = {row["code"] for row in asked["preferences"]}
        for code in sorted(offered & set(codes)):
            tastes.record(
                customer.pk,
                code,
                source=tastes.Source.ONLINE,
                establishment_id=establishment.pk,
            )
        if birthday and asked["birthday"]:
            birthdays.record(customer.pk, **birthday)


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
