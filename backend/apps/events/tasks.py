"""Tâche planifiée des événements : options échues et options de second rang."""

from celery import shared_task


@shared_task
def follow_options() -> int:
    """Chaque minute : une option se libère à l'heure dite (RG-ESP-03)."""
    from apps.core.context import platform_context, tenant_context
    from apps.core.models import Organisation

    from .services import options

    with platform_context(None):
        organisation_ids = list(Organisation.objects.values_list("id", flat=True))
    count = 0
    for organisation_id in organisation_ids:
        with tenant_context(organisation_id=organisation_id):
            count += options.follow()
    return count
