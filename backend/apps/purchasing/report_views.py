"""Suivi, rapports et historique des prix : /api/v1/purchasing/board, reports… (section 10)."""

from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema, extend_schema_field
from rest_framework import serializers
from rest_framework.response import Response

from apps.core import downloads
from apps.core.models import Approval
from apps.inventory.models import StockItem, Unit
from apps.inventory.services import movements

from .models import (
    PurchaseCreditNote,
    PurchaseInvoiceLine,
    PurchaseOrderSending,
    PurchaseReceiptLine,
)
from .services import follow, progress, reports
from .views import FigureField, PurchasingView, headers


class ValueField(serializers.DecimalField):
    """Montant dans la devise de l'établissement."""

    def __init__(self, **options):
        super().__init__(max_digits=18, decimal_places=2, **options)


class RateField(serializers.DecimalField):
    def __init__(self, **options):
        super().__init__(max_digits=18, decimal_places=1, **options)


# Suivi.


class ExpectedOrderSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    number = serializers.CharField()
    supplier = serializers.CharField()
    due = serializers.DateField(allow_null=True)
    days = serializers.IntegerField(help_text="Jours de retard ; zéro si elle n'est pas en retard")
    received = serializers.ChoiceField(choices=list(progress.STATES))
    # État du dernier envoi au fournisseur ; vide : jamais demandé.
    sending = serializers.ChoiceField(choices=PurchaseOrderSending.Status.choices, allow_blank=True)
    reminded_at = serializers.DateTimeField(allow_null=True)


class WaitingApprovalSerializer(serializers.Serializer):
    id = serializers.UUIDField(help_text="Commande à approuver")
    number = serializers.CharField()
    title = serializers.CharField()
    role = serializers.CharField()
    asked_at = serializers.DateTimeField()
    late = serializers.BooleanField()


class InvoiceInGapSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    number = serializers.CharField()
    supplier = serializers.CharField()
    days = serializers.IntegerField(help_text="Ancienneté de la facture")
    # Vide : cette personne ne voit pas les prix.
    amount = serializers.SerializerMethodField(help_text="Montant en litige, taxes comprises")
    currency = serializers.CharField()
    asked = serializers.BooleanField(help_text="Un responsable doit accepter l'écart")

    @extend_schema_field(serializers.DecimalField(max_digits=18, decimal_places=2, allow_null=True))
    def get_amount(self, row):
        return f"{row['amount']:.2f}" if self.context["priced"] else None


class ExpectedCreditSerializer(serializers.Serializer):
    """Avoir attendu et pas encore reçu (9.2)."""

    invoice_id = serializers.UUIDField()
    invoice_number = serializers.CharField()
    supplier_id = serializers.UUIDField()
    supplier = serializers.CharField()
    kind = serializers.ChoiceField(choices=PurchaseCreditNote.Kind.choices)
    return_id = serializers.UUIDField(allow_null=True)
    return_number = serializers.CharField()
    since = serializers.DateField()
    days = serializers.IntegerField()
    amount = serializers.SerializerMethodField(help_text="Taxes comprises")
    received = serializers.SerializerMethodField()
    left = serializers.SerializerMethodField()
    currency = serializers.CharField()

    def _shown(self, value):
        return f"{value:.2f}" if self.context.get("priced", True) else None

    @extend_schema_field(serializers.DecimalField(max_digits=18, decimal_places=2, allow_null=True))
    def get_amount(self, row):
        return self._shown(row["amount"])

    @extend_schema_field(serializers.DecimalField(max_digits=18, decimal_places=2, allow_null=True))
    def get_received(self, row):
        return self._shown(row["received"])

    @extend_schema_field(serializers.DecimalField(max_digits=18, decimal_places=2, allow_null=True))
    def get_left(self, row):
        return self._shown(row["left"])


class PurchaseBoardSerializer(serializers.Serializer):
    day = serializers.DateField()
    today = ExpectedOrderSerializer(many=True)
    late = ExpectedOrderSerializer(many=True)
    to_approve = WaitingApprovalSerializer(many=True)
    to_order = serializers.IntegerField(help_text="Lignes de demandes à commander")
    to_order_urgent = serializers.IntegerField()
    to_send = ExpectedOrderSerializer(many=True)
    undated = ExpectedOrderSerializer(many=True)
    invoices = InvoiceInGapSerializer(many=True)
    credits = ExpectedCreditSerializer(many=True)


