"""Plan de salle et commandes : /api/v1/pos/… (section 4 ; lot V-L2)."""

from drf_spectacular.utils import OpenApiParameter, extend_schema, extend_schema_field
from rest_framework import serializers
from rest_framework.response import Response

from .models import Order, OrderLine, Outlet, Table
from .services import floor, orders
from .views import (
    CategorySerializer,
    OptionGroupSerializer,
    PosItemSerializer,
    PosView,
    headers,
    valid,
)

KEY_HEADER = OpenApiParameter("Idempotency-Key", str, OpenApiParameter.HEADER, required=True)
MONEY = {"max_digits": 18, "decimal_places": None}


class OrderAccess(PosView):
    """Un serveur voit ses commandes ; les autres demandent `order.view_all` (RG-CMD-07)."""

    def actor(self, request):
        def has(code):
            return self.rights.has(code, self.establishment_id)

        return orders.Actor(
            user_id=request.user.pk,
            sees_all=has("order.view_all"),
            may_price=has("order.set_price"),
        )


# Plan de salle (4.1).


class PlanTableSerializer(serializers.ModelSerializer):
    class Meta:
        model = Table
        fields = ["id", "number", "seats", "shape", "x", "y"]


class PlanAreaSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    name = serializers.CharField()
    tables = PlanTableSerializer(many=True)


class FloorPlanSerializer(serializers.Serializer):
    outlet_id = serializers.UUIDField()
    outlet_name = serializers.CharField()
    version = serializers.IntegerField()
    columns = serializers.IntegerField()
    rows = serializers.IntegerField()
    areas = PlanAreaSerializer(many=True)


class PlanTableInput(serializers.Serializer):
    id = serializers.UUIDField(required=False, allow_null=True)
    number = serializers.CharField(max_length=10)
    seats = serializers.IntegerField(min_value=1, max_value=99)
    shape = serializers.ChoiceField(choices=Table.Shape.choices)
    x = serializers.IntegerField(min_value=0, max_value=floor.COLUMNS)
    y = serializers.IntegerField(min_value=0, max_value=floor.ROWS)


class PlanAreaInput(serializers.Serializer):
    id = serializers.UUIDField(required=False, allow_null=True)
    name = serializers.CharField(max_length=60)
    tables = PlanTableInput(many=True, max_length=200)


class FloorPlanInput(serializers.Serializer):
    version = serializers.IntegerField()
    areas = PlanAreaInput(many=True, max_length=20)


@headers
class FloorPlanView(PosView):
    model = Outlet
    required = {"GET": "pos_config.manage", "PUT": "pos_config.manage"}

    def shown(self, outlet):
        body = {
            "outlet_id": outlet.pk,
            "outlet_name": outlet.name,
            "version": outlet.version,
            "columns": floor.COLUMNS,
            "rows": floor.ROWS,
            "areas": floor.plan(outlet),
        }
        return Response(FloorPlanSerializer(body).data)

    @extend_schema(responses=FloorPlanSerializer)
    def get(self, request, pk):
        return self.shown(self.here().get(pk=pk))

    @extend_schema(request=FloorPlanInput, responses=FloorPlanSerializer)
    def put(self, request, pk):
        self.here().get(pk=pk)
        data = valid(FloorPlanInput, request)
        return self.shown(floor.save(pk, expected_version=data["version"], areas=data["areas"]))


# Service en cours : l'état d'une table vient de ses commandes ouvertes.


class OpenOrderSerializer(serializers.ModelSerializer):
    server_name = serializers.SerializerMethodField()
    # Faux : la commande d'un autre, dont le détail demande une permission.
    accessible = serializers.SerializerMethodField()

    class Meta:
        model = Order
        fields = ["id", "number", "table_id", "covers", "server_name", "opened_at", "accessible"]

    def get_server_name(self, order) -> str:
        return self.context["names"].get(order.server_id, "")

    def get_accessible(self, order) -> bool:
        return orders.visible(order, self.context["actor"])


class ServiceSessionSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    register_name = serializers.CharField(source="register.name")
    mine = serializers.SerializerMethodField()

    def get_mine(self, session) -> bool:
        return session.opened_by_id == self.context["actor"].user_id


class ServiceSerializer(serializers.Serializer):
    outlet_id = serializers.UUIDField()
    columns = serializers.IntegerField()
    areas = PlanAreaSerializer(many=True)
    orders = OpenOrderSerializer(many=True)
    sessions = ServiceSessionSerializer(many=True)


