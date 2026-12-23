"""Réceptions : /api/v1/purchasing/receipts… (spécifications, 7 et 14.1)."""

from decimal import Decimal

from django.db.models import Prefetch, Q
from django.http import HttpResponse
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema, extend_schema_field
from rest_framework import serializers
from rest_framework.parsers import MultiPartParser
from rest_framework.response import Response

from apps.core.errors_identity import Refused
from apps.core.pagination import DefaultPagination
from apps.core.services import files
from apps.inventory.models import Unit
from apps.inventory.services import movements, warehouses

from .models import (
    PurchaseOrderVersion,
    PurchaseReceipt,
    PurchaseReceiptLine,
    PurchaseReturn,
)
from .order_views import (
    DeliveryPlaceSerializer,
    OrderReasonInput,
    OrderView,
    PricedSerializer,
    decimals,
)
from .order_views import PurchaseVersionInput as VersionInput
from .services import papers, progress, receipts, returns
from .views import EXTENSIONS, FigureField, flag, headers, names, valid

ZERO = Decimal(0)
STATUSES = PurchaseReceipt.Status


# Livraisons attendues.


class ExpectedDeliverySerializer(serializers.Serializer):
    """Ce qu'un magasinier voit d'une commande : rien des prix."""

    order_id = serializers.UUIDField(source="pk")
    number = serializers.CharField()
    supplier_name = serializers.CharField(source="supplier.name")
    due_on = serializers.SerializerMethodField()
    late = serializers.SerializerMethodField()
    received = serializers.SerializerMethodField()
    # Contrôle déjà ouvert : on le reprend au lieu d'en ouvrir un second.
    checking_id = serializers.SerializerMethodField()

    def get_due_on(self, order) -> str | None:
        due = order.promised_on or order.current[0].expected_on
        return due.isoformat() if due else None

    def get_late(self, order) -> bool:
        due = order.promised_on or order.current[0].expected_on
        return bool(due and due < self.context["today"])

    @extend_schema_field(serializers.ChoiceField(choices=list(progress.STATES)))
    def get_received(self, order):
        return progress.state(order.current[0], self.context["got"])

    def get_checking_id(self, order) -> str | None:
        return str(order.checking[0].pk) if order.checking else None


class ExpectedDeliveryPage(serializers.Serializer):
    count = serializers.IntegerField()
    next = serializers.CharField(allow_null=True)
    previous = serializers.CharField(allow_null=True)
    results = ExpectedDeliverySerializer(many=True)


def expected_rows(establishment_id):
    current = PurchaseOrderVersion.objects.filter(status=PurchaseOrderVersion.Status.CURRENT)
    checking = PurchaseReceipt.objects.filter(status=STATUSES.CHECKING).order_by("created_at")
    return (
        receipts.expected(establishment_id)
        .select_related("supplier")
        .prefetch_related(
            Prefetch("versions", current.prefetch_related("lines"), to_attr="current"),
            Prefetch("receipts", checking, to_attr="checking"),
        )
    )


@headers
class ExpectedDeliveryListView(OrderView):
    required = {"GET": "goods_receipt.view"}

    @extend_schema(
        operation_id="purchasing_deliveries_list",
        parameters=[OpenApiParameter("q", str), OpenApiParameter("page", int)],
        responses=ExpectedDeliveryPage,
    )
    def get(self, request):
        rows = expected_rows(self.establishment_id)
        if q := request.query_params.get("q", "").strip():
            rows = rows.filter(Q(number__icontains=q) | Q(supplier__name__icontains=q))
        pages = DefaultPagination()
        page = pages.paginate_queryset(receipts.by_due_date(rows), request, view=self)
        context = {
            "today": movements.day_of(self.establishment_id),
            "got": progress.accepted([order.pk for order in page]),
        }
        return pages.get_paginated_response(
            ExpectedDeliverySerializer(page, many=True, context=context).data
        )


# Lecture d'une réception.


