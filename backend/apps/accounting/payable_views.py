"""Factures de frais, règlements des fournisseurs et natures des familles (15.5, écrans E163 et
E164). Une facture et un ordre appartiennent à un établissement : celui de l'en-tête."""

from django.db.models import Q
from django.http import HttpResponse
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema, extend_schema_field
from rest_framework import serializers
from rest_framework.parsers import MultiPartParser
from rest_framework.response import Response

from apps.core.pagination import DefaultPagination
from apps.core.services import files, uploads
from apps.purchasing.services import settlement
from apps.socle.models import Currency, Tax

from .models import ExpenseInvoice, Journal, PaymentLine, PaymentOrder, StockFamily
from .services import expenses, families, ledgers, payments, periods
from .views import AccountingView, VersionInput, headers, names, valid

EXPENSE_VIEW, EXPENSE_CREATE = "expense_invoice.view", "expense_invoice.create"
EXPENSE_APPROVE = "expense_invoice.approve"
ORDER_VIEW, ORDER_CREATE = "payment_order.view", "payment_order.create"
ORDER_EXECUTE = "payment_order.execute"
MONEY = {"max_digits": 20, "decimal_places": 4}


def _amount(value, currency, units) -> str:
    return f"{value:.{units.get(currency, 2)}f}"


def _units() -> dict:
    return dict(Currency.objects.values_list("code", "decimals"))


class PayableView(AccountingView):
    """L'objet doit être à l'établissement de l'en-tête."""

    def place(self):
        return ledgers.required(self.establishment_id)

    def rows(self, model):
        return model.objects.filter(establishment_id=self.establishment_id)

    def context(self, rows, *fields):
        people = [getattr(row, field) for row in rows for field in fields]
        return {
            "names": names(people),
            "units": _units(),
            "user_id": str(self.request.user.pk),
            "today": periods.today(),
        }


class AmountField(serializers.SerializerMethodField):
    """Montant à la précision de la devise de sa pièce."""

    def __init__(self, source_name=None, **options):
        self.source_name = source_name
        super().__init__(**options)

    def to_representation(self, row):
        name = self.source_name or self.field_name
        currency = getattr(row, "currency", None) or self.context["currency"]
        return _amount(getattr(row, name), currency, self.context["units"])


AmountField = extend_schema_field(serializers.DecimalField(**MONEY))(AmountField)


# Natures des familles d'articles.


class FamilyNatureSerializer(serializers.Serializer):
    name = serializers.CharField(max_length=60, allow_blank=True)
    nature = serializers.ChoiceField(
        choices=StockFamily.Nature.choices, allow_blank=True, help_text="Vide : à choisir"
    )
    items = serializers.IntegerField(help_text="Articles de cette famille")


class FamilyNatureRow(serializers.Serializer):
    name = serializers.CharField(max_length=60, allow_blank=True)
    nature = serializers.ChoiceField(choices=StockFamily.Nature.choices)


class FamilyNatureInput(serializers.Serializer):
    families = FamilyNatureRow(many=True, max_length=300)


@headers
class StockFamilyListView(AccountingView):
    required = {"GET": "posting_rule.view", "PUT": "posting_rule.publish"}

    def shown(self):
        found = ledgers.of(self.establishment_id)
        return Response(
            FamilyNatureSerializer(families.listing(found) if found else [], many=True).data
        )

    @extend_schema(
        operation_id="accounting_stock_families_list", responses=FamilyNatureSerializer(many=True)
    )
    def get(self, request):
        return self.shown()

    @extend_schema(
        operation_id="accounting_stock_families_update",
        request=FamilyNatureInput,
        responses=FamilyNatureSerializer(many=True),
    )
    def put(self, request):
        families.save(self.ledger().pk, valid(FamilyNatureInput, request)["families"])
        return self.shown()


# Fournisseurs.


class CreditorSerializer(serializers.Serializer):
    third_party_id = serializers.UUIDField(allow_null=True)
    supplier_id = serializers.UUIDField(allow_null=True, help_text="Fiche des Achats")
    code = serializers.CharField()
    name = serializers.CharField()
    account_number = serializers.CharField(allow_blank=True)


@headers
class CreditorListView(PayableView):
    required = {"GET": EXPENSE_VIEW}

    @extend_schema(
        operation_id="accounting_creditors_list",
        parameters=[OpenApiParameter("search", str)],
        responses=CreditorSerializer(many=True),
    )
    def get(self, request):
        found = ledgers.of(self.establishment_id)
        text = request.query_params.get("search", "")
        rows = expenses.creditors(found, self.establishment_id, text) if found else []
        return Response(CreditorSerializer(rows, many=True).data)


