from celery import shared_task


@shared_task
def expire_options() -> int:
    """Chaque minute : annule les options échues de toutes les organisations (RG-RES-06)."""
    from apps.core.context import platform_context, tenant_context
    from apps.core.models import Organisation

    from .services import reservations

    with platform_context(None):
        organisation_ids = list(Organisation.objects.values_list("id", flat=True))
    expired = 0
    for organisation_id in organisation_ids:
        with tenant_context(organisation_id=organisation_id):
            expired += reservations.expire_options()
    return expired