@headers
class BoardView(PurchasingView):
    """Ce qu'on attend aujourd'hui, ce qui est en retard, ce qui bloque (E130)."""

    required = {"GET": "purchase_order.view"}

    @extend_schema(responses=PurchaseBoardSerializer)
    def get(self, request):
        priced = self.rights.has("supplier_price.view", self.establishment_id)
        found = follow.board(self.establishment_id)
        return Response(PurchaseBoardSerializer(found, context={"priced": priced}).data)


# Rapports.


class SpentGroupSerializer(serializers.Serializer):
    id = serializers.UUIDField(allow_null=True)
    name = serializers.CharField()  # Vide : sans famille, ou sans service.
    value = ValueField()
    share = RateField(allow_null=True)


class SpentItemSerializer(serializers.Serializer):
    item_id = serializers.UUIDField()
    code = serializers.CharField()
    name = serializers.CharField()
    family = serializers.CharField()
    unit = serializers.ChoiceField(choices=Unit.choices)
    quantity = FigureField()
    value = ValueField()


class SpentSerializer(serializers.Serializer):
    """Valeur entrée : frais et taxes non récupérables compris."""

    total = ValueField()
    suppliers = SpentGroupSerializer(many=True)
    families = SpentGroupSerializer(many=True)
    departments = SpentGroupSerializer(many=True)
    items = SpentItemSerializer(many=True)


class OpenLineSerializer(serializers.Serializer):
    order_id = serializers.UUIDField()
    number = serializers.CharField()
    supplier = serializers.CharField()
    due = serializers.DateField(allow_null=True)
    label = serializers.CharField()
    unit = serializers.CharField()
    quantity = FigureField()
    value = ValueField()


class ReceptionGapSerializer(serializers.Serializer):
    receipt_id = serializers.UUIDField()
    order_id = serializers.UUIDField()
    day = serializers.DateField()
    number = serializers.CharField()
    supplier = serializers.CharField()
    label = serializers.CharField()
    kind = serializers.ChoiceField(choices=list(reports.KINDS))
    reason = serializers.ChoiceField(choices=PurchaseReceiptLine.Reason.choices, allow_blank=True)
    note = serializers.CharField()
    unit = serializers.CharField()
    quantity = FigureField()
    value = ValueField()


class NotInvoicedSerializer(serializers.Serializer):
    receipt_id = serializers.UUIDField()
    order_id = serializers.UUIDField()
    day = serializers.DateField()
    number = serializers.CharField()
    supplier = serializers.CharField()
    label = serializers.CharField()
    unit = serializers.CharField()
    quantity = FigureField()
    value = ValueField()
    checking = serializers.BooleanField(help_text="Une facture est saisie, pas encore contrôlée")


class InvoiceVarianceSerializer(serializers.Serializer):
    invoice_id = serializers.UUIDField()
    day = serializers.DateField()
    number = serializers.CharField()
    supplier = serializers.CharField()
    label = serializers.CharField()
    kind = serializers.ChoiceField(choices=PurchaseInvoiceLine.Gap.choices)
    amount = ValueField()
    currency = serializers.CharField()
    outcome = serializers.ChoiceField(choices=list(reports.OUTCOMES))
    accepted_by = serializers.CharField()
    reason = serializers.CharField()


class ScheduledInvoiceSerializer(serializers.Serializer):
    invoice_id = serializers.UUIDField()
    number = serializers.CharField()
    supplier = serializers.CharField()
    invoiced_on = serializers.DateField()
    due_on = serializers.DateField()
    days = serializers.IntegerField(help_text="Jours de retard")
    amount = ValueField(help_text="Avoir attendu déduit")
    currency = serializers.CharField()


class ScheduledTotalSerializer(serializers.Serializer):
    currency = serializers.CharField()
    amount = ValueField()
    late = ValueField()


class PaymentScheduleSerializer(serializers.Serializer):
    """Factures bonnes à payer, aujourd'hui ; hors période."""

    rows = ScheduledInvoiceSerializer(many=True)
    totals = ScheduledTotalSerializer(many=True)


class PriceChangeSerializer(serializers.Serializer):
    """Prix d'une unité de stock, dans la devise de l'établissement."""

    item_id = serializers.UUIDField()
    code = serializers.CharField()
    name = serializers.CharField()
    unit = serializers.ChoiceField(choices=Unit.choices)
    from_price = FigureField()
    to_price = FigureField()
    lowest = FigureField()
    highest = FigureField()
    change = RateField(allow_null=True)
    purchases = serializers.IntegerField()


class SupplierPerformanceSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    name = serializers.CharField()
    deliveries = serializers.IntegerField()
    due = serializers.IntegerField()
    on_time = serializers.IntegerField()
    punctuality = RateField(allow_null=True)
    conformity = RateField(allow_null=True)
    credits = serializers.IntegerField(help_text="Avoirs attendus aujourd'hui")
    credit_days = serializers.IntegerField(allow_null=True, help_text="Âge du plus ancien")


