from celery import shared_task

from apps.core.tasks import TenantTask


@shared_task(base=TenantTask)
def deliver_invoices() -> int:
    """Envoie les factures demandées par e-mail dans l'organisation (6.5)."""
    from .services import bills

    return bills.deliver()


@shared_task
def redispatch_invoices() -> int:
    """Chaque minute : rejoue les envois en échec ou laissés par un worker arrêté."""
    from apps.core.context import platform_context, tenant_context
    from apps.core.models import Organisation

    from .services import bills

    with platform_context(None):
        organisation_ids = list(Organisation.objects.values_list("id", flat=True))
    sent = 0
    for organisation_id in organisation_ids:
        with tenant_context(organisation_id=organisation_id):
            sent += bills.deliver()
    return sent
