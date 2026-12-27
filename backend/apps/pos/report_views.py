"""Fin de service et rapports : /api/v1/pos/cash-sessions… et /reports… (section 8 ; lot V-L5)."""

from uuid import UUID

from django.http import HttpResponse
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import serializers
from rest_framework.response import Response

from apps.core import downloads
from apps.core.tenant import ESTABLISHMENT_HEADER
from apps.socle.models import CashSession

from .models import LineDiscount, Order, Outlet
from .order_views import MONEY, OrderAccess, PosOrderSerializer
from .services import orders, reports, shifts
from .services.clock import today
from .views import PosView, headers, valid

PDF = {(200, "application/pdf"): OpenApiTypes.BINARY}


# Fin de service (8.3).


class PendingOrderSerializer(serializers.ModelSerializer):
    outlet_name = serializers.CharField(source="outlet.name")
    table_number = serializers.SerializerMethodField()
    # « Chambre 102 », « À emporter 5 » ; vide pour une table ou le comptoir.
    place = serializers.SerializerMethodField()
    server_name = serializers.SerializerMethodField()
    total = serializers.SerializerMethodField()

    class Meta:
        model = Order
        fields = [
            "id",
            "number",
            "outlet_name",
            "table_number",
            "place",
            "server_name",
            "opened_at",
            "currency",
            "total",
        ]

    def get_table_number(self, order) -> str | None:
        return order.table.number if order.table_id else None

    def get_place(self, order) -> str:
        return orders.place(order) if order.due_at else ""

    def get_server_name(self, order) -> str:
        return self.context["names"].get(order.server_id, "")

    def get_total(self, order) -> str:
        return f"{orders.summary(order)['total']:f}"


class TargetSessionSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    register_name = serializers.CharField(source="register.name")
    cashier = serializers.SerializerMethodField()

    def get_cashier(self, session) -> str:
        return self.context["names"].get(session.opened_by_id, "")


class PendingOrdersSerializer(serializers.Serializer):
    orders = PendingOrderSerializer(many=True)
    # Caisses ouvertes des mêmes points de vente : elles peuvent reprendre les commandes.
    targets = TargetSessionSerializer(many=True)


class SessionTransferInput(serializers.Serializer):
    session_id = serializers.UUIDField(help_text="Caisse ouverte qui reprend")


class OrderTransferInput(SessionTransferInput):
    version = serializers.IntegerField()


class TransferredSerializer(serializers.Serializer):
    count = serializers.IntegerField()


@headers
class OrderTransferView(OrderAccess):
    model = Order
    required = {"POST": "order.transfer"}

    @extend_schema(request=OrderTransferInput, responses=PosOrderSerializer)
    def post(self, request, pk):
        self.here().get(pk=pk)
        data = valid(OrderTransferInput, request)
        order = shifts.transfer(
            pk,
            actor=self.actor(request),
            expected_version=data["version"],
            session_id=data["session_id"],
        )
        return Response(PosOrderSerializer(order).data)


@headers
class SessionOrdersView(OrderAccess):
    """Commandes encore ouvertes sur une caisse : elles empêchent sa clôture (RG-SRV-02)."""

    model = CashSession
    required = {"GET": "order.view"}

    @extend_schema(responses=PendingOrdersSerializer)
    def get(self, request, pk):
        found = shifts.pending(self.here().get(pk=pk), self.actor(request))
        people = {order.server_id for order in found["orders"]}
        people |= {session.opened_by_id for session in found["targets"]}
        context = {"names": orders.names(people)}
        return Response(PendingOrdersSerializer(found, context=context).data)


@headers
class SessionTransferView(OrderAccess):
    model = CashSession
    required = {"POST": "order.transfer"}

    @extend_schema(request=SessionTransferInput, responses=TransferredSerializer)
    def post(self, request, pk):
        session = self.here().get(pk=pk)
        data = valid(SessionTransferInput, request)
        count = shifts.transfer_all(session, actor=self.actor(request), **data)
        return Response({"count": count})


# Rapports (8.4).


class ReportSessionSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    register = serializers.CharField()
    cashier = serializers.CharField()
    opened_at = serializers.CharField()
    closed_at = serializers.CharField()
    # Vide : pas encore validée, le rapport peut encore changer.
    validated_at = serializers.CharField(allow_null=True)
    validated_by = serializers.CharField()
    reason = serializers.CharField()


class ReportTaxSerializer(serializers.Serializer):
    name = serializers.CharField()
    amount = serializers.DecimalField(**MONEY)


class ReportFamilySerializer(serializers.Serializer):
    name = serializers.CharField()
    quantity = serializers.CharField()
    total_ht = serializers.DecimalField(**MONEY)
    total = serializers.DecimalField(**MONEY)


class ReportItemSerializer(ReportFamilySerializer):
    family = serializers.CharField()


class ReportServerSerializer(serializers.Serializer):
    name = serializers.CharField()
    orders = serializers.IntegerField()
    covers = serializers.IntegerField()
    total = serializers.DecimalField(**MONEY)
    average = serializers.DecimalField(**MONEY, allow_null=True)