class ApprovalRowSerializer(serializers.Serializer):
    order_id = serializers.UUIDField()
    number = serializers.CharField()
    title = serializers.CharField()
    amount = ValueField()
    currency = serializers.CharField()
    asked_by = serializers.CharField()
    asked_at = serializers.DateTimeField()
    closed_at = serializers.DateTimeField(allow_null=True)
    status = serializers.ChoiceField(choices=Approval.Status.choices)
    hours = RateField(allow_null=True)
    answered_by = serializers.ListField(child=serializers.CharField())
    delegated = serializers.BooleanField()
    comment = serializers.CharField()
    split = serializers.BooleanField()


class ApprovalReportSerializer(serializers.Serializer):
    asked = serializers.IntegerField()
    approved = serializers.IntegerField()
    refused = serializers.IntegerField()
    returned = serializers.IntegerField()
    pending = serializers.IntegerField()
    delegated = serializers.IntegerField()
    split = serializers.IntegerField()
    average_hours = RateField(allow_null=True)
    rows = ApprovalRowSerializer(many=True)


class PurchaseReportSerializer(serializers.Serializer):
    establishment = serializers.CharField()
    currency = serializers.CharField()
    start = serializers.DateField()
    end = serializers.DateField()
    day = serializers.DateField(help_text="Jour des commandes ouvertes, hors période")
    purchases = SpentSerializer()
    open = OpenLineSerializer(many=True)
    gaps = ReceptionGapSerializer(many=True)
    not_invoiced = NotInvoicedSerializer(many=True)
    variances = InvoiceVarianceSerializer(many=True)
    schedule = PaymentScheduleSerializer()
    credits = ExpectedCreditSerializer(many=True)
    prices = PriceChangeSerializer(many=True)
    suppliers = SupplierPerformanceSerializer(many=True)
    approvals = ApprovalReportSerializer()


class PurchaseReport(PurchasingView):
    required = {"GET": "purchase_report.view"}

    def content(self, request):
        start, end = downloads.period(request, movements.day_of(self.establishment_id))
        return reports.of_period(self.establishment_id, start=start, end=end)


@headers
@extend_schema(parameters=downloads.PERIOD)
class PurchaseReportView(PurchaseReport):
    @extend_schema(responses=PurchaseReportSerializer)
    def get(self, request):
        return Response(PurchaseReportSerializer(self.content(request)).data)


@headers
@extend_schema(parameters=downloads.PERIOD)
class PurchaseReportExportView(PurchaseReport):
    @extend_schema(responses=downloads.RESPONSES)
    def get(self, request):
        made = reports.workbook(self.establishment_id, self.content(request))
        return downloads.workbook(made["name"], made["content"])


# Historique des prix.


class PricedItemSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    name = serializers.CharField()
    unit = serializers.ChoiceField(choices=Unit.choices)


class PaidPriceSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    receipt_id = serializers.UUIDField()
    day = serializers.DateField()
    number = serializers.CharField()
    supplier_id = serializers.UUIDField()
    supplier = serializers.CharField()
    quantity = FigureField()
    # Par unité de stock, dans la devise de la commande puis dans celle de l'établissement.
    price = FigureField()
    currency = serializers.CharField()
    main_price = FigureField()


class SupplierPriceSummarySerializer(serializers.Serializer):
    supplier_id = serializers.UUIDField()
    supplier = serializers.CharField()
    purchases = serializers.IntegerField()
    last_day = serializers.DateField()
    last_price = FigureField()
    average_price = FigureField()


class PriceHistorySerializer(serializers.Serializer):
    currency = serializers.CharField()
    items = PricedItemSerializer(many=True)  # Les articles déjà reçus, pour le choix.
    prices = PaidPriceSerializer(many=True)  # Le plus ancien d'abord ; vide sans article.
    suppliers = SupplierPriceSummarySerializer(many=True)


@headers
class PriceHistoryView(PurchasingView):
    required = {"GET": "purchase_report.view"}

    @extend_schema(
        parameters=[OpenApiParameter("item", OpenApiTypes.UUID)], responses=PriceHistorySerializer
    )
    def get(self, request):
        item = request.query_params.get("item")
        if item:
            pk = serializers.UUIDField().run_validation(item)
            item = StockItem.objects.get(pk=pk, establishment_id=self.establishment_id).pk
        found = reports.price_history(self.establishment_id, item or None)
        return Response(PriceHistorySerializer(found).data)
