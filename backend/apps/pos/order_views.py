"""Plan de salle et commandes : /api/v1/pos/… (section 4 ; lot V-L2)."""

from drf_spectacular.utils import OpenApiParameter, extend_schema, extend_schema_field
from rest_framework import serializers
from rest_framework.response import Response

from apps.core.errors import NotFound
from apps.core.errors_identity import PermissionRefused

from .models import (
    Bill,
    BillLine,
    Inclusion,
    LineDiscount,
    Meal,
    Order,
    OrderLine,
    OrderMenu,
    Outlet,
    Pin,
    PreparationTicket,
    Station,
    Table,
)
from .services import (
    banquets,
    bills,
    floor,
    orders,
    pins,
    preparation,
    reservations,
    rooms,
    set_menus,
    terminals,
)
from .services.clock import local_now, zone
from .views import (
    HOUR,
    TERMINAL_HEADER,
    CategorySerializer,
    OptionGroupSerializer,
    PosItemSerializer,
    PosView,
    StationSerializer,
    headers,
    valid,
)

KEY_HEADER = OpenApiParameter("Idempotency-Key", str, OpenApiParameter.HEADER, required=True)
MONEY = {"max_digits": 18, "decimal_places": None}


class OrderAccess(PosView):
    """Un serveur voit ses commandes ; les autres demandent `order.view_all` (RG-CMD-07)."""

    def actor(self, request):
        return pins.actor(self.rights, self.establishment_id, self.person_id)

    def approver(self, approval):
        """Responsable qui donne son accord avec son PIN, ou None (RG-SRV-04)."""
        if not approval or pins.cancels_alone(self.rights, self.establishment_id):
            return None
        terminal = self.terminal()
        return self.counted(lambda: pins.approve(terminal, approval["pin_id"], approval["pin"]))

    def agreeing(self, approval):
        """Le même, avec ses propres droits : une remise a un plafond (RG-ADD-05)."""
        if not approval:
            return None
        terminal = self.terminal()
        return self.counted(lambda: pins.approver(terminal, approval["pin_id"], approval["pin"]))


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
    # Un plat attend d'être servi ; une saisie n'est pas envoyée.
    ready = serializers.BooleanField()
    unsent = serializers.BooleanField()
    # L'addition est demandée.
    billed = serializers.BooleanField()

    class Meta:
        model = Order
        fields = [
            "id",
            "number",
            "table_id",
            "mode",
            "room",
            "contact_name",
            "covers",
            "server_name",
            "opened_at",
            "accessible",
            "ready",
            "unsent",
            "billed",
        ]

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


class AnnouncedReservationSerializer(serializers.Serializer):
    """Table réservée dont l'heure approche (4.1)."""

    id = serializers.UUIDField()
    table_id = serializers.UUIDField(allow_null=True)
    name = serializers.CharField()
    covers = serializers.IntegerField()
    note = serializers.CharField()
    time = serializers.SerializerMethodField()
    version = serializers.IntegerField()

    def get_time(self, row) -> str:
        return f"{row.starts_at.astimezone(zone(row.establishment_id)):%H:%M}"


class ServiceSerializer(serializers.Serializer):
    outlet_id = serializers.UUIDField()
    columns = serializers.IntegerField()
    areas = PlanAreaSerializer(many=True)
    orders = OpenOrderSerializer(many=True)
    sessions = ServiceSessionSerializer(many=True)
    reservations = AnnouncedReservationSerializer(many=True)
    # Commandes en chambre possibles ici.
    room_service = serializers.BooleanField()
    # Heure du lieu, celle des commandes à heure prévue ; l'appareil peut en avoir une autre.
    now = serializers.CharField()


@headers
class ServiceView(OrderAccess):
    model = Outlet
    required = {"GET": "order.view"}

    @extend_schema(responses=ServiceSerializer)
    def get(self, request, pk):
        outlet = self.here().get(pk=pk)
        return Response(service_of(outlet, self.actor(request), reservations.announced(outlet)))


def service_of(outlet, actor, announced) -> dict:
    """Ce que montre le plan de salle."""
    opened = list(orders.open_in(outlet))
    body = {
        "outlet_id": outlet.pk,
        "columns": floor.COLUMNS,
        "areas": floor.plan(outlet),
        "orders": opened,
        "sessions": orders.sessions(outlet),
        "reservations": announced,
        "room_service": bool(orders.serves_rooms(outlet)),
        "now": f"{local_now(outlet.establishment_id):%H:%M}",
    }
    names = orders.names(order.server_id for order in opened)
    return ServiceSerializer(body, context={"actor": actor, "names": names}).data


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


