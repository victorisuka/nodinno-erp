"""Tâches planifiées des ressources humaines : contrats, échéances, congés et pointage."""

from celery import shared_task


def _everywhere(act) -> int:
    from apps.core.context import platform_context, tenant_context
    from apps.core.models import Organisation

    with platform_context(None):
        organisation_ids = list(Organisation.objects.values_list("id", flat=True))
    count = 0
    for organisation_id in organisation_ids:
        with tenant_context(organisation_id=organisation_id):
            count += act()
    return count


@shared_task
def follow_contracts() -> int:
    """Chaque heure ; rejouable sans effet."""
    from .services import (
        contracts,
        deadlines,
        departures,
        journeys,
        leave_counters,
        payroll,
        payroll_export,
    )

    return _everywhere(
        lambda: (
            contracts.follow()
            + departures.follow()
            + journeys.remind()
            + deadlines.warn()
            + leave_counters.follow_taken()
            + leave_counters.accrue()
            + payroll.warn()
            + payroll_export.expire()
        )
    )


@shared_task
def watch_attendance() -> int:
    """Toutes les cinq minutes : arrivées et départs qui manquent, feuilles à valider, échanges
    dont le créneau a commencé ou changé."""
    from .services import swaps, timesheets

    return _everywhere(lambda: timesheets.warn() + swaps.expire())
