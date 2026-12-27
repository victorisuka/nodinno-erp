"""Chambre du client : imputation et repas compris, /api/v1/pos/… (section 7 ; lot V-L6)."""

from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import serializers
from rest_framework.response import Response

from .bill_views import BillSerializer, BillView
from .models import Inclusion, Meal, Order
from .order_views import KEY_HEADER, OrderAccess, PosOrderSerializer
from .services import bills, rooms
from .views import headers, valid


class StayMealSerializer(serializers.Serializer):
    meal = serializers.ChoiceField(choices=Meal.choices)
    total = serializers.IntegerField()
    left = serializers.IntegerField()


class PosStaySerializer(serializers.Serializer):
    """Le nécessaire pour reconnaître la personne : ni pièce, ni solde, ni plafond (7.1)."""

    stay_id = serializers.UUIDField()
    room = serializers.CharField()
    names = serializers.CharField()
    arrival = serializers.DateField()
    departure = serializers.DateField()
    # Vide : imputation permise.
    refusal = serializers.ChoiceField(
        choices=["IMPUTATION_BLOQUEE", "PLAFOND_ATTEINT"], allow_blank=True
    )
    meals = StayMealSerializer(many=True)


class ChargeToRoomInput(serializers.Serializer):
    stay_id = serializers.UUIDField()


class ReverseRoomInput(serializers.Serializer):
    reason = serializers.CharField(max_length=200)


class IncludedItemInput(serializers.Serializer):
    line_id = serializers.UUIDField()
    quantity = serializers.IntegerField(min_value=1, max_value=999)


class IncludeInput(serializers.Serializer):
    version = serializers.IntegerField()
    stay_id = serializers.UUIDField()
    items = IncludedItemInput(many=True, allow_empty=False, max_length=200)


class OrderVersionInput(serializers.Serializer):
    version = serializers.IntegerField()


@headers
class StaysView(OrderAccess):
    """Clients installés à l'hôtel, par numéro de chambre ou par nom."""

    required = {"GET": "bill.charge_to_room"}

    @extend_schema(
        parameters=[OpenApiParameter("q", str, required=True)],
        responses=PosStaySerializer(many=True),
    )
    def get(self, request):
        rows = rooms.find(self.establishment_id, request.query_params.get("q", ""))
        return Response(PosStaySerializer(rows, many=True).data)


@headers
class ChargeToRoomView(BillView):
    required = {"POST": "bill.charge_to_room"}

    @extend_schema(parameters=[KEY_HEADER], request=ChargeToRoomInput, responses=BillSerializer)
    def post(self, request, pk):
        self.here().get(pk=pk)
        data = valid(ChargeToRoomInput, request)
        return self.shown(
            rooms.charge(pk, actor=self.actor(request), key=self.key(request), **data)
        )


@headers
class ReverseRoomChargeView(BillView):
    """La part redevient à payer, tant que le folio n'est pas facturé (7.4)."""

    required = {"POST": "bill.refund"}

    @extend_schema(request=ReverseRoomInput, responses=PosOrderSerializer)
    def post(self, request, pk):
        self.here().get(pk=pk)
        order = rooms.reverse(pk, actor=self.actor(request), **valid(ReverseRoomInput, request))
        return Response(PosOrderSerializer(order).data)


@headers
class OrderInclusionsView(OrderAccess):
    """Repas compris dans le séjour, cochés au passage du client (7.5)."""

    model = Order
    required = {"POST": "bill.charge_to_room"}

    @extend_schema(request=IncludeInput, responses=PosOrderSerializer)
    def post(self, request, pk):
        self.here().get(pk=pk)
        data = valid(IncludeInput, request)
        order = rooms.include(
            pk, actor=self.actor(request), expected_version=data.pop("version"), **data
        )
        return Response(PosOrderSerializer(order).data)


@headers
class InclusionWithdrawView(OrderAccess):
    required = {"POST": "bill.charge_to_room"}

    @extend_schema(request=OrderVersionInput, responses=PosOrderSerializer)
    def post(self, request, pk):
        Inclusion.objects.get(
            pk=pk, event_ref=None, line__order__establishment_id=self.establishment_id
        )
        order = rooms.withdraw(
            pk,
            actor=self.actor(request),
            expected_version=valid(OrderVersionInput, request)["version"],
        )
        return Response(PosOrderSerializer(order).data)


@headers
class OrderFinishView(OrderAccess):
    """Tout est offert ou compris : la commande se clôt sans rien encaisser."""

    model = Order
    required = {"POST": "bill.create"}

    @extend_schema(request=OrderVersionInput, responses=PosOrderSerializer)
    def post(self, request, pk):
        self.here().get(pk=pk)
        order = bills.finish(
            pk,
            actor=self.actor(request),
            expected_version=valid(OrderVersionInput, request)["version"],
        )
        return Response(PosOrderSerializer(order).data)
