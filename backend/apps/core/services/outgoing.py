"""E-mails suivis des modules : essai immédiat, reprises espacées, puis échec signalé.

Un modèle suivi porte `email`, `status`, `attempts`, `next_attempt_at` et `sent_at`. Les états
sont les mêmes partout : en_attente, envoye, echec.
"""

import datetime
import logging

from django.db import transaction
from django.utils import timezone

from . import mail

logger = logging.getLogger(__name__)
PENDING, SENT, FAILED = "en_attente", "envoye", "echec"
# Délais entre deux essais : près d'une journée, le temps d'une panne de réseau.
DELAYS = [datetime.timedelta(minutes=m) for m in (1, 5, 15, 60, 240, 960)]


def queue(row, recipient) -> None:
    """Met la ligne à l'envoi, sans l'enregistrer."""
    row.email, row.status, row.attempts = recipient, PENDING, 0
    row.next_attempt_at = timezone.now()


def deliver(model, compose, finished) -> int:
    """Envoie les lignes dues de l'organisation du contexte ; un échec n'arrête pas les autres.

    `compose(ligne)` renvoie (sujet, texte, pièces jointes), ou None si le message n'a plus lieu
    d'être : il est alors abandonné. `finished(ligne)` est appelée à la réussite ou à l'abandon.
    """
    sent = 0
    due = model.objects.filter(status=PENDING, next_attempt_at__lte=timezone.now())
    for pk in list(due.values_list("pk", flat=True)[:50]):
        with transaction.atomic():
            # Une autre tâche l'envoie déjà : on passe.
            row = (
                model.objects.select_for_update(skip_locked=True)
                .filter(pk=pk, status=PENDING)
                .first()
            )
            if row is None:
                continue
            message = compose(row)
            if message is None:
                row.status, row.next_attempt_at = FAILED, None
                row.save()
                finished(row)
                continue
            subject, body, attachments = message
            row.attempts += 1
            try:
                mail.deliver(row.email, subject, body, attachments=attachments)
            except Exception:  # noqa: BLE001 (réseau, serveur, adresse refusée : tout se rejoue)
                logger.warning("%s %s non envoyé (essai %s)", model.__name__, pk, row.attempts)
                if row.attempts <= len(DELAYS):
                    row.next_attempt_at = timezone.now() + DELAYS[row.attempts - 1]
                else:
                    row.status, row.next_attempt_at = FAILED, None
            else:
                row.status, row.sent_at, row.next_attempt_at = SENT, timezone.now(), None
                sent += 1
            row.save()
            if row.status != PENDING:
                finished(row)
    return sent
