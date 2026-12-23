"""Encaissements, moyens de paiement et compte client : /api/v1/socle/… (Socle, 11.1, lot L4).

Un encaissement appartient à un établissement : on n'y accède que depuis celui-ci.
Les créations portent l'en-tête Idempotency-Key (RG-PAI-10).
"""

from django.http import HttpResponse
from drf_spectacular.utils import (
    OpenApiParameter,
    OpenApiTypes,
    extend_schema,
    extend_schema_field,
)
from rest_framework import serializers
from rest_framework.response import Response

from apps.core.pagination import DefaultPagination
from apps.core.services import files

from .models import ApprovalRequest, Payment, PaymentAllocation, PaymentMethod, StatementSending
from .services import customers, languages, money, payments, statement_sendings, statements
from .views import SocleView, headers, valid


def text(value, currency) -> str:
    """Montant en texte, à la précision de sa devise (comme les taxes, lot L2)."""
    return str(money.quantize(value, currency))


class PaymentMethodSerializer(serializers.ModelSerializer):
    class Meta:
        model = PaymentMethod
        fields = [
            "id",
            "code",
            "name",
            "kind",
            "currency",
            "accounting_account",
            "needs_validation",
            "comment_required",
            "max_amount",
            "active",
        ]


class PaymentMethodInput(serializers.Serializer):
    code = serializers.RegexField(r"^[A-Za-z0-9_-]{1,30}$")
    name = serializers.CharField(max_length=100)
    kind = serializers.ChoiceField(choices=PaymentMethod.Kind.choices)
    currency = serializers.CharField(max_length=3)
    accounting_account = serializers.CharField(max_length=30, required=False, allow_blank=True)
    needs_validation = serializers.BooleanField(required=False, allow_null=True, default=None)
    comment_required = serializers.BooleanField(required=False)
    max_amount = serializers.DecimalField(
        max_digits=18, decimal_places=4, required=False, allow_null=True, min_value=0
    )


class PaymentMethodEdit(serializers.Serializer):
    name = serializers.CharField(max_length=100, required=False)
    accounting_account = serializers.CharField(max_length=30, required=False, allow_blank=True)
    needs_validation = serializers.BooleanField(required=False)
    comment_required = serializers.BooleanField(required=False)
    max_amount = serializers.DecimalField(
        max_digits=18, decimal_places=4, required=False, allow_null=True, min_value=0
    )
    active = serializers.BooleanField(required=False)


class AllocationSerializer(serializers.ModelSerializer):
    invoice_number = serializers.CharField(source="invoice.number")
    invoice_currency = serializers.CharField(source="invoice.currency")
    amount = serializers.SerializerMethodField()
    invoice_amount = serializers.SerializerMethodField()

    class Meta:
        model = PaymentAllocation
        fields = [
            "invoice_id",
            "invoice_number",
            "invoice_currency",
            "amount",
            "invoice_amount",
            "created_at",
        ]

    def get_amount(self, allocation) -> str:
        return text(allocation.amount, allocation.payment.currency)

    def get_invoice_amount(self, allocation) -> str:
        return text(allocation.invoice_amount, allocation.invoice.currency)


class PaymentRowSerializer(serializers.ModelSerializer):
    customer_name = serializers.CharField(source="customer.display_name")
    method_name = serializers.CharField(source="method.name")
    method_kind = serializers.CharField(source="method.kind")
    amount = serializers.SerializerMethodField()
    tip = serializers.SerializerMethodField()
    available = serializers.SerializerMethodField()

    class Meta:
        model = Payment
        fields = [
            "id",
            "number",
            "status",
            "customer_id",
            "customer_name",
            "method_id",
            "method_name",
            "method_kind",
            "amount",
            "tip",
            "currency",
            "available",
            "received_at",
            "reference",
            "origin_type",
            "origin_id",
        ]

    def get_amount(self, payment) -> str:
        return text(payment.amount, payment.currency)

    def get_tip(self, payment) -> str:
        return text(payment.tip, payment.currency)

    def get_available(self, payment) -> str:
        return text(payments.available(payment), payment.currency)