@headers
class ServiceView(OrderAccess):
    model = Outlet
    required = {"GET": "order.view"}

    @extend_schema(responses=ServiceSerializer)
    def get(self, request, pk):
        outlet = self.here().get(pk=pk)
        opened = list(orders.open_in(outlet))
        body = {
            "outlet_id": outlet.pk,
            "columns": floor.COLUMNS,
            "areas": floor.plan(outlet),
            "orders": opened,
            "sessions": orders.sessions(outlet),
        }
        context = {
            "actor": self.actor(request),
            "names": orders.names(order.server_id for order in opened),
        }
        return Response(ServiceSerializer(body, context=context).data)


class SaleMenuSerializer(serializers.Serializer):
    categories = CategorySerializer(many=True)
    items = PosItemSerializer(many=True)
    groups = OptionGroupSerializer(many=True)
    popular = serializers.ListField(child=serializers.UUIDField())


@headers
class SaleMenuView(PosView):
    """Carte d'un lieu, à cet instant : de quoi saisir une commande sans autre appel."""

    model = Outlet
    required = {"GET": "order.create"}

    @extend_schema(responses=SaleMenuSerializer)
    def get(self, request, pk):
        body = orders.sale_menu(self.here().get(pk=pk))
        return Response(SaleMenuSerializer(body, context={"state": body["state"]}).data)


# Commandes.


class PosLineOptionSerializer(serializers.Serializer):
    option_id = serializers.UUIDField()
    name = serializers.CharField()
    kind = serializers.ChoiceField(choices=["choix", "retrait"])
    price = serializers.DecimalField(**MONEY)


class PosOrderLineSerializer(serializers.Serializer):
    id = serializers.UUIDField(source="line.pk")
    item_id = serializers.UUIDField(source="line.item_id")
    name = serializers.CharField(source="line.name")
    quantity = serializers.IntegerField(source="line.quantity")
    # Options comprises ; la quantité s'applique ensuite.
    unit_price = serializers.DecimalField(source="unit", **MONEY)
    amount = serializers.DecimalField(**MONEY)
    options = PosLineOptionSerializer(many=True)
    guest = serializers.IntegerField(source="line.guest", allow_null=True)
    course = serializers.ChoiceField(
        source="line.course", choices=OrderLine.Course.choices, allow_blank=True
    )
    note = serializers.CharField(source="line.note")
    allergy = serializers.CharField(source="line.allergy")
    created_by_name = serializers.SerializerMethodField()

    def get_created_by_name(self, row) -> str:
        return self.context["names"].get(row["by"], "")


class PosOrderSerializer(serializers.ModelSerializer):
    outlet_name = serializers.CharField(source="outlet.name")
    table_number = serializers.SerializerMethodField()
    register_name = serializers.CharField(source="session.register.name")
    server_name = serializers.SerializerMethodField()
    lines = serializers.SerializerMethodField()
    # Prix hors taxes seulement ; sinon le total suffit.
    subtotal = serializers.SerializerMethodField()
    tax = serializers.SerializerMethodField()
    total = serializers.SerializerMethodField()

    class Meta:
        model = Order
        fields = [
            "id",
            "number",
            "business_date",
            "outlet_id",
            "outlet_name",
            "table_number",
            "register_name",
            "server_name",
            "mode",
            "covers",
            "currency",
            "prices_include_tax",
            "status",
            "cancel_reason",
            "opened_at",
            "lines",
            "subtotal",
            "tax",
            "total",
            "version",
        ]

    def to_representation(self, order):
        self._summary = orders.summary(order)
        return super().to_representation(order)

    def _amount(self, name):
        value = self._summary[name]
        return None if value is None else str(value)

    def get_table_number(self, order) -> str | None:
        return order.table.number if order.table_id else None

    def get_server_name(self, order) -> str:
        return self._summary["names"].get(order.server_id, "")

    @extend_schema_field(PosOrderLineSerializer(many=True))
    def get_lines(self, order):
        return PosOrderLineSerializer(self._summary["lines"], many=True, context=self._summary).data

    def get_subtotal(self, order) -> str | None:
        return self._amount("subtotal")

    def get_tax(self, order) -> str | None:
        return self._amount("tax")

    def get_total(self, order) -> str:
        return str(self._summary["total"])


class OrderInput(serializers.Serializer):
    outlet_id = serializers.UUIDField()
    # Sans table : vente au comptoir.
    table_id = serializers.UUIDField(required=False, allow_null=True)
    covers = serializers.IntegerField(min_value=1, max_value=999, required=False, allow_null=True)
    session_id = serializers.UUIDField(required=False, allow_null=True)
    share = serializers.BooleanField(required=False, default=False)


