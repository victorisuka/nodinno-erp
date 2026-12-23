"""Remises et offerts : /api/v1/pos/… (section 6.3 ; lot V-L7).

La route demande le droit de tenir l'addition ; le plafond de la personne, ou l'accord d'un
responsable, est contrôlé par le service.
"""

from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.response import Response

from .models import Bill, LineDiscount, OrderLine
from .order_views import OrderAccess, PinApprovalInput, PosOrderSerializer
from .services import discounts
from .views import headers, valid


class AgreementInput(serializers.Serializer):
    version = serializers.IntegerField(help_text="Version de la commande")
    reason = serializers.CharField(max_length=300, required=False, allow_blank=True, default="")
    # Accord d'un responsable, au-delà de ce que la personne peut seule.
    approval = PinApprovalInput(required=False, allow_null=True)


class DiscountInput(AgreementInput):
    """L'un ou l'autre. Sur une part, zéro retire la remise."""

    percent = serializers.DecimalField(
        max_digits=7, decimal_places=4, min_value=0, max_value=100, required=False, allow_null=True
    )
    amount = serializers.DecimalField(
        max_digits=18, decimal_places=4, min_value=0, required=False, allow_null=True
    )


class OfferInput(AgreementInput):
    # Absente : tout ce qui reste à payer sur la ligne.
    quantity = serializers.IntegerField(min_value=1, max_value=999, required=False)


class DiscountVersionInput(serializers.Serializer):
    version = serializers.IntegerField(help_text="Version de la commande")


class DiscountAccess(OrderAccess):
    perform = None
    body = None

    def run(self, request, pk):
        data = valid(self.body, request)
        order = type(self).perform(
            pk,
            actor=self.actor(request),
            expected_version=data.pop("version"),
            approver=self.agreeing(data.pop("approval", None)),
            **data,
        )
        return Response(PosOrderSerializer(order).data)


class LineAccess(DiscountAccess):
    required = {"POST": "bill.create"}

    def run(self, request, pk):
        OrderLine.objects.get(pk=pk, order__establishment_id=self.establishment_id)
        return super().run(request, pk)


@headers
class LineDiscountView(LineAccess):
    perform = discounts.discount_line
    body = DiscountInput

    @extend_schema(request=DiscountInput, responses=PosOrderSerializer)
    def post(self, request, pk):
        return self.run(request, pk)


@headers
class LineOfferView(LineAccess):
    perform = discounts.offer
    body = OfferInput

    @extend_schema(request=OfferInput, responses=PosOrderSerializer)
    def post(self, request, pk):
        return self.run(request, pk)


@headers
class BillDiscountView(DiscountAccess):
    model = Bill
    required = {"POST": "bill.create"}
    perform = discounts.discount_bill
    body = DiscountInput

    @extend_schema(request=DiscountInput, responses=PosOrderSerializer)
    def post(self, request, pk):
        self.here().get(pk=pk)
        return self.run(request, pk)


@headers
class DiscountWithdrawView(OrderAccess):
    """Remise ou offert mis par erreur : la ligne reprend son prix."""

    required = {"POST": "bill.create"}

    @extend_schema(request=DiscountVersionInput, responses=PosOrderSerializer)
    def post(self, request, pk):
        LineDiscount.objects.get(pk=pk, line__order__establishment_id=self.establishment_id)
        order = discounts.withdraw(
            pk,
            actor=self.actor(request),
            expected_version=valid(DiscountVersionInput, request)["version"],
        )
        return Response(PosOrderSerializer(order).data)