class OperationSerializer(serializers.Serializer):
    kind = serializers.CharField()
    amount = serializers.CharField()
    reason = serializers.CharField()
    reference = serializers.CharField()
    created_at = serializers.DateTimeField()


class PaymentSerializer(PaymentRowSerializer):
    allocations = AllocationSerializer(many=True)
    operations = serializers.SerializerMethodField()
    refunded = serializers.SerializerMethodField()

    class Meta(PaymentRowSerializer.Meta):
        fields = [
            *PaymentRowSerializer.Meta.fields,
            "establishment_id",
            "main_currency",
            "exchange_rate",
            "value_date",
            "details",
            "comment",
            "validated_at",
            "allocations",
            "operations",
            "refunded",
        ]

    @extend_schema_field(OperationSerializer(many=True))
    def get_operations(self, payment):
        return [
            {
                "kind": op.kind,
                "amount": text(op.amount, payment.currency),
                "reason": op.reason,
                "reference": op.reference,
                "created_at": op.created_at,
            }
            for op in payment.operations.order_by("created_at")
        ]

    def get_refunded(self, payment) -> str:
        return text(payments.refunded(payment), payment.currency)


class AllocationInput(serializers.Serializer):
    invoice_id = serializers.UUIDField()
    amount = serializers.DecimalField(
        max_digits=18, decimal_places=4, required=False, allow_null=True, min_value=0
    )


class PaymentDetails(serializers.Serializer):
    last4 = serializers.CharField(max_length=4, required=False, allow_blank=True)
    terminal = serializers.CharField(max_length=60, required=False, allow_blank=True)
    bank = serializers.CharField(max_length=100, required=False, allow_blank=True)
    cheque_date = serializers.DateField(required=False, allow_null=True)
    operator = serializers.CharField(max_length=60, required=False, allow_blank=True)
    phone = serializers.CharField(max_length=30, required=False, allow_blank=True)
    code = serializers.CharField(max_length=20, required=False, allow_blank=True)


class PaymentInput(serializers.Serializer):
    customer_id = serializers.UUIDField()
    method_id = serializers.UUIDField()
    amount = serializers.DecimalField(max_digits=18, decimal_places=4, min_value=0)
    reference = serializers.CharField(max_length=100, required=False, allow_blank=True)
    details = PaymentDetails(required=False)
    comment = serializers.CharField(max_length=300, required=False, allow_blank=True)
    value_date = serializers.DateField(required=False, allow_null=True)
    origin_type = serializers.CharField(max_length=40, required=False, allow_blank=True)
    origin_id = serializers.CharField(max_length=64, required=False, allow_blank=True)
    allocations = AllocationInput(many=True, required=False)
    oldest_first = serializers.BooleanField(required=False)
    # Espèces : montant remis par le client et devise de la monnaie rendue (RG-DEV-04).
    tendered = serializers.DecimalField(
        max_digits=18, decimal_places=4, required=False, allow_null=True, min_value=0
    )
    change_currency = serializers.CharField(max_length=3, required=False, allow_blank=True)


class AllocateInput(serializers.Serializer):
    allocations = AllocationInput(many=True, required=False)
    oldest_first = serializers.BooleanField(required=False)


class CreditSerializer(serializers.Serializer):
    payment_id = serializers.UUIDField()
    number = serializers.CharField()
    received_at = serializers.DateTimeField()
    currency = serializers.CharField()
    available = serializers.CharField()
    origin_type = serializers.CharField()
    origin_id = serializers.CharField()


class DueSerializer(serializers.Serializer):
    invoice_id = serializers.UUIDField()
    number = serializers.CharField()
    issue_date = serializers.DateField()
    due_date = serializers.DateField(allow_null=True)
    currency = serializers.CharField()
    total = serializers.CharField()
    balance_due = serializers.CharField()


class AccountTotalSerializer(serializers.Serializer):
    currency = serializers.CharField()
    credit = serializers.CharField()
    due = serializers.CharField()
    net = serializers.CharField()


