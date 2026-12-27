"""Événements servis au point de vente : /api/v1/pos/… (spécifications phase 6, 10.4)."""

from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.response import Response

from .bill_views import BillSerializer, BillView
from .models import Inclusion, Order
from .order_views import (
    KEY_HEADER,
    MONEY,
    OrderAccess,
    PinApprovalInput,
    PosOrderSerializer,
)
from .room_views import IncludedItemInput, OrderVersionInput, ReverseRoomInput
from .services import banquets, rooms
from .views import headers, valid

CHARGE = "bill.charge_to_event"
LEVELS = ("libre", "proche", "atteinte")


class ServedEventSerializer(serializers.Serializer):
    """Le nécessaire pour reconnaître l'événement ; rien du client."""

    booking_id = serializers.UUIDField()
    number = serializers.CharField()
    title = serializers.CharField()


class EventTabItemSerializer(serializers.Serializer):
    item_id = serializers.UUIDField()
    name = serializers.CharField()
    planned = serializers.IntegerField()
    left = serializers.IntegerField()


class OrderEventSerializer(ServedEventSerializer):
    open = serializers.BooleanField(help_text="L'événement reçoit encore des consommations")
    currency = serializers.CharField()
    limit = serializers.DecimalField(
        **MONEY, allow_null=True, help_text="Vide : rien ne va au compte de l'organisateur"
    )
    used = serializers.DecimalField(**MONEY, help_text="Additions déjà au compte")
    waiting = serializers.DecimalField(**MONEY, help_text="Commandes de l'événement à régler")
    left = serializers.DecimalField(**MONEY, allow_null=True)
    level = serializers.ChoiceField(choices=LEVELS)
    items = EventTabItemSerializer(many=True, help_text="Compris dans le forfait")


class AttachEventInput(OrderVersionInput):
    booking_id = serializers.UUIDField(allow_null=True)


class ChargeToEventInput(serializers.Serializer):
    accept = serializers.BooleanField(
        required=False, default=False, help_text="Un responsable accepte de dépasser la limite"
    )
    agreed_name = serializers.CharField(
        max_length=150,
        required=False,
        allow_blank=True,
        default="",
        help_text="Organisateur qui accepte de dépasser la limite",
    )
    approval = PinApprovalInput(required=False, allow_null=True)


class IncludeForEventInput(OrderVersionInput):
    items = IncludedItemInput(many=True, allow_empty=False, max_length=200)


@headers
class ServedEventsView(OrderAccess):
    """Événements à servir maintenant."""

    required = {"GET": CHARGE}

    @extend_schema(responses=ServedEventSerializer(many=True))
    def get(self, request):
        rows = banquets.listed(self.establishment_id)
        return Response(ServedEventSerializer(rows, many=True).data)


@headers
class OrderEventView(OrderAccess):
    """Événement de la commande : sa limite, ce qui en reste, son forfait."""

    model = Order
    required = {"GET": CHARGE, "PUT": CHARGE}

    @extend_schema(responses={200: OrderEventSerializer, 204: None})
    def get(self, request, pk):
        self.here().get(pk=pk)
        found = banquets.situation(pk, self.actor(request))
        return Response(status=204) if found is None else Response(OrderEventSerializer(found).data)

    @extend_schema(request=AttachEventInput, responses=PosOrderSerializer)
    def put(self, request, pk):
        self.here().get(pk=pk)
        data = valid(AttachEventInput, request)
        order = banquets.attach(
            pk,
            actor=self.actor(request),
            expected_version=data["version"],
            booking_id=data["booking_id"],
        )
        return Response(PosOrderSerializer(order).data)


@headers
class ChargeToEventView(BillView):
    required = {"POST": CHARGE}

    @extend_schema(parameters=[KEY_HEADER], request=ChargeToEventInput, responses=BillSerializer)
    def post(self, request, pk):
        self.here().get(pk=pk)
        data = valid(ChargeToEventInput, request)
        approver_id = self.approver(data.pop("approval", None))
        return self.shown(
            banquets.charge(
                pk,
                actor=self.actor(request),
                key=self.key(request),
                approver_id=approver_id,
                **data,
            )
        )


@headers
class ReverseEventChargeView(BillView):
    """La part redevient à payer, tant que l'événement n'est pas facturé."""

    required = {"POST": "bill.refund"}

    @extend_schema(request=ReverseRoomInput, responses=PosOrderSerializer)
    def post(self, request, pk):
        self.here().get(pk=pk)
        order = banquets.reverse(pk, actor=self.actor(request), **valid(ReverseRoomInput, request))
        return Response(PosOrderSerializer(order).data)


@headers
class EventInclusionsView(OrderAccess):
    """Articles compris dans le forfait de l'événement : ils sortent à prix nul."""

    model = Order
    required = {"POST": CHARGE}

    @extend_schema(request=IncludeForEventInput, responses=PosOrderSerializer)
    def post(self, request, pk):
        self.here().get(pk=pk)
        data = valid(IncludeForEventInput, request)
        order = banquets.include(
            pk,
            actor=self.actor(request),
            expected_version=data["version"],
            items=data["items"],
        )
        return Response(PosOrderSerializer(order).data)


@headers
class EventInclusionWithdrawView(OrderAccess):
    required = {"POST": CHARGE}

    @extend_schema(request=OrderVersionInput, responses=PosOrderSerializer)
    def post(self, request, pk):
        Inclusion.objects.get(
            pk=pk,
            event_ref__isnull=False,
            line__order__establishment_id=self.establishment_id,
        )
        order = rooms.withdraw(
            pk,
            actor=self.actor(request),
            expected_version=valid(OrderVersionInput, request)["version"],
        )
        return Response(PosOrderSerializer(order).data)
