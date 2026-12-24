"""États comptables : balance, grand livre, contrôle des empreintes et exports (section 13)."""

from django.http import HttpResponse
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import serializers
from rest_framework.response import Response

from apps.core.errors import NotFound
from apps.core.pagination import DefaultPagination

from .entry_views import LegalAmount, unit
from .models import Account, Entry, Ledger
from .services import chain, ledgers, matchings, periods, reports
from .views import AccountingView, headers

VIEW, EXPORT = "accounting_report.view", "accounting_report.export"


class ReportFilters(serializers.Serializer):
    start = serializers.DateField(required=False, help_text="Le 1er janvier par défaut")
    end = serializers.DateField(required=False, help_text="Aujourd'hui par défaut")
    establishment = serializers.UUIDField(
        required=False, help_text="Un seul établissement ; sinon toute la société"
    )


class ReportsView(AccountingView):
    def scope(self, params) -> tuple[Ledger | None, dict]:
        """Le dossier et le périmètre : toute la société exige le droit partout. Sans dossier
        actif, il n'y a rien à montrer (204)."""
        serializer = ReportFilters(data=params)
        serializer.is_valid(raise_exception=True)
        asked = dict(serializer.validated_data)
        found = ledgers.of(self.establishment_id)
        if found is None or not found.currency:
            return None, asked
        asked.setdefault("end", periods.today())
        asked.setdefault("start", asked["end"].replace(month=1, day=1))
        readable = self.sites(self.required["GET"], found.legal_entity_id)
        if site := asked.pop("establishment", None):
            if site not in readable:
                raise NotFound
            asked["sites"] = {site}
        else:
            self.across(found.legal_entity_id)
            asked["sites"] = readable
        return found, asked


class TrialBalanceAmounts(serializers.Serializer):
    opening_debit = LegalAmount()
    opening_credit = LegalAmount()
    debit = LegalAmount()
    credit = LegalAmount()
    closing_debit = LegalAmount()
    closing_credit = LegalAmount()
    draft_debit = LegalAmount()
    draft_credit = LegalAmount()


class TrialBalanceRow(TrialBalanceAmounts):
    account_id = serializers.UUIDField()
    third_party_id = serializers.UUIDField(allow_null=True)
    number = serializers.CharField()
    code = serializers.CharField(allow_blank=True)
    label = serializers.CharField()


class TrialBalanceSerializer(serializers.Serializer):
    currency = serializers.CharField()
    rows = TrialBalanceRow(many=True)
    totals = TrialBalanceAmounts()
    prior_result = LegalAmount(help_text="Résultat des exercices antérieurs, pas encore reporté")


@headers
class BalanceView(ReportsView):
    required = {"GET": VIEW}

    @extend_schema(
        parameters=[
            ReportFilters,
            OpenApiParameter("auxiliary", bool, description="Par tiers des comptes collectifs"),
        ],
        responses=TrialBalanceSerializer,
    )
    def get(self, request):
        found, asked = self.scope(request.query_params)
        if found is None:
            return Response(status=204)
        auxiliary = request.query_params.get("auxiliary") == "true"
        data = reports.balance(found, auxiliary=auxiliary, **asked)
        context = {"unit": unit(found.currency)}
        return Response(
            TrialBalanceSerializer({"currency": found.currency, **data}, context=context).data
        )


class LedgerLineSerializer(serializers.Serializer):
    entry_id = serializers.UUIDField()
    reference = serializers.SerializerMethodField()
    entry_date = serializers.DateField(source="entry.entry_date")
    account_number = serializers.CharField(source="account.number")
    document_number = serializers.CharField(source="entry.document_number")
    label = serializers.SerializerMethodField()
    third_party = serializers.CharField(source="third_party.name", default="")
    establishment = serializers.CharField(source="establishment.name")
    department = serializers.CharField(source="department.label", default="")
    debit = LegalAmount()
    credit = LegalAmount()
    balance = serializers.SerializerMethodField(help_text="Solde après la ligne")
    letters = serializers.SerializerMethodField(help_text="Lettrages de la ligne")

    def get_reference(self, line) -> str:
        return chain.name(line.entry)

    def get_label(self, line) -> str:
        return line.label or line.entry.label

    def get_letters(self, line) -> str:
        return " ".join(
            matchings.letters(part.matching.number)
            for part in line.parts.all()
            if part.matching.undone_at is None
        )

    def get_balance(self, line) -> str:
        return str((self.context["opening"] + line.running).quantize(self.context["unit"]))