class AccountSerializer(serializers.Serializer):
    credits = CreditSerializer(many=True)
    invoices = DueSerializer(many=True)
    totals = AccountTotalSerializer(many=True)


class StatementLineSerializer(serializers.Serializer):
    date = serializers.DateField()
    kind = serializers.CharField()
    reference = serializers.CharField()
    debit = serializers.CharField()
    credit = serializers.CharField()
    balance = serializers.CharField()


class StatementSerializer(serializers.Serializer):
    """Une devise du relevé."""

    currency = serializers.CharField()
    opening = serializers.CharField()
    debit = serializers.CharField()
    credit = serializers.CharField()
    closing = serializers.CharField()
    lines = StatementLineSerializer(many=True)


PERIOD = [OpenApiParameter("from", OpenApiTypes.DATE), OpenApiParameter("to", OpenApiTypes.DATE)]


def period(request) -> tuple:
    dates = serializers.DateField()
    return tuple(
        dates.to_internal_value(request.query_params[key])
        if request.query_params.get(key)
        else None
        for key in ("from", "to")
    )


def scoped(view):
    return Payment.objects.filter(establishment_id=view.establishment_id).select_related(
        "customer", "method"
    )


@headers
class PaymentMethodListView(SocleView):
    """Tout encaisseur voit les moyens ; seul payment_method.manage les paramètre."""

    required = {"GET": "payment.view", "POST": "payment_method.manage"}

    @extend_schema(
        parameters=[OpenApiParameter("all", bool)],
        responses=PaymentMethodSerializer(many=True),
    )
    def get(self, request):
        rows = PaymentMethod.objects.filter(establishment_id=self.establishment_id)
        if request.query_params.get("all") not in ("1", "true"):
            rows = rows.filter(active=True)
        return Response(PaymentMethodSerializer(rows.order_by("code"), many=True).data)

    @extend_schema(request=PaymentMethodInput, responses={201: PaymentMethodSerializer})
    def post(self, request):
        method = payments.add_method(
            establishment_id=self.establishment_id, **valid(PaymentMethodInput, request)
        )
        return Response(PaymentMethodSerializer(method).data, status=201)


@headers
class PaymentMethodDetailView(SocleView):
    required = {"PATCH": "payment_method.manage"}

    @extend_schema(request=PaymentMethodEdit, responses=PaymentMethodSerializer)
    def patch(self, request, pk):
        PaymentMethod.objects.get(pk=pk, establishment_id=self.establishment_id)
        method = payments.update_method(pk, **valid(PaymentMethodEdit, request, partial=True))
        return Response(PaymentMethodSerializer(method).data)


@headers
class PaymentListView(SocleView):
    required = {"GET": "payment.view", "POST": "payment.create"}

    @extend_schema(
        parameters=[
            OpenApiParameter("status", str),
            OpenApiParameter("method", str),
            OpenApiParameter("customer", str),
            OpenApiParameter("q", str),
            OpenApiParameter("page", int),
        ],
        responses=PaymentRowSerializer(many=True),
    )
    def get(self, request):
        params = request.query_params
        rows = scoped(self)
        if params.get("status"):
            rows = rows.filter(status=params["status"])
        if params.get("method"):
            rows = rows.filter(method_id=params["method"])
        if params.get("customer"):
            rows = rows.filter(customer_id=params["customer"])
        if params.get("q"):
            rows = rows.filter(number__icontains=params["q"])
        paginator = DefaultPagination()
        page = paginator.paginate_queryset(rows.order_by("-received_at"), request, view=self)
        return paginator.get_paginated_response(PaymentRowSerializer(page, many=True).data)

    @extend_schema(
        request=PaymentInput,
        parameters=[
            OpenApiParameter("Idempotency-Key", str, OpenApiParameter.HEADER, required=True)
        ],
        responses={201: PaymentSerializer, 200: PaymentSerializer},
    )
    def post(self, request):
        data = valid(PaymentInput, request)
        data["details"] = {k: v for k, v in dict(data.get("details") or {}).items() if v}
        data["allocations"] = [dict(a) for a in data.get("allocations", [])]
        data["change_currency"] = data.get("change_currency") or None
        payment, created = payments.record(
            establishment_id=self.establishment_id,
            idempotency_key=request.headers.get("Idempotency-Key", ""),
            **data,
        )
        return Response(
            PaymentSerializer(scoped(self).get(pk=payment.pk)).data, status=201 if created else 200
        )


