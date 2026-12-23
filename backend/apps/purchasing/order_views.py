"""Commandes et taxes d'achat : /api/v1/purchasing/orders… (spécifications, 14.1)."""

from decimal import Decimal

from django.db.models import Prefetch, Q
from django.http import HttpResponse
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema, extend_schema_field
from rest_framework import serializers
from rest_framework.response import Response

from apps.core.errors_identity import Refused
from apps.core.models import Establishment
from apps.core.pagination import DefaultPagination
from apps.core.services import approvals
from apps.inventory.models import Unit
from apps.inventory.services import movements, warehouses
from apps.inventory.services.units import PRECISION
from apps.socle.models import Currency
from apps.socle.services import cash

from .models import (
    Department,
    PurchaseInvoice,
    PurchaseOrder,
    PurchaseOrderFee,
    PurchaseOrderSending,
    PurchaseOrderVersion,
    PurchaseReceipt,
    PurchaseTax,
)
from .services import (
    direct,
    follow,
    invoice_facts,
    lists,
    order_documents,
    order_facts,
    orders,
    progress,
    receipts,
    requests,
)
from .views import (
    MONEY,
    FigureField,
    PurchasingView,
    SupplierCategoryEdit,
    SupplierCategoryInput,
    flag,
    headers,
    names,
    valid,
)

Content = PurchaseOrderVersion.Status


# Taxes d'achat et services.


class PurchaseTaxSerializer(serializers.ModelSerializer):
    class Meta:
        model = PurchaseTax
        fields = ["id", "name", "rate", "recoverable", "status", "version"]


class PurchaseTaxInput(SupplierCategoryInput):
    rate = serializers.DecimalField(max_digits=7, decimal_places=4, min_value=0, max_value=100)
    recoverable = serializers.BooleanField(
        help_text="Faux : la taxe entre dans le coût de l'article"
    )


class PurchaseTaxEdit(SupplierCategoryEdit):
    rate = serializers.DecimalField(
        max_digits=7, decimal_places=4, min_value=0, max_value=100, required=False
    )
    recoverable = serializers.BooleanField(required=False)


@headers
class PurchaseTaxListView(PurchasingView):
    required = {"POST": "purchase_config.manage"}

    @extend_schema(request=PurchaseTaxInput, responses={201: PurchaseTaxSerializer})
    def post(self, request):
        row = lists.create(PurchaseTax, **valid(PurchaseTaxInput, request))
        return Response(PurchaseTaxSerializer(row).data, status=201)


@headers
class PurchaseTaxView(PurchasingView):
    """Un taux changé ne touche aucune commande déjà soumise : elle garde sa copie."""

    required = {"PATCH": "purchase_config.manage"}

    @extend_schema(request=PurchaseTaxEdit, responses=PurchaseTaxSerializer)
    def patch(self, request, pk):
        data = valid(PurchaseTaxEdit, request)
        row = lists.update(PurchaseTax, pk, expected_version=data.pop("version"), **data)
        return Response(PurchaseTaxSerializer(row).data)


class DepartmentSerializer(serializers.ModelSerializer):
    # Dépôt proposé pour ses demandes d'achat.
    warehouse_id = serializers.UUIDField(allow_null=True)

    class Meta:
        model = Department
        fields = ["id", "name", "warehouse_id", "status", "version"]


class DepartmentEdit(SupplierCategoryEdit):
    warehouse_id = serializers.UUIDField(required=False, allow_null=True)


@headers
class DepartmentListView(PurchasingView):
    required = {"POST": "purchase_config.manage"}

    @extend_schema(request=SupplierCategoryInput, responses={201: DepartmentSerializer})
    def post(self, request):
        data = valid(SupplierCategoryInput, request)
        row = lists.create(Department, establishment_id=self.establishment_id, **data)
        return Response(DepartmentSerializer(row).data, status=201)


@headers
class DepartmentView(PurchasingView):
    required = {"PATCH": "purchase_config.manage"}

    @extend_schema(request=DepartmentEdit, responses=DepartmentSerializer)
    def patch(self, request, pk):
        Department.objects.get(pk=pk, establishment_id=self.establishment_id)
        data = valid(DepartmentEdit, request)
        if data.get("warehouse_id"):
            warehouses.known(self.establishment_id, data["warehouse_id"])
        row = lists.update(Department, pk, expected_version=data.pop("version"), **data)
        return Response(DepartmentSerializer(row).data)


class DeliveryPlaceSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    name = serializers.CharField()
    is_default = serializers.BooleanField()


class OrderSetupSerializer(serializers.Serializer):
    """Ce que l'écran d'une commande propose de choisir."""

    taxes = PurchaseTaxSerializer(many=True)
    departments = DepartmentSerializer(many=True)
    warehouses = DeliveryPlaceSerializer(many=True)
    # Plafond de l'achat direct, dans la devise de l'établissement ; zéro : fermé.
    direct_limit = serializers.IntegerField()
    main_currency = serializers.CharField()
    # Un article froid demande sa température à la réception.
    temperature = serializers.BooleanField()
    # Caisse que la personne a ouverte ici.
    cash_register = serializers.CharField(allow_null=True)
    cash_currencies = serializers.ListField(child=serializers.CharField())


@headers
class OrderSetupView(PurchasingView):
    required = {"GET": "purchase_order.view"}

    @extend_schema(responses=OrderSetupSerializer)
    def get(self, request):
        session = cash.current(self.establishment_id, request.user.pk)
        found = {
            "direct_limit": direct.limit(self.establishment_id),
            "main_currency": Establishment.objects.get(pk=self.establishment_id).main_currency,
            "temperature": receipts.setting("receipt_temperature", self.establishment_id),
            "cash_register": session.register.name if session else None,
            "cash_currencies": session.register.currencies if session else [],
            "taxes": lists.rows(PurchaseTax),
            "departments": lists.departments(self.establishment_id),
            "warehouses": warehouses.active(self.establishment_id),
        }
        return Response(OrderSetupSerializer(found).data)


# Lecture d'une commande. Un montant est nul pour qui ne voit pas les prix (16.5).


def decimals() -> dict:
    return dict(Currency.objects.values_list("code", "decimals"))


@extend_schema_field(serializers.CharField(allow_null=True))
class AmountField(serializers.ReadOnlyField):
    """Montant dans la devise de la commande."""

    def to_representation(self, value):
        places = self.context["decimals"].get(self.context["currency"], 2)
        return str(value.quantize(Decimal(1).scaleb(-places)))


class PricedSerializer(serializers.Serializer):
    """`context["priced"]` : la personne voit les prix ; `priced` : les champs à cacher sinon."""

    priced = ()

    def amount(self, value, currency) -> str | None:
        """Montant à la précision de sa devise ; `decimals` se lit une fois par réponse."""
        if value is None:
            return None
        unit = Decimal(1).scaleb(-self.context["decimals"].get(currency, 2))
        return str(value.quantize(unit))

    def to_representation(self, row):
        data = super().to_representation(row)
        if not self.context["priced"]:
            data.update(dict.fromkeys(self.priced))
        return data


class OrderRowSerializer(PricedSerializer):
    priced = ("total",)

    id = serializers.UUIDField()
    number = serializers.CharField()
    supplier_id = serializers.UUIDField()
    supplier_name = serializers.CharField(source="supplier.name")
    status = serializers.ChoiceField(choices=PurchaseOrder.Status.choices)
    direct = serializers.BooleanField()
    currency = serializers.CharField()
    total = serializers.SerializerMethodField()
    expected_on = serializers.SerializerMethodField()
    promised_on = serializers.DateField(allow_null=True)
    # Une nouvelle version se prépare ou attend son accord ; la commande reste valable.
    revising = serializers.SerializerMethodField()
    late = serializers.SerializerMethodField()
    received = serializers.SerializerMethodField()
    created_at = serializers.DateTimeField()

    @extend_schema_field(serializers.ChoiceField(choices=list(progress.STATES)))
    def get_received(self, order):
        return progress.state(self._version(order), self.context["got"])

    def _version(self, order):
        rows = sorted(order.versions.all(), key=lambda v: (v.status != Content.CURRENT, -v.number))
        return rows[0]

    def get_total(self, order) -> str | None:
        return self.amount(self._version(order).total, order.currency)

    def get_expected_on(self, order) -> str | None:
        found = self._version(order).expected_on
        return found.isoformat() if found else None

    def get_revising(self, order) -> bool:
        kinds = {version.status for version in order.versions.all()}
        return Content.CURRENT in kinds and bool(kinds & set(PurchaseOrderVersion.OPEN))

    def get_late(self, order) -> bool:
        due = order.promised_on or self._version(order).expected_on
        return bool(due and due < self.context["today"] and order.status in PurchaseOrder.LIVE)


