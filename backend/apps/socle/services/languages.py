"""Langue des documents remis aux clients : français ou anglais (décision 0036).

L'interface reste en français. Les deux textes s'écrivent côte à côte, là où ils servent :
`say(langue, "Départ", "Departure")`.
"""

FRENCH, ENGLISH = "fr", "en"
CHOICES = [FRENCH, ENGLISH]
MONTHS = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()


def code(value) -> str:
    """Une langue connue ; toute autre valeur donne le français. La fiche client acceptait un
    texte libre : « en-US », « English » et « Anglais » y sont compris."""
    return ENGLISH if (value or "").strip().lower().startswith(("en", "ang")) else FRENCH


def of(customer, establishment) -> str:
    """Langue du client ; à défaut, celle de l'établissement."""
    return code(customer.language or establishment.language)


def say(language, french, english):
    return english if language == ENGLISH else french


def day(value, language=FRENCH) -> str:
    """En anglais, le mois est écrit : 05/01 se lirait « 1er mai » aux États-Unis."""
    if language == ENGLISH:
        return f"{value.day} {MONTHS[value.month - 1]} {value.year}"
    return f"{value:%d/%m/%Y}"
