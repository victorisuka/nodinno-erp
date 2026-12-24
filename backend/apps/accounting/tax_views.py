"""Déclarations préparatoires de taxe (section 10)."""

from drf_spectacular.utils import OpenApiParameter, extend_schema, extend_schema_field
from rest_framework import serializers
from rest_framework.response import Response

from apps.core.pagination import DefaultPagination

from .entry_views import LegalAmount, unit
from .models import TaxReturn, TaxReturnLine
from .report_views import VIEW, ReportsView
from .services import chain, tax_returns
from .views import VersionInput, headers, names, valid

MANAGE = "tax_return.manage"


class TaxReturnRow(serializers.Serializer):
    id = serializers.UUIDField()
    starts_on = serializers.DateField()
    ends_on = serializers.DateField()
    status = serializers.ChoiceField(choices=TaxReturn.Status.choices)
    due = LegalAmount(allow_null=True, help_text="Vide tant qu'elle n'est pas arrêtée")
    closed_at = serializers.DateTimeField(allow_null=True)
    version = serializers.IntegerField()


class TaxReturnList(serializers.Serializer):
    currency = serializers.CharField()
    next_start = serializers.DateField(allow_null=True)
    first = serializers.BooleanField(help_text="Aucune déclaration encore : son début se choisit")
    rows = TaxReturnRow(many=True)


class TaxAmount(serializers.Serializer):
    account_number = serializers.CharField()
    account_label = serializers.CharField()
    code = serializers.CharField(allow_blank=True, help_text="Vide : ligne sans détail de taxe")
    rate = serializers.DecimalField(max_digits=18, decimal_places=4, allow_null=True)
    base = LegalAmount(allow_null=True)
    amount = LegalAmount()


class TaxBlocks(serializers.Serializer):
    facturee = TaxAmount(many=True)
    recuperable = TaxAmount(many=True)
    autre = TaxAmount(many=True)


class TaxWaiting(serializers.Serializer):
    account_number = serializers.CharField()
    amount = LegalAmount()


class TaxCheck(serializers.Serializer):
    code = serializers.CharField()
    booked = LegalAmount(help_text="Comptée depuis les pièces de la période")
    issued = LegalAmount(help_text="Des pièces émises de la période")
    gap = LegalAmount()
    agrees = serializers.BooleanField(help_text="Aux arrondis près")


class TaxChecks(serializers.Serializer):
    taxes = TaxCheck(many=True)
    base = LegalAmount(help_text="Base de la taxe facturée")
    turnover = LegalAmount(help_text="Chiffre d'affaires de la période (comptes 70)")
    base_gap = LegalAmount()


class TaxFigures(serializers.Serializer):
    blocks = TaxBlocks()
    collected = LegalAmount()
    deductible = LegalAmount()
    other = LegalAmount()
    carried = LegalAmount(help_text="Crédit reporté d'avant")
    due = LegalAmount(help_text="Négatif : crédit à reporter")
    waiting = TaxWaiting(many=True, help_text="Taxe qui attend sa facture, non déclarée")
    checks = TaxChecks()
    drafts = serializers.IntegerField(help_text="Écritures de taxe à valider avant d'arrêter")


class TaxReturnSerializer(TaxReturnRow):
    currency = serializers.CharField(source="ledger.currency")
    figures = serializers.SerializerMethodField()
    entry_id = serializers.UUIDField(allow_null=True)
    entry_reference = serializers.SerializerMethodField()
    note = serializers.CharField(allow_blank=True)
    closed_by = serializers.SerializerMethodField()

    @extend_schema_field(TaxFigures)
    def get_figures(self, row):
        return TaxFigures(tax_returns.figures(row), context=self.context).data

    def get_entry_reference(self, row) -> str:
        return chain.name(row.entry) if row.entry else ""

    def get_closed_by(self, row) -> str:
        return names([row.closed_by_id]).get(row.closed_by_id, "")


class TaxReturnInput(serializers.Serializer):
    starts_on = serializers.DateField(required=False, help_text="Première déclaration seulement")
    ends_on = serializers.DateField()


class TaxReturnCloseInput(VersionInput):
    note = serializers.CharField(max_length=500, required=False, allow_blank=True)


class TaxLineSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    entry_id = serializers.UUIDField()
    reference = serializers.SerializerMethodField()
    entry_date = serializers.DateField(source="entry.entry_date")
    document_date = serializers.DateField(source="entry.document_date")
    document_number = serializers.CharField(source="entry.document_number")
    label = serializers.SerializerMethodField()
    account_number = serializers.CharField(source="account.number")
    amount = LegalAmount(source="value")
    earlier = serializers.SerializerMethodField(
        help_text="Oubliée d'une période d'avant (RG-FIS-01)"
    )

    def get_reference(self, line) -> str:
        return chain.name(line.entry)

    def get_label(self, line) -> str:
        return line.label or line.entry.label

    def get_earlier(self, line) -> bool:
        return line.entry.entry_date < self.context["starts_on"]


class TaxLinePage(serializers.Serializer):
    count = serializers.IntegerField()
    next = serializers.CharField(allow_null=True)
    previous = serializers.CharField(allow_null=True)
    results = TaxLineSerializer(many=True)


class TaxesView(ReportsView):
    """Une déclaration couvre la société : il faut le droit partout (K9)."""

    def returned(self, pk) -> TaxReturn:
        found = self.owned(TaxReturn, pk)
        self.across(found.legal_entity_id)
        row = TaxReturn.objects.select_related("entry__journal", "entry__year").get(pk=pk)
        row.ledger = found
        return row

    def shown(self, pk, status=200):
        row = self.returned(pk)
        context = {"unit": unit(row.ledger.currency)}
        return Response(TaxReturnSerializer(row, context=context).data, status=status)


@headers
class TaxReturnListView(TaxesView):
    required = {"GET": VIEW, "POST": MANAGE}

    @extend_schema(operation_id="accounting_tax_returns_list", responses=TaxReturnList)
    def get(self, request):
        found, _ = self.scope({})
        if found is None:
            return Response(status=204)
        rows = TaxReturn.objects.filter(ledger=found).order_by("-starts_on")
        body = {
            "currency": found.currency,
            "next_start": tax_returns.next_start(found),
            "first": not rows,
            "rows": rows,
        }
        return Response(TaxReturnList(body, context={"unit": unit(found.currency)}).data)

    @extend_schema(request=TaxReturnInput, responses={201: TaxReturnSerializer})
    def post(self, request):
        row = tax_returns.prepare(self.ledger().pk, **valid(TaxReturnInput, request))
        return self.shown(row.pk, 201)


@headers
class TaxReturnView(TaxesView):
    required = {"GET": VIEW, "DELETE": MANAGE}

    @extend_schema(responses=TaxReturnSerializer)
    def get(self, request, pk):
        return self.shown(pk)

    @extend_schema(responses={204: None})
    def delete(self, request, pk):
        tax_returns.remove(self.returned(pk).ledger.pk, pk)
        return Response(status=204)


@headers
class TaxReturnLinesView(TaxesView):
    required = {"GET": VIEW}

    @extend_schema(
        parameters=[
            OpenApiParameter("block", str, enum=TaxReturnLine.Block.values),
            OpenApiParameter("page", int),
        ],
        responses=TaxLinePage,
    )
    def get(self, request, pk):
        row = self.returned(pk)
        block = serializers.ChoiceField(TaxReturnLine.Block.values).run_validation(
            request.query_params.get("block", TaxReturnLine.Block.COLLECTED)
        )
        rows = (
            tax_returns.lines(row, block)
            .select_related("entry__journal", "entry__year", "account")
            .order_by("entry__entry_date", "entry__number", "position", "id")
        )
        pagination = DefaultPagination()
        page = pagination.paginate_queryset(rows, request)
        context = {"unit": unit(row.ledger.currency), "starts_on": row.starts_on}
        return pagination.get_paginated_response(
            TaxLineSerializer(page, many=True, context=context).data
        )


@headers
class TaxReturnCloseView(TaxesView):
    required = {"POST": MANAGE}
    strong = True

    @extend_schema(request=TaxReturnCloseInput, responses=TaxReturnSerializer)
    def post(self, request, pk):
        row = self.returned(pk)
        data = valid(TaxReturnCloseInput, request)
        tax_returns.close(
            row.ledger.pk, pk, expected_version=data["version"], note=data.get("note", "")
        )
        return self.shown(pk)
