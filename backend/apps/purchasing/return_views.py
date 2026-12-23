"""Retours et avoirs : /api/v1/purchasing/returns… et /credit-notes… (spécifications, 9 et 14.1)."""

from decimal import Decimal

from django.db.models import Q
from django.http import HttpResponse
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema, extend_schema_field
from rest_framework import serializers
from rest_framework.parsers import MultiPartParser
from rest_framework.response import Response

from apps.core.models import Establishment
from apps.core.pagination import DefaultPagination
from apps.core.services import files
from apps.inventory.models import Unit

from .models import (
    PurchaseCreditNote,
    PurchaseInvoice,
    PurchaseReceiptLine,
    PurchaseReturn,
    PurchaseReturnCredit,
)
from .order_views import OrderReasonInput, PricedSerializer, PurchaseVersionInput, decimals
from .report_views import ExpectedCreditSerializer
from .services import credit_facts, credit_notes, invoices, papers, returns
from .views import EXTENSIONS, MONEY, FigureField, PurchasingView, flag, headers, names, valid

ZERO = Decimal(0)
Status, NoteStatus = PurchaseReturn.Status, PurchaseCreditNote.Status


# Retours.


class ReturnRowSerializer(PricedSerializer):
    priced = ("value",)

    id = serializers.UUIDField()
    number = serializers.CharField()
    status = serializers.ChoiceField(choices=Status.choices)
    outcome = serializers.ChoiceField(choices=PurchaseReturn.Outcome.choices)
    returned_on = serializers.DateField()
    receipt_id = serializers.UUIDField()
    receipt_number = serializers.CharField(source="receipt.number")
    order_id = serializers.UUIDField(source="receipt.order_id")
    order_number = serializers.CharField(source="receipt.order.number")
    supplier_name = serializers.CharField(source="receipt.order.supplier.name")
    base_currency = serializers.CharField()
    value = serializers.SerializerMethodField(help_text="Coût d'entrée, devise de l'établissement")

    def get_value(self, row) -> str | None:
        if row.status == Status.DRAFT:
            return None
        total = sum((line.value or ZERO for line in row.lines.all()), ZERO)
        return self.amount(total, row.base_currency)


class SupplierReturnPage(serializers.Serializer):
    count = serializers.IntegerField()
    next = serializers.CharField(allow_null=True)
    previous = serializers.CharField(allow_null=True)
    results = ReturnRowSerializer(many=True)


class ReturnLineSerializer(serializers.Serializer):
    receipt_line_id = serializers.UUIDField()
    label = serializers.CharField(source="receipt_line.label")
    unit = serializers.CharField()
    factor = FigureField()
    stock_unit = serializers.ChoiceField(
        source="receipt_line.stock_item.unit", choices=Unit.choices
    )
    by_stock_unit = serializers.BooleanField()
    quantity = FigureField()
    reason = serializers.ChoiceField(choices=PurchaseReceiptLine.Reason.choices, allow_blank=True)
    lot = serializers.CharField(source="receipt_line.lot")
    expires_on = serializers.DateField(source="receipt_line.expires_on", allow_null=True)
    warehouse_id = serializers.UUIDField()
    warehouse_name = serializers.CharField(source="warehouse.name")


class ReturnStockSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    name = serializers.CharField()
    quantity = FigureField(help_text="Présent dans ce dépôt, en unité de stock")


class ReturnableLineSerializer(serializers.Serializer):
    receipt_line_id = serializers.UUIDField()
    label = serializers.CharField()
    unit = serializers.CharField()
    factor = FigureField()
    stock_unit = serializers.ChoiceField(choices=Unit.choices)
    lot = serializers.CharField()
    expires_on = serializers.DateField(allow_null=True)
    warehouse_id = serializers.UUIDField(help_text="Dépôt de la réception")
    left = FigureField(help_text="Peut encore être rendu, en unité de la réception")
    stocks = ReturnStockSerializer(many=True)


