"""Articles, dépôts et mouvements de stock : /api/v1/inventory/… (cahier des charges, 7.1)."""

from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from drf_spectacular.utils import OpenApiParameter, extend_schema, extend_schema_field
from rest_framework import serializers
from rest_framework.response import Response

from apps.core.models import Establishment, User
from apps.core.pagination import DefaultPagination
from apps.core.tenant import ESTABLISHMENT_HEADER, HEADER, TenantAPIView

from .models import StockBatch, StockItem, StockMovement, StockStatus, Unit, Warehouse
from .services import batches, items, movements, warehouses

headers = extend_schema(
    parameters=[
        OpenApiParameter(HEADER, str, OpenApiParameter.HEADER, required=True),
        OpenApiParameter(ESTABLISHMENT_HEADER, str, OpenApiParameter.HEADER, required=True),
    ]
)
archived_filter = OpenApiParameter("archived", bool)
CENT = Decimal("0.01")


def valid(serializer_class, request, **options):
    serializer = serializer_class(data=request.data, **options)
    serializer.is_valid(raise_exception=True)
    return dict(serializer.validated_data)


def worth(quantity, cost) -> str | None:
    return None if cost is None else str((quantity * cost).quantize(CENT, ROUND_HALF_UP))


class QuantityField(serializers.DecimalField):
    def __init__(self, **options):
        super().__init__(max_digits=18, decimal_places=6, **options)


class InventoryView(TenantAPIView):
    module = "inventory"
    model = None

    def here(self, model=None):
        return (model or self.model).objects.filter(establishment_id=self.establishment_id)

    def listed(self, request, rows):
        if request.query_params.get("archived") in ("1", "true"):
            return rows
        return rows.filter(status=StockStatus.ACTIVE)

    def change(self, request, pk, serializer_class, update):
        self.here().get(pk=pk)
        data = valid(serializer_class, request)
        return update(pk, expected_version=data.pop("version"), **data)


# Dépôts.


class WarehouseSerializer(serializers.ModelSerializer):
    class Meta:
        model = Warehouse
        fields = ["id", "name", "location", "is_default", "status", "version"]


class WarehouseInput(serializers.Serializer):
    name = serializers.CharField(max_length=60)
    location = serializers.CharField(max_length=100, required=False, allow_blank=True)


class WarehouseEdit(serializers.Serializer):
    version = serializers.IntegerField()
    name = serializers.CharField(max_length=60, required=False)
    location = serializers.CharField(max_length=100, required=False, allow_blank=True)
    # Vrai : ce dépôt remplace celui par défaut.
    is_default = serializers.BooleanField(required=False)


@headers
class WarehouseListView(InventoryView):
    required = {"GET": "stock_item.view", "POST": "warehouse.manage"}

    @extend_schema(parameters=[archived_filter], responses=WarehouseSerializer(many=True))
    def get(self, request):
        rows = self.listed(request, self.here(Warehouse)).order_by("name")
        return Response(WarehouseSerializer(rows, many=True).data)

    @extend_schema(request=WarehouseInput, responses={201: WarehouseSerializer})
    def post(self, request):
        row = warehouses.create(
            establishment_id=self.establishment_id, **valid(WarehouseInput, request)
        )
        return Response(WarehouseSerializer(row).data, status=201)


@headers
class WarehouseDetailView(InventoryView):
    model = Warehouse
    required = {"PATCH": "warehouse.manage"}

    @extend_schema(request=WarehouseEdit, responses=WarehouseSerializer)
    def patch(self, request, pk):
        row = self.change(request, pk, WarehouseEdit, warehouses.update)
        return Response(WarehouseSerializer(row).data)


@headers
@extend_schema(request=None, responses=WarehouseSerializer)
class WarehouseStatusView(InventoryView):
    model = Warehouse
    archived = True
    required = {"POST": "warehouse.manage"}

    def post(self, request, pk):
        self.here().get(pk=pk)
        return Response(WarehouseSerializer(warehouses.set_archived(pk, self.archived)).data)


# Articles.


class StockLevelSerializer(serializers.Serializer):
    warehouse_id = serializers.UUIDField()
    warehouse_name = serializers.CharField(source="warehouse.name")
    quantity = QuantityField()


