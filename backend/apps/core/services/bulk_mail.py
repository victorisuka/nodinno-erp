"""E-mails commerciaux : un serveur à part, et une preuve d'accord pour chaque message.

Ce composant ne connaît ni la campagne ni le client. Il refuse un message sans la référence de
l'accord qui l'autorise (spécifications du CRM, 13.1). Les confirmations de réservation passent par
`mail` : une campagne mal reçue ne doit pas les abîmer.
"""

import smtplib
from dataclasses import dataclass, field
from email.message import MIMEPart
from email.utils import formataddr

from django.conf import settings
from django.core.mail import EmailMultiAlternatives, get_connection

HEADER_LINE = 998  # RFC 5322, 2.1.1.


@dataclass(frozen=True)
class Envelope:
    recipient: str
    name: str  # L'établissement ou le groupe, jamais un prénom (RG-CAM-06).
    address: str
    subject: str
    text: str
    html: str
    reply_to: str = ""
    headers: dict = field(default_factory=dict)
    images: tuple = ()  # (identifiant, contenu JPEG)


class Refusal(Exception):
    """Ce message est refusé ; `lasting` : l'adresse ne recevra jamais."""

    def __init__(self, lasting):
        super().__init__("Message refusé.")
        self.lasting = lasting


class Outage(Exception):
    """Le serveur d'envoi ne répond pas : rien à reprocher à ce message."""


def ready() -> bool:
    """Un serveur est réglé pour les campagnes ; en développement, la console suffit."""
    return bool(settings.DEBUG or settings.CAMPAIGN_EMAIL["host"])


def _connection():
    if settings.DEBUG and not settings.CAMPAIGN_EMAIL["host"]:
        return get_connection()
    return get_connection(
        settings.CAMPAIGN_EMAIL_BACKEND, timeout=settings.EMAIL_TIMEOUT, **settings.CAMPAIGN_EMAIL
    )


class _Letter(EmailMultiAlternatives):
    """Un lien de désinscription dépasse une ligne ; replié, il serait codé et aucune messagerie ne
    le reconnaîtrait. Les en-têtes gardent donc leur longueur, dans la limite de la norme."""

    def message(self, **options):
        made = super().message(**options)
        made.policy = made.policy.clone(max_line_length=HEADER_LINE)
        return made


def built(envelope) -> EmailMultiAlternatives:
    message = _Letter(
        envelope.subject,
        envelope.text,
        formataddr((envelope.name, envelope.address)),
        [envelope.recipient],
        reply_to=[envelope.reply_to] if envelope.reply_to else None,
        headers=envelope.headers,
    )
    message.attach_alternative(envelope.html, "text/html")
    for name, content in envelope.images:
        part = MIMEPart()
        part.set_content(
            content,
            maintype="image",
            subtype="jpeg",
            disposition="inline",
            filename=f"{name}.jpg",
            cid=f"<{name}>",
        )
        message.attach(part)
    return message


def send(envelope, *, proof) -> None:
    if not proof:
        raise ValueError("Un message commercial porte la référence de son accord.")
    try:
        _connection().send_messages([built(envelope)])
    except (smtplib.SMTPRecipientsRefused, smtplib.SMTPResponseException) as error:
        code = _code(error)
        if isinstance(error, smtplib.SMTPAuthenticationError | smtplib.SMTPConnectError):
            raise Outage from None
        if code >= 500:
            # Seul un refus du destinataire condamne l'adresse, pas un refus du contenu.
            raise Refusal(isinstance(error, smtplib.SMTPRecipientsRefused)) from None
        raise TemporaryRefusal from None
    except smtplib.SMTPException, OSError:
        raise Outage from None


class TemporaryRefusal(Exception):
    """Boîte pleine, serveur occupé : on réessaie."""


def _code(error) -> int:
    if isinstance(error, smtplib.SMTPRecipientsRefused):
        return max((code for code, _ in error.recipients.values()), default=500)
    return error.smtp_code
