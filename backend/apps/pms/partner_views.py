"""Agences, commissions, comptes société, rapport par source (section 9 ; lot P-L9)."""

from drf_spectacular.utils import OpenApiParameter, extend_schema, extend_schema_field
from rest_framework import serializers
from rest_framework.response import Response

from apps.core.errors_identity import Refused
from apps.socle.services import customers, money

from .closure_views import PERIOD, _range
from .models import Agency, AgencyRate, Commission
from .services import agencies, credit
from .views import PmsView, headers, valid


def text(value, code):
    return str(money.quantize(value, code))


class AgencyRateSerializer(serializers.ModelSerializer):
    plan_id = serializers.UUIDField(allow_null=True)
    room_type_id = serializers.UUIDField(allow_null=True)
    plan_code = serializers.CharField(source="plan.code", default=None)
    room_type_code = serializers.CharField(source="room_type.code", default=None)

    class Meta:
        model = AgencyRate
        fields = ["plan_id", "room_type_id", "plan_code", "room_type_code", "percent"]


class AgencySerializer(serializers.ModelSerializer):
    customer_id = serializers.UUIDField()
    customer_name = serializers.CharField(source="customer.display_name")
    rates = serializers.SerializerMethodField()

    class Meta:
        model = Agency
        fields = [
            "id",
            "customer_id",
            "customer_name",
            "commission_percent",
            "on_penalty",
            "conditions",
            "active",
            "rates",
        ]

    @extend_schema_field(AgencyRateSerializer(many=True))
    def get_rates(self, agency):
        rows = agency.rates.select_related("plan", "room_type").order_by("created_at")
        return AgencyRateSerializer(rows, many=True).data


class AgencyRateInput(serializers.Serializer):
    plan_id = serializers.UUIDField(required=False, allow_null=True)
    room_type_id = serializers.UUIDField(required=False, allow_null=True)
    percent = serializers.DecimalField(max_digits=7, decimal_places=4, min_value=0, max_value=100)


class AgencyInput(serializers.Serializer):
    customer_id = serializers.UUIDField()
    commission_percent = serializers.DecimalField(
        max_digits=7, decimal_places=4, min_value=0, max_value=100
    )
    on_penalty = serializers.BooleanField(required=False, default=False)
    conditions = serializers.CharField(required=False, allow_blank=True, default="")
    active = serializers.BooleanField(required=False, default=True)
    rates = AgencyRateInput(many=True, required=False, default=list)


class CommissionSerializer(serializers.ModelSerializer):
    agency_id = serializers.UUIDField()
    agency_name = serializers.CharField(source="agency.customer.display_name")
    reservation_id = serializers.UUIDField()
    reservation_number = serializers.CharField(source="reservation.number")
    departure = serializers.DateField(source="reservation.departure")
    base = serializers.SerializerMethodField()
    amount = serializers.SerializerMethodField()

    class Meta:
        model = Commission
        fields = [
            "id",
            "agency_id",
            "agency_name",
            "reservation_id",
            "reservation_number",
            "departure",
            "kind",
            "base",
            "percent",
            "amount",
            "currency",
            "status",
            "settlement",
            "settlement_reference",
            "paid_at",
            "reason",
        ]

    def get_base(self, row) -> str:
        return text(row.base, row.currency)

    def get_amount(self, row) -> str:
        return text(row.amount, row.currency)


class SettleInput(serializers.Serializer):
    commission_ids = serializers.ListField(child=serializers.UUIDField(), allow_empty=False)
    settlement = serializers.ChoiceField(choices=Commission.Settlement.choices)
    reference = serializers.CharField(max_length=100, required=False, allow_blank=True)


class CommissionReasonInput(serializers.Serializer):
    reason = serializers.CharField(max_length=200, required=False, allow_blank=True)


class CompanyAccountSerializer(serializers.Serializer):
    customer_id = serializers.UUIDField()
    name = serializers.CharField()
    currency = serializers.CharField()
    limit = serializers.CharField()
    exposure = serializers.CharField()
    available = serializers.CharField()
    exceeded = serializers.BooleanField()
    payment_days = serializers.IntegerField(allow_null=True)
    error = serializers.CharField()


class SourceTypeSerializer(serializers.Serializer):
    code = serializers.CharField()
    revenue = serializers.CharField()


class SourceRowSerializer(serializers.Serializer):
    source = serializers.CharField()
    agent = serializers.CharField()
    currency = serializers.CharField()
    nights = serializers.IntegerField()
    revenue = serializers.CharField()
    by_type = SourceTypeSerializer(many=True)
    reservations = serializers.IntegerField()
    cancelled = serializers.IntegerField()
    no_shows = serializers.IntegerField()
    lost_percent = serializers.CharField()
    commission_due = serializers.CharField()
    commission_paid = serializers.CharField()