class ReturnCreditSerializer(PricedSerializer):
    """Avoir attendu sur une facture, pour ce retour."""

    priced = ("amount", "left")

    invoice_id = serializers.UUIDField()
    invoice_number = serializers.CharField()
    currency = serializers.CharField()
    amount = serializers.SerializerMethodField(help_text="Taxes comprises")
    left = serializers.SerializerMethodField(help_text="Pas encore reçu")

    def get_amount(self, row) -> str | None:
        return self.amount(row["amount"], row["currency"])

    def get_left(self, row) -> str | None:
        return self.amount(row["left"], row["currency"])


class SupplierReturnSerializer(ReturnRowSerializer):
    note = serializers.CharField()
    delivery_note = serializers.CharField(source="receipt.delivery_note")
    received_on = serializers.DateField(source="receipt.received_on")
    validated_by = serializers.SerializerMethodField()
    validated_at = serializers.DateTimeField(allow_null=True)
    reversed_by = serializers.SerializerMethodField()
    reversed_at = serializers.DateTimeField(allow_null=True)
    reversal_reason = serializers.CharField()
    version = serializers.IntegerField()
    lines = serializers.SerializerMethodField()
    credits = serializers.SerializerMethodField()
    # Un avoir est enregistré : le retour ne se contrepasse plus.
    has_credit_note = serializers.SerializerMethodField()
    # Vide une fois le retour validé.
    offered = serializers.SerializerMethodField()

    def get_validated_by(self, row) -> str:
        return self.context["names"].get(row.validated_by_id, "")

    def get_reversed_by(self, row) -> str:
        return self.context["names"].get(row.reversed_by_id, "")

    @extend_schema_field(ReturnLineSerializer(many=True))
    def get_lines(self, row):
        lines = sorted(row.lines.all(), key=lambda line: line.position)
        return ReturnLineSerializer(lines, many=True).data

    @extend_schema_field(ReturnCreditSerializer(many=True))
    def get_credits(self, row):
        return ReturnCreditSerializer(self.context["credits"], many=True, context=self.context).data

    def get_has_credit_note(self, row) -> bool:
        return row.credit_notes.exists()

    @extend_schema_field(ReturnableLineSerializer(many=True))
    def get_offered(self, row):
        return ReturnableLineSerializer(self.context["offered"], many=True).data


class SupplierReturnInput(serializers.Serializer):
    receipt_id = serializers.UUIDField()
    operation_id = serializers.UUIDField(help_text="Choisi par l'appareil : un envoi, un retour")


class ReturnLineInput(serializers.Serializer):
    receipt_line_id = serializers.UUIDField()
    quantity = FigureField()
    by_stock_unit = serializers.BooleanField(
        required=False, help_text="Vrai : compté en unité de stock (carton entamé)"
    )
    warehouse_id = serializers.UUIDField(required=False, allow_null=True)
    reason = serializers.ChoiceField(
        choices=PurchaseReceiptLine.Reason.choices, required=False, allow_blank=True
    )


class SupplierReturnEdit(PurchaseVersionInput):
    returned_on = serializers.DateField(required=False)
    outcome = serializers.ChoiceField(choices=PurchaseReturn.Outcome.choices, required=False)
    note = serializers.CharField(max_length=300, required=False, allow_blank=True)
    lines = ReturnLineInput(many=True, required=False)


def _credits(row) -> list[dict]:
    """Ce que ce retour attend de chaque facture."""
    linked = PurchaseReturnCredit.objects.filter(return_line__purchase_return=row)
    if row.status != Status.VALIDATED:
        return []
    found = PurchaseInvoice.objects.filter(pk__in=linked.values("invoice_line__invoice_id"))
    return [
        {
            "invoice_id": pk,
            "invoice_number": balance.invoice.supplier_number,
            "currency": balance.invoice.currency,
            "amount": entry.amount,
            "left": entry.left,
        }
        for pk, balance in credit_facts.balances(found.order_by("invoiced_on", "pk")).items()
        for entry in balance.expected
        if entry.source and entry.source.pk == row.pk
    ]