@headers
class PaymentDetailView(SocleView):
    required = {"GET": "payment.view"}

    @extend_schema(responses=PaymentSerializer)
    def get(self, request, pk):
        return Response(PaymentSerializer(scoped(self).get(pk=pk)).data)


@headers
class ValidatePaymentView(SocleView):
    required = {"POST": "payment.create"}

    @extend_schema(request=None, responses=PaymentSerializer)
    def post(self, request, pk):
        scoped(self).get(pk=pk)
        payments.validate(pk, user_id=request.user.pk)
        return Response(PaymentSerializer(scoped(self).get(pk=pk)).data)


@headers
class AllocatePaymentView(SocleView):
    required = {"POST": "payment.create"}

    @extend_schema(request=AllocateInput, responses=PaymentSerializer)
    def post(self, request, pk):
        scoped(self).get(pk=pk)
        data = valid(AllocateInput, request)
        payments.allocate(
            pk,
            [dict(a) for a in data.get("allocations", [])],
            oldest_first=data.get("oldest_first", False),
        )
        return Response(PaymentSerializer(scoped(self).get(pk=pk)).data)


@headers
class ReceiptView(SocleView):
    """Produit au premier affichage, puis conservé et renvoyé tel quel."""

    required = {"GET": "payment.view"}

    @extend_schema(responses={(200, "application/pdf"): OpenApiTypes.BINARY})
    def get(self, request, pk):
        scoped(self).get(pk=pk)
        payment = payments.receipt(pk)
        response = HttpResponse(files.read(payment.receipt), content_type="application/pdf")
        response["Content-Disposition"] = f'inline; filename="{payment.number}.pdf"'
        return response


@headers
class CustomerAccountView(SocleView):
    """Compte client (E51) dans l'établissement : crédits, factures dues, solde net."""

    required = {"GET": "customer.view"}

    @extend_schema(responses=AccountSerializer)
    def get(self, request, pk):
        self.get_customer(pk)
        data = payments.account(pk, self.establishment_id)
        return Response(
            {
                "credits": [
                    {
                        "payment_id": p.pk,
                        "number": p.number,
                        "received_at": p.received_at,
                        "currency": p.currency,
                        "available": text(amount, p.currency),
                        "origin_type": p.origin_type,
                        "origin_id": p.origin_id,
                    }
                    for p, amount in data["credits"]
                ],
                "invoices": [
                    {
                        "invoice_id": i.pk,
                        "number": i.number,
                        "issue_date": i.issue_date,
                        "due_date": i.due_date,
                        "currency": i.currency,
                        "total": text(i.total, i.currency),
                        "balance_due": text(due, i.currency),
                    }
                    for i, due in data["invoices"]
                ],
                "totals": [
                    {
                        "currency": t["currency"],
                        **{k: text(t[k], t["currency"]) for k in ("credit", "due", "net")},
                    }
                    for t in data["totals"]
                ],
            }
        )


@headers
class CustomerStatementView(SocleView):
    """Relevé de compte : débits, crédits et solde cumulé, par devise."""

    required = {"GET": "customer.view"}

    @extend_schema(parameters=PERIOD, responses=StatementSerializer(many=True))
    def get(self, request, pk):
        self.get_customer(pk)
        rows = statements.accounts(pk, self.establishment_id, *period(request))

        def amounts(row, currency, *keys):
            return {key: text(row[key], currency) for key in keys}

        body = [
            {
                "currency": row["currency"],
                **amounts(row, row["currency"], "opening", "debit", "credit", "closing"),
                "lines": [
                    {**line, **amounts(line, row["currency"], "debit", "credit", "balance")}
                    for line in row["lines"]
                ],
            }
            for row in rows
        ]
        return Response(StatementSerializer(body, many=True).data)