class CoversInput(serializers.Serializer):
    version = serializers.IntegerField()
    covers = serializers.IntegerField(min_value=1, max_value=999)


class OrderCancelInput(serializers.Serializer):
    version = serializers.IntegerField()
    reason = serializers.CharField(max_length=300, required=False, allow_blank=True, default="")


class LineDetails(serializers.Serializer):
    option_ids = serializers.ListField(child=serializers.UUIDField(), required=False, max_length=50)
    guest = serializers.IntegerField(min_value=1, max_value=999, required=False, allow_null=True)
    course = serializers.ChoiceField(
        choices=OrderLine.Course.choices, required=False, allow_blank=True
    )
    note = serializers.CharField(max_length=140, required=False, allow_blank=True)
    allergy = serializers.CharField(max_length=140, required=False, allow_blank=True)


class PosLineInput(LineDetails):
    # Créé par l'appareil : renvoyée après une coupure, la saisie ne compte qu'une fois.
    operation_id = serializers.UUIDField()
    item_id = serializers.UUIDField()
    quantity = serializers.IntegerField(min_value=1, max_value=999, required=False, default=1)
    unit_price = serializers.DecimalField(
        max_digits=18, decimal_places=4, min_value=0, required=False, allow_null=True
    )


class PosLineEdit(LineDetails):
    version = serializers.IntegerField(help_text="Version de la commande")
    quantity = serializers.IntegerField(min_value=1, max_value=999, required=False)


class OrderView(OrderAccess):
    model = Order

    def shown(self, order, status=200):
        return Response(PosOrderSerializer(order).data, status=status)


@headers
class OrderListView(OrderView):
    required = {"POST": "order.create"}

    @extend_schema(parameters=[KEY_HEADER], request=OrderInput, responses={201: PosOrderSerializer})
    def post(self, request):
        order = orders.open_order(
            establishment_id=self.establishment_id,
            actor=self.actor(request),
            key=request.headers.get("Idempotency-Key", "")[:100],
            **valid(OrderInput, request),
        )
        return self.shown(order, 201)


@headers
class OrderDetailView(OrderView):
    required = {"GET": "order.view", "PATCH": "order.create"}

    @extend_schema(responses=PosOrderSerializer)
    def get(self, request, pk):
        self.here().get(pk=pk)
        return self.shown(orders.get(pk, self.actor(request)))

    @extend_schema(request=CoversInput, responses=PosOrderSerializer)
    def patch(self, request, pk):
        self.here().get(pk=pk)
        data = valid(CoversInput, request)
        return self.shown(
            orders.set_covers(
                pk,
                actor=self.actor(request),
                expected_version=data["version"],
                covers=data["covers"],
            )
        )


@headers
class OrderCancelView(OrderView):
    """Avant tout envoi ; une ligne envoyée s'annulera avec `order.cancel` (lot V-L3)."""

    required = {"POST": "order.create"}

    @extend_schema(request=OrderCancelInput, responses=PosOrderSerializer)
    def post(self, request, pk):
        self.here().get(pk=pk)
        data = valid(OrderCancelInput, request)
        return self.shown(
            orders.cancel(
                pk,
                actor=self.actor(request),
                expected_version=data["version"],
                reason=data["reason"],
            )
        )


@headers
class OrderLineListView(OrderView):
    required = {"POST": "order.create"}

    @extend_schema(request=PosLineInput, responses=PosOrderSerializer)
    def post(self, request, pk):
        self.here().get(pk=pk)
        return self.shown(
            orders.add_line(pk, actor=self.actor(request), **valid(PosLineInput, request))
        )


@headers
class OrderLineDetailView(OrderView):
    model = OrderLine
    required = {"PATCH": "order.create", "DELETE": "order.create"}

    def here(self, model=None):
        return OrderLine.objects.filter(order__establishment_id=self.establishment_id)

    @extend_schema(request=PosLineEdit, responses=PosOrderSerializer)
    def patch(self, request, pk):
        self.here().get(pk=pk)
        data = valid(PosLineEdit, request)
        return self.shown(
            orders.update_line(
                pk, actor=self.actor(request), expected_version=data.pop("version"), **data
            )
        )

    @extend_schema(
        parameters=[OpenApiParameter("version", int, required=True)], responses=PosOrderSerializer
    )
    def delete(self, request, pk):
        self.here().get(pk=pk)
        version = serializers.IntegerField().run_validation(request.query_params.get("version"))
        return self.shown(
            orders.remove_line(pk, actor=self.actor(request), expected_version=version)
        )