class OrderPage(serializers.Serializer):
    count = serializers.IntegerField()
    next = serializers.CharField(allow_null=True)
    previous = serializers.CharField(allow_null=True)
    results = OrderRowSerializer(many=True)


class OrderLineSerializer(PricedSerializer):
    priced = ("unit_price", "agreed_price", "total_ht", "total_tax", "increase")

    line_key = serializers.UUIDField()
    stock_item_id = serializers.UUIDField(allow_null=True)
    department_id = serializers.UUIDField(allow_null=True)
    label = serializers.CharField()
    reference = serializers.CharField()
    quantity = FigureField()
    unit = serializers.CharField()
    factor = FigureField()
    stock_unit = serializers.ChoiceField(
        source="stock_item.unit", choices=Unit.choices, default=None, allow_null=True
    )
    unit_price = FigureField(allow_null=True)
    agreed_price = FigureField(allow_null=True)
    discount_percent = serializers.DecimalField(max_digits=5, decimal_places=2)
    tax_id = serializers.UUIDField(allow_null=True)
    tax_name = serializers.CharField()
    tax_rate = serializers.DecimalField(max_digits=7, decimal_places=4)
    expected_on = serializers.DateField(allow_null=True)
    total_ht = AmountField()
    total_tax = AmountField()
    # Déjà accepté, en unité de commande.
    received = serializers.SerializerMethodField()
    # Repères de la version qui se décide ; vides sur les autres.
    stock = serializers.SerializerMethodField()
    incoming = serializers.SerializerMethodField()
    increase = serializers.SerializerMethodField()
    last_supplier = serializers.SerializerMethodField()

    def get_received(self, line) -> str:
        got = self.context["got"].get((self.context["order_id"], line.line_key), Decimal(0))
        return str((got / line.factor).quantize(PRECISION))

    def _mark(self, line, name):
        value = self.context.get("marks", {}).get(line.line_key, {}).get(name)
        return None if value is None else str(value)

    def get_stock(self, line) -> str | None:
        return self._mark(line, "stock")

    def get_incoming(self, line) -> str | None:
        return self._mark(line, "incoming")

    def get_increase(self, line) -> str | None:
        return self._mark(line, "increase")

    def get_last_supplier(self, line) -> str:
        return self._mark(line, "last_supplier") or ""


class OrderFeeSerializer(PricedSerializer):
    priced = ("amount", "total_tax")

    kind = serializers.ChoiceField(choices=PurchaseOrderFee.Kind.choices)
    amount = AmountField()
    tax_id = serializers.UUIDField(allow_null=True)
    tax_name = serializers.CharField()
    tax_rate = serializers.DecimalField(max_digits=7, decimal_places=4)
    total_tax = AmountField()


class OrderSendingSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    kind = serializers.ChoiceField(choices=PurchaseOrderSending.Kind.choices)
    channel = serializers.ChoiceField(choices=PurchaseOrderSending.Channel.choices)
    email = serializers.CharField()
    status = serializers.ChoiceField(choices=PurchaseOrderSending.Status.choices)
    sent_by = serializers.SerializerMethodField()
    created_at = serializers.DateTimeField()
    sent_on = serializers.DateField(allow_null=True)

    def get_sent_by(self, row) -> str:
        return self.context["names"].get(row.sent_by_id, "")


