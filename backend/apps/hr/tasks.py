"""Tâche planifiée des ressources humaines : contrats, échéances et compteurs de congé."""

from celery import shared_task


@shared_task
def follow_contracts() -> int:
    """Chaque heure ; rejouable sans effet."""
    from apps.core.context import platform_context, tenant_context
    from apps.core.models import Organisation

    from .services import contracts, deadlines, leave_counters

    with platform_context(None):
        organisation_ids = list(Organisation.objects.values_list("id", flat=True))
    count = 0
    for organisation_id in organisation_ids:
        with tenant_context(organisation_id=organisation_id):
            count += contracts.follow() + deadlines.warn()
            count += leave_counters.follow_taken() + leave_counters.accrue()
    return count