class ReceiptRowSerializer(PricedSerializer):
    priced = ("value",)

    id = serializers.UUIDField()
    number = serializers.CharField()
    status = serializers.ChoiceField(choices=STATUSES.choices)
    order_id = serializers.UUIDField()
    order_number = serializers.CharField(source="order.number")
    supplier_name = serializers.CharField(source="order.supplier.name")
    direct = serializers.BooleanField(source="order.direct", help_text="Reçue par achat direct")
    received_on = serializers.DateField()
    delivery_note = serializers.CharField()
    # Un responsable doit se prononcer sur un surplus.
    excess_asked = serializers.BooleanField()
    refused = serializers.SerializerMethodField()
    value = serializers.SerializerMethodField()
    base_currency = serializers.CharField()

    def get_refused(self, receipt) -> bool:
        return any(line.refused for line in receipt.lines.all())

    def get_value(self, receipt) -> str | None:
        if receipt.status == STATUSES.CHECKING:
            return None
        total = sum((line.value or ZERO for line in receipt.lines.all()), ZERO)
        return self.amount(total, receipt.base_currency)


class ReceiptPage(serializers.Serializer):
    count = serializers.IntegerField()
    next = serializers.CharField(allow_null=True)
    previous = serializers.CharField(allow_null=True)
    results = ReceiptRowSerializer(many=True)


class ReceiptLineSerializer(PricedSerializer):
    priced = ("net_price", "fees", "unit_cost", "value")

    line_key = serializers.UUIDField()
    stock_item_id = serializers.UUIDField(allow_null=True)
    label = serializers.CharField()
    unit = serializers.CharField()
    factor = FigureField()
    by_stock_unit = serializers.BooleanField()
    stock_unit = serializers.ChoiceField(
        source="stock_item.unit", choices=Unit.choices, default=None, allow_null=True
    )
    warehouse_id = serializers.UUIDField(allow_null=True)
    warehouse_name = serializers.CharField(source="warehouse.name", default="")
    delivered = FigureField(allow_null=True)
    refused = FigureField()
    accepted = FigureField()
    refusal_reason = serializers.ChoiceField(
        choices=PurchaseReceiptLine.Reason.choices, allow_blank=True
    )
    lot = serializers.CharField()
    expires_on = serializers.DateField(allow_null=True)
    temperature = serializers.DecimalField(max_digits=5, decimal_places=1, allow_null=True)
    # Devise de la commande.
    net_price = FigureField(allow_null=True)
    fees = serializers.DecimalField(max_digits=18, decimal_places=4)
    # Devise de l'établissement.
    unit_cost = FigureField(allow_null=True)
    value = serializers.SerializerMethodField()

    def get_value(self, line) -> str | None:
        return self.amount(line.value, line.receipt.base_currency)


class ReceivableLineSerializer(serializers.Serializer):
    """Ligne de la commande, pour la saisie. À l'aveugle, ses quantités sont vides."""

    line_key = serializers.UUIDField()
    label = serializers.CharField()
    unit = serializers.CharField()
    factor = FigureField()
    stock_unit = serializers.ChoiceField(choices=Unit.choices, allow_null=True)
    # En unité de commande.
    ordered = FigureField(allow_null=True)
    remaining = FigureField(allow_null=True)
    is_weighed = serializers.BooleanField()
    needs_temperature = serializers.BooleanField()
    tracks_expiry = serializers.BooleanField()
    warehouse_id = serializers.UUIDField(allow_null=True)


class SameNoteSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    number = serializers.CharField()
    received_on = serializers.DateField()


class ReceiptReturnSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    number = serializers.CharField()
    status = serializers.ChoiceField(choices=PurchaseReturn.Status.choices)
    returned_on = serializers.DateField()