class OrderVersionSerializer(PricedSerializer):
    priced = ("total_ht", "total_tax", "total", "base_total", "exchange_rate")

    number = serializers.IntegerField()
    status = serializers.ChoiceField(choices=PurchaseOrderVersion.Status.choices)
    warehouse_id = serializers.UUIDField(allow_null=True)
    warehouse_name = serializers.CharField(source="warehouse.name", default="")
    payment_term_id = serializers.UUIDField(allow_null=True)
    payment_term_name = serializers.CharField(source="payment_term.name", default="")
    expected_on = serializers.DateField(allow_null=True)
    note = serializers.CharField()
    total_ht = AmountField()
    total_tax = AmountField()
    total = AmountField()
    base_total = serializers.SerializerMethodField()
    base_currency = serializers.CharField()
    exchange_rate = serializers.DecimalField(max_digits=24, decimal_places=10, allow_null=True)
    submitted_at = serializers.DateTimeField(allow_null=True)
    approved_at = serializers.DateTimeField(allow_null=True)
    lines = serializers.SerializerMethodField()
    fees = serializers.SerializerMethodField()
    sendings = serializers.SerializerMethodField()

    def get_base_total(self, version) -> str | None:
        return self.amount(version.base_total, version.base_currency)

    def _marked(self, version) -> dict:
        shown = self.context["shown"] == version.pk
        return {**self.context, "marks": self.context["facts"]["marks"] if shown else {}}

    @extend_schema_field(OrderLineSerializer(many=True))
    def get_lines(self, version):
        rows = sorted(version.lines.all(), key=lambda line: line.position)
        return OrderLineSerializer(rows, many=True, context=self._marked(version)).data

    @extend_schema_field(OrderFeeSerializer(many=True))
    def get_fees(self, version):
        rows = sorted(version.fees.all(), key=lambda fee: fee.position)
        return OrderFeeSerializer(rows, many=True, context=self.context).data

    @extend_schema_field(OrderSendingSerializer(many=True))
    def get_sendings(self, version):
        rows = sorted(version.sendings.all(), key=lambda row: row.created_at, reverse=True)
        return OrderSendingSerializer(rows, many=True, context=self.context).data


class OrderAlertSerializer(serializers.Serializer):
    code = serializers.ChoiceField(
        choices=[
            "prix_convenu",
            "hausse",
            "minimum",
            "multiple",
            "minimum_commande",
            "fractionnement",
        ]
    )
    line_key = serializers.UUIDField(allow_null=True)
    label = serializers.CharField()
    value = serializers.CharField()
    currency = serializers.CharField(default="")
    count = serializers.IntegerField(default=0)


class OrderChangeSerializer(PricedSerializer):
    """Une ligne ajoutée, retirée ou changée par la nouvelle version."""

    priced = ("price_before", "price_after")

    kind = serializers.ChoiceField(choices=["ajoutee", "retiree", "modifiee", "frais", "entete"])
    label = serializers.CharField()
    quantity_before = FigureField(source="before.quantity", default=None, allow_null=True)
    quantity_after = FigureField(source="after.quantity", default=None, allow_null=True)
    price_before = FigureField(source="before.unit_price", default=None, allow_null=True)
    price_after = FigureField(source="after.unit_price", default=None, allow_null=True)
    details = serializers.ListField(
        child=serializers.ChoiceField(choices=list(orders.DETAILS)), default=list
    )


class OrderAnswerSerializer(serializers.Serializer):
    """Une étape du circuit d'une version, avec sa réponse."""

    version = serializers.IntegerField()
    position = serializers.IntegerField()
    role = serializers.CharField()
    outcome = serializers.CharField()
    person = serializers.CharField()
    comment = serializers.CharField()
    decided_at = serializers.DateTimeField(allow_null=True)


class OrderReceiptSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    number = serializers.CharField()
    status = serializers.ChoiceField(choices=PurchaseReceipt.Status.choices)
    received_on = serializers.DateField()


class OrderOriginSerializer(serializers.Serializer):
    """Demande d'achat servie par une ligne de la commande."""

    line_key = serializers.UUIDField()
    request_id = serializers.UUIDField()
    number = serializers.CharField()
    department = serializers.CharField()
    needed_on = serializers.DateField()
    urgent = serializers.BooleanField()


class DirectPaymentSerializer(serializers.Serializer):
    register = serializers.CharField()
    returned = serializers.BooleanField(help_text="L'argent est revenu dans la caisse")


class OrderInvoiceSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    number = serializers.CharField(source="supplier_number")
    status = serializers.ChoiceField(choices=PurchaseInvoice.Status.choices)
    invoiced_on = serializers.DateField()


class PurchaseOrderSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    number = serializers.CharField()
    direct = serializers.BooleanField(help_text="Achat direct : payé et reçu avant l'accord")
    # Vide : pas un achat direct, ou réglé autrement que par une caisse.
    cash = serializers.SerializerMethodField()
    status = serializers.ChoiceField(choices=PurchaseOrder.Status.choices)
    supplier_id = serializers.UUIDField()
    supplier_name = serializers.CharField(source="supplier.name")
    currency = serializers.CharField()
    buyer = serializers.SerializerMethodField()
    contact_name = serializers.CharField()
    contact_email = serializers.CharField()
    contact_phone = serializers.CharField()
    internal_note = serializers.CharField()
    promised_on = serializers.DateField(allow_null=True)
    first_promised_on = serializers.DateField(allow_null=True)
    supplier_reference = serializers.CharField()
    closing_reason = serializers.CharField()
    version = serializers.IntegerField()
    # Faux : les montants sont cachés à cette personne.
    priced = serializers.SerializerMethodField()
    notice_due = serializers.SerializerMethodField()
    # Envoyée, en retard et pas entièrement reçue : le fournisseur peut être relancé.
    chasable = serializers.SerializerMethodField()
    received = serializers.SerializerMethodField()
    receipts = serializers.SerializerMethodField()
    requests = serializers.SerializerMethodField()
    # Avancement des factures, à part de celui des livraisons (décision A5).
    invoiced = serializers.SerializerMethodField()
    invoices = serializers.SerializerMethodField()
    versions = serializers.SerializerMethodField()
    alerts = serializers.SerializerMethodField()
    changes = serializers.SerializerMethodField()
    answers = serializers.SerializerMethodField()
    can_answer = serializers.SerializerMethodField()

    def get_buyer(self, order) -> str:
        return self.context["names"].get(order.buyer_id, "")

    @extend_schema_field(DirectPaymentSerializer(allow_null=True))
    def get_cash(self, order):
        found = direct.payment(order) if order.direct else None
        return DirectPaymentSerializer(found).data if found else None

    def get_priced(self, order) -> bool:
        return self.context["priced"]

    @extend_schema_field(serializers.ChoiceField(choices=list(progress.STATES)))
    def get_received(self, order):
        version = self.context["current"]
        return progress.state(version, self.context["got"]) if version else progress.NONE

    @extend_schema_field(OrderReceiptSerializer(many=True))
    def get_receipts(self, order):
        rows = order.receipts.order_by("received_on", "created_at")
        return OrderReceiptSerializer(rows, many=True).data

    @extend_schema_field(OrderOriginSerializer(many=True))
    def get_requests(self, order):
        return OrderOriginSerializer(requests.origins(order), many=True).data

    @extend_schema_field(serializers.ChoiceField(choices=list(progress.STATES)))
    def get_invoiced(self, order):
        return invoice_facts.progress_of(order)

    @extend_schema_field(OrderInvoiceSerializer(many=True))
    def get_invoices(self, order):
        rows = PurchaseInvoice.objects.filter(lines__order=order).distinct()
        return OrderInvoiceSerializer(rows.order_by("invoiced_on", "created_at"), many=True).data

    def get_chasable(self, order) -> bool:
        return order.status == PurchaseOrder.Status.SENT and follow.overdue(order)

    def get_notice_due(self, order) -> bool:
        return orders.notice_due(order)

    @extend_schema_field(OrderVersionSerializer(many=True))
    def get_versions(self, order):
        rows = sorted(order.versions.all(), key=lambda v: -v.number)
        return OrderVersionSerializer(rows, many=True, context=self.context).data

    @extend_schema_field(OrderAlertSerializer(many=True))
    def get_alerts(self, order):
        alerts = self.context["facts"]["alerts"] if self.context["priced"] else []
        return OrderAlertSerializer(alerts, many=True).data

    @extend_schema_field(OrderChangeSerializer(many=True))
    def get_changes(self, order):
        return OrderChangeSerializer(self.context["changes"], many=True, context=self.context).data

    @extend_schema_field(OrderAnswerSerializer(many=True))
    def get_answers(self, order):
        return OrderAnswerSerializer(self.context["answers"], many=True).data

    def get_can_answer(self, order) -> bool:
        return self.context["can_answer"]


# Saisie.