class ReportSalesSerializer(serializers.Serializer):
    currency = serializers.CharField()
    bills = serializers.IntegerField()
    orders = serializers.IntegerField()
    covers = serializers.IntegerField()
    average = serializers.DecimalField(**MONEY, allow_null=True)
    total_ht = serializers.DecimalField(**MONEY)
    taxes = ReportTaxSerializer(many=True)
    total = serializers.DecimalField(**MONEY)
    refunded = serializers.DecimalField(**MONEY)
    # Imputations sur chambre annulées dans ce périmètre.
    room_reversed = serializers.DecimalField(**MONEY)
    net = serializers.DecimalField(**MONEY)
    families = ReportFamilySerializer(many=True)
    items = ReportItemSerializer(many=True)
    servers = ReportServerSerializer(many=True)


class ReportPaymentSerializer(serializers.Serializer):
    method = serializers.CharField()
    currency = serializers.CharField()
    count = serializers.IntegerField()
    amount = serializers.DecimalField(**MONEY)
    tips = serializers.DecimalField(**MONEY)


class ReportTipSerializer(serializers.Serializer):
    server = serializers.CharField()
    currency = serializers.CharField()
    amount = serializers.DecimalField(**MONEY)


class ReportRoomSerializer(serializers.Serializer):
    at = serializers.CharField()
    order = serializers.IntegerField()
    outlet = serializers.CharField()
    room = serializers.CharField()
    guest = serializers.CharField()
    currency = serializers.CharField()
    # Négatif : une imputation annulée.
    amount = serializers.DecimalField(**MONEY)
    reversed = serializers.BooleanField()
    reason = serializers.CharField()
    by = serializers.CharField()


class ReportEventChargeSerializer(serializers.Serializer):
    at = serializers.CharField()
    order = serializers.IntegerField()
    outlet = serializers.CharField()
    event = serializers.CharField()
    title = serializers.CharField()
    currency = serializers.CharField()
    amount = serializers.DecimalField(**MONEY)
    reversed = serializers.BooleanField()
    reason = serializers.CharField()
    by = serializers.CharField()


class ReportIncludedSerializer(serializers.Serializer):
    meal = serializers.CharField()
    item = serializers.CharField()
    quantity = serializers.IntegerField()
    currency = serializers.CharField()
    value = serializers.DecimalField(**MONEY)


class ReportUnpaidSerializer(serializers.Serializer):
    order = serializers.IntegerField()
    invoice = serializers.CharField()
    customer = serializers.CharField()
    currency = serializers.CharField()
    amount = serializers.DecimalField(**MONEY)
    reason = serializers.CharField()
    by = serializers.CharField()


class ReportCancellationSerializer(serializers.Serializer):
    at = serializers.CharField()
    order = serializers.IntegerField()
    outlet = serializers.CharField()
    item = serializers.CharField()
    quantity = serializers.IntegerField()
    currency = serializers.CharField()
    amount = serializers.DecimalField(**MONEY)
    prepared = serializers.BooleanField()
    reason = serializers.CharField()
    by = serializers.CharField()
    approved_by = serializers.CharField()


class ReportDiscountSerializer(serializers.Serializer):
    at = serializers.CharField()
    order = serializers.IntegerField()
    outlet = serializers.CharField()
    kind = serializers.ChoiceField(choices=LineDiscount.Kind.choices)
    item = serializers.CharField()  # Vide : toute l'addition.
    quantity = serializers.IntegerField()
    percent = serializers.CharField(allow_null=True)
    currency = serializers.CharField()
    amount = serializers.DecimalField(**MONEY)
    reason = serializers.CharField()
    by = serializers.CharField()
    approved_by = serializers.CharField()


class ReportRefundSerializer(serializers.Serializer):
    at = serializers.CharField()
    order = serializers.IntegerField()
    invoice = serializers.CharField()
    credit_note = serializers.CharField()
    currency = serializers.CharField()
    amount = serializers.DecimalField(**MONEY)
    given_back = serializers.BooleanField()
    reason = serializers.CharField()
    by = serializers.CharField()


class ReportCashSerializer(serializers.Serializer):
    currency = serializers.CharField()
    opening = serializers.DecimalField(**MONEY)
    expected = serializers.DecimalField(**MONEY)
    counted = serializers.DecimalField(**MONEY)
    difference = serializers.DecimalField(**MONEY)


class PosReportSerializer(serializers.Serializer):
    establishment = serializers.CharField()
    start = serializers.CharField(allow_null=True)
    end = serializers.CharField(allow_null=True)
    outlet = serializers.CharField()
    service = serializers.CharField()
    session = ReportSessionSerializer(allow_null=True)
    sales = ReportSalesSerializer(many=True)
    payments = ReportPaymentSerializer(many=True)
    tips = ReportTipSerializer(many=True)
    rooms = ReportRoomSerializer(many=True)
    events = ReportEventChargeSerializer(many=True)
    included = ReportIncludedSerializer(many=True)
    discounts = ReportDiscountSerializer(many=True)
    unpaid = ReportUnpaidSerializer(many=True)
    cancellations = ReportCancellationSerializer(many=True)
    refunds = ReportRefundSerializer(many=True)
    cash = ReportCashSerializer(many=True)


class ReportSessionRowSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    register = serializers.CharField(source="register.name")
    cashier = serializers.SerializerMethodField()
    opened_at = serializers.DateTimeField()
    closed_at = serializers.DateTimeField()
    validated = serializers.SerializerMethodField()

    def get_cashier(self, session) -> str:
        return self.context["names"].get(session.opened_by_id, "")

    def get_validated(self, session) -> bool:
        return session.status == CashSession.Status.VALIDATED


class ReportOutletSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    name = serializers.CharField()
    services = serializers.SerializerMethodField()

    def get_services(self, outlet) -> list[str]:
        return [row["name"] for row in outlet.services]


class ReportIndexSerializer(serializers.Serializer):
    today = serializers.DateField(help_text="Journée d'exploitation en cours")
    outlets = ReportOutletSerializer(many=True)
    # Caisses fermées, les plus récentes d'abord.
    sessions = ReportSessionRowSerializer(many=True)


def printed(establishment_id, content):
    body, name = reports.document(establishment_id, content)
    response = HttpResponse(body, content_type="application/pdf")
    response["Content-Disposition"] = f'inline; filename="{name}"'
    return response


def exported(establishment_id, content):
    made = reports.workbook(establishment_id, content)
    return downloads.workbook(made["name"], made["content"])


class DayReport(PosView):
    """Un jour ou une période, pour l'établissement, un point de vente ou un de ses services."""

    required = {"GET": "pos_report.view"}
    asked = extend_schema(
        parameters=[
            *downloads.PERIOD,
            OpenApiParameter("outlet", OpenApiTypes.UUID),
            OpenApiParameter("service", str),
        ]
    )

    def content(self, request):
        day = today(self.establishment_id)
        start, end = (
            serializers.DateField().run_validation(request.query_params.get(key) or day)
            for key in ("from", "to")
        )
        if start > end:
            raise serializers.ValidationError({"from": ["La période est inversée."]})
        outlet = request.query_params.get("outlet")
        return reports.of_days(
            self.establishment_id,
            start=start,
            end=end,
            outlet_id=serializers.UUIDField().run_validation(outlet) if outlet else None,
            service=request.query_params.get("service", ""),
        )


@headers
@DayReport.asked
class DayReportView(DayReport):
    @extend_schema(responses=PosReportSerializer)
    def get(self, request):
        return Response(self.content(request))


@headers
@DayReport.asked
class DayReportPdfView(DayReport):
    @extend_schema(responses=PDF)
    def get(self, request):
        return printed(self.establishment_id, self.content(request))


@headers
@DayReport.asked
class DayReportExportView(DayReport):
    @extend_schema(responses=downloads.RESPONSES)
    def get(self, request):
        return exported(self.establishment_id, self.content(request))


@headers
class ReportIndexView(PosView):
    """Ce que l'écran des rapports propose de choisir."""

    required = {"GET": "pos_report.view"}

    @extend_schema(responses=ReportIndexSerializer)
    def get(self, request):
        rows = reports.closed_sessions(self.establishment_id)
        found = {
            "today": today(self.establishment_id),
            "outlets": self.here(Outlet).order_by("name"),  # Archivés compris : ils ont vendu.
            "sessions": rows,
        }
        context = {"names": orders.names({row.opened_by_id for row in rows})}
        return Response(ReportIndexSerializer(found, context=context).data)


class SessionReport(PosView):
    """`pos_report.view`, ou sa propre caisse avec `cash.use`."""

    required = {"GET": "pos_report.view"}
    only_own = False

    def enter_establishment(self, membership, code):
        try:
            place = UUID(self.request.headers.get(ESTABLISHMENT_HEADER) or "")
        except ValueError:
            place = None
        if place and not self.rights.has(code, place) and self.rights.has("cash.use", place):
            code, self.only_own = "cash.use", True
        super().enter_establishment(membership, code)

    def content(self, pk):
        rows = self.here(CashSession)
        if self.only_own:
            rows = rows.filter(opened_by_id=self.person_id)
        return reports.of_session(rows.get(pk=pk))


@headers
class SessionReportView(SessionReport):
    @extend_schema(responses=PosReportSerializer)
    def get(self, request, pk):
        return Response(self.content(pk))


@headers
class SessionReportPdfView(SessionReport):
    @extend_schema(responses=PDF)
    def get(self, request, pk):
        return printed(self.establishment_id, self.content(pk))


@headers
class SessionReportExportView(SessionReport):
    @extend_schema(responses=downloads.RESPONSES)
    def get(self, request, pk):
        return exported(self.establishment_id, self.content(pk))
