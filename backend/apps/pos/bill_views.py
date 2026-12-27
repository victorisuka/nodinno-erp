"""Additions, encaissement et remboursement : /api/v1/pos/bills… (section 6 ; lot V-L4)."""

from django.http import HttpResponse
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema, extend_schema_field
from rest_framework import serializers
from rest_framework.response import Response

from apps.socle.models import PaymentMethod

from .models import Bill, BillLine, BillRefund, BillSending, EventCharge, Order, RoomCharge
from .order_views import (
    KEY_HEADER,
    MONEY,
    OrderAccess,
    PinApprovalInput,
    PosOrderSerializer,
)
from .services import bills, orders
from .views import headers, valid

MODES = ["complete", "convive", "article", "egale"]


class BillPaymentSerializer(serializers.Serializer):
    method_name = serializers.CharField()
    kind = serializers.ChoiceField(choices=PaymentMethod.Kind.choices)
    amount = serializers.DecimalField(**MONEY)
    tip = serializers.DecimalField(**MONEY)  # En plus du montant.
    currency = serializers.CharField()
    reference = serializers.CharField()
    # Espèces : ce que le client a donné, et la monnaie rendue.
    tendered = serializers.DecimalField(**MONEY, allow_null=True)
    change = serializers.DecimalField(**MONEY, allow_null=True)
    change_currency = serializers.CharField()


class BillLineSerializer(serializers.ModelSerializer):
    credited = serializers.SerializerMethodField()

    class Meta:
        model = BillLine
        fields = ["id", "label", "quantity", "total", "credited"]

    def get_credited(self, line) -> str:
        return f"{self.context['credited'].get(line.position, 0):f}"


class BillRefundSerializer(serializers.ModelSerializer):
    number = serializers.CharField(source="credit_note.number")
    total = serializers.DecimalField(source="credit_note.total", **MONEY)

    class Meta:
        model = BillRefund
        fields = ["id", "number", "total", "reason", "given_back", "restock", "created_at"]


class BillRoomSerializer(serializers.ModelSerializer):
    class Meta:
        model = RoomCharge
        fields = ["room", "guest", "hotel_date", "reversed_at", "reversal_reason"]


class BillEventSerializer(serializers.ModelSerializer):
    class Meta:
        model = EventCharge
        fields = ["event_number", "event_title", "reversed_at", "reversal_reason"]


class BillSerializer(serializers.ModelSerializer):
    order_number = serializers.IntegerField(source="order.number")
    outlet_name = serializers.CharField(source="order.outlet.name")
    table_number = serializers.SerializerMethodField()
    # « Chambre 102 », « À emporter 5 » ; vide pour une table ou le comptoir.
    place = serializers.SerializerMethodField()
    invoice_number = serializers.SerializerMethodField()
    # Vide : client de passage.
    customer_name = serializers.SerializerMethodField()
    lines = serializers.SerializerMethodField()
    payments = serializers.SerializerMethodField()
    refunds = BillRefundSerializer(many=True)
    # Portée sur une chambre au lieu d'être payée.
    room_charge = serializers.SerializerMethodField()
    # Portée au compte d'un événement.
    event_charge = serializers.SerializerMethodField()

    class Meta:
        model = Bill
        fields = [
            "id",
            "order_id",
            "order_number",
            "outlet_name",
            "table_number",
            "place",
            "currency",
            "total",
            "status",
            "invoice_number",
            "customer_name",
            "business_date",
            "settled_at",
            "left_due",
            "reason",
            "lines",
            "payments",
            "refunds",
            "room_charge",
            "event_charge",
        ]

    @extend_schema_field(BillEventSerializer(allow_null=True))
    def get_event_charge(self, bill):
        done = bill.event_charges.first()
        return BillEventSerializer(done).data if done else None

    @extend_schema_field(BillRoomSerializer(allow_null=True))
    def get_room_charge(self, bill):
        done = bill.room_charges.first()
        return BillRoomSerializer(done).data if done else None

    def get_table_number(self, bill) -> str | None:
        return bill.order.table.number if bill.order.table_id else None

    def get_place(self, bill) -> str:
        return orders.place(bill.order) if bill.order.due_at else ""

    def get_invoice_number(self, bill) -> str | None:
        return bill.invoice.number if bill.invoice_id else None

    def get_customer_name(self, bill) -> str:
        customer = bill.customer
        return (
            "" if customer is None or customer.walk_in_establishment_id else (customer.display_name)
        )

    @extend_schema_field(BillLineSerializer(many=True))
    def get_lines(self, bill):
        rows = sorted(bill.lines.all(), key=lambda row: row.position)
        return BillLineSerializer(rows, many=True, context={"credited": bills.credited(bill)}).data

    @extend_schema_field(BillPaymentSerializer(many=True))
    def get_payments(self, bill):
        return BillPaymentSerializer(bills.money_in(bill), many=True).data


