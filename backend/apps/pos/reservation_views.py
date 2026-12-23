"""Réservations de tables, commandes à emporter et en chambre (4.2 et 4.7 ; lot V-L8)."""

from uuid import UUID

from drf_spectacular.utils import OpenApiParameter, extend_schema, extend_schema_field
from rest_framework import serializers
from rest_framework.response import Response

from apps.core.tenant import ESTABLISHMENT_HEADER

from .models import Order, Outlet, RecordStatus, TableReminder, TableReservation
from .move_views import OrderServerSerializer
from .order_views import (
    KEY_HEADER,
    OrderAccess,
    PlanTableSerializer,
    PosOrderSerializer,
)
from .services import moves, orders, preparation, reservations
from .services.clock import local_now, zone
from .views import HOUR, headers, valid

MANAGE, OVERRIDE = "table_reservation.manage", "table_reservation.override"


# À emporter et en chambre (E95).


class ScheduledOrderSerializer(serializers.ModelSerializer):
    outlet_name = serializers.CharField(source="outlet.name")
    server_name = serializers.SerializerMethodField()
    due_day = serializers.SerializerMethodField()
    due_time = serializers.SerializerMethodField()
    progress = serializers.ChoiceField(choices=["a_envoyer", "en_preparation", "prete", "remise"])
    paid = serializers.SerializerMethodField()
    # Faux : la commande d'un autre ; son téléphone n'est pas montré.
    accessible = serializers.SerializerMethodField()
    contact_phone = serializers.SerializerMethodField()

    class Meta:
        model = Order
        fields = [
            "id",
            "number",
            "outlet_id",
            "outlet_name",
            "mode",
            "contact_name",
            "contact_phone",
            "room",
            "due_at",
            "due_day",
            "due_time",
            "server_name",
            "progress",
            "paid",
            "accessible",
        ]

    def get_server_name(self, order) -> str:
        return self.context["names"].get(order.server_id, "")

    def get_due_day(self, order) -> str:
        return f"{order.due_at.astimezone(self.context['zone']):%Y-%m-%d}"

    def get_due_time(self, order) -> str:
        return f"{order.due_at.astimezone(self.context['zone']):%H:%M}"

    def get_paid(self, order) -> bool:
        return order.status == Order.Status.CLOSED

    def get_accessible(self, order) -> bool:
        return orders.visible(order, self.context["actor"])

    def get_contact_phone(self, order) -> str:
        return order.contact_phone if self.get_accessible(order) else ""


class ScheduledListSerializer(serializers.Serializer):
    # Jour de l'horloge du lieu : une commande attendue demain montre sa date.
    today = serializers.DateField()
    orders = ScheduledOrderSerializer(many=True)


@headers
class ScheduledOrdersView(OrderAccess):
    required = {"GET": "order.view"}

    @extend_schema(responses=ScheduledListSerializer)
    def get(self, request):
        rows = orders.scheduled(self.establishment_id)
        context = {
            "actor": self.actor(request),
            "names": orders.names(row.server_id for row in rows),
            "zone": zone(self.establishment_id),
        }
        body = {"today": local_now(self.establishment_id).date(), "orders": rows}
        return Response(ScheduledListSerializer(body, context=context).data)


@headers
class OrderHandOverView(OrderAccess):
    model = Order
    required = {"POST": "order.create"}

    @extend_schema(request=None, responses=PosOrderSerializer)
    def post(self, request, pk):
        self.here().get(pk=pk)
        order = preparation.hand_over(pk, actor=self.actor(request))
        return Response(PosOrderSerializer(order).data)


# Réservations de tables (E96). Jours et heures sont ceux du lieu, jamais de l'appareil.