class StockItemSerializer(serializers.ModelSerializer):
    quantity = QuantityField(source="total")
    value = serializers.SerializerMethodField()
    low = serializers.SerializerMethodField()
    # Du premier lot à périmer ; vide : pas suivi, ou rien de daté.
    next_expiry = serializers.SerializerMethodField()
    expiry_state = serializers.SerializerMethodField()
    levels = serializers.SerializerMethodField()

    class Meta:
        model = StockItem
        fields = [
            "id",
            "code",
            "name",
            "family",
            "unit",
            "purchase_unit",
            "purchase_factor",
            "alert_threshold",
            "average_cost",
            "quantity",
            "value",
            "low",
            "tracks_expiry",
            "expiry_alert_days",
            "next_expiry",
            "expiry_state",
            "levels",
            "status",
            "version",
        ]

    def get_value(self, item) -> str | None:
        return worth(item.total, item.average_cost) if item.total > 0 else "0.00"

    def get_low(self, item) -> bool:
        return items.is_low(item, item.total)

    def _soonest(self, item):
        if not item.tracks_expiry:
            return None, ""
        if "soonest" not in self.context:
            self.context["soonest"] = batches.soonest(item.establishment_id)
        return self.context["soonest"].get(item.pk, (None, ""))

    def get_next_expiry(self, item) -> date | None:
        return self._soonest(item)[0]

    @extend_schema_field(serializers.ChoiceField(choices=["perime", "proche", "bon", ""]))
    def get_expiry_state(self, item):
        return self._soonest(item)[1]

    @extend_schema_field(StockLevelSerializer(many=True))
    def get_levels(self, item):
        found = sorted((row for row in item.levels.all() if row.quantity), key=lambda r: str(r.pk))
        return StockLevelSerializer(found, many=True).data


class StockListSerializer(serializers.Serializer):
    currency = serializers.CharField()
    # Valeur au coût moyen des articles présents.
    value = serializers.CharField()
    items = StockItemSerializer(many=True)


class StockItemInput(serializers.Serializer):
    code = serializers.RegexField(r"^[A-Za-z0-9_-]{1,30}$")
    name = serializers.CharField(max_length=100)
    family = serializers.CharField(max_length=60, required=False, allow_blank=True)
    unit = serializers.ChoiceField(choices=Unit.choices)
    purchase_unit = serializers.CharField(max_length=30, required=False, allow_blank=True)
    purchase_factor = QuantityField(required=False, allow_null=True)
    alert_threshold = QuantityField(required=False, allow_null=True)
    tracks_expiry = serializers.BooleanField(required=False)
    expiry_alert_days = serializers.IntegerField(
        required=False, allow_null=True, min_value=0, max_value=365
    )


class StockItemEdit(serializers.Serializer):
    version = serializers.IntegerField()
    name = serializers.CharField(max_length=100, required=False)
    family = serializers.CharField(max_length=60, required=False, allow_blank=True)
    unit = serializers.ChoiceField(choices=Unit.choices, required=False)
    purchase_unit = serializers.CharField(max_length=30, required=False, allow_blank=True)
    purchase_factor = QuantityField(required=False, allow_null=True)
    alert_threshold = QuantityField(required=False, allow_null=True)
    # Faux : les dates en cours s'effacent.
    tracks_expiry = serializers.BooleanField(required=False)
    expiry_alert_days = serializers.IntegerField(
        required=False, allow_null=True, min_value=0, max_value=365
    )


@headers
class StockItemListView(InventoryView):
    required = {"GET": "stock_item.view", "POST": "stock_item.edit"}

    @extend_schema(parameters=[archived_filter], responses=StockListSerializer)
    def get(self, request):
        rows = list(self.listed(request, items.rows(self.establishment_id)))
        values = [Decimal(worth(r.total, r.average_cost) or 0) for r in rows if r.total > 0]
        body = {
            "currency": Establishment.objects.get(pk=self.establishment_id).main_currency,
            "value": str(sum(values, Decimal("0.00"))),
            "items": rows,
        }
        return Response(StockListSerializer(body).data)

    @extend_schema(request=StockItemInput, responses={201: StockItemSerializer})
    def post(self, request):
        item = items.create(
            establishment_id=self.establishment_id, **valid(StockItemInput, request)
        )
        return Response(StockItemSerializer(item).data, status=201)


@headers
class StockItemDetailView(InventoryView):
    model = StockItem
    required = {"PATCH": "stock_item.edit"}

    @extend_schema(request=StockItemEdit, responses=StockItemSerializer)
    def patch(self, request, pk):
        return Response(
            StockItemSerializer(self.change(request, pk, StockItemEdit, items.update)).data
        )


