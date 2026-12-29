from celery import Task, shared_task
from django.core.mail import send_mail

from .context import tenant_context


class TenantTask(Task):
    """Base des tâches d'une organisation (RG-TEN-03).

    Usage : `@shared_task(base=TenantTask)`, puis `.delay(organisation_id=..., ...)`.
    """

    # Sans cela, `.delay()` refuse l'argument organisation_id, absent de la signature des tâches.
    typing = False

    def __call__(self, *args, organisation_id=None, **kwargs):
        if not organisation_id:
            raise ValueError("Tâche sans organisation.")
        with tenant_context(organisation_id=organisation_id):
            return super().__call__(*args, **kwargs)


# Tâche plateforme : ne lit aucune donnée cliente, le message est déjà composé.
@shared_task(autoretry_for=(OSError,), retry_backoff=True, max_retries=5)
def send_email(recipient: str, subject: str, body: str, html: str = "") -> None:
    send_mail(subject, body, None, [recipient], html_message=html or None)


@shared_task(base=TenantTask)
def dispatch_events() -> int:
    from .services import events

    return events.dispatch()


@shared_task(base=TenantTask)
def deliver_events() -> int:
    """Livre les événements métier dus aux lecteurs abonnés (Socle, 11.3)."""
    from .services import domain_events

    return domain_events.deliver()


# Tâche plateforme : relance la diffusion là où un worker arrêté a laissé des événements.
@shared_task
def redispatch_pending() -> int:
    from .context import platform_context
    from .models import Organisation

    with platform_context(None):
        organisation_ids = list(Organisation.objects.values_list("id", flat=True))
    for organisation_id in organisation_ids:
        dispatch_events.delay(organisation_id=str(organisation_id))
        # Et les événements métier dont la livraison est due (rejeu jusqu'à accusé).
        deliver_events.delay(organisation_id=str(organisation_id))
    return len(organisation_ids)


# Tâche plateforme : rappelle les approbations sans réponse, organisation par organisation.
@shared_task
def remind_approvals() -> int:
    from .context import platform_context, tenant_context
    from .models import Organisation
    from .services import approvals

    with platform_context(None):
        organisation_ids = list(Organisation.objects.values_list("id", flat=True))
    count = 0
    for organisation_id in organisation_ids:
        with tenant_context(organisation_id=organisation_id):
            count += approvals.remind()
    return count