class OrderLineInput(serializers.Serializer):
    line_key = serializers.UUIDField(required=False, allow_null=True)
    # Vide : une ligne libre, avec son libellé et son service.
    stock_item_id = serializers.UUIDField(required=False, allow_null=True)
    department_id = serializers.UUIDField(required=False, allow_null=True)
    label = serializers.CharField(max_length=200, required=False, allow_blank=True)
    quantity = FigureField()
    unit = serializers.CharField(max_length=30, required=False, allow_blank=True)
    unit_price = FigureField(
        required=False,
        allow_null=True,
        help_text="Vide : le prix convenu, sinon le dernier prix de ce fournisseur",
    )
    discount_percent = serializers.DecimalField(
        max_digits=5, decimal_places=2, min_value=0, max_value=100, required=False
    )
    tax_id = serializers.UUIDField(required=False, allow_null=True)
    expected_on = serializers.DateField(required=False, allow_null=True)


class OrderFeeInput(serializers.Serializer):
    kind = serializers.ChoiceField(choices=PurchaseOrderFee.Kind.choices)
    amount = serializers.DecimalField(**MONEY)
    tax_id = serializers.UUIDField(required=False, allow_null=True)


class OrderDetailsFields(serializers.Serializer):
    contact_name = serializers.CharField(max_length=100, required=False, allow_blank=True)
    contact_email = serializers.EmailField(required=False, allow_blank=True)
    contact_phone = serializers.CharField(max_length=30, required=False, allow_blank=True)
    internal_note = serializers.CharField(max_length=1000, required=False, allow_blank=True)


class OrderFields(OrderDetailsFields):
    currency = serializers.CharField(max_length=3, required=False, allow_blank=True)
    warehouse_id = serializers.UUIDField(required=False, allow_null=True)
    payment_term_id = serializers.UUIDField(required=False, allow_null=True)
    expected_on = serializers.DateField(required=False, allow_null=True)
    note = serializers.CharField(max_length=1000, required=False, allow_blank=True)
    lines = OrderLineInput(many=True, required=False)
    fees = OrderFeeInput(many=True, required=False)


class PurchaseOrderInput(OrderFields):
    supplier_id = serializers.UUIDField()


class PurchaseOrderEdit(OrderFields):
    version = serializers.IntegerField()
    supplier_id = serializers.UUIDField(required=False)


class PurchaseVersionInput(serializers.Serializer):
    version = serializers.IntegerField(help_text="Version de la fiche lue par l'écran")


class OrderDetailsInput(OrderDetailsFields, PurchaseVersionInput):
    pass


class OrderConfirmInput(PurchaseVersionInput):
    promised_on = serializers.DateField()
    supplier_reference = serializers.CharField(max_length=60, required=False, allow_blank=True)


class OrderReasonInput(PurchaseVersionInput):
    reason = serializers.CharField(max_length=300)


class OrderSendInput(PurchaseVersionInput):
    # « Livrée sans envoi » se déduit d'une réception.
    channel = serializers.ChoiceField(choices=PurchaseOrderSending.CHOSEN)
    email = serializers.EmailField(required=False, allow_blank=True)
    message = serializers.CharField(max_length=1000, required=False, allow_blank=True)
    sent_on = serializers.DateField(required=False, allow_null=True)


def content_of(data) -> dict:
    for name in ("lines", "fees"):
        if name in data:
            data[name] = [dict(row) for row in data[name]]
    return data


def answers_of(order) -> list[dict]:
    """Les accords et les refus de chaque version, la plus récente d'abord (RG-APP-07)."""
    found = []
    rows = list(approvals.for_object(orders.KIND, order.pk))
    people = approvals.names(d.user_id for row in rows for d in row.decisions.all())
    for row in rows:
        decisions = {d.step_id: d for d in row.decisions.all()}
        for step in sorted(row.steps.all(), key=lambda s: s.position):
            made = decisions.get(step.pk)
            waiting = row.status == approvals.Status.PENDING
            found.append(
                {
                    "version": row.object_version,
                    "position": step.position,
                    "role": step.role_name,
                    "outcome": made.outcome if made else "en_attente" if waiting else "sans_suite",
                    "person": people.get(made.user_id, "") if made else "",
                    "comment": made.comment if made else "",
                    "decided_at": made.created_at if made else None,
                }
            )
    return found