# Factures de frais.


class ExpenseLineSerializer(serializers.Serializer):
    account_id = serializers.UUIDField()
    account_number = serializers.CharField(source="account.number")
    account_label = serializers.CharField(source="account.label")
    department_id = serializers.UUIDField(allow_null=True)
    department = serializers.CharField(source="department.label", default="")
    label = serializers.CharField()
    net = AmountField()
    tax = serializers.CharField()
    tax_amount = AmountField()
    recoverable = serializers.BooleanField()


class ExpenseRowSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    supplier_number = serializers.CharField()
    third_party_id = serializers.UUIDField()
    third_party = serializers.CharField(source="third_party.name")
    label = serializers.CharField()
    invoiced_on = serializers.DateField()
    due_on = serializers.DateField()
    currency = serializers.CharField()
    total = AmountField()
    paid_amount = AmountField()
    status = serializers.ChoiceField(choices=ExpenseInvoice.Status.choices)
    overdue = serializers.SerializerMethodField()
    mine = serializers.SerializerMethodField(help_text="Vous l'avez saisie : un autre l'approuve")
    version = serializers.IntegerField()

    def get_overdue(self, row) -> bool:
        waiting = (ExpenseInvoice.Status.TO_APPROVE, ExpenseInvoice.Status.PAYABLE)
        return row.status in waiting and row.due_on < self.context["today"]

    def get_mine(self, row) -> bool:
        return self.context["user_id"] in row.authors


class ExpensePage(serializers.Serializer):
    count = serializers.IntegerField()
    next = serializers.CharField(allow_null=True)
    previous = serializers.CharField(allow_null=True)
    results = ExpenseRowSerializer(many=True)


class ExpenseSerializer(ExpenseRowSerializer):
    has_file = serializers.SerializerMethodField()
    entry_id = serializers.UUIDField(allow_null=True)
    cancel_entry_id = serializers.UUIDField(allow_null=True)
    created_by = serializers.SerializerMethodField()
    decided_by = serializers.SerializerMethodField()
    decided_at = serializers.DateTimeField(allow_null=True)
    reason = serializers.CharField()
    lines = serializers.SerializerMethodField()

    def get_has_file(self, row) -> bool:
        return row.file_id is not None

    def get_created_by(self, row) -> str:
        return self.context["names"].get(row.created_by_id, "")

    def get_decided_by(self, row) -> str:
        return self.context["names"].get(row.decided_by_id, "")

    @extend_schema_field(ExpenseLineSerializer(many=True))
    def get_lines(self, row):
        context = {**self.context, "currency": row.currency}
        lines = row.lines.select_related("account", "department")
        return ExpenseLineSerializer(lines, many=True, context=context).data


class ExpenseLineInput(serializers.Serializer):
    account_id = serializers.UUIDField()
    department_id = serializers.UUIDField(required=False, allow_null=True)
    label = serializers.CharField(max_length=200, required=False, allow_blank=True)
    net = serializers.DecimalField(**MONEY)
    tax = serializers.CharField(max_length=40, required=False, allow_blank=True)
    tax_amount = serializers.DecimalField(**MONEY, required=False)
    recoverable = serializers.BooleanField(required=False)


class CreditorInput(serializers.Serializer):
    third_party_id = serializers.UUIDField(required=False, allow_null=True)
    supplier_id = serializers.UUIDField(required=False, allow_null=True)


class ExpenseInput(CreditorInput):
    supplier_number = serializers.CharField(max_length=60)
    label = serializers.CharField(max_length=200)
    invoiced_on = serializers.DateField()
    due_on = serializers.DateField()
    currency = serializers.CharField(max_length=3)
    total = serializers.DecimalField(**MONEY, help_text="Celui du document, taxes comprises")
    lines = ExpenseLineInput(many=True)


class ExpenseEdit(ExpenseInput):
    version = serializers.IntegerField()


class PayableReasonInput(VersionInput):
    reason = serializers.CharField(max_length=300)


class ExpenseFilters(serializers.Serializer):
    status = serializers.ChoiceField(choices=ExpenseInvoice.Status.choices, required=False)
    search = serializers.CharField(required=False, allow_blank=True)


