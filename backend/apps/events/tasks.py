"""Tâches planifiées des événements : options, devis, acomptes en retard et envois."""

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


@shared_task
def follow_deposits() -> int:
    """Chaque minute : un acompte en retard se signale, les relances en échec repartent."""
    from .services import deposits

    return _each_organisation(lambda: deposits.warn() + deposits.deliver())


@shared_task
def forget_allergies() -> int:
    """Chaque jour : le texte des allergies s'efface après le délai réglé."""
    from .services import sheets

    return _each_organisation(sheets.forget_allergies)


@shared_task(base=TenantTask)
def deliver_reminders() -> int:
    """Envoie aussitôt les relances demandées dans l'organisation."""
    from .services import deposits

    return deposits.deliver()
