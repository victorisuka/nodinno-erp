"""Tâches planifiées des événements : options échues, validité et envoi des devis."""

from celery import shared_task

from apps.core.tasks import TenantTask


def _each_organisation(run) -> int:
    from apps.core.context import platform_context, tenant_context
    from apps.core.models import Organisation

    with platform_context(None):
        organisation_ids = list(Organisation.objects.values_list("id", flat=True))
    count = 0
    for organisation_id in organisation_ids:
        with tenant_context(organisation_id=organisation_id):
            count += run()
    return count


@shared_task
def follow_options() -> int:
    """Chaque minute : une option se libère à l'heure dite (RG-ESP-03)."""
    from .services import options

    return _each_organisation(options.follow)


@shared_task
def follow_quotes() -> int:
    """Chaque minute : les devis dépassés expirent, les e-mails en échec repartent."""
    from .services import quote_documents, quotes

    return _each_organisation(lambda: quotes.expire() + quote_documents.deliver())


@shared_task(base=TenantTask)
def deliver_quotes() -> int:
    """Envoie aussitôt les devis demandés dans l'organisation."""
    from .services import quote_documents

    return quote_documents.deliver()
