from celery import shared_task

from apps.core.tasks import TenantTask


@shared_task(base=TenantTask)
def deliver_invoices() -> int:
    """Envoie les factures demandées par e-mail dans l'organisation (6.5)."""
    from .services import bills

    return bills.deliver()


def _everywhere(action) -> int:
    """`action` dans chaque organisation, l'une après l'autre."""
    from apps.core.context import platform_context, tenant_context
    from apps.core.models import Organisation

    with platform_context(None):
        organisation_ids = list(Organisation.objects.values_list("id", flat=True))
    done = 0
    for organisation_id in organisation_ids:
        with tenant_context(organisation_id=organisation_id):
            done += action()
    return done


@shared_task
def redispatch_invoices() -> int:
    """Chaque minute : rejoue les envois en échec ou laissés par un worker arrêté."""
    from .services import bills

    return _everywhere(bills.deliver)


@shared_task
def remind_table_reservations() -> int:
    """Toutes les cinq minutes : rappelle les tables réservées qui approchent (4.2)."""
    from .services import reservations

    return _everywhere(reservations.remind)