class PurchaseReceiptSerializer(ReceiptRowSerializer):
    supplier_blocked = serializers.SerializerMethodField()
    photo_type = serializers.CharField(source="photo.content_type", default="")
    excess_reason = serializers.CharField()
    by_buyer = serializers.SerializerMethodField()
    validated_by = serializers.SerializerMethodField()
    validated_at = serializers.DateTimeField(allow_null=True)
    reversed_by = serializers.SerializerMethodField()
    reversed_at = serializers.DateTimeField(allow_null=True)
    reversal_reason = serializers.CharField()
    version = serializers.IntegerField()
    blind = serializers.SerializerMethodField()
    lines = serializers.SerializerMethodField()
    same_note = serializers.SerializerMethodField()
    returns = serializers.SerializerMethodField()
    returnable = serializers.SerializerMethodField()
    # Vides une fois la réception validée.
    order_lines = serializers.SerializerMethodField()
    warehouses = serializers.SerializerMethodField()

    def get_supplier_blocked(self, receipt) -> bool:
        return receipts.supplier_warning(receipt.order.supplier)

    def get_by_buyer(self, receipt) -> bool:
        """L'acheteur reçoit sa propre commande : dit avant, gardé après (RG-REC-07)."""
        if receipt.status == STATUSES.CHECKING:
            return receipt.order.buyer_id == self.context["user_id"]
        return receipt.by_buyer

    def get_validated_by(self, receipt) -> str:
        return self.context["names"].get(receipt.validated_by_id, "")

    def get_reversed_by(self, receipt) -> str:
        return self.context["names"].get(receipt.reversed_by_id, "")

    def get_blind(self, receipt) -> bool:
        return self.context["blind"]

    @extend_schema_field(ReceiptLineSerializer(many=True))
    def get_lines(self, receipt):
        rows = sorted(receipt.lines.all(), key=lambda line: line.position)
        return ReceiptLineSerializer(rows, many=True, context=self.context).data

    @extend_schema_field(SameNoteSerializer(many=True))
    def get_same_note(self, receipt):
        if receipt.status != STATUSES.CHECKING:
            return []
        return SameNoteSerializer(receipts.duplicates(receipt), many=True).data

    @extend_schema_field(ReceiptReturnSerializer(many=True))
    def get_returns(self, receipt):
        rows = receipt.returns.order_by("returned_on", "created_at")
        return ReceiptReturnSerializer(rows, many=True).data

    def get_returnable(self, receipt) -> bool:
        return returns.returnable(receipt)

    @extend_schema_field(ReceivableLineSerializer(many=True))
    def get_order_lines(self, receipt):
        return ReceivableLineSerializer(self.context["order_lines"], many=True).data

    @extend_schema_field(DeliveryPlaceSerializer(many=True))
    def get_warehouses(self, receipt):
        return DeliveryPlaceSerializer(self.context["warehouses"], many=True).data


# Saisie.


class ReceiptLineInput(serializers.Serializer):
    line_key = serializers.UUIDField()
    by_stock_unit = serializers.BooleanField(
        required=False, help_text="Vrai : compté en unité de stock (poids réel, carton entamé)"
    )
    warehouse_id = serializers.UUIDField(required=False, allow_null=True)
    delivered = FigureField(allow_null=True, help_text="Vide : pas encore compté")
    refused = FigureField(required=False, allow_null=True)
    refusal_reason = serializers.ChoiceField(
        choices=PurchaseReceiptLine.Reason.choices, required=False, allow_blank=True
    )
    lot = serializers.CharField(max_length=40, required=False, allow_blank=True)
    expires_on = serializers.DateField(required=False, allow_null=True)
    temperature = serializers.DecimalField(
        max_digits=5, decimal_places=1, required=False, allow_null=True
    )


class PurchaseReceiptInput(serializers.Serializer):
    order_id = serializers.UUIDField()
    operation_id = serializers.UUIDField(help_text="Choisi par l'appareil : un envoi, une fiche")
    received_on = serializers.DateField(required=False, allow_null=True)


