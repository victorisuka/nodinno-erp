"""Tâches planifiées des achats : rappels de documents, envoi des commandes."""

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
def remind_documents() -> int:
    """Chaque jour : contrats et attestations bientôt expirés."""
    from .services import papers

    return _each_organisation(papers.remind)


@shared_task
def warn_late_orders() -> int:
    """Chaque heure : prévient l'acheteur le jour même où une commande passe en retard."""
    from .services import follow

    return _each_organisation(follow.warn_late)


@shared_task(base=TenantTask)
def deliver_orders() -> int:
    """Envoie les commandes et les avis d'annulation demandés dans l'organisation."""
    from .services import order_documents

    return order_documents.deliver()


@shared_task
def redispatch_orders() -> int:
    """Chaque minute : rejoue les envois en échec ou laissés par un worker arrêté."""
    from .services import order_documents

    return _each_organisation(order_documents.deliver)