class ReturnView(PurchasingView):
    @property
    def pricing(self) -> dict:
        priced = self.rights.has("supplier_price.view", self.establishment_id)
        return {"priced": priced, "decimals": decimals()}

    def rows(self):
        return (
            returns.of_place(self.establishment_id)
            .select_related("receipt__order__supplier")
            .prefetch_related("lines")
        )

    def row(self, pk) -> PurchaseReturn:
        return self.rows().get(pk=pk)

    def shown(self, pk, status=200):
        row = (
            self.rows()
            .prefetch_related("lines__receipt_line__stock_item", "lines__warehouse")
            .get(pk=pk)
        )
        context = {
            **self.pricing,
            "names": names([row], "validated_by_id", "reversed_by_id"),
            "credits": _credits(row),
            "offered": returns.offered(row.receipt) if row.status == Status.DRAFT else [],
        }
        return Response(SupplierReturnSerializer(row, context=context).data, status=status)


@headers
class ReturnListView(ReturnView):
    required = {"GET": "supplier_return.view", "POST": "supplier_return.create"}

    @extend_schema(
        operation_id="purchasing_returns_list",
        parameters=[
            OpenApiParameter("q", str),
            OpenApiParameter("status", str, enum=Status.values),
            OpenApiParameter("page", int),
        ],
        responses=SupplierReturnPage,
    )
    def get(self, request):
        rows, asked = self.rows(), request.query_params
        if q := asked.get("q", "").strip():
            rows = rows.filter(
                Q(number__icontains=q)
                | Q(receipt__number__icontains=q)
                | Q(receipt__order__number__icontains=q)
                | Q(receipt__order__supplier__name__icontains=q)
            )
        if asked.get("status") in Status.values:
            rows = rows.filter(status=asked["status"])
        pages = DefaultPagination()
        page = pages.paginate_queryset(
            rows.order_by("-returned_on", "-created_at", "pk"), request, view=self
        )
        return pages.get_paginated_response(
            ReturnRowSerializer(page, many=True, context=self.pricing).data
        )

    @extend_schema(request=SupplierReturnInput, responses={201: SupplierReturnSerializer})
    def post(self, request):
        data = valid(SupplierReturnInput, request)
        made = returns.create(establishment_id=self.establishment_id, **data)
        return self.shown(made.pk, 201)


@headers
class ReturnDetailView(ReturnView):
    required = {
        "GET": "supplier_return.view",
        "PATCH": "supplier_return.create",
        "DELETE": "supplier_return.create",
    }

    @extend_schema(responses=SupplierReturnSerializer)
    def get(self, request, pk):
        return self.shown(pk)

    @extend_schema(request=SupplierReturnEdit, responses=SupplierReturnSerializer)
    def patch(self, request, pk):
        self.row(pk)
        data = valid(SupplierReturnEdit, request)
        returns.update(pk, expected_version=data.pop("version"), **data)
        return self.shown(pk)

    @extend_schema(responses={204: None})
    def delete(self, request, pk):
        self.row(pk)
        returns.delete(pk)
        return Response(status=204)


@headers
class ReturnValidateView(ReturnView):
    required = {"POST": "supplier_return.create"}

    @extend_schema(request=PurchaseVersionInput, responses=SupplierReturnSerializer)
    def post(self, request, pk):
        self.row(pk)
        returns.validate(pk, expected_version=valid(PurchaseVersionInput, request)["version"])
        return self.shown(pk)


@headers
class ReturnReverseView(ReturnView):
    required = {"POST": "supplier_return.create"}

    @extend_schema(request=OrderReasonInput, responses=SupplierReturnSerializer)
    def post(self, request, pk):
        self.row(pk)
        data = valid(OrderReasonInput, request)
        returns.reverse(pk, expected_version=data["version"], reason=data["reason"])
        return self.shown(pk)


