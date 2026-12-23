"""Tâches planifiées du stock : alertes de péremption."""

from celery import shared_task


@shared_task
def remind_expiries() -> int:
    """Chaque heure : lots qui approchent de leur date ou qui viennent de la dépasser."""
    from apps.core.context import platform_context, tenant_context
    from apps.core.models import Organisation

    from .services import batches

    with platform_context(None):
        organisation_ids = list(Organisation.objects.values_list("id", flat=True))
    count = 0
    for organisation_id in organisation_ids:
        with tenant_context(organisation_id=organisation_id):
            count += batches.remind()
    return count
