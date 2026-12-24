"""Tâches planifiées de la maintenance : demandes restées sans prise en charge."""

from celery import shared_task


@shared_task
def warn_late_requests() -> int:
    """Toutes les cinq minutes : une urgence se compte en minutes."""
    from apps.core.context import platform_context, tenant_context
    from apps.core.models import Organisation

    from .services import requests

    with platform_context(None):
        organisation_ids = list(Organisation.objects.values_list("id", flat=True))
    count = 0
    for organisation_id in organisation_ids:
        with tenant_context(organisation_id=organisation_id):
            count += requests.warn_late()
    return count