class OrderView(PurchasingView):
    @property
    def priced(self) -> bool:
        return self.rights.has("supplier_price.view", self.establishment_id)

    def order(self, pk) -> PurchaseOrder:
        return orders.of_place(self.establishment_id).get(pk=pk)

    def pricing(self) -> None:
        """Préparer une commande, c'est en fixer les prix : il faut les voir."""
        if not self.priced:
            raise Refused("Il faut le droit de voir les prix.", code="DROIT_INSUFFISANT")

    def can_answer(self, order, opened) -> bool:
        if opened is None or opened.status != Content.PENDING or self.membership is None:
            return False
        waiting = approvals.for_object(orders.KIND, order.pk).first()
        return approvals.answerable(waiting, self.membership.pk)

    def shown(self, pk, status=200):
        versions = PurchaseOrderVersion.objects.select_related("warehouse", "payment_term")
        order = (
            orders.of_place(self.establishment_id)
            .select_related("supplier", "establishment")
            .prefetch_related(
                Prefetch(
                    "versions",
                    versions.prefetch_related("lines__stock_item", "fees", "sendings"),
                )
            )
            .get(pk=pk)
        )
        rows = list(order.versions.all())
        opened = next((v for v in rows if v.status in PurchaseOrderVersion.OPEN), None)
        valid_one = next((v for v in rows if v.status == Content.CURRENT), None)
        # Les repères servent tant qu'une version se prépare ou se décide.
        facts = order_facts.of(order, opened) if opened else {"marks": {}, "alerts": []}
        compared = orders.differences(valid_one, opened) if opened and valid_one else []
        people = names([order], "buyer_id") | names(
            [row for version in rows for row in version.sendings.all()], "sent_by_id"
        )
        context = {
            "priced": self.priced,
            "decimals": decimals(),
            "currency": order.currency,
            "facts": facts,
            "shown": opened.pk if opened else None,
            "changes": compared,
            "answers": answers_of(order),
            "can_answer": self.can_answer(order, opened),
            "names": people,
            # Un achat direct est reçu avant son accord.
            "current": valid_one or (opened if order.direct else None),
            "order_id": order.pk,
            "got": progress.accepted([order.pk]),
        }
        return Response(PurchaseOrderSerializer(order, context=context).data, status=status)


@headers
class OrderListView(OrderView):
    required = {"GET": "purchase_order.view", "POST": "purchase_order.create"}

    @extend_schema(
        operation_id="purchasing_orders_list",
        parameters=[
            OpenApiParameter("q", str),
            OpenApiParameter("status", str, enum=PurchaseOrder.Status.values),
            OpenApiParameter("supplier", OpenApiTypes.UUID),
            OpenApiParameter("late", bool),
            OpenApiParameter("page", int),
        ],
        responses=OrderPage,
    )
    def get(self, request):
        today = movements.day_of(self.establishment_id)
        rows = orders.of_place(self.establishment_id)
        asked = request.query_params
        if q := asked.get("q", "").strip():
            rows = rows.filter(Q(number__icontains=q) | Q(supplier__name__icontains=q))
        if asked.get("status") in PurchaseOrder.Status.values:
            rows = rows.filter(status=asked["status"])
        if asked.get("supplier"):
            supplier_id = serializers.UUIDField().run_validation(asked["supplier"])
            rows = rows.filter(supplier_id=supplier_id)
        if flag(request, "late"):
            rows = orders.late(rows, today)
        rows = rows.select_related("supplier").prefetch_related("versions__lines")
        pages = DefaultPagination()
        page = pages.paginate_queryset(rows.order_by("-created_at", "pk"), request, view=self)
        context = {
            "priced": self.priced,
            "today": today,
            "decimals": decimals(),
            "got": progress.accepted([order.pk for order in page]),
        }
        return pages.get_paginated_response(
            OrderRowSerializer(page, many=True, context=context).data
        )

    @extend_schema(request=PurchaseOrderInput, responses={201: PurchaseOrderSerializer})
    def post(self, request):
        self.pricing()
        data = content_of(valid(PurchaseOrderInput, request))
        order = orders.create(establishment_id=self.establishment_id, **data)
        return self.shown(order.pk, 201)


