"""Tâches planifiées de la comptabilité."""

from celery import shared_task


def _each_organisation(run) -> int:
    from apps.core.context import platform_context, tenant_context
    from apps.core.models import Organisation

    with platform_context(None):
        organisation_ids = list(Organisation.objects.values_list("id", flat=True))
    count = 0
    for organisation_id in organisation_ids:
        with tenant_context(organisation_id=organisation_id):
            count += run()
    return count


@shared_task
def open_months() -> int:
    """Chaque heure : ouvre les périodes dont le premier jour est arrivé."""
    from .services import periods

    return _each_organisation(periods.open_months)


@shared_task
def verify_chains() -> int:
    """Chaque nuit : recalcule les empreintes des écritures validées."""
    from .services import entries

    return _each_organisation(entries.verify_chains)
