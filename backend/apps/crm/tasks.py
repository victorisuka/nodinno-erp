"""Tâches de la relation client : mesures qui vieillissent, reconstruction de l'historique."""

from uuid import UUID

from celery import shared_task


@shared_task
def follow_measures() -> int:
    """Chaque heure ; rejouable sans effet."""
    from apps.core.context import platform_context, tenant_context
    from apps.core.models import Organisation

    from .services import measures

    with platform_context(None):
        organisation_ids = list(Organisation.objects.values_list("id", flat=True))
    count = 0
    for organisation_id in organisation_ids:
        with tenant_context(organisation_id=organisation_id):
            count += measures.roll()
    return count


@shared_task
def follow_knowledge() -> int:
    """Chaque heure : anniversaires du jour, remarques à effacer, demandes à rappeler."""
    from apps.core.context import platform_context, tenant_context
    from apps.core.models import Organisation

    from .services import birthdays, notes, requests

    with platform_context(None):
        organisation_ids = list(Organisation.objects.values_list("id", flat=True))
    count = 0
    for organisation_id in organisation_ids:
        with tenant_context(organisation_id=organisation_id):
            count += birthdays.greet() + notes.expire() + requests.remind()
    return count


@shared_task
def follow_complaints() -> int:
    """Chaque minute : une réclamation critique se prend en charge en dix."""
    from apps.core.context import platform_context, tenant_context
    from apps.core.models import Organisation

    from .services import complaints

    with platform_context(None):
        organisation_ids = list(Organisation.objects.values_list("id", flat=True))
    count = 0
    for organisation_id in organisation_ids:
        with tenant_context(organisation_id=organisation_id):
            count += complaints.follow()
    return count


@shared_task
def follow_loyalty() -> int:
    """Chaque heure : réservations de points échues, mois à arrêter. En journée aussi : niveaux à
    revoir, points à faire expirer, annonces aux membres."""
    from django.utils import timezone

    from apps.core.context import platform_context, tenant_context
    from apps.core.models import Organisation

    from .services import liability, loyalty, redemption

    daytime = 8 <= timezone.localtime().hour < 20
    with platform_context(None):
        organisation_ids = list(Organisation.objects.values_list("id", flat=True))
    count = 0
    for organisation_id in organisation_ids:
        with tenant_context(organisation_id=organisation_id):
            count += redemption.expire() + liability.close_months()
            if daytime:
                count += loyalty.follow()
    return count


@shared_task
def follow_segments() -> int:
    """Chaque nuit : « depuis 9 mois » change sans qu'aucun fait n'arrive."""
    from apps.core.context import platform_context, tenant_context
    from apps.core.models import Organisation

    from .services import segments

    with platform_context(None):
        organisation_ids = list(Organisation.objects.values_list("id", flat=True))
    count = 0
    for organisation_id in organisation_ids:
        with tenant_context(organisation_id=organisation_id):
            count += segments.night()
    return count


@shared_task
def follow_campaigns() -> int:
    """Chaque minute : lance ce qui est dû et écrit au débit réglé. Chaque message a ses propres
    transactions : une coupure n'en renvoie aucun."""
    from apps.core.context import platform_context

    from .services import sendings

    with platform_context(None):
        organisation_ids = sendings.organisations()
    return sendings.run(organisation_ids)


@shared_task
def follow_senders() -> int:
    """Chaque heure : relit les domaines vérifiés depuis plus d'un jour."""
    from apps.core.context import platform_context, tenant_context

    from .services import senders, sendings

    with platform_context(None):
        organisation_ids = sendings.organisations()
    count = 0
    for organisation_id in organisation_ids:
        with tenant_context(organisation_id=organisation_id):
            count += senders.follow()
    return count


# Hors de `TenantTask` : chaque lot d'objets a sa propre transaction, pour ne bloquer personne.
@shared_task
def rebuild_history(organisation_id: str, establishment_id: str) -> int:
    from .services import history

    return history.rebuild(UUID(organisation_id), UUID(establishment_id))