class BillRowSerializer(serializers.ModelSerializer):
    order_number = serializers.IntegerField(source="order.number")
    outlet_name = serializers.CharField(source="order.outlet.name")
    invoice_number = serializers.SerializerMethodField()
    customer_name = serializers.SerializerMethodField()
    refunded = serializers.SerializerMethodField()
    room = serializers.SerializerMethodField()
    event_number = serializers.SerializerMethodField()

    class Meta:
        model = Bill
        fields = [
            "id",
            "order_number",
            "outlet_name",
            "currency",
            "total",
            "invoice_number",
            "customer_name",
            "business_date",
            "settled_at",
            "left_due",
            "refunded",
            "room",
            "event_number",
            "status",
        ]

    get_invoice_number = BillSerializer.get_invoice_number
    get_customer_name = BillSerializer.get_customer_name

    def get_refunded(self, bill) -> bool:
        return bool(bill.refunds.all())

    def get_room(self, bill) -> str | None:
        return next((row.room for row in bill.room_charges.all()), None)

    def get_event_number(self, bill) -> str | None:
        return next((row.event_number for row in bill.event_charges.all()), None)


class SplitItemInput(serializers.Serializer):
    line_id = serializers.UUIDField()
    quantity = serializers.DecimalField(max_digits=12, decimal_places=4, min_value=0)


class BillsInput(serializers.Serializer):
    version = serializers.IntegerField(help_text="Version de la commande")
    mode = serializers.ChoiceField(choices=MODES)
    # Parts égales : le nombre de payeurs.
    count = serializers.IntegerField(min_value=1, max_value=bills.MAX_PARTS, required=False)
    # Par article : les lignes de chaque part ; ce qui n'est pas pris forme la dernière.
    parts = serializers.ListField(
        child=SplitItemInput(many=True), required=False, max_length=bills.MAX_PARTS
    )


class BillPaymentInput(serializers.Serializer):
    method_id = serializers.UUIDField()
    # Dans la devise du moyen ; absent : tout ce qui reste.
    amount = serializers.DecimalField(
        max_digits=18, decimal_places=4, required=False, allow_null=True
    )
    # En plus du montant, dans la même devise.
    tip = serializers.DecimalField(
        max_digits=18, decimal_places=4, min_value=0, required=False, allow_null=True
    )
    reference = serializers.CharField(max_length=100, required=False, allow_blank=True)
    comment = serializers.CharField(max_length=300, required=False, allow_blank=True)
    details = serializers.DictField(child=serializers.CharField(max_length=100), required=False)
    tendered = serializers.DecimalField(
        max_digits=18, decimal_places=4, required=False, allow_null=True
    )
    change_currency = serializers.CharField(max_length=3, required=False, allow_blank=True)


