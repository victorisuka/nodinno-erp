"""Tâches planifiées de la maintenance : retards, blocages de chambre, préventif et échéances."""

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
def warn_late_requests() -> int:
    """Toutes les cinq minutes : une urgence se compte en minutes."""
    from .services import requests

    return _everywhere(requests.warn_late)


@shared_task
def follow_room_blocks() -> int:
    """Toutes les cinq minutes : une réservation déplacée libère la chambre à bloquer."""
    from .services import issues, room_blocks

    return _everywhere(lambda: issues.catch_up() + room_blocks.follow())


@shared_task
def prepare_work() -> int:
    """Chaque heure : les ordres à venir se créent dès le changement de jour de chaque lieu."""
    from .services import inspections, plans

    return _everywhere(lambda: plans.run() + inspections.run())


@shared_task
def warn_deadlines() -> int:
    """Chaque heure : contrats, contrôles et garanties, une alerte par palier."""
    from .services import deadlines

    return _everywhere(deadlines.warn_all)
