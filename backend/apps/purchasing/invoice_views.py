"""Factures fournisseurs : /api/v1/purchasing/invoices… (spécifications, 8 et 14.1)."""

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
from apps.inventory.services import movements
from apps.socle.models import Currency

from .models import (
    ListStatus,
    PurchaseCreditNote,
    PurchaseInvoice,
    PurchaseInvoiceLine,
    PurchaseOrderFee,
    PurchaseTax,
)
from .order_views import OrderReasonInput, PurchaseTaxSerializer, PurchaseVersionInput
from .services import credit_facts, invoice_facts, invoices, papers
from .views import EXTENSIONS, MONEY, FigureField, PurchasingView, flag, headers, names, valid

Status = PurchaseInvoice.Status
GAPS = PurchaseInvoiceLine.Gap.choices


# Ce qui reste à facturer.


class BillableReceiptLineSerializer(serializers.Serializer):
    line_key = serializers.UUIDField()
    label = serializers.CharField()
    quantity = FigureField(help_text="Reste à facturer, en unité de commande")


class BillableReceiptSerializer(serializers.Serializer):
    id = serializers.UUIDField(source="receipt.pk")
    number = serializers.CharField(source="receipt.number")
    received_on = serializers.DateField(source="receipt.received_on")
    delivery_note = serializers.CharField(source="receipt.delivery_note")
    order_id = serializers.UUIDField(source="receipt.order_id")
    order_number = serializers.CharField(source="receipt.order.number")
    lines = BillableReceiptLineSerializer(many=True)


class BillableOrderLineSerializer(serializers.Serializer):
    line_key = serializers.UUIDField(source="source.line_key")
    label = serializers.CharField(source="source.label")
    unit = serializers.CharField(source="source.unit")
    stock_unit = serializers.ChoiceField(
        source="source.stock_item.unit", choices=Unit.choices, default=None, allow_null=True
    )
    price = FigureField(help_text="Prix de la commande, remise déduite")
    tax_id = serializers.UUIDField(source="source.tax_id", allow_null=True)
    ordered = FigureField()
    left = FigureField(help_text="Reçu et pas encore facturé")


class BillableFeeSerializer(serializers.Serializer):
    kind = serializers.ChoiceField(choices=PurchaseOrderFee.Kind.choices)
    left = serializers.DecimalField(**MONEY)
    tax_id = serializers.UUIDField(allow_null=True)


class BillableOrderSerializer(serializers.Serializer):
    id = serializers.UUIDField(source="order.pk")
    number = serializers.CharField(source="order.number")
    lines = BillableOrderLineSerializer(many=True)
    fees = BillableFeeSerializer(many=True)


class BillableSerializer(serializers.Serializer):
    receipts = BillableReceiptSerializer(many=True)
    orders = BillableOrderSerializer(many=True)


class InvoiceSetupSerializer(serializers.Serializer):
    currencies = serializers.ListField(child=serializers.CharField())
    main_currency = serializers.CharField()
    taxes = PurchaseTaxSerializer(many=True)


# Facture.


class InvoiceGapSerializer(serializers.Serializer):
    kind = serializers.ChoiceField(choices=GAPS)
    net = serializers.DecimalField(**MONEY, help_text="Hors taxe ; pour la taxe, son montant")
    gross = serializers.DecimalField(**MONEY, help_text="Taxes comprises")
    over = serializers.BooleanField(help_text="Hors tolérance")
    credit = serializers.BooleanField(help_text="Un avoir est attendu")


class SupplierInvoiceLineSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    order_id = serializers.UUIDField(allow_null=True)
    order_number = serializers.CharField(source="order.number", default="")
    line_key = serializers.UUIDField(allow_null=True)
    fee_kind = serializers.ChoiceField(choices=PurchaseOrderFee.Kind.choices, allow_blank=True)
    label = serializers.CharField()
    unit = serializers.CharField()
    stock_unit = serializers.SerializerMethodField()
    quantity = FigureField()
    unit_price = FigureField()
    tax_id = serializers.UUIDField(allow_null=True)
    tax_name = serializers.CharField()
    tax_rate = FigureField()
    total_ht = serializers.DecimalField(**MONEY)
    total_tax = serializers.DecimalField(**MONEY)
    # Vides tant que le rapprochement n'est pas fait, ou pour une ligne sans commande.
    expected_quantity = FigureField(allow_null=True)
    expected_price = FigureField(allow_null=True)
    expected_tax_rate = FigureField(allow_null=True)
    gaps = serializers.SerializerMethodField()

    @extend_schema_field(serializers.ChoiceField(choices=Unit.choices, allow_null=True))
    def get_stock_unit(self, line):
        return self.context["units"].get((line.order_id, line.line_key))

    @extend_schema_field(InvoiceGapSerializer(many=True))
    def get_gaps(self, line):
        rows = [
            {
                "kind": kind,
                "net": Decimal(gap["net"]),
                "gross": Decimal(gap["gross"]),
                "over": gap["over"],
                "credit": kind in line.credit,
            }
            for kind, gap in line.gaps.items()
        ]
        return InvoiceGapSerializer(rows, many=True).data


class InvoiceWrittenSerializer(serializers.Serializer):
    """Totaux calculés des lignes, face à ceux du document."""

    total_ht = serializers.DecimalField(**MONEY)
    total_tax = serializers.DecimalField(**MONEY)
    total = serializers.DecimalField(**MONEY)
    difference = serializers.DecimalField(**MONEY)
    tax_difference = serializers.DecimalField(**MONEY)
    balanced = serializers.BooleanField()


class SupplierInvoiceRowSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    supplier_id = serializers.UUIDField()
    supplier_name = serializers.CharField(source="supplier.name")
    supplier_number = serializers.CharField()
    status = serializers.ChoiceField(choices=Status.choices)
    invoiced_on = serializers.DateField()
    due_on = serializers.DateField()
    overdue = serializers.SerializerMethodField()
    currency = serializers.CharField()
    total = serializers.DecimalField(**MONEY)
    disputed = serializers.DecimalField(**MONEY, help_text="Écarts pour lesquels un avoir est dû")
    # Avoirs attendus et pas encore reçus, retours compris : déduits du paiement.
    awaited = serializers.SerializerMethodField()
    payable = serializers.SerializerMethodField()
    # Le rapprochement est fait ; un responsable doit accepter un écart.
    matched = serializers.SerializerMethodField()
    asked = serializers.SerializerMethodField()

    def get_overdue(self, invoice) -> bool:
        return invoice.status == Status.PAYABLE and invoice.due_on < self.context["today"]

    @extend_schema_field(serializers.DecimalField(**MONEY))
    def get_payable(self, invoice):
        """Ce qui reste à payer ; une fois réglée, ce qui l'a été."""
        if invoice.paid_amount is not None:
            return f"{invoice.paid_amount:.2f}"
        if invoice.status not in PurchaseInvoice.SETTLED:
            return f"{invoice.total:.2f}"
        return f"{self.context['balances'][invoice.pk].due:.2f}"

    @extend_schema_field(serializers.DecimalField(**MONEY))
    def get_awaited(self, invoice):
        return f"{self.context['balances'][invoice.pk].awaited:.2f}"

    def get_matched(self, invoice) -> bool:
        return invoice.matched_at is not None

    def get_asked(self, invoice) -> bool:
        return invoice.asked_at is not None


class InvoiceExpectedCreditSerializer(serializers.Serializer):
    kind = serializers.ChoiceField(choices=PurchaseCreditNote.Kind.choices)
    return_id = serializers.UUIDField(source="source.pk", default=None, allow_null=True)
    return_number = serializers.CharField(source="source.number", default="")
    amount = serializers.DecimalField(**MONEY)
    received = serializers.DecimalField(**MONEY)
    left = serializers.DecimalField(**MONEY)


class InvoiceCreditNoteSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    supplier_number = serializers.CharField()
    credited_on = serializers.DateField()
    status = serializers.ChoiceField(choices=PurchaseCreditNote.Status.choices)
    total = serializers.DecimalField(**MONEY)


class SupplierInvoiceSerializer(SupplierInvoiceRowSerializer):
    # Avoirs attendus, reçus, et ce que le fournisseur doit rendre si tout est déjà réglé.
    expected_credits = serializers.SerializerMethodField()
    credit_notes = serializers.SerializerMethodField()
    credited = serializers.SerializerMethodField(help_text="Avoirs contrôlés")
    refund = serializers.SerializerMethodField(help_text="Crédit chez le fournisseur")
    total_tax = serializers.DecimalField(**MONEY)
    note = serializers.CharField()
    file_type = serializers.CharField(source="file.content_type", default="")
    exchange_rate = serializers.DecimalField(max_digits=24, decimal_places=10, allow_null=True)
    base_currency = serializers.CharField()
    entered_by = serializers.SerializerMethodField()
    approved_by = serializers.SerializerMethodField()
    approved_at = serializers.DateTimeField(allow_null=True)
    variance_by = serializers.SerializerMethodField()
    variance_reason = serializers.CharField()
    rejected_by = serializers.SerializerMethodField()
    rejection_reason = serializers.CharField()
    paid_on = serializers.DateField(allow_null=True)
    payment_method = serializers.ChoiceField(
        choices=PurchaseInvoice.Method.choices, allow_blank=True
    )
    payment_reference = serializers.CharField()
    version = serializers.IntegerField()
    # Faux : cette personne a saisi la facture, elle n'en accepte pas les écarts.
    can_accept = serializers.SerializerMethodField()
    invoices_blocked = serializers.SerializerMethodField(
        help_text="Les factures de ce fournisseur sont bloquées"
    )
    written = serializers.SerializerMethodField()
    lines = serializers.SerializerMethodField()

    @extend_schema_field(InvoiceExpectedCreditSerializer(many=True))
    def get_expected_credits(self, invoice):
        rows = self.context["balances"][invoice.pk].expected
        return InvoiceExpectedCreditSerializer(rows, many=True).data

    @extend_schema_field(InvoiceCreditNoteSerializer(many=True))
    def get_credit_notes(self, invoice):
        rows = invoice.credit_notes.order_by("credited_on", "created_at")
        return InvoiceCreditNoteSerializer(rows, many=True).data

    @extend_schema_field(serializers.DecimalField(**MONEY))
    def get_credited(self, invoice):
        return f"{self.context['balances'][invoice.pk].credited:.2f}"

    @extend_schema_field(serializers.DecimalField(**MONEY))
    def get_refund(self, invoice):
        return f"{self.context['balances'][invoice.pk].refund:.2f}"

    def _name(self, pk) -> str:
        return self.context["names"].get(pk, "")

    def get_entered_by(self, invoice) -> str:
        return self._name(invoice.created_by_id)

    def get_approved_by(self, invoice) -> str:
        return self._name(invoice.approved_by_id)

    def get_variance_by(self, invoice) -> str:
        return self._name(invoice.variance_by_id)

    def get_rejected_by(self, invoice) -> str:
        return self._name(invoice.rejected_by_id)

    def get_can_accept(self, invoice) -> bool:
        return self.context["can_accept"]

    def get_invoices_blocked(self, invoice) -> bool:
        return invoices._blocked(invoice)

    @extend_schema_field(InvoiceWrittenSerializer)
    def get_written(self, invoice):
        return InvoiceWrittenSerializer(invoices.written(invoice)).data

    @extend_schema_field(SupplierInvoiceLineSerializer(many=True))
    def get_lines(self, invoice):
        rows = invoice.lines.select_related("order").order_by("position")
        return SupplierInvoiceLineSerializer(rows, many=True, context=self.context).data


class SupplierInvoicePage(serializers.Serializer):
    count = serializers.IntegerField()
    next = serializers.CharField(allow_null=True)
    previous = serializers.CharField(allow_null=True)
    results = SupplierInvoiceRowSerializer(many=True)


