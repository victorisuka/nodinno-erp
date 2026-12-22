"""Relances des factures échues : /api/v1/socle/… (EF-SOC-14 ; PMS, 9.2)."""

from django.http import HttpResponse
from drf_spectacular.utils import OpenApiParameter, OpenApiTypes, extend_schema
from rest_framework import serializers
from rest_framework.response import Response

from apps.core.services import files

from .models import Invoice, Reminder
from .services import languages, money, reminders
from .views import SocleView, headers, valid


class MoneySerializer(serializers.Serializer):
    currency = serializers.CharField()
    amount = serializers.SerializerMethodField()

    def get_amount(self, row) -> str:
        return str(money.quantize(row["amount"], row["currency"]))


class OverdueInvoiceSerializer(serializers.Serializer):
    invoice_id = serializers.UUIDField(source="invoice.pk")
    number = serializers.CharField(source="invoice.number")
    due_date = serializers.DateField(source="invoice.due_date")
    currency = serializers.CharField(source="invoice.currency")
    balance = serializers.SerializerMethodField()
    late = serializers.IntegerField()
    reminders = serializers.IntegerField()
    last = serializers.DateField(allow_null=True)
    pause = serializers.CharField()
    ready = serializers.BooleanField()

    def get_balance(self, row) -> str:
        return str(money.quantize(row["balance"], row["invoice"].currency))


class OverdueCustomerSerializer(serializers.Serializer):
    customer_id = serializers.UUIDField(source="customer.pk")
    customer_name = serializers.CharField(source="customer.display_name")
    is_company = serializers.SerializerMethodField()
    email = serializers.CharField()
    language = serializers.CharField()
    invoices = OverdueInvoiceSerializer(many=True)
    totals = MoneySerializer(many=True)
    credits = MoneySerializer(many=True)
    level = serializers.IntegerField()
    ready = serializers.BooleanField()
    exhausted = serializers.BooleanField()
    reminded_today = serializers.BooleanField()
    late = serializers.IntegerField()

    def get_is_company(self, row) -> bool:
        return row["customer"].kind == "societe"


class ReminderSerializer(serializers.ModelSerializer):
    customer_id = serializers.UUIDField()
    customer_name = serializers.CharField(source="customer.display_name")
    totals = serializers.SerializerMethodField()
    invoices = serializers.SerializerMethodField()

    class Meta:
        model = Reminder
        fields = [
            "id",
            "customer_id",
            "customer_name",
            "level",
            "day",
            "email",
            "note",
            "status",
            "attempts",
            "sent_at",
            "totals",
            "invoices",
        ]

    def get_totals(self, row) -> list[str]:
        return [f"{t['amount']} {t['currency']}" for t in row.content["totals"]]

    def get_invoices(self, row) -> list[str]:
        return [line["number"] for line in row.content["lines"]]


class ReminderPreviewInput(serializers.Serializer):
    customer_id = serializers.UUIDField()
    message = serializers.CharField(max_length=1000, required=False, allow_blank=True)
    # Vide : la langue du client.
    language = serializers.ChoiceField(choices=languages.CHOICES, required=False, allow_blank=True)


class ReminderInput(ReminderPreviewInput):
    email = serializers.EmailField(required=False, allow_blank=True)
    # Remise autrement (courrier, téléphone) : notée, rien n'est envoyé.
    handed = serializers.BooleanField(required=False, default=False)
    note = serializers.CharField(max_length=200, required=False, allow_blank=True)
    again = serializers.BooleanField(required=False, default=False)


class PauseInput(serializers.Serializer):
    reason = serializers.CharField(max_length=200, required=False, allow_blank=True)


class ReminderMessagesSerializer(serializers.Serializer):
    # Message proposé, par langue puis par niveau.
    messages = serializers.DictField(child=serializers.DictField(child=serializers.CharField()))
    customers = OverdueCustomerSerializer(many=True)


def _rows(view):
    return Reminder.objects.filter(establishment_id=view.establishment_id).select_related(
        "customer", "document"
    )


@headers
class OverdueView(SocleView):
    """Clients qui ont des factures échues, ceux à relancer d'abord."""

    required = {"GET": "reminder.send"}

    @extend_schema(responses=ReminderMessagesSerializer)
    def get(self, request):
        body = {
            "messages": {
                language: {str(k): v for k, v in reminders.messages(language).items()}
                for language in (languages.FRENCH, languages.ENGLISH)
            },
            "customers": reminders.overview(self.establishment_id),
        }
        return Response(ReminderMessagesSerializer(body).data)


@headers
class ReminderListView(SocleView):
    required = {"GET": "reminder.send", "POST": "reminder.send"}

    @extend_schema(
        parameters=[OpenApiParameter("customer", str)], responses=ReminderSerializer(many=True)
    )
    def get(self, request):
        rows = _rows(self)
        if request.query_params.get("customer"):
            rows = rows.filter(customer_id=request.query_params["customer"])
        return Response(ReminderSerializer(rows.order_by("-created_at")[:100], many=True).data)

    @extend_schema(request=ReminderInput, responses={201: ReminderSerializer})
    def post(self, request):
        data = valid(ReminderInput, request)
        reminder = reminders.create(self.establishment_id, data.pop("customer_id"), **data)
        return Response(ReminderSerializer(reminder).data, status=201)


@headers
class ReminderPreviewView(SocleView):
    """La lettre telle qu'elle partirait, sans rien enregistrer."""

    required = {"POST": "reminder.send"}

    @extend_schema(
        request=ReminderPreviewInput, responses={(200, "application/pdf"): OpenApiTypes.BINARY}
    )
    def post(self, request):
        data = valid(ReminderPreviewInput, request)
        letter = reminders.prepare(self.establishment_id, data.pop("customer_id"), **data)
        return HttpResponse(letter["pdf"], content_type="application/pdf")


@headers
class ReminderPdfView(SocleView):
    required = {"GET": "reminder.send"}

    @extend_schema(responses={(200, "application/pdf"): OpenApiTypes.BINARY})
    def get(self, request, pk):
        document = _rows(self).get(pk=pk).document
        response = HttpResponse(files.read(document), content_type="application/pdf")
        response["Content-Disposition"] = f'inline; filename="{document.name}"'
        return response


@headers
class ReminderRetryView(SocleView):
    required = {"POST": "reminder.send"}

    @extend_schema(request=None, responses=ReminderSerializer)
    def post(self, request, pk):
        _rows(self).get(pk=pk)
        return Response(ReminderSerializer(reminders.retry(pk)).data)


@headers
class PauseView(SocleView):
    """Suspend les relances d'une facture contestée ; DELETE les reprend."""

    required = {"POST": "reminder.send", "DELETE": "reminder.send"}

    def invoice(self, pk):
        return Invoice.objects.get(pk=pk, establishment_id=self.establishment_id)

    @extend_schema(request=PauseInput, responses={204: None})
    def post(self, request, pk):
        self.invoice(pk)
        reminders.pause(pk, reason=valid(PauseInput, request).get("reason", ""))
        return Response(status=204)

    @extend_schema(responses={204: None})
    def delete(self, request, pk):
        self.invoice(pk)
        reminders.resume(pk)
        return Response(status=204)