@headers
class CustomerStatementPdfView(SocleView):
    """Le même relevé, à remettre au client."""

    required = {"GET": "customer.view"}

    @extend_schema(
        parameters=[*PERIOD, OpenApiParameter("language", str, enum=languages.CHOICES)],
        responses={(200, "application/pdf"): OpenApiTypes.BINARY},
    )
    def get(self, request, pk):
        self.get_customer(pk)
        made = statements.document(
            pk,
            self.establishment_id,
            *period(request),
            language=request.query_params.get("language", ""),
        )
        response = HttpResponse(made["pdf"], content_type="application/pdf")
        response["Content-Disposition"] = f'inline; filename="{made["name"]}"'
        return response


class StatementSendingSerializer(serializers.ModelSerializer):
    class Meta:
        model = StatementSending
        fields = ["id", "day", "start", "end", "language", "email", "status", "sent_at"]


class StatementSendingInput(serializers.Serializer):
    # Mêmes règles que le relevé : sans début, tout l'historique ; sans fin, jusqu'à aujourd'hui.
    start = serializers.DateField(required=False, allow_null=True)
    end = serializers.DateField(required=False, allow_null=True)
    # Vides : l'adresse principale et la langue du client.
    email = serializers.EmailField(required=False, allow_blank=True)
    language = serializers.ChoiceField(choices=languages.CHOICES, required=False, allow_blank=True)
    message = serializers.CharField(max_length=1000, required=False, allow_blank=True)
    again = serializers.BooleanField(required=False, default=False)


@headers
class CustomerStatementSendingView(SocleView):
    """Envoi du relevé au client par e-mail, et ses envois passés dans l'établissement."""

    required = {"GET": "reminder.send", "POST": "reminder.send"}

    @extend_schema(responses=StatementSendingSerializer(many=True))
    def get(self, request, pk):
        self.get_customer(pk)
        rows = StatementSending.objects.filter(
            customer=customers.resolve(pk), establishment_id=self.establishment_id
        ).order_by("-created_at")[:20]
        return Response(StatementSendingSerializer(rows, many=True).data)

    @extend_schema(request=StatementSendingInput, responses={201: StatementSendingSerializer})
    def post(self, request, pk):
        self.get_customer(pk)
        data = valid(StatementSendingInput, request)
        sending = statement_sendings.create(pk, self.establishment_id, **data)
        return Response(StatementSendingSerializer(sending).data, status=201)


@headers
class StatementSendingPdfView(SocleView):
    """Le relevé tel que le client l'a reçu."""

    required = {"GET": "reminder.send"}

    @extend_schema(responses={(200, "application/pdf"): OpenApiTypes.BINARY})
    def get(self, request, pk):
        document = (
            StatementSending.objects.select_related("document")
            .get(pk=pk, establishment_id=self.establishment_id)
            .document
        )
        response = HttpResponse(files.read(document), content_type="application/pdf")
        response["Content-Disposition"] = f'inline; filename="{document.name}"'
        return response


KEY_HEADER = OpenApiParameter("Idempotency-Key", str, OpenApiParameter.HEADER, required=True)


class ReverseInput(serializers.Serializer):
    reason = serializers.CharField(max_length=300)
    unpaid_cheque = serializers.BooleanField(required=False, default=False)


class RefundInput(serializers.Serializer):
    amount = serializers.DecimalField(max_digits=18, decimal_places=4, min_value=0)
    reason = serializers.CharField(max_length=300)
    reference = serializers.CharField(max_length=100, required=False, allow_blank=True)


