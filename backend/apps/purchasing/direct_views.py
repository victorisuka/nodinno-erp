"""Achat direct : /api/v1/purchasing/direct-purchases… (spécifications, 5.6)."""

import json

from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.parsers import MultiPartParser

from .order_views import (
    OrderActionView,
    OrderFeeInput,
    OrderReasonInput,
    OrderView,
    PurchaseOrderSerializer,
    content_of,
)
from .receipt_views import photo_of
from .services import direct, papers
from .views import FigureField, headers, valid


class DirectLineInput(serializers.Serializer):
    # Vide : une ligne libre, avec son libellé et son service.
    stock_item_id = serializers.UUIDField(required=False, allow_null=True)
    department_id = serializers.UUIDField(required=False, allow_null=True)
    label = serializers.CharField(max_length=200, required=False, allow_blank=True)
    quantity = FigureField()
    unit = serializers.CharField(max_length=30, required=False, allow_blank=True)
    by_stock_unit = serializers.BooleanField(
        required=False, help_text="Vrai : acheté en unité de stock, sans conditionnement"
    )
    unit_price = FigureField(help_text="Prix payé ; aucun prix n'est proposé à sa place")
    tax_id = serializers.UUIDField(required=False, allow_null=True)
    lot = serializers.CharField(max_length=40, required=False, allow_blank=True)
    expires_on = serializers.DateField(required=False, allow_null=True)
    temperature = serializers.DecimalField(
        max_digits=5, decimal_places=1, required=False, allow_null=True
    )


class DirectPurchaseContent(serializers.Serializer):
    operation_id = serializers.UUIDField(help_text="Choisi par l'appareil : un envoi, un achat")
    supplier_id = serializers.UUIDField()
    currency = serializers.CharField(max_length=3, required=False, allow_blank=True)
    warehouse_id = serializers.UUIDField(required=False, allow_null=True)
    bought_on = serializers.DateField(required=False, allow_null=True)
    receipt_number = serializers.CharField(max_length=60, required=False, allow_blank=True)
    internal_note = serializers.CharField(max_length=1000, required=False, allow_blank=True)
    from_cash = serializers.BooleanField(
        required=False, help_text="Vrai : l'argent sort de la caisse ouverte par la personne"
    )
    confirm_expiry = serializers.BooleanField(required=False)
    lines = DirectLineInput(many=True)
    fees = OrderFeeInput(many=True, required=False)


class ContentField(serializers.Field):
    """JSON envoyé à côté du fichier, vérifié comme un corps ordinaire."""

    def to_internal_value(self, data):
        try:
            found = json.loads(data)
        except TypeError, ValueError:
            raise serializers.ValidationError("Contenu illisible.") from None
        serializer = DirectPurchaseContent(data=found)
        serializer.is_valid(raise_exception=True)
        return dict(serializer.validated_data)


class DirectPurchaseForm(serializers.Serializer):
    file = serializers.FileField()
    content = ContentField()


class DirectPurchaseInput(serializers.Serializer):
    """La forme publiée : `content` est un objet JSON."""

    file = serializers.FileField(help_text="Photo ou PDF du reçu")
    content = DirectPurchaseContent()


@headers
class DirectPurchaseListView(OrderView):
    required = {"POST": direct.BUY}
    parser_classes = [MultiPartParser]

    @extend_schema(
        request={"multipart/form-data": DirectPurchaseInput},
        responses={201: PurchaseOrderSerializer},
    )
    def post(self, request):
        self.pricing()
        data = valid(DirectPurchaseForm, request)
        order = direct.buy(
            establishment_id=self.establishment_id,
            photo=data["file"].read(papers.MAX_BYTES + 1),
            **content_of(data["content"]),
        )
        return self.shown(order.pk, 201)


@headers
class DirectPurchaseCancelView(OrderActionView):
    """Le stock ressort : le même droit que pour contrepasser une réception."""

    required = {"POST": "goods_receipt.reverse"}
    input = OrderReasonInput
    act = direct.cancel

    @extend_schema(request=OrderReasonInput, responses=PurchaseOrderSerializer)
    def post(self, request, pk):
        return super().post(request, pk)


@headers
class DirectPurchasePhotoView(OrderView):
    """Le reçu, pour la personne qui approuve."""

    required = {"GET": "purchase_order.view"}

    @extend_schema(responses={(200, "application/pdf"): OpenApiTypes.BINARY})
    def get(self, request, pk):
        order = self.order(pk)
        self.pricing()
        return photo_of(order.receipts.select_related("photo").get(order__direct=True))