@headers
class OrderDetailView(OrderView):
    required = {
        "GET": "purchase_order.view",
        "PATCH": "purchase_order.edit",
        "DELETE": "purchase_order.edit",
    }

    @extend_schema(responses=PurchaseOrderSerializer)
    def get(self, request, pk):
        return self.shown(pk)

    @extend_schema(request=PurchaseOrderEdit, responses=PurchaseOrderSerializer)
    def patch(self, request, pk):
        self.order(pk)
        self.pricing()
        data = content_of(valid(PurchaseOrderEdit, request))
        orders.update(pk, expected_version=data.pop("version"), **data)
        return self.shown(pk)

    @extend_schema(responses={204: None})
    def delete(self, request, pk):
        self.order(pk)
        orders.delete(pk)
        return Response(status=204)


class OrderActionView(OrderView):
    """Une action d'état : la version lue par l'écran, et ce que l'action demande."""

    input = PurchaseVersionInput
    act = None

    def post(self, request, pk):
        self.order(pk)
        data = valid(self.input, request)
        type(self).act(pk, expected_version=data.pop("version"), **data)
        return self.shown(pk)


@headers
@extend_schema(request=PurchaseVersionInput, responses=PurchaseOrderSerializer)
class OrderSubmitView(OrderActionView):
    required = {"POST": "purchase_order.create"}
    act = orders.submit


@headers
class OrderReviseView(OrderActionView):
    """POST prépare la version suivante ; DELETE l'abandonne, la commande continue."""

    required = {"POST": "purchase_order.edit", "DELETE": "purchase_order.edit"}
    act = orders.revise

    @extend_schema(request=PurchaseVersionInput, responses=PurchaseOrderSerializer)
    def post(self, request, pk):
        self.pricing()
        return super().post(request, pk)

    @extend_schema(responses=PurchaseOrderSerializer)
    def delete(self, request, pk):
        self.order(pk)
        orders.drop_revision(pk)
        return self.shown(pk)


@headers
@extend_schema(request=OrderDetailsInput, responses=PurchaseOrderSerializer)
class OrderDetailsView(OrderActionView):
    required = {"POST": "purchase_order.edit"}
    input = OrderDetailsInput
    act = orders.set_details


@headers
@extend_schema(request=OrderConfirmInput, responses=PurchaseOrderSerializer)
class OrderConfirmView(OrderActionView):
    required = {"POST": "purchase_order.edit"}
    input = OrderConfirmInput
    act = orders.confirm


@headers
@extend_schema(request=OrderSendInput, responses=PurchaseOrderSerializer)
class OrderSendView(OrderActionView):
    required = {"POST": "purchase_order.send"}
    input = OrderSendInput
    act = order_documents.send


@headers
@extend_schema(request=OrderSendInput, responses=PurchaseOrderSerializer)
class OrderChaseView(OrderActionView):
    """Relance d'une livraison en retard."""

    required = {"POST": "purchase_order.send"}
    input = OrderSendInput
    act = order_documents.chase


@headers
@extend_schema(request=OrderReasonInput, responses=PurchaseOrderSerializer)
class OrderCloseView(OrderActionView):
    required = {"POST": "purchase_order.close"}
    input = OrderReasonInput
    act = orders.close


@headers
@extend_schema(request=OrderReasonInput, responses=PurchaseOrderSerializer)
class OrderCancelView(OrderActionView):
    required = {"POST": "purchase_order.cancel"}
    input = OrderReasonInput
    act = orders.cancel


@headers
class OrderPdfView(OrderView):
    required = {"GET": "purchase_order.view"}

    @extend_schema(
        parameters=[OpenApiParameter("number", int, description="Version ; la dernière sinon")],
        responses={(200, "application/pdf"): OpenApiTypes.BINARY},
    )
    def get(self, request, pk):
        order = self.order(pk)
        self.pricing()  # Le bon porte les prix.
        asked = request.query_params.get("number")
        number = serializers.IntegerField().run_validation(asked) if asked else None
        made = order_documents.document(order, number)
        response = HttpResponse(made["pdf"], content_type="application/pdf")
        response["Content-Disposition"] = f'inline; filename="{made["name"]}"'
        return response