class BillSettleInput(serializers.Serializer):
    payments = BillPaymentInput(many=True, required=False, max_length=20)
    customer_id = serializers.UUIDField(required=False, allow_null=True)
    # Compte société : le reste demeure dû, dans la limite du plafond (6.6).
    on_account = serializers.BooleanField(required=False, default=False)
    # Addition à zéro, ou client parti sans payer.
    reason = serializers.CharField(max_length=300, required=False, allow_blank=True, default="")
    approval = PinApprovalInput(required=False, allow_null=True)


class CollectionMethodSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    name = serializers.CharField()
    kind = serializers.ChoiceField(choices=PaymentMethod.Kind.choices)
    currency = serializers.CharField()
    # Vers la devise de l'addition.
    rate = serializers.DecimalField(**MONEY)
    due = serializers.DecimalField(**MONEY)
    decimals = serializers.IntegerField()
    needs_reference = serializers.BooleanField()
    needs_comment = serializers.BooleanField()


class CollectionSerializer(serializers.Serializer):
    methods = CollectionMethodSerializer(many=True)
    # Vide : la personne n'a pas de caisse ouverte pour ce lieu.
    register_name = serializers.CharField(allow_null=True)
    change_currencies = serializers.ListField(child=serializers.CharField())


class BillRefundLineInput(serializers.Serializer):
    line_id = serializers.UUIDField(help_text="Ligne de l'addition")
    quantity = serializers.DecimalField(
        max_digits=12, decimal_places=4, required=False, allow_null=True
    )


class BillRefundInput(serializers.Serializer):
    reason = serializers.CharField(max_length=300)
    # Absent : tout ce qui n'est pas déjà crédité.
    lines = BillRefundLineInput(many=True, required=False, allow_empty=False)
    give_back = serializers.BooleanField(required=False, default=True)
    restock = serializers.BooleanField(required=False, default=False)


class BillRefundResultSerializer(serializers.Serializer):
    bill = BillSerializer()
    # La sortie d'argent dépasse le seuil : un autre responsable l'approuve (Socle, 9.4).
    pending_approval = serializers.BooleanField()


class PosCustomerSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    name = serializers.CharField()
    number = serializers.CharField()
    on_account = serializers.BooleanField()


class BillReissueInput(serializers.Serializer):
    customer_id = serializers.UUIDField()


class BillSendInput(serializers.Serializer):
    email = serializers.EmailField(required=False, allow_blank=True, default="")


class BillSendingSerializer(serializers.ModelSerializer):
    class Meta:
        model = BillSending
        fields = ["id", "email", "status"]


class BillView(OrderAccess):
    model = Bill

    def shown(self, bill, status=200):
        return Response(BillSerializer(bill).data, status=status)

    def key(self, request):
        return request.headers.get("Idempotency-Key", "")[:80]


@headers
class OrderBillsView(OrderAccess):
    """Demande l'addition, entière ou partagée (6.1 et 6.2)."""

    model = Order
    required = {"POST": "bill.create"}

    @extend_schema(request=BillsInput, responses=PosOrderSerializer)
    def post(self, request, pk):
        self.here().get(pk=pk)
        data = valid(BillsInput, request)
        order = bills.create(
            pk, actor=self.actor(request), expected_version=data.pop("version"), **data
        )
        return Response(PosOrderSerializer(order).data)


@headers
class BillListView(BillView):
    required = {"GET": "bill.view"}

    @extend_schema(
        parameters=[OpenApiParameter("q", str), OpenApiParameter("day", OpenApiTypes.DATE)],
        responses=BillRowSerializer(many=True),
    )
    def get(self, request):
        day = request.query_params.get("day")
        rows = bills.search(
            self.establishment_id,
            self.actor(request),
            query=request.query_params.get("q", ""),
            day=serializers.DateField().run_validation(day) if day else None,
        )
        return Response(BillRowSerializer(rows, many=True).data)