# Saisie.


class SupplierInvoiceLineInput(serializers.Serializer):
    # Vide : une ligne que rien n'a commandé.
    order_id = serializers.UUIDField(required=False, allow_null=True)
    line_key = serializers.UUIDField(required=False, allow_null=True)
    fee_kind = serializers.ChoiceField(
        choices=PurchaseOrderFee.Kind.choices, required=False, allow_blank=True
    )
    label = serializers.CharField(max_length=200, required=False, allow_blank=True)
    unit = serializers.CharField(max_length=30, required=False, allow_blank=True)
    quantity = FigureField(required=False, allow_null=True)
    unit_price = FigureField(help_text="Hors taxe, remise déduite")
    tax_id = serializers.UUIDField(required=False, allow_null=True)


class SupplierInvoiceEdit(serializers.Serializer):
    version = serializers.IntegerField()
    supplier_number = serializers.CharField(max_length=60, required=False)
    invoiced_on = serializers.DateField(required=False)
    due_on = serializers.DateField(
        required=False, allow_null=True, help_text="Vide : selon les conditions de paiement"
    )
    total = serializers.DecimalField(**MONEY, required=False, help_text="Taxes comprises")
    total_tax = serializers.DecimalField(**MONEY, required=False)
    note = serializers.CharField(max_length=1000, required=False, allow_blank=True)
    lines = SupplierInvoiceLineInput(many=True, required=False)


class SupplierInvoiceInput(SupplierInvoiceEdit):
    version = None
    supplier_id = serializers.UUIDField()
    currency = serializers.CharField(max_length=3)
    supplier_number = serializers.CharField(max_length=60)
    invoiced_on = serializers.DateField()
    total = serializers.DecimalField(**MONEY, help_text="Taxes comprises")
    total_tax = serializers.DecimalField(**MONEY)


class InvoiceCreditInput(serializers.Serializer):
    line_id = serializers.UUIDField()
    kinds = serializers.ListField(child=serializers.ChoiceField(choices=GAPS))


class InvoiceApproveInput(PurchaseVersionInput):
    credits = InvoiceCreditInput(
        many=True, required=False, help_text="Écarts pour lesquels un avoir est attendu"
    )


class InvoiceAcceptInput(InvoiceApproveInput):
    reason = serializers.CharField(max_length=300)


class InvoicePaymentInput(PurchaseVersionInput):
    paid_on = serializers.DateField()
    method = serializers.ChoiceField(choices=PurchaseInvoice.Method.choices)
    reference = serializers.CharField(max_length=100, required=False, allow_blank=True)


class InvoiceFileInput(serializers.Serializer):
    file = serializers.FileField()


# Routes.


class InvoiceView(PurchasingView):
    def invoice_of(self, pk) -> PurchaseInvoice:
        rows = invoices.of_place(self.establishment_id)
        return rows.select_related("supplier", "file").get(pk=pk)

    def written(self, serializer) -> dict:
        data = valid(serializer, self.request)
        if "lines" in data:
            data["lines"] = [dict(row) for row in data["lines"]]
        return data

    def shown(self, pk, status=200):
        row = self.invoice_of(pk)
        orders = {line.order_id for line in row.lines.all() if line.order_id}
        known, _ = invoice_facts.version_lines(orders)
        people = ("created_by_id", "approved_by_id", "variance_by_id", "rejected_by_id")
        context = {
            "balances": credit_facts.balances([row]),
            "today": movements.day_of(self.establishment_id),
            "names": names([row], *people),
            "can_accept": self.rights.has(invoices.ACCEPT, self.establishment_id)
            and str(self.request.user.pk) not in row.authors,
            "units": {key: line.stock_item.unit for key, line in known.items() if line.stock_item},
        }
        return Response(SupplierInvoiceSerializer(row, context=context).data, status=status)


