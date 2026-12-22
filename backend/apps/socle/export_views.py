"""Exports vers un tableur : /api/v1/socle/exports/… (décision 0040)."""

from drf_spectacular.utils import extend_schema

from apps.core import downloads
from apps.core.models import Establishment
from apps.core.services import sequences

from .services import exports
from .views import SocleView, headers


class ExportView(SocleView):
    """Une période, un classeur ; la permission est celle de l'écran correspondant."""

    def workbook(self, request, build):
        today = sequences.operating_date(Establishment.objects.get(pk=self.establishment_id))
        made = build(self.establishment_id, *downloads.period(request, today))
        return downloads.workbook(made["name"], made["content"])


@headers
class InvoiceExportView(ExportView):
    required = {"GET": "invoice.view"}

    @extend_schema(parameters=downloads.PERIOD, responses=downloads.RESPONSES)
    def get(self, request):
        return self.workbook(request, exports.invoices)


@headers
class PaymentExportView(ExportView):
    required = {"GET": "payment.view"}

    @extend_schema(parameters=downloads.PERIOD, responses=downloads.RESPONSES)
    def get(self, request):
        return self.workbook(request, exports.receipts)


@headers
class CashExportView(ExportView):
    required = {"GET": "cash.validate"}

    @extend_schema(parameters=downloads.PERIOD, responses=downloads.RESPONSES)
    def get(self, request):
        return self.workbook(request, exports.cash_sessions)
