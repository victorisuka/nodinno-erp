"""Rapprochement : /api/v1/socle/bank-statements, statement-lines (E58, lot L7)."""

from drf_spectacular.utils import OpenApiParameter, extend_schema, extend_schema_field
from rest_framework import serializers
from rest_framework.parsers import MultiPartParser
from rest_framework.response import Response

from .models import BankStatement, StatementLine
from .payment_views import PaymentRowSerializer, text
from .services import reconciliation
from .views import SocleView, headers, valid


class BankStatementLineSerializer(serializers.ModelSerializer):
    amount = serializers.SerializerMethodField()
    difference = serializers.SerializerMethodField()
    payment_number = serializers.CharField(source="payment.number", default=None)

    class Meta:
        model = StatementLine
        fields = [
            "id",
            "position",
            "date",
            "amount",
            "reference",
            "label",
            "status",
            "payment_id",
            "payment_number",
            "difference",
            "matched_at",
        ]

    def get_amount(self, line) -> str:
        return text(line.amount, line.statement.currency)

    def get_difference(self, line) -> str | None:
        return None if line.difference is None else text(line.difference, line.statement.currency)


class BankStatementSerializer(serializers.ModelSerializer):
    method_name = serializers.CharField(source="method.name")
    counts = serializers.SerializerMethodField()

    class Meta:
        model = BankStatement
        fields = ["id", "name", "method_id", "method_name", "currency", "created_at", "counts"]

    def get_counts(self, statement) -> dict[str, int]:
        counts = {status: 0 for status in StatementLine.Status.values}
        for line in statement.lines.values_list("status", flat=True):
            counts[line] += 1
        return counts


class BankStatementDetailSerializer(BankStatementSerializer):
    lines = serializers.SerializerMethodField()

    class Meta(BankStatementSerializer.Meta):
        fields = [*BankStatementSerializer.Meta.fields, "lines"]

    @extend_schema_field(BankStatementLineSerializer(many=True))
    def get_lines(self, statement):
        rows = statement.lines.select_related("payment", "statement").order_by("position")
        return BankStatementLineSerializer(rows, many=True).data


class BankImportInput(serializers.Serializer):
    method_id = serializers.UUIDField()
    file = serializers.FileField()


class BankMatchInput(serializers.Serializer):
    payment_id = serializers.UUIDField()


def statements(view):
    return BankStatement.objects.filter(establishment_id=view.establishment_id).select_related(
        "method"
    )


def lines(view):
    return StatementLine.objects.filter(statement__establishment_id=view.establishment_id)


@headers
class StatementListView(SocleView):
    required = {"GET": "payment.reconcile", "POST": "payment.reconcile"}
    parser_classes = [MultiPartParser]

    @extend_schema(responses=BankStatementSerializer(many=True))
    def get(self, request):
        rows = statements(self).order_by("-created_at")[:100]
        return Response(BankStatementSerializer(rows, many=True).data)

    @extend_schema(
        request={"multipart/form-data": BankImportInput},
        responses={201: BankStatementDetailSerializer},
    )
    def post(self, request):
        data = valid(BankImportInput, request)
        upload = data["file"]
        statement = reconciliation.import_statement(
            establishment_id=self.establishment_id,
            method_id=data["method_id"],
            name=upload.name,
            content=upload.read(reconciliation.MAX_BYTES + 1),
            user_id=request.user.pk,
        )
        return Response(BankStatementDetailSerializer(statement).data, status=201)


@headers
class StatementDetailView(SocleView):
    required = {"GET": "payment.reconcile"}

    @extend_schema(responses=BankStatementDetailSerializer)
    def get(self, request, pk):
        return Response(BankStatementDetailSerializer(statements(self).get(pk=pk)).data)


@headers
class LineSuggestionsView(SocleView):
    """Encaissements non pointés du même moyen, les plus proches d'abord."""

    required = {"GET": "payment.reconcile"}

    @extend_schema(responses=PaymentRowSerializer(many=True))
    def get(self, request, pk):
        line = lines(self).select_related("statement__method").get(pk=pk)
        return Response(PaymentRowSerializer(reconciliation.suggestions(line), many=True).data)


@headers
class MatchLineView(SocleView):
    required = {"POST": "payment.reconcile"}

    @extend_schema(request=BankMatchInput, responses=BankStatementLineSerializer)
    def post(self, request, pk):
        lines(self).get(pk=pk)
        line = reconciliation.match(
            pk, valid(BankMatchInput, request)["payment_id"], user_id=request.user.pk
        )
        return Response(BankStatementLineSerializer(line).data)


@headers
class UnmatchLineView(SocleView):
    required = {"POST": "payment.reconcile"}

    @extend_schema(request=None, responses=BankStatementLineSerializer)
    def post(self, request, pk):
        lines(self).get(pk=pk)
        line = reconciliation.unmatch(pk, user_id=request.user.pk)
        return Response(BankStatementLineSerializer(line).data)


@headers
class UnmatchedPaymentsView(SocleView):
    """Encaissements d'un moyen encore absents de tout relevé."""

    required = {"GET": "payment.reconcile"}

    @extend_schema(
        parameters=[OpenApiParameter("method", str)],
        responses=PaymentRowSerializer(many=True),
    )
    def get(self, request):
        method_id = request.query_params.get("method")
        if not method_id:
            return Response([])
        from .models import PaymentMethod

        PaymentMethod.objects.get(pk=method_id, establishment_id=self.establishment_id)
        rows = reconciliation.unmatched_payments(method_id).select_related("customer", "method")
        return Response(PaymentRowSerializer(rows[:200], many=True).data)