@headers
class InvoiceSetupView(InvoiceView):
    required = {"GET": "supplier_invoice.create"}

    @extend_schema(responses=InvoiceSetupSerializer)
    def get(self, request):
        found = {
            "currencies": Currency.objects.order_by("code").values_list("code", flat=True),
            "main_currency": Establishment.objects.get(pk=self.establishment_id).main_currency,
            "taxes": PurchaseTax.objects.filter(status=ListStatus.ACTIVE).order_by("name"),
        }
        return Response(InvoiceSetupSerializer(found).data)


@headers
class InvoiceBillableView(InvoiceView):
    """Livraisons et commandes d'un fournisseur qui restent à facturer."""

    required = {"GET": "supplier_invoice.create"}

    @extend_schema(
        parameters=[
            OpenApiParameter("supplier", OpenApiTypes.UUID),
            OpenApiParameter("currency", str),
            OpenApiParameter("invoice", OpenApiTypes.UUID, description="Facture en modification"),
        ],
        responses=BillableSerializer,
    )
    def get(self, request):
        asked = request.query_params
        if not asked.get("supplier"):
            return Response(BillableSerializer({"receipts": [], "orders": []}).data)
        supplier_id = serializers.UUIDField().run_validation(asked.get("supplier"))
        but = None
        if asked.get("invoice"):
            pk = serializers.UUIDField().run_validation(asked["invoice"])
            but = self.invoice_of(pk)
        found = invoice_facts.offered(
            self.establishment_id,
            supplier_id=supplier_id,
            currency=asked.get("currency", "").upper(),
            but=but,
        )
        return Response(BillableSerializer(found).data)


@headers
class InvoiceListView(InvoiceView):
    required = {"GET": "supplier_invoice.view", "POST": "supplier_invoice.create"}

    @extend_schema(
        operation_id="purchasing_invoices_list",
        parameters=[
            OpenApiParameter("q", str),
            OpenApiParameter("status", str, enum=Status.values),
            OpenApiParameter("supplier", OpenApiTypes.UUID),
            OpenApiParameter("asked", bool, description="Un écart attend un accord"),
            OpenApiParameter("overdue", bool),
            OpenApiParameter("page", int),
        ],
        responses=SupplierInvoicePage,
    )
    def get(self, request):
        rows, asked = invoices.of_place(self.establishment_id), request.query_params
        today = movements.day_of(self.establishment_id)
        if q := asked.get("q", "").strip():
            rows = rows.filter(Q(supplier_number__icontains=q) | Q(supplier__name__icontains=q))
        if asked.get("status") in Status.values:
            rows = rows.filter(status=asked["status"])
        if asked.get("supplier"):
            rows = rows.filter(
                supplier_id=serializers.UUIDField().run_validation(asked["supplier"])
            )
        if flag(request, "asked"):
            rows = rows.filter(status=Status.GAP, asked_at__isnull=False)
        if flag(request, "overdue"):
            rows = rows.filter(status=Status.PAYABLE, due_on__lt=today)
        # À payer : la plus proche échéance d'abord.
        by = ("due_on",) if asked.get("status") == Status.PAYABLE else ("-invoiced_on",)
        pages = DefaultPagination()
        page = pages.paginate_queryset(
            rows.select_related("supplier").order_by(*by, "-created_at", "pk"), request, view=self
        )
        return pages.get_paginated_response(
            SupplierInvoiceRowSerializer(
                page,
                many=True,
                context={"today": today, "balances": credit_facts.balances(page)},
            ).data
        )

    @extend_schema(request=SupplierInvoiceInput, responses={201: SupplierInvoiceSerializer})
    def post(self, request):
        data = self.written(SupplierInvoiceInput)
        made = invoices.create(establishment_id=self.establishment_id, **data)
        return self.shown(made.pk, 201)