@headers
class BillDetailView(BillView):
    required = {"GET": "bill.view"}

    @extend_schema(responses=BillSerializer)
    def get(self, request, pk):
        self.here().get(pk=pk)
        return self.shown(bills.readable(pk, self.actor(request)))


@headers
class BillCollectionView(BillView):
    """Moyens de paiement et caisse de la personne, pour l'écran d'encaissement (E98)."""

    required = {"GET": "bill.settle"}

    @extend_schema(responses=CollectionSerializer)
    def get(self, request, pk):
        self.here().get(pk=pk)
        return Response(CollectionSerializer(bills.collection(pk, self.actor(request))).data)


@headers
class BillSettleView(BillView):
    required = {"POST": "bill.settle"}

    @extend_schema(parameters=[KEY_HEADER], request=BillSettleInput, responses=BillSerializer)
    def post(self, request, pk):
        self.here().get(pk=pk)
        data = valid(BillSettleInput, request)
        approver_id = self.approver(data.pop("approval", None))
        return self.shown(
            bills.settle(
                pk,
                actor=self.actor(request),
                key=self.key(request),
                payments_=data.pop("payments", []),
                approver_id=approver_id,
                **data,
            )
        )


@headers
class BillRefundView(BillView):
    required = {"POST": "bill.refund"}

    @extend_schema(
        parameters=[KEY_HEADER], request=BillRefundInput, responses=BillRefundResultSerializer
    )
    def post(self, request, pk):
        self.here().get(pk=pk)
        actor = self.actor(request)
        _, pending = bills.refund(
            pk, actor=actor, key=self.key(request), **valid(BillRefundInput, request)
        )
        body = {"bill": bills.readable(pk, actor), "pending_approval": pending}
        return Response(BillRefundResultSerializer(body).data)


@headers
class BillReissueView(BillView):
    """Facture au nom du client demandée après le paiement (6.5)."""

    required = {"POST": "bill.settle"}

    @extend_schema(request=BillReissueInput, responses=BillSerializer)
    def post(self, request, pk):
        self.here().get(pk=pk)
        return self.shown(
            bills.reissue(pk, actor=self.actor(request), **valid(BillReissueInput, request))
        )


class BillDocumentView(BillView):
    produce = None

    def post(self, request, pk):
        self.here().get(pk=pk)
        content, name = type(self).produce(pk, self.actor(request))
        response = HttpResponse(content, content_type="application/pdf")
        response["Content-Disposition"] = f'inline; filename="{name}"'
        response["Cache-Control"] = "private, no-store"
        return response


@headers
@extend_schema(request=None, responses={(200, "application/pdf"): OpenApiTypes.BINARY})
class BillNoteView(BillDocumentView):
    required = {"POST": "bill.view"}
    produce = bills.note


@headers
@extend_schema(request=None, responses={(200, "application/pdf"): OpenApiTypes.BINARY})
class BillTicketView(BillDocumentView):
    """POST et non GET : à partir de la deuxième impression, le ticket porte DUPLICATA."""

    required = {"POST": "bill.view"}
    produce = bills.ticket


@headers
class BillSendView(BillView):
    required = {"POST": "bill.view"}

    @extend_schema(request=BillSendInput, responses={202: BillSendingSerializer})
    def post(self, request, pk):
        self.here().get(pk=pk)
        sending = bills.send_invoice(pk, actor=self.actor(request), **valid(BillSendInput, request))
        return Response(BillSendingSerializer(sending).data, status=202)


@headers
class BillCustomersView(BillView):
    """Clients à facturer, sans leur fiche : le terminal ne montre que le nom et le numéro."""

    required = {"GET": "bill.settle"}

    @extend_schema(
        parameters=[OpenApiParameter("q", str, required=True)],
        responses=PosCustomerSerializer(many=True),
    )
    def get(self, request):
        query = request.query_params.get("q", "").strip()
        rows = bills.find_customers(query) if len(query) >= 2 else []
        return Response(PosCustomerSerializer(rows, many=True).data)
