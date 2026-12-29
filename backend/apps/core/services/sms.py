"""SMS : compter les parties, puis confier le texte au prestataire (EF-TRA-21).

Aucun prestataire n'est encore choisi : le canal reste fermé. En développement, une simulation
écrit le SMS dans le journal du serveur. Un vrai prestataire s'ajoute dans `PROVIDERS`.
"""

import logging
import unicodedata
from dataclasses import dataclass

from django.conf import settings

log = logging.getLogger(__name__)
# Alphabet de base de la norme GSM 03.38 ; les caractères étendus comptent double.
BASIC = set(
    "@£$¥èéùìòÇ\nØø\rÅåΔ_ΦΓΛΩΠΨΣΘΞÆæßÉ !\"#¤%&'()*+,-./0123456789:;<=>?"
    "¡ABCDEFGHIJKLMNOPQRSTUVWXYZÄÖÑÜ§¿abcdefghijklmnopqrstuvwxyzäöñüà"
)
EXTENDED = set("^{}\\[~]|€\f")
SIMULATION = "simulation"


@dataclass(frozen=True)
class Size:
    characters: int
    parts: int
    limit: int  # Caractères par partie, pour ce texte.
    culprits: str  # Lettres hors de l'alphabet de base : elles réduisent la limite.


def size(text) -> Size:
    culprits = "".join(sorted({c for c in text if c not in BASIC and c not in EXTENDED}))
    if culprits:
        # Codé en UTF-16 : un émoji compte pour deux.
        length, single, joined = len(text.encode("utf-16-le")) // 2, 70, 67
    else:
        length, single, joined = sum(2 if c in EXTENDED else 1 for c in text), 160, 153
    if length <= single:
        return Size(length, 1, single, culprits)
    return Size(length, -(-length // joined), joined, culprits)


def plain(text) -> str:
    """Le même texte dans l'alphabet de base : « Hôtel » s'écrit « Hotel ». Un nom ajouté à chaque
    SMS n'en double pas le prix."""

    def simpler(letter):
        base = unicodedata.normalize("NFKD", letter)[0]
        return letter if letter in BASIC or letter in EXTENDED or base not in BASIC else base

    return "".join(simpler(letter) for letter in text.replace("’", "'"))


@dataclass(frozen=True)
class Text:
    recipient: str
    sender: str
    text: str
    reference: str


def _simulate(message) -> None:
    log.info("SMS simulé de %s, %s partie(s).", message.sender, size(message.text).parts)
    if settings.DEBUG:
        print(f"[SMS simulé] {message.sender} → {message.recipient}\n{message.text}")  # noqa: T201


PROVIDERS = {SIMULATION: _simulate}


def ready() -> bool:
    """La simulation n'ouvre le canal qu'en développement : en service, elle perdrait tout."""
    if settings.SMS_PROVIDER == SIMULATION:
        return settings.DEBUG
    return settings.SMS_PROVIDER in PROVIDERS


def send(message, *, proof) -> None:
    """Lève les mêmes erreurs que `bulk_mail.send`."""
    if not proof:
        raise ValueError("Un message commercial porte la référence de son accord.")
    if not ready():
        raise RuntimeError("Aucun prestataire SMS.")
    PROVIDERS[settings.SMS_PROVIDER](message)


def answer(message) -> None:
    """Confirme un retrait demandé par SMS : ce n'est pas un message commercial (5.5)."""
    if ready():
        PROVIDERS[settings.SMS_PROVIDER](message)