class ExpensesView(PayableView):
    def owned_row(self, pk) -> ExpenseInvoice:
        return self.rows(ExpenseInvoice).get(pk=pk)

    def shown(self, pk, status=200):
        row = self.rows(ExpenseInvoice).select_related("third_party").get(pk=pk)
        context = self.context([row], "created_by_id", "decided_by_id")
        return Response(ExpenseSerializer(row, context=context).data, status=status)


@headers
class ExpenseListView(ExpensesView):
    required = {"GET": EXPENSE_VIEW, "POST": EXPENSE_CREATE}

    @extend_schema(
        operation_id="accounting_expense_invoices_list",
        parameters=[ExpenseFilters, OpenApiParameter("page", int)],
        responses=ExpensePage,
    )
    def get(self, request):
        serializer = ExpenseFilters(data=request.query_params)
        serializer.is_valid(raise_exception=True)
        asked, rows = serializer.validated_data, self.rows(ExpenseInvoice)
        if "status" in asked:
            rows = rows.filter(status=asked["status"])
        if text := asked.get("search", "").strip():
            rows = rows.filter(
                Q(supplier_number__icontains=text)
                | Q(third_party__name__icontains=text)
                | Q(label__icontains=text)
            )
        pagination = DefaultPagination()
        page = pagination.paginate_queryset(
            rows.select_related("third_party").order_by("-invoiced_on", "-created_at"), request
        )
        return pagination.get_paginated_response(
            ExpenseRowSerializer(page, many=True, context=self.context(page)).data
        )

    @extend_schema(request=ExpenseInput, responses={201: ExpenseSerializer})
    def post(self, request):
        data = valid(ExpenseInput, request)
        row = expenses.create(self.place().pk, self.establishment_id, **data)
        return self.shown(row.pk, 201)


class ChoiceSerializer(serializers.Serializer):
    code = serializers.CharField()
    name = serializers.CharField()


class ExpenseSetupSerializer(serializers.Serializer):
    active = serializers.BooleanField()
    today = serializers.DateField()
    currency = serializers.CharField(allow_blank=True)
    currencies = serializers.ListField(child=serializers.CharField())
    taxes = ChoiceSerializer(many=True)


@headers
class ExpenseSetupView(ExpensesView):
    required = {"GET": EXPENSE_VIEW}

    @extend_schema(responses=ExpenseSetupSerializer)
    def get(self, request):
        found = ledgers.of(self.establishment_id)
        data = {
            "active": bool(found) and found.status == "actif",
            "today": periods.today(),
            "currency": found.currency if found else "",
            "currencies": Currency.objects.order_by("code").values_list("code", flat=True),
            "taxes": Tax.objects.order_by("code"),
        }
        return Response(ExpenseSetupSerializer(data).data)


@headers
class ExpenseView(ExpensesView):
    required = {"GET": EXPENSE_VIEW, "PUT": EXPENSE_CREATE, "DELETE": EXPENSE_CREATE}

    @extend_schema(responses=ExpenseSerializer)
    def get(self, request, pk):
        return self.shown(pk)

    @extend_schema(request=ExpenseEdit, responses=ExpenseSerializer)
    def put(self, request, pk):
        row = self.owned_row(pk)
        data = valid(ExpenseEdit, request)
        expenses.update(row.ledger_id, pk, expected_version=data.pop("version"), **data)
        return self.shown(pk)

    @extend_schema(responses={204: None})
    def delete(self, request, pk):
        expenses.delete(self.owned_row(pk).ledger_id, pk)
        return Response(status=204)


class ExpenseFileInput(serializers.Serializer):
    file = serializers.FileField()


@headers
class ExpenseFileView(ExpensesView):
    required = {"GET": EXPENSE_VIEW, "POST": EXPENSE_CREATE}
    parser_classes = [MultiPartParser]

    @extend_schema(responses={(200, "application/pdf"): OpenApiTypes.BINARY})
    def get(self, request, pk):
        row = self.rows(ExpenseInvoice).select_related("file").get(pk=pk)
        if row.file is None:
            raise ExpenseInvoice.DoesNotExist
        response = HttpResponse(files.read(row.file), content_type=row.file.content_type)
        name = f"{pk}{uploads.EXTENSIONS[row.file.content_type]}"
        response["Content-Disposition"] = f'attachment; filename="{name}"'
        response["X-Content-Type-Options"] = "nosniff"
        return response

    @extend_schema(
        request={"multipart/form-data": ExpenseFileInput}, responses={201: ExpenseSerializer}
    )
    def post(self, request, pk):
        row = self.owned_row(pk)
        content = valid(ExpenseFileInput, request)["file"].read(uploads.MAX_BYTES + 1)
        expenses.attach(row.ledger_id, pk, content)
        return self.shown(pk, 201)


