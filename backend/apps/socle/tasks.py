from celery import shared_task

from apps.core.tasks import TenantTask


@shared_task(base=TenantTask, autoretry_for=(OSError,), retry_backoff=True, max_retries=5)
def render_invoice_pdf(invoice_id: str) -> None:
    """Le PDF ne retarde pas l'émission ; un échec se rejoue (spécifications du Socle, 8.2)."""
    from .models import Invoice
    from .services import invoices

    try:
        invoices.render_pdf(invoice_id)
    except Exception:
        Invoice.objects.filter(pk=invoice_id, pdf__isnull=True).update(pdf_status="echec")
        raise


@shared_task(
    base=TenantTask,
    bind=True,
    autoretry_for=(Exception,),
    retry_backoff=True,
    retry_backoff_max=3600,
    max_retries=8,
)
def certify_invoice(self, invoice_id: str) -> None:
    """Rejouée automatiquement ; après la dernière tentative, l'échec est signalé (RG-FAC-13)."""
    from .services import invoices

    try:
        invoices.certify(invoice_id)
    except Exception:
        if self.request.retries >= self.max_retries:
            invoices.certification_failed(invoice_id)
        raise


def _each_organisation(work) -> int:
    from apps.core.context import platform_context, tenant_context
    from apps.core.models import Organisation

    with platform_context(None):
        organisation_ids = list(Organisation.objects.values_list("id", flat=True))
    done = 0
    for organisation_id in organisation_ids:
        with tenant_context(organisation_id=organisation_id):
            done += work()
    return done


@shared_task(base=TenantTask)
def deliver_reminders() -> int:
    """Envoie les relances demandées dans l'organisation."""
    from .services import reminders

    return reminders.deliver()


@shared_task
def redispatch_reminders() -> int:
    """Chaque minute : rejoue les envois en échec ou laissés par un worker arrêté."""
    from .services import reminders

    return _each_organisation(reminders.deliver)


@shared_task(base=TenantTask)
def deliver_statements() -> int:
    """Envoie les relevés de compte demandés dans l'organisation."""
    from .services import statement_sendings

    return statement_sendings.deliver()


@shared_task
def redispatch_statements() -> int:
    """Chaque minute : rejoue les envois en échec ou laissés par un worker arrêté."""
    from .services import statement_sendings

    return _each_organisation(statement_sendings.deliver)


@shared_task
def notify_due_reminders() -> int:
    """Chaque jour : prévient des nouveaux clients à relancer ; n'écrit jamais au client."""
    from .services import reminders

    return _each_organisation(
        lambda: sum(map(reminders.remind_staff, reminders.establishments_with_overdue()))
    )
