"""E-mails transactionnels, mis en file une fois la transaction validée."""

from functools import partial

from django.conf import settings
from django.core.mail import EmailMessage
from django.db import transaction

from ..tasks import send_email


def _queue(recipient: str, subject: str, body: str, html: str = "") -> None:
    more = {"html": html} if html else {}
    transaction.on_commit(partial(send_email.delay, recipient, subject, body, **more))


def invitation(user, organisation, token: str) -> None:
    _queue(
        user.email,
        f"Invitation à rejoindre {organisation.name}",
        f"Vous êtes invité à rejoindre {organisation.name} sur Nodinno ERP.\n"
        f"Ce lien est valable 72 heures :\n{settings.FRONTEND_URL}/invitation/{token}\n",
    )


def password_reset(user, token: str) -> None:
    _queue(
        user.email,
        "Réinitialisation de votre mot de passe",
        f"Ce lien est valable 30 minutes :\n{settings.FRONTEND_URL}/reinitialisation/{token}\n"
        "Si vous n'avez rien demandé, ignorez ce message.\n",
    )


def password_changed(user) -> None:
    if user.email:
        _queue(
            user.email,
            "Votre mot de passe a été modifié",
            "Si vous n'êtes pas à l'origine de ce changement, prévenez votre administrateur.\n",
        )


def message(recipient: str, subject: str, body: str, html: str = "") -> None:
    """E-mail d'un module, envoyé seulement si la transaction est validée."""
    _queue(recipient, subject, body, html)


def deliver(recipient: str, subject: str, body: str, *, attachments=()) -> None:
    """Envoi immédiat, avec pièces jointes (nom, contenu, type) ; lève l'erreur du serveur.

    Pour une tâche qui suit elle-même ses échecs : le contenu ne passe pas par la file.
    """
    EmailMessage(subject, body, None, [recipient], attachments=list(attachments)).send()
