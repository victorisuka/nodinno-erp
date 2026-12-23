"""Rapports du stock : /api/v1/inventory/reports (EF-INV-11)."""

from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import serializers
from rest_framework.response import Response

from apps.core import downloads

from .models import Unit, Warehouse
from .services import movements, reports
from .views import InventoryView, QuantityField, headers


class AmountField(serializers.DecimalField):
    def __init__(self, **options):
        super().__init__(max_digits=18, decimal_places=2, **options)


class RatioField(serializers.DecimalField):
    def __init__(self, **options):
        super().__init__(max_digits=18, decimal_places=1, **options)


class StockValuesSerializer(serializers.Serializer):
    """Une sortie est négative : début + mouvements + autres = fin."""

    opening_value = AmountField()
    entries_value = AmountField()
    consumption_value = AmountField()
    losses_value = AmountField()
    gaps_value = AmountField()
    transfers_value = AmountField()
    closing_value = AmountField()
    # Consommation rapportée au stock moyen ; vide sans stock.
    rotation = RatioField(allow_null=True)


class StockTotalsSerializer(StockValuesSerializer):
    # Arrondis, et articles valorisés après coup par un achat.
    other_value = AmountField()
    without_cost = serializers.IntegerField()


class StockFamilySerializer(StockTotalsSerializer):
    name = serializers.CharField()


class StockReportItemSerializer(StockValuesSerializer):
    item_id = serializers.UUIDField()
    code = serializers.CharField()
    name = serializers.CharField()
    family = serializers.CharField()
    unit = serializers.ChoiceField(choices=Unit.choices)
    opening = QuantityField()
    entries = QuantityField()
    consumption = QuantityField()
    losses = QuantityField()
    gaps = QuantityField()
    transfers = QuantityField()
    closing = QuantityField()
    average_cost = QuantityField(allow_null=True)
    # Jours que tiendrait ce qui reste, au rythme de la période.
    coverage = serializers.IntegerField(allow_null=True)
    idle = serializers.BooleanField()  # En stock, mais rien de consommé.
    missing = QuantityField()  # Vendu alors que le stock n'en avait plus.


class StockDetailSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    day = serializers.DateField()
    name = serializers.CharField()
    unit = serializers.ChoiceField(choices=Unit.choices)
    warehouse = serializers.CharField()
    quantity = QuantityField()
    value = AmountField(allow_null=True)
    reason = serializers.CharField()
    by = serializers.CharField()


class ReportWarehouseSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    name = serializers.CharField()


class StockReportSerializer(serializers.Serializer):
    establishment = serializers.CharField()
    currency = serializers.CharField()
    start = serializers.DateField()
    end = serializers.DateField()
    warehouse = serializers.CharField()  # Vide : tous les dépôts.
    days = serializers.IntegerField()
    warehouses = ReportWarehouseSerializer(many=True)  # Ceux que l'écran propose.
    totals = StockTotalsSerializer()
    families = StockFamilySerializer(many=True)
    items = StockReportItemSerializer(many=True)
    losses = StockDetailSerializer(many=True)
    gaps = StockDetailSerializer(many=True)


class StockReport(InventoryView):
    required = {"GET": "stock_report.view"}
    asked = extend_schema(
        parameters=[*downloads.PERIOD, OpenApiParameter("warehouse", OpenApiTypes.UUID)]
    )

    def content(self, request):
        start, end = downloads.period(request, movements.day_of(self.establishment_id))
        warehouse = request.query_params.get("warehouse")
        if warehouse:
            pk = serializers.UUIDField().run_validation(warehouse)
            warehouse = self.here(Warehouse).get(pk=pk).pk
        return reports.of_period(
            self.establishment_id, start=start, end=end, warehouse_id=warehouse or None
        )


@headers
@StockReport.asked
class StockReportView(StockReport):
    @extend_schema(responses=StockReportSerializer)
    def get(self, request):
        return Response(StockReportSerializer(self.content(request)).data)


@headers
@StockReport.asked
class StockReportExportView(StockReport):
    @extend_schema(responses=downloads.RESPONSES)
    def get(self, request):
        made = reports.workbook(self.establishment_id, self.content(request))
        return downloads.workbook(made["name"], made["content"])