@headers
class ReturnPdfView(ReturnView):
    required = {"GET": "supplier_return.view"}

    @extend_schema(responses={(200, "application/pdf"): OpenApiTypes.BINARY})
    def get(self, request, pk):
        made = returns.document(self.row(pk))
        response = HttpResponse(made["pdf"], content_type="application/pdf")
        response["Content-Disposition"] = f'inline; filename="{made["name"]}"'
        return response


# Avoirs.


class SupplierCreditNoteRowSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    supplier_number = serializers.CharField()
    supplier_name = serializers.CharField(source="supplier.name")
    credited_on = serializers.DateField()
    status = serializers.ChoiceField(choices=NoteStatus.choices)
    kind = serializers.ChoiceField(choices=PurchaseCreditNote.Kind.choices)
    invoice_id = serializers.UUIDField()
    invoice_number = serializers.CharField(source="invoice.supplier_number")
    return_id = serializers.UUIDField(source="purchase_return_id", allow_null=True)
    return_number = serializers.CharField(source="purchase_return.number", default="")
    currency = serializers.CharField(source="invoice.currency")
    total = serializers.DecimalField(**MONEY, help_text="Taxes comprises")


class SupplierCreditNotePage(serializers.Serializer):
    count = serializers.IntegerField()
    next = serializers.CharField(allow_null=True)
    previous = serializers.CharField(allow_null=True)
    results = SupplierCreditNoteRowSerializer(many=True)


class SupplierCreditNoteSerializer(SupplierCreditNoteRowSerializer):
    total_tax = serializers.DecimalField(**MONEY)
    note = serializers.CharField()
    file_type = serializers.CharField(source="file.content_type", default="")
    entered_by = serializers.SerializerMethodField()
    approved_by = serializers.SerializerMethodField()
    approved_at = serializers.DateTimeField(allow_null=True)
    version = serializers.IntegerField()

    def get_entered_by(self, note) -> str:
        return self.context["names"].get(note.created_by_id, "")

    def get_approved_by(self, note) -> str:
        return self.context["names"].get(note.approved_by_id, "")


class SupplierCreditNoteEdit(PurchaseVersionInput):
    supplier_number = serializers.CharField(max_length=60, required=False)
    credited_on = serializers.DateField(required=False)
    total = serializers.DecimalField(**MONEY, required=False, help_text="Taxes comprises")
    total_tax = serializers.DecimalField(**MONEY, required=False)
    note = serializers.CharField(max_length=1000, required=False, allow_blank=True)


class SupplierCreditNoteInput(SupplierCreditNoteEdit):
    version = None
    invoice_id = serializers.UUIDField()
    kind = serializers.ChoiceField(choices=PurchaseCreditNote.Kind.choices)
    return_id = serializers.UUIDField(required=False, allow_null=True)
    supplier_number = serializers.CharField(max_length=60)
    credited_on = serializers.DateField()
    total = serializers.DecimalField(**MONEY, help_text="Taxes comprises")
    total_tax = serializers.DecimalField(**MONEY)


class CreditNoteFileInput(serializers.Serializer):
    file = serializers.FileField()


class CreditNoteView(PurchasingView):
    def note(self, pk) -> PurchaseCreditNote:
        rows = credit_notes.of_place(self.establishment_id)
        return rows.select_related("supplier", "invoice", "purchase_return", "file").get(pk=pk)

    def shown(self, pk, status=200):
        note = self.note(pk)
        context = {"names": names([note], "created_by_id", "approved_by_id")}
        return Response(SupplierCreditNoteSerializer(note, context=context).data, status=status)