class LineDiscountSerializer(serializers.ModelSerializer):
    requested_by_name = serializers.SerializerMethodField()
    # Vide : accordé sans avoir besoin d'un accord.
    approved_by_name = serializers.SerializerMethodField()

    class Meta:
        model = LineDiscount
        fields = [
            "id",
            "kind",
            "quantity",
            "percent",
            "reason",
            "requested_by_name",
            "approved_by_name",
        ]

    def get_requested_by_name(self, row) -> str:
        return self.context["names"].get(row.requested_by_id, "")

    def get_approved_by_name(self, row) -> str:
        return self.context["names"].get(row.approved_by_id, "")


class PosLineOptionSerializer(serializers.Serializer):
    option_id = serializers.UUIDField()
    name = serializers.CharField()
    kind = serializers.ChoiceField(choices=["choix", "retrait"])
    price = serializers.DecimalField(**MONEY)


class CancellationSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    quantity = serializers.IntegerField()
    reason = serializers.CharField()
    prepared = serializers.BooleanField()
    requested_by_name = serializers.SerializerMethodField()
    # Vide : annulé sans avoir besoin d'un accord.
    approved_by_name = serializers.SerializerMethodField()
    created_at = serializers.DateTimeField()

    def get_requested_by_name(self, row) -> str:
        return self.context["names"].get(row.requested_by_id, "")

    def get_approved_by_name(self, row) -> str:
        return self.context["names"].get(row.approved_by_id, "")


class OrderTicketSerializer(serializers.ModelSerializer):
    station_name = serializers.CharField(source="station.name")

    class Meta:
        model = PreparationTicket
        fields = ["id", "number", "station_name", "status", "sent_at", "ready_at"]


class LineInclusionSerializer(serializers.ModelSerializer):
    class Meta:
        model = Inclusion
        fields = ["id", "quantity", "meal", "room", "event_number", "guest"]


class PosOrderLineSerializer(serializers.Serializer):
    id = serializers.UUIDField(source="line.pk")
    item_id = serializers.UUIDField(source="line.item_id")
    name = serializers.CharField(source="line.name")
    quantity = serializers.IntegerField(source="line.quantity")
    cancelled_quantity = serializers.IntegerField(source="line.cancelled_quantity")
    status = serializers.ChoiceField(source="line.status", choices=OrderLine.Status.choices)
    ticket_id = serializers.UUIDField(source="line.ticket_id", allow_null=True)
    cancellations = CancellationSerializer(source="line.cancellations", many=True)
    # Options comprises ; la quantité non annulée s'applique ensuite.
    unit_price = serializers.DecimalField(source="unit", **MONEY)
    # Remise déduite ; ce qu'un séjour comprend ou ce qui est offert n'y compte pas.
    amount = serializers.DecimalField(**MONEY)
    # Montant de la remise de la ligne.
    reduction = serializers.DecimalField(source="less", **MONEY)
    discount = LineDiscountSerializer(allow_null=True)
    # Menu composé dont la ligne fait partie.
    menu_id = serializers.UUIDField(source="line.menu_id", allow_null=True)
    menu_name = serializers.SerializerMethodField()
    # Repas que l'article peut servir ; vide : aucun.
    meal = serializers.ChoiceField(source="line.item.meal", choices=Meal.choices, allow_blank=True)
    inclusions = LineInclusionSerializer(source="included", many=True)
    options = PosLineOptionSerializer(many=True)
    guest = serializers.IntegerField(source="line.guest", allow_null=True)
    course = serializers.ChoiceField(
        source="line.course", choices=OrderLine.Course.choices, allow_blank=True
    )
    note = serializers.CharField(source="line.note")
    allergy = serializers.CharField(source="line.allergy")
    created_by_name = serializers.SerializerMethodField()

    def get_menu_name(self, row) -> str:
        return row["line"].menu.name if row["line"].menu_id else ""

    def get_created_by_name(self, row) -> str:
        return self.context["names"].get(row["by"], "")