class PurchaseReceiptEdit(VersionInput):
    received_on = serializers.DateField(required=False)
    delivery_note = serializers.CharField(max_length=60, required=False, allow_blank=True)
    lines = ReceiptLineInput(many=True, required=False)


class ReceiptValidateInput(VersionInput):
    confirm_expiry = serializers.BooleanField(required=False)
    excess_reason = serializers.CharField(
        max_length=300,
        required=False,
        allow_blank=True,
        help_text="Accord d'un responsable pour garder ce qui dépasse la commande",
    )


class ReceiptPhotoInput(serializers.Serializer):
    file = serializers.FileField()


def photo_of(receipt) -> HttpResponse:
    stored = receipt.photo
    if stored is None:
        raise PurchaseReceipt.DoesNotExist
    response = HttpResponse(files.read(stored), content_type=stored.content_type)
    # Téléchargé, jamais ouvert dans la page : le fichier vient de l'extérieur.
    name = f"{receipt.pk}{EXTENSIONS[stored.content_type]}"
    response["Content-Disposition"] = f'attachment; filename="{name}"'
    response["X-Content-Type-Options"] = "nosniff"
    return response


class ReceiptView(OrderView):
    def receipt(self, pk) -> PurchaseReceipt:
        return receipts.of_place(self.establishment_id).get(pk=pk)

    def shown(self, pk, status=200):
        receipt = (
            receipts.of_place(self.establishment_id)
            .select_related("order__supplier", "photo")
            .prefetch_related("lines__stock_item", "lines__warehouse", "lines__receipt")
            .get(pk=pk)
        )
        checking = receipt.status == STATUSES.CHECKING
        blind = checking and receipts.setting("blind_receipt", self.establishment_id)
        context = {
            "priced": self.priced,
            "decimals": decimals(),
            "names": names([receipt], "validated_by_id", "reversed_by_id"),
            "user_id": self.request.user.pk,
            "blind": blind,
            "order_lines": receipts.receivable_lines(receipt, blind=blind) if checking else [],
            "warehouses": warehouses.active(self.establishment_id) if checking else [],
        }
        return Response(PurchaseReceiptSerializer(receipt, context=context).data, status=status)


@headers
class ReceiptListView(ReceiptView):
    required = {"GET": "goods_receipt.view", "POST": "goods_receipt.create"}

    @extend_schema(
        operation_id="purchasing_receipts_list",
        parameters=[
            OpenApiParameter("q", str),
            OpenApiParameter("status", str, enum=STATUSES.values),
            OpenApiParameter("order", OpenApiTypes.UUID),
            OpenApiParameter("excess", bool, description="Surplus en attente d'un accord"),
            OpenApiParameter("page", int),
        ],
        responses=ReceiptPage,
    )
    def get(self, request):
        rows = receipts.of_place(self.establishment_id)
        asked = request.query_params
        if q := asked.get("q", "").strip():
            rows = rows.filter(
                Q(number__icontains=q)
                | Q(delivery_note__icontains=q)
                | Q(order__number__icontains=q)
                | Q(order__supplier__name__icontains=q)
            )
        if asked.get("status") in STATUSES.values:
            rows = rows.filter(status=asked["status"])
        if asked.get("order"):
            rows = rows.filter(order_id=serializers.UUIDField().run_validation(asked["order"]))
        if flag(request, "excess"):
            rows = rows.filter(status=STATUSES.CHECKING, excess_asked=True)
        rows = rows.select_related("order__supplier").prefetch_related("lines")
        pages = DefaultPagination()
        ordered = rows.order_by("-received_on", "-created_at", "pk")
        page = pages.paginate_queryset(ordered, request, view=self)
        context = {"priced": self.priced, "decimals": decimals()}
        return pages.get_paginated_response(
            ReceiptRowSerializer(page, many=True, context=context).data
        )

    @extend_schema(request=PurchaseReceiptInput, responses={201: PurchaseReceiptSerializer})
    def post(self, request):
        data = valid(PurchaseReceiptInput, request)
        made = receipts.create(establishment_id=self.establishment_id, **data)
        return self.shown(made.pk, 201)