class ExpenseStepView(ExpensesView):
    def step(self, call, pk, input_class=VersionInput):
        row = self.owned_row(pk)
        data = valid(input_class, self.request)
        call(row.ledger_id, pk, expected_version=data.pop("version"), **data)
        return self.shown(pk)


@headers
class ExpenseSubmitView(ExpenseStepView):
    required = {"POST": EXPENSE_CREATE}

    @extend_schema(request=VersionInput, responses=ExpenseSerializer)
    def post(self, request, pk):
        return self.step(expenses.submit, pk)


@headers
class ExpenseApproveView(ExpenseStepView):
    required = {"POST": EXPENSE_APPROVE}

    @extend_schema(request=VersionInput, responses=ExpenseSerializer)
    def post(self, request, pk):
        return self.step(expenses.approve, pk)


@headers
class ExpenseRefuseView(ExpenseStepView):
    required = {"POST": EXPENSE_APPROVE}

    @extend_schema(request=PayableReasonInput, responses=ExpenseSerializer)
    def post(self, request, pk):
        return self.step(expenses.refuse, pk, PayableReasonInput)


@headers
class ExpenseCancelView(ExpenseStepView):
    required = {"POST": EXPENSE_CREATE}

    @extend_schema(request=PayableReasonInput, responses=ExpenseSerializer)
    def post(self, request, pk):
        return self.step(expenses.cancel, pk, PayableReasonInput)


# Règlements.

BANKS = (settlement.MISSING, settlement.PENDING, settlement.CHANGED, settlement.READY)
PROBLEMS = ("", payments.UNBOOKED, payments.BUSY)


class PayableSerializer(serializers.Serializer):
    kind = serializers.ChoiceField(choices=PaymentLine.Kind.choices)
    object_id = serializers.UUIDField()
    code = serializers.CharField()
    name = serializers.CharField()
    number = serializers.CharField()
    currency = serializers.CharField()
    amount = AmountField()
    due_on = serializers.DateField(allow_null=True)
    overdue = serializers.SerializerMethodField()
    problem = serializers.ChoiceField(choices=PROBLEMS)
    order = serializers.CharField(help_text="Ordre de règlement qui la retient")
    bank = serializers.ChoiceField(choices=BANKS, help_text="Coordonnées, pour un virement")

    def get_overdue(self, row) -> bool:
        return row.due_on is not None and row.due_on < self.context["today"]


class PaymentJournalSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    code = serializers.CharField()
    label = serializers.CharField()
    account_number = serializers.CharField(source="account.number")
    currency = serializers.CharField(source="account.currency")
    methods = serializers.SerializerMethodField()

    @extend_schema_field(
        serializers.ListField(child=serializers.ChoiceField(PaymentOrder.Method.choices))
    )
    def get_methods(self, row):
        return [method for method, kind in payments.JOURNALS.items() if kind == row.type]


class PayableListSerializer(serializers.Serializer):
    """Ce qu'il y a à payer, et avec quoi."""

    active = serializers.BooleanField()
    today = serializers.DateField()
    payables = PayableSerializer(many=True)
    journals = PaymentJournalSerializer(many=True)


@headers
class PayableListView(PayableView):
    required = {"GET": ORDER_VIEW}

    @extend_schema(operation_id="accounting_payables", responses=PayableListSerializer)
    def get(self, request):
        found = ledgers.of(self.establishment_id)
        active = found is not None and found.status == "actif"
        journals = Journal.objects.filter(
            ledger=found, status=Journal.Status.ACTIVE, type__in=Journal.TREASURY
        )
        data = {
            "active": active,
            "today": periods.today(),
            "payables": payments.payables(found, self.establishment_id) if active else [],
            "journals": journals.select_related("account").order_by("code") if active else [],
        }
        return Response(PayableListSerializer(data, context=self.context([])).data)


class PaymentLineSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    kind = serializers.ChoiceField(choices=PaymentLine.Kind.choices)
    third_party_id = serializers.UUIDField()
    third_party = serializers.CharField(source="third_party.name")
    object_id = serializers.UUIDField(allow_null=True)
    number = serializers.CharField()
    amount = AmountField()
    withheld = AmountField()
    rejected = serializers.BooleanField()
    bank = serializers.SerializerMethodField()

    @extend_schema_field(serializers.ChoiceField(choices=BANKS))
    def get_bank(self, line):
        supplier = line.third_party.source_id
        return self.context["banks"].get(supplier, settlement.MISSING)


class PaymentOrderRowSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    number = serializers.CharField()
    method = serializers.ChoiceField(choices=PaymentOrder.Method.choices)
    journal_id = serializers.UUIDField()
    journal = serializers.CharField(source="journal.label")
    currency = serializers.CharField()
    total = serializers.SerializerMethodField(help_text="Ce qui sort de la banque ou de la caisse")
    suppliers = serializers.SerializerMethodField()
    planned_on = serializers.DateField()
    paid_on = serializers.DateField(allow_null=True)
    status = serializers.ChoiceField(choices=PaymentOrder.Status.choices)
    version = serializers.IntegerField()

    @extend_schema_field(serializers.DecimalField(**MONEY))
    def get_total(self, row):
        return _amount(payments.total(row), row.currency, self.context["units"])

    def get_suppliers(self, row) -> list[str]:
        return sorted({line.third_party.name for line in row.lines.all()})


class PaymentOrderPage(serializers.Serializer):
    count = serializers.IntegerField()
    next = serializers.CharField(allow_null=True)
    previous = serializers.CharField(allow_null=True)
    results = PaymentOrderRowSerializer(many=True)


class PaymentOrderSerializer(PaymentOrderRowSerializer):
    note = serializers.CharField()
    prepared_by = serializers.SerializerMethodField()
    executed_by = serializers.SerializerMethodField()
    executed_at = serializers.DateTimeField(allow_null=True)
    confirmed_by = serializers.SerializerMethodField()
    file_hash = serializers.CharField(help_text="Empreinte SHA-256 du fichier de virements")
    file_taken_at = serializers.DateTimeField(allow_null=True)
    reference = serializers.CharField()
    reason = serializers.CharField()
    entry_id = serializers.UUIDField(allow_null=True)
    cancel_entry_id = serializers.UUIDField(allow_null=True)
    lines = serializers.SerializerMethodField()

    def get_prepared_by(self, row) -> str:
        return self.context["names"].get(row.created_by_id, "")

    def get_executed_by(self, row) -> str:
        return self.context["names"].get(row.executed_by_id, "")

    def get_confirmed_by(self, row) -> str:
        return self.context["names"].get(row.confirmed_by_id, "")

    @extend_schema_field(PaymentLineSerializer(many=True))
    def get_lines(self, row):
        lines = list(row.lines.all())
        suppliers = {line.third_party.source_id for line in lines} - {None}
        context = {
            **self.context,
            "currency": row.currency,
            "banks": settlement.bank_states(suppliers),
        }
        return PaymentLineSerializer(lines, many=True, context=context).data


class PaymentLineInput(CreditorInput):
    kind = serializers.ChoiceField(choices=PaymentLine.Kind.choices)
    object_id = serializers.UUIDField(required=False, allow_null=True)
    number = serializers.CharField(max_length=60, required=False, allow_blank=True)
    amount = serializers.DecimalField(**MONEY)
    withheld = serializers.DecimalField(
        **MONEY, required=False, help_text="Retenue à la source, due à l'État"
    )

    def validate(self, data):
        if data["kind"] != PaymentLine.Kind.ADVANCE and not data.get("object_id"):
            raise serializers.ValidationError("Choisissez la pièce à régler.")
        return data


class PaymentOrderInput(serializers.Serializer):
    journal_id = serializers.UUIDField()
    method = serializers.ChoiceField(choices=PaymentOrder.Method.choices)
    currency = serializers.CharField(max_length=3)
    planned_on = serializers.DateField()
    note = serializers.CharField(max_length=300, required=False, allow_blank=True)
    lines = PaymentLineInput(many=True)


class PaymentOrderEdit(PaymentOrderInput):
    version = serializers.IntegerField()


class PaymentConfirmInput(VersionInput):
    paid_on = serializers.DateField()
    reference = serializers.CharField(max_length=100)
    rejected = serializers.ListField(
        child=serializers.UUIDField(), required=False, help_text="Lignes refusées par la banque"
    )


class PaymentOrderFilters(serializers.Serializer):
    status = serializers.ChoiceField(choices=PaymentOrder.Status.choices, required=False)