@headers
@extend_schema(request=None, responses=StockItemSerializer)
class StockItemStatusView(InventoryView):
    model = StockItem
    archived = True
    required = {"POST": "stock_item.edit"}

    def post(self, request, pk):
        self.here().get(pk=pk)
        return Response(StockItemSerializer(items.set_archived(pk, self.archived)).data)


# Lots et péremption.


class StockBatchRowSerializer(serializers.Serializer):
    """Un lot présent, ou (sans identifiant) ce qui reste à dater dans un dépôt."""

    id = serializers.UUIDField(allow_null=True)
    item_id = serializers.UUIDField(source="item.pk")
    item_name = serializers.CharField(source="item.name")
    unit = serializers.ChoiceField(source="item.unit", choices=Unit.choices)
    warehouse_id = serializers.UUIDField(source="warehouse.pk")
    warehouse_name = serializers.CharField(source="warehouse.name")
    lot = serializers.CharField(allow_blank=True)
    expires_on = serializers.DateField(allow_null=True)
    quantity = QuantityField()
    value = serializers.SerializerMethodField()
    state = serializers.ChoiceField(choices=["perime", "proche", "bon", "sans_date"])
    version = serializers.IntegerField(allow_null=True)

    def get_value(self, row) -> str | None:
        return worth(row["quantity"], row["item"].average_cost)


class StockBatchListSerializer(serializers.Serializer):
    currency = serializers.CharField()
    today = serializers.DateField()
    rows = StockBatchRowSerializer(many=True)


class StockBatchInput(serializers.Serializer):
    item_id = serializers.UUIDField()
    warehouse_id = serializers.UUIDField()
    quantity = QuantityField()
    expires_on = serializers.DateField()
    lot = serializers.CharField(max_length=40, required=False, allow_blank=True)


class StockBatchEdit(serializers.Serializer):
    version = serializers.IntegerField()
    expires_on = serializers.DateField()
    lot = serializers.CharField(max_length=40, required=False, allow_blank=True)


@headers
class StockBatchListView(InventoryView):
    required = {"GET": "stock_item.view", "POST": "stock_movement.create"}

    def shown(self, status=200):
        content = batches.listing(self.establishment_id)
        return Response(StockBatchListSerializer(content).data, status=status)

    @extend_schema(responses=StockBatchListSerializer)
    def get(self, request):
        return self.shown()

    @extend_schema(request=StockBatchInput, responses={201: StockBatchListSerializer})
    def post(self, request):
        batches.date_stock(
            establishment_id=self.establishment_id, **valid(StockBatchInput, request)
        )
        return self.shown(201)


@headers
class StockBatchDetailView(StockBatchListView):
    http_method_names = ["patch", "options"]
    required = {"PATCH": "stock_movement.create"}

    @extend_schema(request=StockBatchEdit, responses=StockBatchListSerializer)
    def patch(self, request, pk):
        StockBatch.objects.get(pk=pk, item__establishment_id=self.establishment_id)
        data = valid(StockBatchEdit, request)
        batches.correct(pk, expected_version=data.pop("version"), **data)
        return self.shown()


# Mouvements.


class MovementBatchSerializer(serializers.Serializer):
    lot = serializers.CharField(allow_blank=True)
    expires_on = serializers.DateField()
    quantity = QuantityField()


class StockMovementSerializer(serializers.ModelSerializer):
    item_name = serializers.CharField(source="item.name")
    unit = serializers.ChoiceField(source="item.unit", choices=Unit.choices)
    warehouse_name = serializers.CharField(source="warehouse.name")
    value = serializers.SerializerMethodField()
    by = serializers.SerializerMethodField()
    reversible = serializers.SerializerMethodField()
    reversed = serializers.SerializerMethodField()
    # Lots pris ou rangés ; vide : article sans suivi, ou stock sans date.
    batches = serializers.SerializerMethodField()

    class Meta:
        model = StockMovement
        fields = [
            "id",
            "kind",
            "item_id",
            "item_name",
            "unit",
            "warehouse_id",
            "warehouse_name",
            "quantity",
            "shortage",
            "unit_cost",
            "value",
            "balance",
            "reason",
            "reference",
            "business_date",
            "created_at",
            "by",
            "reverses_id",
            "reversible",
            "reversed",
            "batches",
        ]

    def get_value(self, row) -> str | None:
        return worth(row.quantity, row.unit_cost)

    def get_by(self, row) -> str | None:
        # Demandé par un autre module : automatique, même si clore un inventaire l'a libéré.
        if row.source_type and row.kind not in (StockMovement.Kind.COUNT, StockMovement.Kind.ENTRY):
            return None
        return self.context["names"].get(row.created_by_id)

    def get_reversed(self, row) -> bool:
        return row.pk in self.context["reversed"]

    @extend_schema_field(MovementBatchSerializer(many=True))
    def get_batches(self, row):
        return MovementBatchSerializer(self.context["batches"].get(row.pk, []), many=True).data

    def get_reversible(self, row) -> bool:
        # Une entrée d'achat se corrige sur sa réception.
        if row.kind not in movements.MANUAL or row.reverses_id or row.source_type:
            return False
        return not self.get_reversed(row)