class OrderBillLineSerializer(serializers.ModelSerializer):
    line_id = serializers.UUIDField()

    class Meta:
        model = BillLine
        fields = ["id", "line_id", "label", "quantity", "total"]


class OrderBillSerializer(serializers.ModelSerializer):
    """Part de la commande, pour la salle."""

    rank = serializers.IntegerField()
    invoice_number = serializers.SerializerMethodField()
    lines = OrderBillLineSerializer(many=True)
    # Chambre qui porte cette part.
    room = serializers.SerializerMethodField()
    # Événement au compte duquel elle est portée.
    event_number = serializers.SerializerMethodField()
    # Le membre dont les points servent ; vide sans remise de fidélité.
    loyalty_member = serializers.SerializerMethodField()
    loyalty_points = serializers.IntegerField()
    loyalty_discount = serializers.DecimalField(max_digits=18, decimal_places=4)

    class Meta:
        model = Bill
        fields = [
            "id",
            "rank",
            "guest",
            "currency",
            "total",
            # Remise sur toute la part, déjà déduite.
            "discount",
            "discount_percent",
            "discount_reason",
            "loyalty_points",
            "loyalty_discount",
            "loyalty_member",
            "status",
            "invoice_number",
            "left_due",
            "room",
            "event_number",
            "lines",
        ]

    def get_loyalty_member(self, bill) -> str:
        return bill.customer.display_name if bill.loyalty_ref and bill.customer_id else ""

    def get_event_number(self, bill) -> str | None:
        return next((row.event_number for row in bill.event_charges.all()), None)

    def get_room(self, bill) -> str | None:
        return next((row.room for row in bill.room_charges.all()), None)

    def get_invoice_number(self, bill) -> str | None:
        return bill.invoice.number if bill.invoice_id else None


