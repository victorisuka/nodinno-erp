"""Clôture de journée et rapports : /api/v1/pms/… (spécifications du PMS, section 11 ; P-L8)."""

import datetime

from drf_spectacular.utils import OpenApiParameter, OpenApiTypes, extend_schema
from rest_framework import serializers
from rest_framework.response import Response

from apps.core import downloads

from .models import Closure
from .services import closing, exports, rooms
from .views import PmsView, headers


class TypeFigureSerializer(serializers.Serializer):
    rooms = serializers.IntegerField()
    revenue = serializers.CharField()


class FamilyFigureSerializer(serializers.Serializer):
    total_ht = serializers.CharField()
    total = serializers.CharField()


class DayReportSerializer(serializers.Serializer):
    day = serializers.DateField()
    currency = serializers.CharField()
    rooms = serializers.IntegerField()
    out_of_service = serializers.IntegerField()
    available = serializers.IntegerField()
    occupied = serializers.IntegerField()
    occupancy = serializers.CharField()
    room_revenue = serializers.CharField()
    adr = serializers.CharField()
    revpar = serializers.CharField()
    by_type = serializers.DictField(child=TypeFigureSerializer())
    arrivals = serializers.IntegerField()
    departures = serializers.IntegerField()
    no_shows = serializers.IntegerField()
    no_show_penalties = serializers.CharField()
    in_house = serializers.IntegerField()
    charges = serializers.DictField(child=FamilyFigureSerializer())


class ClosureSerializer(serializers.ModelSerializer):
    report = DayReportSerializer()
    warnings = serializers.ListField(child=serializers.CharField())
    closed_by = serializers.SerializerMethodField()

    class Meta:
        model = Closure
        fields = ["id", "day", "report", "warnings", "created_at", "closed_by"]

    def get_closed_by(self, closure) -> str:
        user = closure.created_by
        return f"{user.first_name} {user.last_name}".strip() if user else ""


class ClosureCheckSerializer(serializers.Serializer):
    day = serializers.DateField()
    clock_day = serializers.DateField()
    blockers = serializers.ListField(child=serializers.CharField())
    warnings = serializers.ListField(child=serializers.CharField())


class PeriodTotalsSerializer(serializers.Serializer):
    occupied = serializers.IntegerField()
    available = serializers.IntegerField()
    occupancy = serializers.CharField()
    room_revenue = serializers.CharField()
    adr = serializers.CharField()
    revpar = serializers.CharField()
    no_shows = serializers.IntegerField()


class PeriodTypeSerializer(serializers.Serializer):
    code = serializers.CharField()
    rooms = serializers.IntegerField()
    revenue = serializers.CharField()


class PeriodReportSerializer(serializers.Serializer):
    start = serializers.DateField()
    end = serializers.DateField()
    currency = serializers.CharField()
    days = DayReportSerializer(many=True)
    totals = PeriodTotalsSerializer()
    by_type = PeriodTypeSerializer(many=True)


class BalanceRowSerializer(serializers.Serializer):
    reservation_id = serializers.UUIDField()
    number = serializers.CharField()
    room = serializers.CharField()
    folio = serializers.IntegerField()
    payer = serializers.CharField()
    invoice = serializers.CharField()
    invoice_id = serializers.UUIDField(allow_null=True)
    balance = serializers.CharField()
    currency = serializers.CharField()


class NoShowSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    number = serializers.CharField()
    customer_name = serializers.CharField(source="customer.display_name")
    arrival = serializers.DateField()
    penalty = serializers.CharField()
    currency = serializers.CharField()
    penalty_invoice = serializers.CharField(source="penalty_invoice.number", default=None)


def _range(view, request):
    """Période demandée ; à défaut, les sept dernières journées avant la journée en cours."""
    params = request.query_params
    if not params.get("start") and not params.get("end"):
        end = rooms.today(view.establishment_id) - datetime.timedelta(days=1)
        return end - datetime.timedelta(days=6), end
    field = serializers.DateField()
    try:
        return field.to_internal_value(params["start"]), field.to_internal_value(params["end"])
    except (KeyError, serializers.ValidationError) as error:
        raise serializers.ValidationError({"start": ["Période attendue (AAAA-MM-JJ)."]}) from error


PERIOD = [OpenApiParameter("start", OpenApiTypes.DATE), OpenApiParameter("end", OpenApiTypes.DATE)]


@headers
class ClosureCheckView(PmsView):
    """Points bloquants et avertissements avant la clôture (11.2)."""

    required = {"GET": "closure.run"}

    @extend_schema(responses=ClosureCheckSerializer)
    def get(self, request):
        return Response(ClosureCheckSerializer(closing.checks(self.establishment_id)).data)


@headers
class ClosureListView(PmsView):
    """Journées clôturées ; POST clôture la journée en cours (workflow 12.6)."""

    required = {"GET": "report.view", "POST": "closure.run"}

    @extend_schema(responses=ClosureSerializer(many=True))
    def get(self, request):
        rows = Closure.objects.filter(establishment_id=self.establishment_id).select_related(
            "created_by"
        )
        return Response(ClosureSerializer(rows.order_by("-day")[:62], many=True).data)

    @extend_schema(request=None, responses={201: ClosureSerializer})
    def post(self, request):
        closure = closing.close(self.establishment_id, user_id=request.user.pk)
        return Response(ClosureSerializer(closure).data, status=201)


@headers
class PeriodReportView(PmsView):
    """Occupation, ADR, RevPAR et chiffre par type, lus sur les rapports figés (RG-CLO-06)."""

    required = {"GET": "report.view"}

    @extend_schema(parameters=PERIOD, responses=PeriodReportSerializer)
    def get(self, request):
        start, end = _range(self, request)
        return Response(
            PeriodReportSerializer(closing.period(self.establishment_id, start, end)).data
        )


@headers
class BalancesReportView(PmsView):
    required = {"GET": "report.view"}

    @extend_schema(responses=BalanceRowSerializer(many=True))
    def get(self, request):
        return Response(
            BalanceRowSerializer(closing.balances(self.establishment_id), many=True).data
        )


@headers
class NoShowReportView(PmsView):
    required = {"GET": "report.view"}

    @extend_schema(parameters=PERIOD, responses=NoShowSerializer(many=True))
    def get(self, request):
        start, end = _range(self, request)
        rows = closing.no_shows(self.establishment_id, start, end)
        return Response(NoShowSerializer(rows, many=True).data)


@headers
class ReportExportView(PmsView):
    """Les mêmes rapports dans un classeur (décision 0040)."""

    required = {"GET": "report.view"}

    @extend_schema(parameters=downloads.PERIOD, responses=downloads.RESPONSES)
    def get(self, request):
        yesterday = rooms.today(self.establishment_id) - datetime.timedelta(days=1)
        made = exports.operations(self.establishment_id, *downloads.period(request, yesterday))
        return downloads.workbook(made["name"], made["content"])
