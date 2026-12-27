from celery import shared_task

from apps.core.tasks import TenantTask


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


@shared_task
def release_allotments() -> int:
    """Chaque minute : les chambres sans nom reviennent à la vente à la date dite."""
    from apps.core.context import platform_context, tenant_context
    from apps.core.models import Organisation

    from .services import allotments

    with platform_context(None):
        organisation_ids = list(Organisation.objects.values_list("id", flat=True))
    released = 0
    for organisation_id in organisation_ids:
        with tenant_context(organisation_id=organisation_id):
            released += allotments.release_due()
    return released


@shared_task
def remind_late_closures() -> int:
    """Chaque heure : prévient les responsables d'une clôture oubliée (RG-CLO-05)."""
    from apps.core.context import platform_context, tenant_context
    from apps.core.models import Organisation

    from .models import Closure
    from .services import closing

    with platform_context(None):
        organisation_ids = list(Organisation.objects.values_list("id", flat=True))
    sent = 0
    for organisation_id in organisation_ids:
        with tenant_context(organisation_id=organisation_id):
            for establishment_id in Closure.objects.values_list(
                "establishment_id", flat=True
            ).distinct():
                sent += closing.remind(establishment_id)
    return sent


@shared_task
def purge_pre_registrations() -> int:
    """Chaque jour : efface les saisies de clients restées sans vérification (6.10)."""
    from apps.core.context import platform_context, tenant_context
    from apps.core.models import Organisation

    from .services import pre_registration

    with platform_context(None):
        organisation_ids = list(Organisation.objects.values_list("id", flat=True))
    purged = 0
    for organisation_id in organisation_ids:
        with tenant_context(organisation_id=organisation_id):
            purged += pre_registration.purge()
    return purged


@shared_task
def send_pre_registrations() -> int:
    """Toutes les cinq minutes : liens de pré-enregistrement dus avant l'arrivée (0034)."""
    from apps.core.context import platform_context, tenant_context
    from apps.core.models import Organisation

    from .services import pre_registration

    with platform_context(None):
        organisation_ids = list(Organisation.objects.values_list("id", flat=True))
    sent = 0
    for organisation_id in organisation_ids:
        with tenant_context(organisation_id=organisation_id):
            pre_registration.schedule()
        # Autre transaction : les réservations ne restent pas verrouillées pendant l'envoi.
        with tenant_context(organisation_id=organisation_id):
            sent += pre_registration.deliver()
    return sent


@shared_task(base=TenantTask)
def deliver_confirmations() -> int:
    """Envoie les confirmations dues de l'organisation (6.2)."""
    from .services import confirmations

    return confirmations.deliver()


@shared_task
def redispatch_confirmations() -> int:
    """Chaque minute : rejoue les envois en échec ou laissés par un worker arrêté."""
    from apps.core.context import platform_context, tenant_context
    from apps.core.models import Organisation

    from .services import confirmations

    with platform_context(None):
        organisation_ids = list(Organisation.objects.values_list("id", flat=True))
    sent = 0
    for organisation_id in organisation_ids:
        with tenant_context(organisation_id=organisation_id):
            sent += confirmations.deliver()
    return sent
