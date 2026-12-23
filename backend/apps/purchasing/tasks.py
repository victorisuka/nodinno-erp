from celery import shared_task


@shared_task
def remind_documents() -> int:
    """Chaque jour : contrats et attestations bientôt expirés."""
    from apps.core.context import platform_context, tenant_context
    from apps.core.models import Organisation

    from .services import papers

    with platform_context(None):
        organisation_ids = list(Organisation.objects.values_list("id", flat=True))
    count = 0
    for organisation_id in organisation_ids:
        with tenant_context(organisation_id=organisation_id):
            count += papers.remind()
    return count
