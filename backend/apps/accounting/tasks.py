"""Tâches planifiées de la comptabilité."""

from celery import shared_task

from apps.core.tasks import TenantTask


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


@shared_task(base=TenantTask)
def catch_up_documents() -> int:
    """À l'activation d'un dossier : reçoit les pièces déjà émises par les modules."""
    from .services import documents

    return documents.catch_up_all()


@shared_task
def group_documents() -> int:
    """Chaque heure : écrit les ventes et encaissements de passage des journées terminées."""
    from .services import documents

    return _each_organisation(documents.group_all)


@shared_task
def check_documents() -> int:
    """Chaque nuit : rattrape les pièces manquantes, signale les anomalies anciennes et lettre ce
    qui attendait."""
    from .services import documents, matchings

    return _each_organisation(documents.check_all) + _each_organisation(matchings.run_all)


@shared_task
def verify_chains() -> int:
    """Chaque nuit : recalcule les empreintes des écritures validées."""
    from .services import entries

    return _each_organisation(entries.verify_chains)


@shared_task
def remind_seals() -> int:
    """Chaque jour : rappelle la clôture informatique trente jours avant sa date limite."""
    from .services import seals

    return _each_organisation(seals.remind)


@shared_task
def watch_budgets() -> int:
    """Chaque jour : prévient des charges qui dépassent leur budget du mois."""
    from .services import budgets

    return _each_organisation(budgets.watch)
