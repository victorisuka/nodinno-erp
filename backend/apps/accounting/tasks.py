"""Tâches planifiées de la comptabilité."""

from celery import shared_task


@shared_task
def open_months() -> int:
    """Chaque heure : ouvre les périodes dont le premier jour est arrivé."""
    from apps.core.context import platform_context, tenant_context
    from apps.core.models import Organisation

    from .services import periods

    with platform_context(None):
        organisation_ids = list(Organisation.objects.values_list("id", flat=True))
    count = 0
    for organisation_id in organisation_ids:
        with tenant_context(organisation_id=organisation_id):
            count += periods.open_months()
    return count