@headers
class ReceiptDetailView(ReceiptView):
    required = {
        "GET": "goods_receipt.view",
        "PATCH": "goods_receipt.create",
        "DELETE": "goods_receipt.create",
    }

    @extend_schema(responses=PurchaseReceiptSerializer)
    def get(self, request, pk):
        return self.shown(pk)

    @extend_schema(request=PurchaseReceiptEdit, responses=PurchaseReceiptSerializer)
    def patch(self, request, pk):
        self.receipt(pk)
        data = valid(PurchaseReceiptEdit, request)
        receipts.update(pk, expected_version=data.pop("version"), **data)
        return self.shown(pk)

    @extend_schema(responses={204: None})
    def delete(self, request, pk):
        self.receipt(pk)
        receipts.delete(pk)
        return Response(status=204)


@headers
class ReceiptValidateView(ReceiptView):
    required = {"POST": "goods_receipt.create"}

    @extend_schema(request=ReceiptValidateInput, responses=PurchaseReceiptSerializer)
    def post(self, request, pk):
        self.receipt(pk)
        data = valid(ReceiptValidateInput, request)
        if data.get("excess_reason", "").strip() and not self.rights.has(
            receipts.EXCEED, self.establishment_id
        ):
            raise Refused("Un surplus s'accepte par un responsable.", code="DROIT_INSUFFISANT")
        receipts.validate(pk, expected_version=data.pop("version"), **data)
        return self.shown(pk)


@headers
class ReceiptAskView(ReceiptView):
    required = {"POST": "goods_receipt.create"}

    @extend_schema(request=VersionInput, responses=PurchaseReceiptSerializer)
    def post(self, request, pk):
        self.receipt(pk)
        receipts.ask(pk, expected_version=valid(VersionInput, request)["version"])
        return self.shown(pk)


@headers
class ReceiptReverseView(ReceiptView):
    required = {"POST": "goods_receipt.reverse"}

    @extend_schema(request=OrderReasonInput, responses=PurchaseReceiptSerializer)
    def post(self, request, pk):
        self.receipt(pk)
        data = valid(OrderReasonInput, request)
        receipts.reverse(pk, expected_version=data["version"], reason=data["reason"])
        return self.shown(pk)


@headers
class ReceiptPhotoView(ReceiptView):
    required = {
        "GET": "goods_receipt.view",
        "POST": "goods_receipt.create",
        "DELETE": "goods_receipt.create",
    }
    parser_classes = [MultiPartParser]

    @extend_schema(responses={(200, "application/pdf"): OpenApiTypes.BINARY})
    def get(self, request, pk):
        receipt = self.receipt(pk)
        if receipt.order.direct:
            self.pricing()  # Le reçu d'un achat porte les prix.
        return photo_of(receipt)

    @extend_schema(
        request={"multipart/form-data": ReceiptPhotoInput}, responses=PurchaseReceiptSerializer
    )
    def post(self, request, pk):
        self.receipt(pk)
        content = valid(ReceiptPhotoInput, request)["file"].read(papers.MAX_BYTES + 1)
        receipts.set_photo(pk, content)
        return self.shown(pk)

    @extend_schema(responses=PurchaseReceiptSerializer)
    def delete(self, request, pk):
        self.receipt(pk)
        receipts.set_photo(pk, None)
        return self.shown(pk)


@headers
class ReceiptPdfView(ReceiptView):
    required = {"GET": "goods_receipt.view"}

    @extend_schema(responses={(200, "application/pdf"): OpenApiTypes.BINARY})
    def get(self, request, pk):
        made = receipts.document(self.receipt(pk))
        response = HttpResponse(made["pdf"], content_type="application/pdf")
        response["Content-Disposition"] = f'inline; filename="{made["name"]}"'
        return response
