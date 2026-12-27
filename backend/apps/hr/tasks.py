"""Tâche planifiée des ressources humaines : débuts et fins de contrat, alertes d'échéance."""

from celery import shared_task


@shared_task
def follow_contracts() -> int:
    """Chaque heure ; rejouable sans effet."""
    from apps.core.context import platform_context, tenant_context
    from apps.core.models import Organisation

    from .services import contracts, deadlines

    with platform_context(None):
        organisation_ids = list(Organisation.objects.values_list("id", flat=True))
    count = 0
    for organisation_id in organisation_ids:
        with tenant_context(organisation_id=organisation_id):
            count += contracts.follow() + deadlines.warn()
    return count
