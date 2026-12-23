"""Changement de table, fusion et changement de serveur : /api/v1/pos/orders/… (4.6 ; V-L7)."""

from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.response import Response

from .models import Order
from .order_views import OrderAccess, PosOrderSerializer
from .services import moves, orders
from .views import headers, valid


class MoveInput(serializers.Serializer):
    version = serializers.IntegerField()


class ChangeTableInput(MoveInput):
    table_id = serializers.UUIDField(help_text="Table libre du même point de vente")


class OrderMergeInput(MoveInput):
    target_id = serializers.UUIDField(help_text="Commande ouverte qui reçoit les lignes")


class MoveLinesInput(OrderMergeInput):
    line_ids = serializers.ListField(
        child=serializers.UUIDField(), allow_empty=False, max_length=200
    )


class ChangeServerInput(MoveInput):
    server_id = serializers.UUIDField()


class OrderServerSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    name = serializers.CharField()


class MoveView(OrderAccess):
    model = Order
    required = {"POST": "order.transfer"}
    body = None
    perform = None

    def run(self, request, pk):
        self.here().get(pk=pk)
        data = valid(self.body, request)
        if "target_id" in data:
            self.here().get(pk=data["target_id"])
        order = type(self).perform(
            pk, actor=self.actor(request), expected_version=data.pop("version"), **data
        )
        return Response(PosOrderSerializer(order).data)


@headers
class ChangeTableView(MoveView):
    body = ChangeTableInput
    perform = moves.change_table

    @extend_schema(request=ChangeTableInput, responses=PosOrderSerializer)
    def post(self, request, pk):
        return self.run(request, pk)


@headers
class MoveLinesView(MoveView):
    body = MoveLinesInput
    perform = moves.move_lines

    @extend_schema(request=MoveLinesInput, responses=PosOrderSerializer)
    def post(self, request, pk):
        return self.run(request, pk)


@headers
class MergeView(MoveView):
    """Renvoie la commande qui a reçu les lignes."""

    body = OrderMergeInput
    perform = moves.merge

    @extend_schema(request=OrderMergeInput, responses=PosOrderSerializer)
    def post(self, request, pk):
        return self.run(request, pk)


@headers
class ChangeServerView(MoveView):
    body = ChangeServerInput
    perform = moves.change_server

    @extend_schema(request=ChangeServerInput, responses=PosOrderSerializer)
    def post(self, request, pk):
        return self.run(request, pk)


@headers
class OrderServersView(OrderAccess):
    model = Order
    required = {"GET": "order.transfer"}

    @extend_schema(responses=OrderServerSerializer(many=True))
    def get(self, request, pk):
        self.here().get(pk=pk)
        order = orders.get(pk, self.actor(request))
        return Response(OrderServerSerializer(moves.servers(order), many=True).data)