class TableReservationSerializer(serializers.ModelSerializer):
    outlet_name = serializers.CharField(source="outlet.name")
    table_number = serializers.SerializerMethodField()
    day = serializers.SerializerMethodField()
    time = serializers.SerializerMethodField()
    end_time = serializers.SerializerMethodField()
    duration = serializers.SerializerMethodField()
    # L'heure est passée et personne n'est venu.
    late = serializers.SerializerMethodField()
    order_number = serializers.SerializerMethodField()
    # Dernier rappel ; vide : aucun.
    reminder = serializers.SerializerMethodField()

    class Meta:
        model = TableReservation
        fields = [
            "id",
            "outlet_id",
            "outlet_name",
            "table_id",
            "table_number",
            "day",
            "time",
            "end_time",
            "duration",
            "covers",
            "customer_id",
            "name",
            "phone",
            "email",
            "note",
            "status",
            "late",
            "forced",
            "cancel_reason",
            "order_id",
            "order_number",
            "reminder",
            "version",
        ]

    def _local(self, moment):
        return moment.astimezone(self.context["zone"])

    def get_table_number(self, row) -> str | None:
        return row.table.number if row.table_id else None

    def get_day(self, row) -> str:
        return f"{self._local(row.starts_at):%Y-%m-%d}"

    def get_time(self, row) -> str:
        return f"{self._local(row.starts_at):%H:%M}"

    def get_end_time(self, row) -> str:
        return f"{self._local(row.ends_at):%H:%M}"

    def get_duration(self, row) -> int:
        return int((row.ends_at - row.starts_at).total_seconds() // 60)

    def get_late(self, row) -> bool:
        now = local_now(row.establishment_id)
        return row.status == TableReservation.Status.UPCOMING and row.starts_at <= now

    def get_order_number(self, row) -> int | None:
        return row.order.number if row.order_id else None

    @extend_schema_field(serializers.ChoiceField(choices=["", *TableReminder.Status.values]))
    def get_reminder(self, row):
        sent = [r for r in row.reminders.all() if r.starts_at == row.starts_at]
        return sent[-1].status if sent else ""


class TableReservationDaySerializer(serializers.Serializer):
    day = serializers.DateField()
    count = serializers.IntegerField()
    covers = serializers.IntegerField()


class TableReservationRegisterSerializer(serializers.Serializer):
    """Caisse ouverte, à choisir s'il y en a plusieurs."""

    id = serializers.UUIDField()
    register_name = serializers.CharField(source="register.name")


class TableReservationOutletSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    name = serializers.CharField()
    tables = PlanTableSerializer(many=True)
    sessions = TableReservationRegisterSerializer(many=True)


class TableReservationSetupSerializer(serializers.Serializer):
    """Lieux et tables, sans le droit de voir la carte."""

    today = serializers.DateField()
    outlets = TableReservationOutletSerializer(many=True)
    may_override = serializers.BooleanField()
    # Vrai : la personne peut servir elle-même les clients qu'elle installe.
    may_serve = serializers.BooleanField()
    servers = OrderServerSerializer(many=True)


class TableReservationEdit(serializers.Serializer):
    day = serializers.DateField(required=False)
    time = serializers.RegexField(HOUR, required=False)
    duration = serializers.IntegerField(
        min_value=15, max_value=720, required=False, help_text="En minutes"
    )
    covers = serializers.IntegerField(min_value=1, max_value=999, required=False)
    table_id = serializers.UUIDField(required=False, allow_null=True)
    customer_id = serializers.UUIDField(required=False, allow_null=True)
    name = serializers.CharField(max_length=100, required=False, allow_blank=True)
    phone = serializers.CharField(max_length=30, required=False, allow_blank=True)
    email = serializers.EmailField(required=False, allow_blank=True)
    note = serializers.CharField(max_length=300, required=False, allow_blank=True)
    # Malgré l'avertissement : table déjà réservée ou trop petite.
    force = serializers.BooleanField(required=False, default=False)


class TableReservationInput(TableReservationEdit):
    outlet_id = serializers.UUIDField()
    day = serializers.DateField()
    time = serializers.RegexField(HOUR)
    covers = serializers.IntegerField(min_value=1, max_value=999)


class TableReservationPatch(TableReservationEdit):
    version = serializers.IntegerField()


class TableReservationVersionInput(serializers.Serializer):
    version = serializers.IntegerField()


class TableReservationCancelInput(TableReservationVersionInput):
    reason = serializers.CharField(max_length=300, required=False, allow_blank=True, default="")


class TableReservationSeatInput(TableReservationVersionInput):
    # Absents : ceux de la réservation.
    table_id = serializers.UUIDField(required=False, allow_null=True)
    covers = serializers.IntegerField(min_value=1, max_value=999, required=False, allow_null=True)
    session_id = serializers.UUIDField(required=False, allow_null=True)
    # Absent : la personne elle-même.
    server_id = serializers.UUIDField(required=False, allow_null=True)


class ReservationView(OrderAccess):
    model = TableReservation

    def held(self, code):
        return self.rights.has(code, self.establishment_id)

    def shown(self, rows, many=False, status=200):
        context = {"zone": zone(self.establishment_id)}
        return Response(
            TableReservationSerializer(rows, many=many, context=context).data, status=status
        )


def _date(name, required=False):
    return OpenApiParameter(name, {"type": "string", "format": "date"}, required=required)


OUTLET = OpenApiParameter("outlet", str, required=False, description="Un seul point de vente")


def _given(request, name, default):
    value = request.query_params.get(name)
    return serializers.DateField().run_validation(value) if value else default


@headers
class ReservationListView(ReservationView):
    required = {"GET": MANAGE, "POST": MANAGE}

    def outlet(self, request):
        given = request.query_params.get("outlet")
        return self.here(Outlet).get(pk=given).pk if given else None

    @extend_schema(
        parameters=[_date("day"), OUTLET], responses=TableReservationSerializer(many=True)
    )
    def get(self, request):
        day = _given(request, "day", local_now(self.establishment_id).date())
        rows = reservations.of_day(self.establishment_id, day, self.outlet(request))
        return self.shown(rows, many=True)

    @extend_schema(
        parameters=[KEY_HEADER],
        request=TableReservationInput,
        responses={201: TableReservationSerializer},
    )
    def post(self, request):
        row = reservations.create(
            establishment_id=self.establishment_id,
            key=request.headers.get("Idempotency-Key", "")[:100],
            may_override=self.held(OVERRIDE),
            **valid(TableReservationInput, request),
        )
        return self.shown(row, status=201)


@headers
class ReservationCalendarView(ReservationListView):
    required = {"GET": MANAGE}
    http_method_names = ["get", "head", "options"]

    @extend_schema(
        parameters=[_date("from", True), _date("to", True), OUTLET],
        responses=TableReservationDaySerializer(many=True),
    )
    def get(self, request):
        today = local_now(self.establishment_id).date()
        first = _given(request, "from", today)
        rows = reservations.calendar(
            self.establishment_id, first, _given(request, "to", first), self.outlet(request)
        )
        return Response(TableReservationDaySerializer(rows, many=True).data)


@headers
class ReservationSetupView(ReservationView):
    required = {"GET": MANAGE}

    @extend_schema(responses=TableReservationSetupSerializer)
    def get(self, request):
        outlets = self.here(Outlet).filter(status=RecordStatus.ACTIVE).order_by("name")
        body = {
            "today": local_now(self.establishment_id).date(),
            "outlets": [
                {
                    "id": outlet.pk,
                    "name": outlet.name,
                    "tables": outlet.tables.filter(status=RecordStatus.ACTIVE).order_by("number"),
                    "sessions": orders.sessions(outlet),
                }
                for outlet in outlets
            ],
            "may_override": self.held(OVERRIDE),
            "may_serve": self.held("order.create"),
            "servers": moves.waiters(self.establishment_id),
        }
        return Response(TableReservationSetupSerializer(body).data)


@headers
class ReservationDetailView(ReservationView):
    required = {"PATCH": MANAGE}

    @extend_schema(request=TableReservationPatch, responses=TableReservationSerializer)
    def patch(self, request, pk):
        self.here().get(pk=pk)
        data = valid(TableReservationPatch, request)
        row = reservations.update(
            pk,
            expected_version=data.pop("version"),
            may_override=self.held(OVERRIDE),
            **data,
        )
        return self.shown(row)


@headers
class ReservationCancelView(ReservationView):
    required = {"POST": MANAGE}

    @extend_schema(request=TableReservationCancelInput, responses=TableReservationSerializer)
    def post(self, request, pk):
        self.here().get(pk=pk)
        data = valid(TableReservationCancelInput, request)
        return self.shown(
            reservations.cancel(pk, expected_version=data["version"], reason=data["reason"])
        )


@headers
class ReservationNoShowView(ReservationView):
    required = {"POST": MANAGE}

    @extend_schema(request=TableReservationVersionInput, responses=TableReservationSerializer)
    def post(self, request, pk):
        self.here().get(pk=pk)
        data = valid(TableReservationVersionInput, request)
        return self.shown(reservations.no_show(pk, expected_version=data["version"]))


@headers
class ReservationSeatView(ReservationView):
    """L'accueil installe les clients et choisit leur serveur ; un serveur les prend lui-même."""

    required = {"POST": "order.create"}

    def needed(self, code):
        """L'un des deux droits suffit."""
        try:
            establishment_id = UUID(self.request.headers.get(ESTABLISHMENT_HEADER) or "")
        except ValueError:
            return code
        return MANAGE if self.rights.has(MANAGE, establishment_id) else code

    @extend_schema(request=TableReservationSeatInput, responses=TableReservationSerializer)
    def post(self, request, pk):
        self.here().get(pk=pk)
        data = valid(TableReservationSeatInput, request)
        row = reservations.seat(
            pk,
            actor=self.actor(request),
            may_serve=self.held("order.create"),
            expected_version=data.pop("version"),
            **data,
        )
        return self.shown(row)
