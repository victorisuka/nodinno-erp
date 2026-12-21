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