@headers
class AgencyListView(PmsView):
    """E77 : conditions des agences ; l'envoi crée ou remplace la fiche de ce client."""

    required = {"GET": "agency.manage", "POST": "agency.manage"}

    @extend_schema(responses=AgencySerializer(many=True))
    def get(self, request):
        rows = Agency.objects.select_related("customer").order_by("created_at")
        return Response(AgencySerializer(rows, many=True).data)

    @extend_schema(request=AgencyInput, responses=AgencySerializer)
    def post(self, request):
        return Response(AgencySerializer(agencies.save_agency(**valid(AgencyInput, request))).data)


def _commissions(view):
    return Commission.objects.filter(
        reservation__establishment_id=view.establishment_id
    ).select_related("agency__customer", "reservation")


@headers
class CommissionListView(PmsView):
    required = {"GET": "agency.manage"}

    @extend_schema(
        parameters=[OpenApiParameter("status", str), OpenApiParameter("agency", str)],
        responses=CommissionSerializer(many=True),
    )
    def get(self, request):
        rows = _commissions(self)
        if request.query_params.get("status"):
            rows = rows.filter(status=request.query_params["status"])
        if request.query_params.get("agency"):
            rows = rows.filter(agency_id=request.query_params["agency"])
        return Response(CommissionSerializer(rows.order_by("-created_at")[:500], many=True).data)


@headers
class SettleCommissionsView(PmsView):
    required = {"POST": "agency.manage"}

    @extend_schema(request=SettleInput, responses=CommissionSerializer(many=True))
    def post(self, request):
        data = valid(SettleInput, request)
        ids = list(
            _commissions(self).filter(pk__in=data["commission_ids"]).values_list("pk", flat=True)
        )
        if len(ids) != len(set(data["commission_ids"])):
            raise Refused("Choisissez des commissions de cet établissement.")
        rows = agencies.settle(
            ids, settlement=data["settlement"], reference=data.get("reference", "")
        )
        return Response(CommissionSerializer(rows, many=True).data)


@headers
class CancelCommissionView(PmsView):
    required = {"POST": "agency.manage"}

    @extend_schema(request=CommissionReasonInput, responses=CommissionSerializer)
    def post(self, request, pk):
        _commissions(self).get(pk=pk)
        row = agencies.cancel(pk, reason=valid(CommissionReasonInput, request).get("reason", ""))
        return Response(CommissionSerializer(row).data)


@headers
class CompanyAccountsView(PmsView):
    """Comptes société (9.2) : plafond, encours et reste disponible."""

    required = {"GET": "agency.manage"}

    @extend_schema(responses=CompanyAccountSerializer(many=True))
    def get(self, request):
        rows = []
        for customer in customers.credit_accounts():
            limit, code = customers.credit_limit(customer)
            row = {
                "customer_id": customer.pk,
                "name": customer.display_name,
                "currency": code,
                "limit": text(limit, code),
                "payment_days": customer.payment_days,
                "exposure": "",
                "available": "",
                "exceeded": False,
                "error": "",
            }
            try:
                state = credit.situation(customer)
                row["exposure"] = text(state["exposure"], code)
                row["available"] = text(state["available"], code)
                row["exceeded"] = state["exceeded"]
            except Refused as error:  # Taux de change absent : dit, jamais inventé.
                row["error"] = str(error.detail)
            rows.append(row)
        return Response(CompanyAccountSerializer(rows, many=True).data)


@headers
class SourceReportView(PmsView):
    """Rapport par source (9.3) : nuits, chiffre, pertes et commissions."""

    required = {"GET": "report.view"}

    @extend_schema(parameters=PERIOD, responses=SourceRowSerializer(many=True))
    def get(self, request):
        start, end = _range(self, request)
        rows = []
        for row in agencies.by_source(self.establishment_id, start, end):
            code, lost = row["currency"], row["cancelled"] + row["no_shows"]
            rows.append(
                {
                    **row,
                    "revenue": text(row["revenue"], code),
                    "by_type": [
                        {"code": key, "revenue": text(value, code)}
                        for key, value in sorted(row["by_type"].items())
                    ],
                    "lost_percent": f"{100 * lost / row['reservations']:.1f}"
                    if row["reservations"]
                    else "0.0",
                    "commission_due": text(row["commission_due"], code),
                    "commission_paid": text(row["commission_paid"], code),
                }
            )
        return Response(SourceRowSerializer(rows, many=True).data)