@headers
class CreditNoteListView(CreditNoteView):
    required = {"GET": "supplier_invoice.view", "POST": "supplier_invoice.create"}

    @extend_schema(
        operation_id="purchasing_credit_notes_list",
        parameters=[
            OpenApiParameter("q", str),
            OpenApiParameter("pending", bool, description="À contrôler"),
            OpenApiParameter("page", int),
        ],
        responses=SupplierCreditNotePage,
    )
    def get(self, request):
        rows = credit_notes.of_place(self.establishment_id)
        if q := request.query_params.get("q", "").strip():
            rows = rows.filter(
                Q(supplier_number__icontains=q)
                | Q(supplier__name__icontains=q)
                | Q(invoice__supplier_number__icontains=q)
            )
        if flag(request, "pending"):
            rows = rows.filter(status=NoteStatus.ENTERED)
        rows = rows.select_related("supplier", "invoice", "purchase_return")
        pages = DefaultPagination()
        page = pages.paginate_queryset(
            rows.order_by("-credited_on", "-created_at", "pk"), request, view=self
        )
        return pages.get_paginated_response(SupplierCreditNoteRowSerializer(page, many=True).data)

    @extend_schema(request=SupplierCreditNoteInput, responses={201: SupplierCreditNoteSerializer})
    def post(self, request):
        data = valid(SupplierCreditNoteInput, request)
        made = credit_notes.create(establishment_id=self.establishment_id, **data)
        return self.shown(made.pk, 201)


@headers
class ExpectedCreditsView(CreditNoteView):
    """Avoirs attendus et pas encore reçus, avec leur ancienneté."""

    required = {"GET": "supplier_invoice.view"}

    @extend_schema(
        operation_id="purchasing_credit_notes_expected",
        responses=ExpectedCreditSerializer(many=True),
    )
    def get(self, request):
        found = credit_facts.expected(Establishment.objects.get(pk=self.establishment_id))
        return Response(ExpectedCreditSerializer(found, many=True).data)


@headers
class CreditNoteDetailView(CreditNoteView):
    required = {
        "GET": "supplier_invoice.view",
        "PATCH": "supplier_invoice.create",
        "DELETE": "supplier_invoice.create",
    }

    @extend_schema(responses=SupplierCreditNoteSerializer)
    def get(self, request, pk):
        return self.shown(pk)

    @extend_schema(request=SupplierCreditNoteEdit, responses=SupplierCreditNoteSerializer)
    def patch(self, request, pk):
        self.note(pk)
        data = valid(SupplierCreditNoteEdit, request)
        credit_notes.update(pk, expected_version=data.pop("version"), **data)
        return self.shown(pk)

    @extend_schema(responses={204: None})
    def delete(self, request, pk):
        self.note(pk)
        credit_notes.delete(pk)
        return Response(status=204)


@headers
class CreditNoteApproveView(CreditNoteView):
    required = {"POST": invoices.APPROVE}

    @extend_schema(request=PurchaseVersionInput, responses=SupplierCreditNoteSerializer)
    def post(self, request, pk):
        self.note(pk)
        version = valid(PurchaseVersionInput, request)["version"]
        credit_notes.approve(pk, expected_version=version)
        return self.shown(pk)


@headers
class CreditNoteFileView(CreditNoteView):
    required = {"GET": "supplier_invoice.view", "POST": "supplier_invoice.create"}
    parser_classes = [MultiPartParser]

    @extend_schema(responses={(200, "application/pdf"): OpenApiTypes.BINARY})
    def get(self, request, pk):
        stored = self.note(pk).file
        if stored is None:
            return Response(status=404)
        response = HttpResponse(files.read(stored), content_type=stored.content_type)
        # Téléchargé, jamais ouvert dans la page : le fichier vient de l'extérieur.
        name = f"avoir-{pk}{EXTENSIONS[stored.content_type]}"
        response["Content-Disposition"] = f'attachment; filename="{name}"'
        response["X-Content-Type-Options"] = "nosniff"
        return response

    @extend_schema(
        request={"multipart/form-data": CreditNoteFileInput},
        responses=SupplierCreditNoteSerializer,
    )
    def post(self, request, pk):
        self.note(pk)
        content = valid(CreditNoteFileInput, request)["file"].read(papers.MAX_BYTES + 1)
        credit_notes.attach(pk, content)
        return self.shown(pk)