class RefundRequestSerializer(serializers.ModelSerializer):
    payment_number = serializers.SerializerMethodField()
    customer_name = serializers.SerializerMethodField()
    currency = serializers.SerializerMethodField()
    amount = serializers.SerializerMethodField()

    class Meta:
        model = ApprovalRequest
        fields = [
            "id",
            "object_id",
            "payment_number",
            "customer_name",
            "amount",
            "currency",
            "reason",
            "status",
            "created_at",
        ]

    def _payment(self, request):
        return Payment.objects.select_related("customer").get(pk=request.object_id)

    def get_payment_number(self, request) -> str:
        return self._payment(request).number

    def get_customer_name(self, request) -> str:
        return self._payment(request).customer.display_name

    def get_currency(self, request) -> str:
        return self._payment(request).currency

    def get_amount(self, request) -> str:
        return text(request.value, self._payment(request).currency)


class RefundResultSerializer(serializers.Serializer):
    """Remboursement fait (`payment`), ou en attente d'approbation (`request`)."""

    status = serializers.ChoiceField(choices=["rembourse", "en_attente"])
    payment = PaymentSerializer(required=False)
    request = RefundRequestSerializer(required=False)


class DecisionNote(serializers.Serializer):
    note = serializers.CharField(max_length=300, required=False, allow_blank=True)


@headers
class ReversePaymentView(SocleView):
    """Contrepassation : le jour même, ou chèque impayé (section 6.5, RG-PAI-08)."""

    required = {"POST": "payment.reverse"}

    @extend_schema(request=ReverseInput, parameters=[KEY_HEADER], responses=PaymentSerializer)
    def post(self, request, pk):
        scoped(self).get(pk=pk)
        data = valid(ReverseInput, request)
        payments.reverse(
            pk,
            reason=data["reason"],
            unpaid_cheque=data["unpaid_cheque"],
            idempotency_key=request.headers.get("Idempotency-Key", ""),
        )
        return Response(PaymentSerializer(scoped(self).get(pk=pk)).data)


@headers
class RefundPaymentView(SocleView):
    """E52 Remboursement : au-dessus du seuil, une demande part à un autre responsable."""

    required = {"POST": "payment.refund"}

    @extend_schema(
        request=RefundInput,
        parameters=[KEY_HEADER],
        responses={201: RefundResultSerializer, 202: RefundResultSerializer},
    )
    def post(self, request, pk):
        scoped(self).get(pk=pk)
        data = valid(RefundInput, request)
        result = payments.refund(
            pk,
            amount=data["amount"],
            reason=data["reason"],
            reference=data.get("reference", ""),
            idempotency_key=request.headers.get("Idempotency-Key", ""),
            user_id=request.user.pk,
        )
        if isinstance(result, ApprovalRequest):
            body = {"status": "en_attente", "request": RefundRequestSerializer(result).data}
            return Response(body, status=202)
        payment = PaymentSerializer(scoped(self).get(pk=pk)).data
        return Response({"status": "rembourse", "payment": payment}, status=201)


def refund_requests(view):
    ids = scoped(view).values("id")
    return ApprovalRequest.objects.filter(kind=payments.REFUND, object_id__in=ids)


@headers
class RefundRequestListView(SocleView):
    required = {"GET": "payment.refund"}

    @extend_schema(responses=RefundRequestSerializer(many=True))
    def get(self, request):
        rows = refund_requests(self).filter(status=ApprovalRequest.Status.PENDING)
        return Response(RefundRequestSerializer(rows.order_by("created_at"), many=True).data)


class _RefundDecision(SocleView):
    required = {"POST": "payment.refund"}
    approve: bool

    @extend_schema(request=DecisionNote, responses=RefundRequestSerializer)
    def post(self, request, pk):
        refund_requests(self).get(pk=pk)
        data = valid(DecisionNote, request)
        decided, _operation = payments.decide_refund(
            pk, user_id=request.user.pk, approve=self.approve, note=data.get("note", "")
        )
        return Response(RefundRequestSerializer(decided).data)


@headers
class ApproveRefundView(_RefundDecision):
    approve = True


@headers
class RefuseRefundView(_RefundDecision):
    approve = False
