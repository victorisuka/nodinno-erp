"""Envoi groupé des relevés de compte : /api/v1/socle/statement-sendings (décision 0045)."""

from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import serializers
from rest_framework.response import Response

from .models import StatementSending
from .payment_views import PERIOD, StatementSendingSerializer, period
from .reminder_views import MoneySerializer
from .services import statement_sendings
from .views import SocleView, headers, valid

MAX_ITEMS = 50  # Un PDF par client : l'écran envoie une longue liste par paquets.


class StatementOwingSerializer(serializers.Serializer):
    customer_id = serializers.UUIDField(source="customer.pk")
    customer_name = serializers.CharField(source="customer.display_name")
    email = serializers.CharField()
    language = serializers.CharField()
    balances = MoneySerializer(many=True)
    last = StatementSendingSerializer(allow_null=True)
    sent = serializers.BooleanField()


class StatementSendingRowSerializer(StatementSendingSerializer):
    customer_id = serializers.UUIDField()
    customer_name = serializers.CharField(source="customer.display_name")

    class Meta(StatementSendingSerializer.Meta):
        fields = [*StatementSendingSerializer.Meta.fields, "customer_id", "customer_name"]


class StatementBatchItemInput(serializers.Serializer):
    customer_id = serializers.UUIDField()
    # Vide : l'adresse principale du client.
    email = serializers.EmailField(required=False, allow_blank=True)
    again = serializers.BooleanField(required=False, default=False)


class StatementBatchInput(serializers.Serializer):
    start = serializers.DateField(required=False, allow_null=True)
    end = serializers.DateField(required=False, allow_null=True)
    message = serializers.CharField(max_length=1000, required=False, allow_blank=True)
    items = StatementBatchItemInput(many=True, allow_empty=False, max_length=MAX_ITEMS)


class StatementBatchResultSerializer(serializers.Serializer):
    customer_id = serializers.UUIDField()
    done = serializers.BooleanField()
    code = serializers.CharField()
    message = serializers.CharField()


@headers
class OwingView(SocleView):
    """Clients qui ont un solde à régler, à qui envoyer leur relevé."""

    required = {"GET": "reminder.send"}

    @extend_schema(parameters=PERIOD, responses=StatementOwingSerializer(many=True))
    def get(self, request):
        rows = statement_sendings.owing(self.establishment_id, *period(request))
        return Response(StatementOwingSerializer(rows, many=True).data)


@headers
class SendingListView(SocleView):
    """Derniers relevés envoyés, tous clients réunis, et envoi groupé."""

    required = {"GET": "reminder.send", "POST": "reminder.send"}

    @extend_schema(
        parameters=[OpenApiParameter("status", str)],
        responses=StatementSendingRowSerializer(many=True),
    )
    def get(self, request):
        rows = StatementSending.objects.filter(
            establishment_id=self.establishment_id
        ).select_related("customer")
        if request.query_params.get("status"):
            rows = rows.filter(status=request.query_params["status"])
        return Response(
            StatementSendingRowSerializer(rows.order_by("-created_at")[:100], many=True).data
        )

    @extend_schema(request=StatementBatchInput, responses=StatementBatchResultSerializer(many=True))
    def post(self, request):
        data = valid(StatementBatchInput, request)
        results = statement_sendings.create_many(self.establishment_id, data.pop("items"), **data)
        return Response(StatementBatchResultSerializer(results, many=True).data)