class LedgerTotals(serializers.Serializer):
    opening = LegalAmount()
    debit = LegalAmount()
    credit = LegalAmount()
    closing = LegalAmount()
    draft_debit = LegalAmount()
    draft_credit = LegalAmount()


class LedgerPage(serializers.Serializer):
    number = serializers.CharField()
    label = serializers.CharField()
    currency = serializers.CharField()
    totals = LedgerTotals()
    count = serializers.IntegerField()
    next = serializers.CharField(allow_null=True)
    previous = serializers.CharField(allow_null=True)
    results = LedgerLineSerializer(many=True)


@headers
class AccountLedgerView(ReportsView):
    required = {"GET": VIEW}

    @extend_schema(
        parameters=[
            ReportFilters,
            OpenApiParameter("third_party", OpenApiTypes.UUID),
            OpenApiParameter("page", int),
        ],
        responses=LedgerPage,
    )
    def get(self, request, pk):
        account = Account.objects.get(pk=pk, ledger=ledgers.of(self.establishment_id))
        found, asked = self.scope(request.query_params)
        if found is None:
            return Response(status=204)
        party = request.query_params.get("third_party")
        if party:
            party = serializers.UUIDField().run_validation(party)
        totals, rows = reports.ledger_lines(found, account, third_party_id=party or None, **asked)
        pagination = DefaultPagination()
        page = pagination.paginate_queryset(rows.prefetch_related("parts__matching"), request)
        context = {"unit": unit(found.currency), "opening": totals["opening"]}
        body = pagination.get_paginated_response(
            LedgerLineSerializer(page, many=True, context=context).data
        ).data
        head = {"number": account.number, "label": account.label, "currency": found.currency}
        return Response({**head, "totals": LedgerTotals(totals, context=context).data, **body})


class ChainSerializer(serializers.Serializer):
    checked = serializers.IntegerField()
    broken = serializers.ListField(child=serializers.CharField(), help_text="Écritures en cause")


@headers
class ChainView(AccountingView):
    """Recalcule les empreintes de toutes les écritures validées du dossier."""

    required = {"GET": VIEW}

    @extend_schema(responses=ChainSerializer)
    def get(self, request):
        found = ledgers.of(self.establishment_id)
        if found is None:
            return Response(status=204)
        self.across(found.legal_entity_id)
        rows = Entry.objects.filter(ledger=found, status__in=Entry.BOOKED)
        broken = [chain.name(entry) for entry in chain.broken(rows)]
        return Response(ChainSerializer({"checked": rows.count(), "broken": broken}).data)


@headers
class ExportView(ReportsView):
    required = {"GET": EXPORT}

    @extend_schema(
        parameters=[ReportFilters, OpenApiParameter("kind", str, enum=reports.KINDS)],
        responses={(200, "text/csv"): OpenApiTypes.BINARY},
    )
    def get(self, request):
        kind = serializers.ChoiceField(reports.KINDS).run_validation(
            request.query_params.get("kind", "journal")
        )
        found, asked = self.scope(request.query_params)
        if found is None:
            return Response(status=204)
        decimals = -unit(found.currency).as_tuple().exponent
        content, fingerprint = reports.export(found, kind, decimals=decimals, **asked)
        response = HttpResponse(content, content_type="text/csv; charset=utf-8")
        name = f"{kind}-{asked['start']}-{asked['end']}.csv"
        response["Content-Disposition"] = f'attachment; filename="{name}"'
        response["X-Content-SHA256"] = fingerprint
        return response