def shown(rows):
    rows = list(rows)
    # Lus à part : une personne hors de l'organisation (assistance) y est invisible.
    people = User.objects.filter(pk__in={row.created_by_id for row in rows if row.created_by_id})
    corrected = StockMovement.objects.filter(reverses__in=[row.pk for row in rows])
    context = {
        "names": {user.pk: f"{user.first_name} {user.last_name}".strip() for user in people},
        "batches": batches.of_movements(rows),
        "reversed": set(corrected.values_list("reverses_id", flat=True)),
    }
    return StockMovementSerializer(rows, many=True, context=context).data


class MovementLine(serializers.Serializer):
    item_id = serializers.UUIDField()
    quantity = QuantityField()
    # Quantité et prix donnés par unité d'achat (carton, sac…).
    packaged = serializers.BooleanField(required=False)
    unit_price = QuantityField(required=False, allow_null=True, min_value=Decimal(0))
    # Entrée d'un article suivi : sa date, et le numéro du fabricant s'il y en a un.
    lot = serializers.CharField(max_length=40, required=False, allow_blank=True)
    expires_on = serializers.DateField(required=False, allow_null=True)
    # Sortie d'un lot précis ; vide : le premier à périmer.
    batch_id = serializers.UUIDField(required=False, allow_null=True)


class MovementInput(serializers.Serializer):
    # Choisi par l'appareil : le même envoi reçu deux fois ne compte qu'une fois.
    operation_id = serializers.UUIDField()
    kind = serializers.ChoiceField(choices=StockMovement.Kind.choices)
    warehouse_id = serializers.UUIDField()
    # Dépôt d'arrivée d'un transfert.
    target_id = serializers.UUIDField(required=False, allow_null=True)
    reason = serializers.CharField(max_length=300, required=False, allow_blank=True)
    reference = serializers.CharField(max_length=60, required=False, allow_blank=True)
    # Transport, douane : répartis sur les articles selon leur valeur.
    fees = QuantityField(required=False, min_value=Decimal(0))
    # Accepter une entrée dont la date est proche.
    confirm_expiry = serializers.BooleanField(required=False)
    lines = MovementLine(many=True, max_length=200)


class MovementReverseInput(serializers.Serializer):
    reason = serializers.CharField(max_length=300)


@headers
class MovementListView(InventoryView):
    required = {"GET": "stock_item.view", "POST": "stock_movement.create"}

    @extend_schema(
        parameters=[
            OpenApiParameter("item", str),
            OpenApiParameter("warehouse", str),
            OpenApiParameter("kind", str),
            OpenApiParameter("page", int),
        ],
        responses=StockMovementSerializer(many=True),
    )
    def get(self, request):
        rows = self.here(StockMovement).select_related("item", "warehouse")
        for name, field in (("item", "item_id"), ("warehouse", "warehouse_id"), ("kind", "kind")):
            if request.query_params.get(name):
                rows = rows.filter(**{field: request.query_params[name]})
        paginator = DefaultPagination()
        page = paginator.paginate_queryset(rows.order_by("-created_at", "-id"), request, view=self)
        return paginator.get_paginated_response(shown(page))

    @extend_schema(request=MovementInput, responses={201: StockMovementSerializer(many=True)})
    def post(self, request):
        rows = movements.record(
            establishment_id=self.establishment_id, **valid(MovementInput, request)
        )
        return Response(shown(rows), status=201)


@headers
class MovementReverseView(InventoryView):
    model = StockMovement
    required = {"POST": "stock_movement.create"}

    @extend_schema(
        request=MovementReverseInput, responses={201: StockMovementSerializer(many=True)}
    )
    def post(self, request, pk):
        self.here().get(pk=pk)
        return Response(
            shown(movements.reverse(pk, **valid(MovementReverseInput, request))), status=201
        )