@headers
class InvoiceDetailView(InvoiceView):
    required = {
        "GET": "supplier_invoice.view",
        "PATCH": "supplier_invoice.create",
        "DELETE": "supplier_invoice.create",
    }

    @extend_schema(responses=SupplierInvoiceSerializer)
    def get(self, request, pk):
        return self.shown(pk)

    @extend_schema(request=SupplierInvoiceEdit, responses=SupplierInvoiceSerializer)
    def patch(self, request, pk):
        self.invoice_of(pk)
        data = self.written(SupplierInvoiceEdit)
        invoices.update(pk, expected_version=data.pop("version"), **data)
        return self.shown(pk)

    @extend_schema(responses={204: None})
    def delete(self, request, pk):
        self.invoice_of(pk)
        invoices.delete(pk)
        return Response(status=204)


class InvoiceActionView(InvoiceView):
    """POST : une étape de la facture."""

    input = PurchaseVersionInput
    act = None

    def post(self, request, pk):
        self.invoice_of(pk)
        data = valid(self.input, request)
        type(self).act(pk, expected_version=data.pop("version"), **data, **self.extra())
        return self.shown(pk)

    def extra(self) -> dict:
        return {}


@headers
@extend_schema(request=PurchaseVersionInput, responses=SupplierInvoiceSerializer)
class InvoiceMatchView(InvoiceActionView):
    required = {"POST": "supplier_invoice.create"}
    act = invoices.match


@headers
@extend_schema(request=InvoiceApproveInput, responses=SupplierInvoiceSerializer)
class InvoiceApproveView(InvoiceActionView):
    required = {"POST": invoices.APPROVE}
    input = InvoiceApproveInput
    act = invoices.approve


@headers
@extend_schema(request=InvoiceApproveInput, responses=SupplierInvoiceSerializer)
class InvoiceAskView(InvoiceActionView):
    required = {"POST": "supplier_invoice.create"}
    input = InvoiceApproveInput
    act = invoices.ask


@headers
@extend_schema(request=InvoiceAcceptInput, responses=SupplierInvoiceSerializer)
class InvoiceAcceptView(InvoiceActionView):
    required = {"POST": invoices.ACCEPT}
    input = InvoiceAcceptInput
    act = invoices.accept_variance

    def extra(self):
        return {"limit": self.rights.limit(invoices.ACCEPT, self.establishment_id)}


@headers
@extend_schema(request=OrderReasonInput, responses=SupplierInvoiceSerializer)
class InvoiceRejectView(InvoiceActionView):
    required = {"POST": invoices.APPROVE}
    input = OrderReasonInput
    act = invoices.reject


@headers
@extend_schema(request=InvoicePaymentInput, responses=SupplierInvoiceSerializer)
class InvoicePaymentView(InvoiceActionView):
    """Règlement fait ailleurs, noté pour information."""

    required = {"POST": invoices.APPROVE}
    input = InvoicePaymentInput
    act = invoices.record_payment


@headers
@extend_schema(request=OrderReasonInput, responses=SupplierInvoiceSerializer)
class InvoicePaymentCancelView(InvoiceActionView):
    required = {"POST": invoices.APPROVE}
    input = OrderReasonInput
    act = invoices.cancel_payment


@headers
class InvoiceFileView(InvoiceView):
    required = {"GET": "supplier_invoice.view", "POST": "supplier_invoice.create"}
    parser_classes = [MultiPartParser]

    @extend_schema(responses={(200, "application/pdf"): OpenApiTypes.BINARY})
    def get(self, request, pk):
        row = self.invoice_of(pk)
        if row.file is None:
            return Response(status=404)
        response = HttpResponse(files.read(row.file), content_type=row.file.content_type)
        # Téléchargé, jamais ouvert dans la page : le fichier vient de l'extérieur.
        name = f"facture-{pk}{EXTENSIONS[row.file.content_type]}"
        response["Content-Disposition"] = f'attachment; filename="{name}"'
        response["X-Content-Type-Options"] = "nosniff"
        return response

    @extend_schema(
        request={"multipart/form-data": InvoiceFileInput}, responses=SupplierInvoiceSerializer
    )
    def post(self, request, pk):
        self.invoice_of(pk)
        content = valid(InvoiceFileInput, request)["file"].read(papers.MAX_BYTES + 1)
        invoices.attach(pk, content)
        return self.shown(pk)
