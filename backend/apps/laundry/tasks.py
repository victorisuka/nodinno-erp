"""Tâche planifiée de la blanchisserie : lots de lavage en retard, linge non réclamé."""

from celery import shared_task


@shared_task
def warn_late_batches() -> int:
    """Chaque heure ; chaque lot en retard, chaque ticket non réclamé ne se signale qu'une fois."""
    from apps.core.context import platform_context, tenant_context
    from apps.core.models import Organisation

    from .services import batches, tickets

    with platform_context(None):
        organisation_ids = list(Organisation.objects.values_list("id", flat=True))
    count = 0
    for organisation_id in organisation_ids:
        with tenant_context(organisation_id=organisation_id):
            count += batches.warn_late() + tickets.warn_unclaimed()
    return count