class PosOrderSerializer(serializers.ModelSerializer):
    outlet_name = serializers.CharField(source="outlet.name")
    table_number = serializers.SerializerMethodField()
    register_name = serializers.CharField(source="session.register.name")
    # Commande qui a repris les lignes de celle-ci.
    merged_into_number = serializers.SerializerMethodField()
    server_name = serializers.SerializerMethodField()
    lines = serializers.SerializerMethodField()
    tickets = serializers.SerializerMethodField()
    # Prix hors taxes seulement ; sinon le total suffit.
    subtotal = serializers.SerializerMethodField()
    tax = serializers.SerializerMethodField()
    total = serializers.SerializerMethodField()
    # Parts en vigueur ; vide tant que l'addition n'est pas demandée.
    bills = serializers.SerializerMethodField()
    # Au comptoir : le paiement avant la préparation.
    pay_first = serializers.SerializerMethodField()
    # À emporter ou en chambre : jour et heure attendus, à l'horloge du lieu.
    due_day = serializers.SerializerMethodField()
    due_time = serializers.SerializerMethodField()
    # Hôtel dont les clients peuvent mettre l'addition sur leur chambre ; vide : aucun.
    hotel_name = serializers.SerializerMethodField()
    # Des événements sont servis d'ici ; `event_*` : celui de cette commande.
    serves_events = serializers.SerializerMethodField()
    event_id = serializers.UUIDField(source="event_ref", allow_null=True)

    class Meta:
        model = Order
        fields = [
            "id",
            "number",
            "business_date",
            "outlet_id",
            "outlet_name",
            "table_number",
            "session_id",
            "register_name",
            "server_name",
            "mode",
            "covers",
            "contact_name",
            "contact_phone",
            "room",
            "due_day",
            "due_time",
            "currency",
            "prices_include_tax",
            "status",
            "cancel_reason",
            "merged_into_id",
            "merged_into_number",
            "opened_at",
            "lines",
            "tickets",
            "subtotal",
            "tax",
            "total",
            "bills",
            "pay_first",
            "hotel_name",
            "serves_events",
            "event_id",
            "event_number",
            "event_title",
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

    def get_merged_into_number(self, order) -> int | None:
        return order.merged_into.number if order.merged_into_id else None

    def get_server_name(self, order) -> str:
        return self._summary["names"].get(order.server_id, "")

    @extend_schema_field(PosOrderLineSerializer(many=True))
    def get_lines(self, order):
        return PosOrderLineSerializer(self._summary["lines"], many=True, context=self._summary).data

    @extend_schema_field(OrderTicketSerializer(many=True))
    def get_tickets(self, order):
        rows = order.tickets.select_related("station").order_by("number")
        return OrderTicketSerializer(rows, many=True).data

    @extend_schema_field(OrderBillSerializer(many=True))
    def get_bills(self, order):
        return OrderBillSerializer(bills.of(order), many=True).data

    def get_pay_first(self, order) -> bool:
        return bills.pays_first(order)

    def get_due_day(self, order) -> str | None:
        if not order.due_at:
            return None
        return f"{order.due_at.astimezone(zone(order.establishment_id)):%Y-%m-%d}"

    def get_due_time(self, order) -> str | None:
        return orders.local_time(order)

    def get_hotel_name(self, order) -> str | None:
        found = rooms.hotel(order.establishment_id)
        return found.name if found else None

    def get_serves_events(self, order) -> bool:
        return banquets.place(order.establishment_id) is not None

    def get_subtotal(self, order) -> str | None:
        return self._amount("subtotal")

    def get_tax(self, order) -> str | None:
        return self._amount("tax")

    def get_total(self, order) -> str:
        return str(self._summary["total"])


class ContactInput(serializers.Serializer):
    """À emporter : un nom et une heure ; en chambre : un numéro et une heure (4.7)."""

    contact_name = serializers.CharField(max_length=100, required=False, allow_blank=True)
    contact_phone = serializers.CharField(max_length=30, required=False, allow_blank=True)
    room = serializers.CharField(max_length=20, required=False, allow_blank=True)
    due_time = serializers.RegexField(HOUR, required=False, help_text="Heure du lieu, HH:MM")


class OrderInput(ContactInput):
    outlet_id = serializers.UUIDField()
    # Absent : sur place avec une table, au comptoir sans table.
    mode = serializers.ChoiceField(choices=Order.Mode.choices, required=False)
    # Sans table : vente au comptoir.
    table_id = serializers.UUIDField(required=False, allow_null=True)
    covers = serializers.IntegerField(min_value=1, max_value=999, required=False, allow_null=True)
    session_id = serializers.UUIDField(required=False, allow_null=True)
    share = serializers.BooleanField(required=False, default=False)


class OrderEdit(ContactInput):
    version = serializers.IntegerField()
    covers = serializers.IntegerField(min_value=1, max_value=999, required=False)


class PinApprovalInput(serializers.Serializer):
    pin_id = serializers.UUIDField()
    pin = serializers.CharField(max_length=8, write_only=True)


class OrderCancelInput(serializers.Serializer):
    version = serializers.IntegerField()
    reason = serializers.CharField(max_length=300, required=False, allow_blank=True, default="")
    # Déjà préparé : la marchandise est perdue. Forcé pour ce que le poste a déclaré prêt.
    prepared = serializers.BooleanField(required=False, default=False)
    # Accord d'un responsable, si la personne ne peut pas annuler seule ce qui est envoyé.
    approval = PinApprovalInput(required=False, allow_null=True)


class LineCancelInput(OrderCancelInput):
    # Absente : toute la quantité encore active.
    quantity = serializers.IntegerField(min_value=1, max_value=999, required=False)


class SendInput(serializers.Serializer):
    version = serializers.IntegerField()
    operation_id = serializers.UUIDField()
    # Absent : tout ce qui est saisi ; sinon ces étapes, "" pour les lignes sans étape.
    courses = serializers.ListField(
        child=serializers.ChoiceField(choices=OrderLine.Course.choices, allow_blank=True),
        required=False,
        min_length=1,
        max_length=4,
    )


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

    @extend_schema(request=OrderEdit, responses=PosOrderSerializer)
    def patch(self, request, pk):
        self.here().get(pk=pk)
        data = valid(OrderEdit, request)
        return self.shown(
            orders.update(
                pk, actor=self.actor(request), expected_version=data.pop("version"), **data
            )
        )


@headers
class OrderCancelView(OrderView):
    """Avant tout envoi, le serveur seul ; ensuite avec `order.cancel` ou un accord."""

    required = {"POST": "order.create"}

    @extend_schema(request=OrderCancelInput, responses=PosOrderSerializer)
    def post(self, request, pk):
        self.here().get(pk=pk)
        data = valid(OrderCancelInput, request)
        approver_id = self.approver(data.pop("approval", None))
        return self.shown(
            orders.cancel(
                pk,
                actor=self.actor(request),
                expected_version=data.pop("version"),
                approver_id=approver_id,
                **data,
            )
        )


@headers
class OrderSendView(OrderView):
    required = {"POST": "order.create"}

    @extend_schema(request=SendInput, responses=PosOrderSerializer)
    def post(self, request, pk):
        self.here().get(pk=pk)
        data = valid(SendInput, request)
        return self.shown(
            preparation.send(
                pk, actor=self.actor(request), expected_version=data.pop("version"), **data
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


@headers
class LineCancelView(OrderView):
    """Ligne envoyée : avec `order.cancel` sans plafond, ou l'accord d'un responsable."""

    model = OrderLine
    required = {"POST": "order.create"}
    here = OrderLineDetailView.here

    @extend_schema(request=LineCancelInput, responses=PosOrderSerializer)
    def post(self, request, pk):
        self.here().get(pk=pk)
        data = valid(LineCancelInput, request)
        approver_id = self.approver(data.pop("approval", None))
        return self.shown(
            preparation.cancel_line(
                pk,
                actor=self.actor(request),
                expected_version=data.pop("version"),
                approver_id=approver_id,
                **data,
            )
        )


# Menus composés (EF-POS-04).


class MenuChoiceInput(serializers.Serializer):
    step_id = serializers.UUIDField()
    item_id = serializers.UUIDField()
    option_ids = serializers.ListField(
        child=serializers.UUIDField(), required=False, default=list, max_length=50
    )
    note = serializers.CharField(max_length=140, required=False, allow_blank=True, default="")
    allergy = serializers.CharField(max_length=140, required=False, allow_blank=True, default="")


class OrderMenuInput(serializers.Serializer):
    operation_id = serializers.UUIDField()
    item_id = serializers.UUIDField(help_text="Article de la carte qui est un menu")
    quantity = serializers.IntegerField(min_value=1, max_value=999, required=False, default=1)
    guest = serializers.IntegerField(min_value=1, max_value=999, required=False, allow_null=True)
    choices = MenuChoiceInput(many=True, max_length=20)


@headers
class OrderMenusView(OrderView):
    required = {"POST": "order.create"}

    @extend_schema(request=OrderMenuInput, responses=PosOrderSerializer)
    def post(self, request, pk):
        self.here().get(pk=pk)
        return self.shown(
            set_menus.add(pk, actor=self.actor(request), **valid(OrderMenuInput, request))
        )


@headers
class OrderMenuView(OrderView):
    """Retire un menu entier, tant que rien n'en est parti."""

    model = OrderMenu
    required = {"DELETE": "order.create"}

    @extend_schema(
        parameters=[OpenApiParameter("version", int, required=True)], responses=PosOrderSerializer
    )
    def delete(self, request, pk):
        OrderMenu.objects.get(pk=pk, order__establishment_id=self.establishment_id)
        version = serializers.IntegerField().run_validation(request.query_params.get("version"))
        return self.shown(set_menus.remove(pk, actor=self.actor(request), expected_version=version))


# Écran de préparation (5.2) : aucun prix, aucun client.


class TicketCancellationSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    quantity = serializers.IntegerField()
    reason = serializers.CharField()


class TicketLineSerializer(serializers.ModelSerializer):
    # Ce qu'il reste à préparer ; zéro si tout est annulé.
    quantity = serializers.IntegerField(source="active_quantity")
    options = serializers.SerializerMethodField()
    unread = TicketCancellationSerializer(many=True)

    class Meta:
        model = OrderLine
        fields = [
            "id",
            "name",
            "short_name",
            "quantity",
            "guest",
            "course",
            "note",
            "allergy",
            "options",
            "unread",
        ]

    @extend_schema_field(
        serializers.ListField(child=serializers.DictField(child=serializers.CharField()))
    )
    def get_options(self, line):
        rows = sorted(line.options.all(), key=lambda o: o.position)
        return [{"name": o.name, "kind": o.kind} for o in rows]


class PreparationTicketSerializer(serializers.ModelSerializer):
    station_name = serializers.CharField(source="station.name")
    order_number = serializers.IntegerField(source="order.number")
    outlet_name = serializers.CharField(source="order.outlet.name")
    mode = serializers.ChoiceField(source="order.mode", choices=Order.Mode.choices)
    room = serializers.CharField(source="order.room")
    contact_name = serializers.CharField(source="order.contact_name")
    due_time = serializers.SerializerMethodField()
    table_number = serializers.SerializerMethodField()
    covers = serializers.IntegerField(source="order.covers", allow_null=True)
    server_name = serializers.SerializerMethodField()
    # Seulement ce qui reste à préparer ou une annulation à lire.
    lines = serializers.SerializerMethodField()

    class Meta:
        model = PreparationTicket
        fields = [
            "id",
            "number",
            "station_id",
            "station_name",
            "status",
            "order_number",
            "outlet_name",
            "mode",
            "room",
            "contact_name",
            "due_time",
            "table_number",
            "covers",
            "server_name",
            "sent_at",
            "ready_at",
            # Saisi pendant une coupure : peut-être déjà annoncé de vive voix.
            "offline",
            # Avis de changement de table ou de commande, tant qu'il n'est pas lu.
            "moved_from",
            "lines",
        ]

    def get_table_number(self, ticket) -> str | None:
        return ticket.order.table.number if ticket.order.table_id else None

    def get_due_time(self, ticket) -> str | None:
        return orders.local_time(ticket.order)

    def get_server_name(self, ticket) -> str:
        return self.context["names"].get(ticket.sent_by_id, "")

    @extend_schema_field(TicketLineSerializer(many=True))
    def get_lines(self, ticket):
        rows = [line for line in ticket.lines.all() if line.active_quantity or line.unread]
        return TicketLineSerializer(rows, many=True).data


class AcknowledgeInput(serializers.Serializer):
    cancellation_ids = serializers.ListField(
        child=serializers.UUIDField(), required=False, default=list, max_length=200
    )
    # Avis de changement lu, tel qu'il était affiché.
    moved_from = serializers.CharField(max_length=60, required=False, allow_blank=True, default="")


class TicketView(PosView):
    model = PreparationTicket

    def shown(self, station_id=None):
        rows = list(preparation.board(self.establishment_id, station_id))
        context = {"names": orders.names(row.sent_by_id for row in rows)}
        return Response(PreparationTicketSerializer(rows, many=True, context=context).data)


STATION = OpenApiParameter("station", str, required=False, description="Un seul poste")


@headers
class TicketListView(TicketView):
    required = {"GET": "preparation.execute"}

    @extend_schema(parameters=[STATION], responses=PreparationTicketSerializer(many=True))
    def get(self, request):
        station_id = request.query_params.get("station")
        if station_id:
            station_id = self.here(Station).get(pk=station_id).pk
        return self.shown(station_id)


@headers
@extend_schema(request=None, responses={204: None})
class TicketActionView(TicketView):
    """« Commencé » ou « prêt », selon la route."""

    required = {"POST": "preparation.execute"}
    perform = None

    def post(self, request, pk):
        self.here().get(pk=pk)
        type(self).perform(pk)
        return Response(status=204)


class TicketStartView(TicketActionView):
    perform = preparation.start


class TicketReadyView(TicketActionView):
    perform = preparation.ready


@headers
class TicketAcknowledgeView(TicketView):
    required = {"POST": "preparation.execute"}

    @extend_schema(request=AcknowledgeInput, responses={204: None})
    def post(self, request, pk):
        self.here().get(pk=pk)
        preparation.acknowledge(pk, **valid(AcknowledgeInput, request))
        return Response(status=204)


@headers
class TicketServeView(OrderView):
    """En salle : le serveur a porté les plats."""

    model = PreparationTicket
    required = {"POST": "order.create"}

    @extend_schema(request=None, responses=PosOrderSerializer)
    def post(self, request, pk):
        self.here().get(pk=pk)
        return self.shown(preparation.serve(pk, actor=self.actor(request)))


@headers
class PreparationStationsView(PosView):
    """Postes proposés à l'écran de préparation, sans le droit de les régler."""

    required = {"GET": "preparation.execute"}

    @extend_schema(responses=StationSerializer(many=True))
    def get(self, request):
        return Response(
            StationSerializer(self.listed(request, Station).order_by("name"), many=True).data
        )


# Codes PIN (8.5).


class PersonSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    name = serializers.CharField()
    # Peut donner son accord à une annulation, à une remise, à un offert.
    approves = serializers.BooleanField()
    discounts = serializers.BooleanField()
    offers = serializers.BooleanField()


class TerminalServersSerializer(serializers.Serializer):
    lock_seconds = serializers.IntegerField()
    servers = PersonSerializer(many=True)


class ServerSessionSerializer(serializers.Serializer):
    """Le jeton ne se relit pas ; l'écran le perd en se verrouillant."""

    id = serializers.UUIDField()
    name = serializers.CharField()
    token = serializers.CharField()
    permissions = serializers.ListField(child=serializers.CharField())
    cancels_alone = serializers.BooleanField()


KEY = OpenApiParameter(TERMINAL_HEADER, str, OpenApiParameter.HEADER, required=True)


@headers
class TerminalServersView(PosView):
    """E90 : les noms proposés à l'écran verrouillé d'un terminal déclaré."""

    required = {"GET": "order.view"}

    @extend_schema(
        parameters=[OpenApiParameter(TERMINAL_HEADER, str, OpenApiParameter.HEADER)],
        responses=TerminalServersSerializer,
    )
    def get(self, request):
        declared = bool(request.headers.get(TERMINAL_HEADER))
        if declared:
            self.terminal()
        body = {
            "lock_seconds": pins.lock_seconds(self.establishment_id),
            # Appareil non déclaré : aucun PIN n'y sert, aucun nom n'est donné.
            "servers": pins.people(self.establishment_id) if declared else [],
        }
        return Response(TerminalServersSerializer(body).data)


@headers
class PinLoginView(PosView):
    required = {"POST": "order.view"}

    @extend_schema(
        parameters=[KEY], request=PinApprovalInput, responses={200: ServerSessionSerializer}
    )
    def post(self, request):
        data = valid(PinApprovalInput, request)
        terminal = self.terminal()
        pin, token = self.counted(lambda: pins.login(terminal, data["pin_id"], data["pin"]))
        held, user_id = pins.rights_of(pin), pin.membership.user_id
        body = {
            "id": pin.pk,
            "name": orders.names([user_id]).get(user_id, ""),
            "token": token,
            "permissions": sorted(c for c in pins.ALLOWED if held.has(c, self.establishment_id)),
            "cancels_alone": pins.cancels_alone(held, self.establishment_id),
        }
        return Response(ServerSessionSerializer(body).data)


@headers
class TerminalLockView(PosView):
    required = {"POST": "order.view"}

    @extend_schema(parameters=[KEY], request=None, responses={204: None})
    def post(self, request):
        terminals.lock(self.terminal())
        return Response(status=204)


class PinRowSerializer(PersonSerializer):
    set_at = serializers.DateTimeField()


class MyPinSerializer(serializers.Serializer):
    set_at = serializers.DateTimeField(allow_null=True)


class MyPinInput(serializers.Serializer):
    password = serializers.CharField(max_length=200, write_only=True)
    pin = serializers.CharField(max_length=8, write_only=True)


@headers
class PinListView(PosView):
    required = {"GET": "pos_config.manage"}

    @extend_schema(responses=PinRowSerializer(many=True))
    def get(self, request):
        return Response(PinRowSerializer(pins.people(self.establishment_id), many=True).data)


@headers
class PinDetailView(PosView):
    """Un responsable retire un code oublié ou divulgué ; il ne le choisit jamais."""

    required = {"DELETE": "pos_config.manage"}

    @extend_schema(request=None, responses={204: None})
    def delete(self, request, pk):
        if pk not in {row["id"] for row in pins.people(self.establishment_id)}:
            raise NotFound
        pins.remove(Pin.objects.get(pk=pk))
        return Response(status=204)


@headers
class MyPinView(PosView):
    required = {"GET": "order.view", "PUT": "order.view"}

    @extend_schema(responses=MyPinSerializer)
    def get(self, request):
        pin = Pin.objects.filter(membership=self.membership).first() if self.membership else None
        return Response(MyPinSerializer({"set_at": pin and pin.set_at}).data)

    @extend_schema(request=MyPinInput, responses=MyPinSerializer)
    def put(self, request):
        if self.server or self.membership is None:
            raise PermissionRefused("Un code PIN se choisit depuis son propre compte.")
        data = valid(MyPinInput, request)
        pin = self.counted(
            lambda: pins.define(
                self.membership, user=request.user, password=data["password"], code=data["pin"]
            )
        )
        return Response(MyPinSerializer({"set_at": pin.set_at}).data)