class OrdersView(PayableView):
    def owned_row(self, pk) -> PaymentOrder:
        return self.rows(PaymentOrder).get(pk=pk)

    def shown(self, pk, status=200):
        rows = self.rows(PaymentOrder).select_related("journal")
        row = rows.prefetch_related("lines__third_party").get(pk=pk)
        context = self.context([row], "created_by_id", "executed_by_id", "confirmed_by_id")
        return Response(PaymentOrderSerializer(row, context=context).data, status=status)

    def step(self, call, pk, input_class=VersionInput):
        row = self.owned_row(pk)
        data = valid(input_class, self.request)
        call(row.ledger_id, pk, expected_version=data.pop("version"), **data)
        return self.shown(pk)


@headers
class PaymentOrderListView(OrdersView):
    required = {"GET": ORDER_VIEW, "POST": ORDER_CREATE}

    @extend_schema(
        operation_id="accounting_payment_orders_list",
        parameters=[PaymentOrderFilters, OpenApiParameter("page", int)],
        responses=PaymentOrderPage,
    )
    def get(self, request):
        serializer = PaymentOrderFilters(data=request.query_params)
        serializer.is_valid(raise_exception=True)
        rows = self.rows(PaymentOrder)
        if "status" in serializer.validated_data:
            rows = rows.filter(status=serializer.validated_data["status"])
        rows = rows.select_related("journal").prefetch_related("lines__third_party")
        pagination = DefaultPagination()
        page = pagination.paginate_queryset(rows.order_by("-created_at", "pk"), request)
        return pagination.get_paginated_response(
            PaymentOrderRowSerializer(page, many=True, context=self.context(page)).data
        )

    @extend_schema(request=PaymentOrderInput, responses={201: PaymentOrderSerializer})
    def post(self, request):
        data = valid(PaymentOrderInput, request)
        row = payments.create(self.place().pk, self.establishment_id, **data)
        return self.shown(row.pk, 201)


@headers
class PaymentOrderView(OrdersView):
    required = {"GET": ORDER_VIEW, "PUT": ORDER_CREATE}

    @extend_schema(responses=PaymentOrderSerializer)
    def get(self, request, pk):
        return self.shown(pk)

    @extend_schema(request=PaymentOrderEdit, responses=PaymentOrderSerializer)
    def put(self, request, pk):
        return self.step(payments.update, pk, PaymentOrderEdit)


@headers
class PaymentOrderSubmitView(OrdersView):
    required = {"POST": ORDER_CREATE}

    @extend_schema(request=VersionInput, responses=PaymentOrderSerializer)
    def post(self, request, pk):
        return self.step(payments.submit, pk)


@headers
class PaymentOrderCancelView(OrdersView):
    required = {"POST": ORDER_CREATE}

    @extend_schema(request=PayableReasonInput, responses=PaymentOrderSerializer)
    def post(self, request, pk):
        return self.step(payments.cancel, pk, PayableReasonInput)


@headers
class PaymentOrderExecuteView(OrdersView):
    required = {"POST": ORDER_EXECUTE}
    strong = True  # L'argent part (18.4).

    @extend_schema(request=VersionInput, responses=PaymentOrderSerializer)
    def post(self, request, pk):
        return self.step(payments.execute, pk)


@headers
class PaymentOrderFileView(OrdersView):
    """POST : le fichier ne se télécharge qu'une fois."""

    required = {"POST": ORDER_EXECUTE}
    strong = True

    @extend_schema(request=None, responses={(200, "text/csv"): OpenApiTypes.BINARY})
    def post(self, request, pk):
        content, name = payments.take_file(self.owned_row(pk).ledger_id, pk)
        response = HttpResponse(content, content_type="text/csv; charset=utf-8")
        response["Content-Disposition"] = f'attachment; filename="{name}"'
        response["X-Content-Type-Options"] = "nosniff"
        response["Cache-Control"] = "no-store"
        return response


@headers
class PaymentOrderConfirmView(OrdersView):
    required = {"POST": ORDER_EXECUTE}
    strong = True

    @extend_schema(request=PaymentConfirmInput, responses=PaymentOrderSerializer)
    def post(self, request, pk):
        return self.step(payments.confirm, pk, PaymentConfirmInput)


@headers
class PaymentOrderReverseView(OrdersView):
    required = {"POST": ORDER_EXECUTE}
    strong = True

    @extend_schema(request=PayableReasonInput, responses=PaymentOrderSerializer)
    def post(self, request, pk):
        return self.step(payments.reverse, pk, PayableReasonInput)
