"""Inventaire physique : /api/v1/inventory/counts (EF-INV-06)."""

from decimal import Decimal

from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import serializers
from rest_framework.response import Response

from apps.core.models import User
from apps.core.pagination import DefaultPagination

from .models import PendingSettlement, StockCount, Unit
from .services import counts
from .views import InventoryView, QuantityField, headers, valid, worth


class CountRowSerializer(serializers.ModelSerializer):
    warehouse_name = serializers.CharField(source="warehouse.name")
    opened_by = serializers.SerializerMethodField()
    submitted_by = serializers.SerializerMethodField()
    closed_by = serializers.SerializerMethodField()

    class Meta:
        model = StockCount
        fields = [
            "id",
            "number",
            "status",
            "warehouse_id",
            "warehouse_name",
            "opened_at",
            "opened_by",
            "submitted_at",
            "submitted_by",
            "closed_at",
            "closed_by",
            "reason",
            "version",
        ]

    def get_opened_by(self, row) -> str | None:
        return self.context["names"].get(row.opened_by_id)

    def get_submitted_by(self, row) -> str | None:
        return self.context["names"].get(row.submitted_by_id)

    def get_closed_by(self, row) -> str | None:
        return self.context["names"].get(row.closed_by_id)


class CountLineSerializer(serializers.Serializer):
    item_id = serializers.UUIDField()
    code = serializers.CharField()
    name = serializers.CharField()
    family = serializers.CharField()
    unit = serializers.ChoiceField(choices=Unit.choices)
    purchase_unit = serializers.CharField()
    purchase_factor = QuantityField(allow_null=True)
    counted = QuantityField(allow_null=True)
    note = serializers.CharField()
    counted_by = serializers.CharField(allow_null=True)
    # Vides pendant le comptage : on compte sans savoir ce qui est attendu.
    expected = QuantityField(allow_null=True)
    gap = QuantityField(allow_null=True)
    # Écart au coût moyen ; vide aussi quand l'article n'a pas de coût.
    value = serializers.CharField(allow_null=True)


class CountSheetSerializer(CountRowSerializer):
    lines = CountLineSerializer(many=True, source="sheet")
    currency = serializers.CharField(source="establishment.main_currency")
    # Ventes qui sortiront du stock à la clôture.
    waiting = serializers.IntegerField()

    class Meta(CountRowSerializer.Meta):
        fields = [*CountRowSerializer.Meta.fields, "lines", "currency", "waiting"]


class CountInput(serializers.Serializer):
    warehouse_id = serializers.UUIDField()


class CountLineInput(serializers.Serializer):
    item_id = serializers.UUIDField()
    # Vide : pas compté. Zéro : il n'y en a plus.
    counted = QuantityField(allow_null=True, min_value=Decimal(0))
    note = serializers.CharField(max_length=200, required=False, allow_blank=True)


class CountLinesInput(serializers.Serializer):
    lines = CountLineInput(many=True, max_length=500)


class CountVersionInput(serializers.Serializer):
    version = serializers.IntegerField()


class CountCancelInput(serializers.Serializer):
    reason = serializers.CharField(max_length=300)


def _names(ids) -> dict:
    people = User.objects.filter(pk__in={pk for pk in ids if pk})
    return {user.pk: f"{user.first_name} {user.last_name}".strip() for user in people}


def _people(rows):
    return [pk for r in rows for pk in (r.opened_by_id, r.submitted_by_id, r.closed_by_id)]


def sheet(pk) -> dict:
    count = StockCount.objects.select_related("warehouse", "establishment").get(pk=pk)
    lines = list(count.lines.select_related("item").order_by("item__family", "item__name"))
    names = _names([*_people([count]), *(line.counted_by_id for line in lines)])
    blind = count.status == StockCount.Status.OPEN
    closed = count.status not in StockCount.ONGOING
    count.sheet = []
    for line in lines:
        gap = None if blind or line.counted is None else line.counted - line.expected
        cost = line.unit_cost if closed else line.item.average_cost
        count.sheet.append(
            {
                "item_id": line.item_id,
                "code": line.item.code,
                "name": line.item.name,
                "family": line.item.family,
                "unit": line.item.unit,
                "purchase_unit": line.item.purchase_unit,
                "purchase_factor": line.item.purchase_factor,
                "counted": line.counted,
                "note": line.note,
                "counted_by": names.get(line.counted_by_id),
                "expected": None if blind else line.expected,
                "gap": gap,
                "value": None if gap is None else worth(gap, cost),
            }
        )
    count.waiting = 0
    if not closed:
        waiting = PendingSettlement.objects.filter(establishment_id=count.establishment_id)
        count.waiting = waiting.count()
    return CountSheetSerializer(count, context={"names": names}).data


@headers
class CountListView(InventoryView):
    required = {"GET": "stock_item.view", "POST": "stock_movement.create"}

    @extend_schema(
        parameters=[OpenApiParameter("page", int)], responses=CountRowSerializer(many=True)
    )
    def get(self, request):
        rows = self.here(StockCount).select_related("warehouse").order_by("-number")
        paginator = DefaultPagination()
        page = paginator.paginate_queryset(rows, request, view=self)
        context = {"names": _names(_people(page))}
        return paginator.get_paginated_response(
            CountRowSerializer(page, many=True, context=context).data
        )

    @extend_schema(request=CountInput, responses={201: CountSheetSerializer})
    def post(self, request):
        count = counts.open_count(
            establishment_id=self.establishment_id, **valid(CountInput, request)
        )
        return Response(sheet(count.pk), status=201)


class CountView(InventoryView):
    model = StockCount

    def act(self, pk, perform, **values):
        self.here().get(pk=pk)
        perform(pk, **values)
        return Response(sheet(pk))


@headers
class CountDetailView(CountView):
    required = {"GET": "stock_item.view"}

    @extend_schema(responses=CountSheetSerializer)
    def get(self, request, pk):
        self.here().get(pk=pk)
        return Response(sheet(pk))


@headers
class CountLinesView(CountView):
    required = {"PUT": "stock_movement.create"}

    @extend_schema(request=CountLinesInput, responses=CountSheetSerializer)
    def put(self, request, pk):
        self.here().get(pk=pk)
        return self.act(pk, counts.save_lines, **valid(CountLinesInput, request))


@headers
class CountSubmitView(CountView):
    required = {"POST": "stock_movement.create"}

    @extend_schema(request=None, responses=CountSheetSerializer)
    def post(self, request, pk):
        return self.act(pk, counts.submit)


class CountDecisionView(CountView):
    required = {"POST": "stock_count.validate"}
    perform = None

    @extend_schema(request=CountVersionInput, responses=CountSheetSerializer)
    def post(self, request, pk):
        self.here().get(pk=pk)
        version = valid(CountVersionInput, request)["version"]
        return self.act(pk, type(self).perform, expected_version=version)


@headers
class CountReopenView(CountDecisionView):
    perform = counts.reopen


@headers
class CountValidateView(CountDecisionView):
    perform = counts.validate


@headers
class CountCancelView(CountView):
    required = {"POST": "stock_count.validate"}

    @extend_schema(request=CountCancelInput, responses=CountSheetSerializer)
    def post(self, request, pk):
        self.here().get(pk=pk)
        return self.act(pk, counts.cancel, **valid(CountCancelInput, request))
