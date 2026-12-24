"""Bilan, compte de résultat, table de correspondance, livres et clôtures (sections 5.2 et 13)."""

from django.http import HttpResponse
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import serializers
from rest_framework.parsers import MultiPartParser
from rest_framework.response import Response

from apps.core.errors import NotFound
from apps.core.models import Establishment
from apps.core.services import files

from .entry_views import LegalAmount, unit
from .models import BookSeal, Period, SealedBook, StatementTable
from .report_views import EXPORT, VIEW, ReportFilters, ReportsView
from .services import editions, exports, ledgers, periods, seals, statement_tables, statements
from .views import (
    AccountingView,
    LedgerCheckSerializer,
    VersionInput,
    headers,
    names,
    valid,
)


def pdf_response(content, name) -> HttpResponse:
    response = HttpResponse(content, content_type="application/pdf")
    response["Content-Disposition"] = f'attachment; filename="{name}"'
    return response


# États.


class StatementAccount(serializers.Serializer):
    account_id = serializers.UUIDField(allow_null=True, help_text="Vide : résultat à reporter")
    number = serializers.CharField()
    label = serializers.CharField()
    amount = LegalAmount()


class StatementRow(serializers.Serializer):
    code = serializers.CharField()
    label = serializers.CharField()
    kind = serializers.ChoiceField(statement_tables.KIND_CHOICES)
    gross = LegalAmount()
    depreciation = LegalAmount()
    amount = LegalAmount()
    previous = LegalAmount(allow_null=True, help_text="Vide : aucun exercice précédent tenu ici")
    accounts = StatementAccount(many=True)


class StatementProblem(serializers.Serializer):
    code = serializers.CharField()
    detail = serializers.CharField()


class StatementsSerializer(serializers.Serializer):
    currency = serializers.CharField()
    start = serializers.DateField()
    end = serializers.DateField()
    final = serializers.BooleanField(help_text="Arrêté par une clôture ; sinon provisoire")
    table_number = serializers.IntegerField(source="table.number")
    drafts = serializers.IntegerField(help_text="Écritures en brouillard, non comptées")
    problems = StatementProblem(many=True, help_text="L'état n'est pas publiable")
    assets = StatementRow(many=True, allow_null=True, help_text="Société entière seulement")
    liabilities = StatementRow(many=True, allow_null=True)
    income = StatementRow(many=True)


@headers
class StatementsView(ReportsView):
    required = {"GET": VIEW}

    @extend_schema(parameters=[ReportFilters], responses=StatementsSerializer)
    def get(self, request):
        found, asked = self.scope(request.query_params)
        if found is None:
            return Response(status=204)
        whole = not request.query_params.get("establishment")
        data = statements.show(found, whole=whole, **asked)
        body = {
            **data,
            "currency": found.currency,
            "start": asked["start"],
            "end": asked["end"],
        }
        return Response(StatementsSerializer(body, context={"unit": unit(found.currency)}).data)


@headers
class BookPdfView(ReportsView):
    """Un livre ou les états en PDF, marqués « provisoire » : la clôture garde les définitifs."""

    required = {"GET": EXPORT}

    @extend_schema(
        parameters=[ReportFilters, OpenApiParameter("kind", str, enum=editions.KINDS)],
        responses={(200, "application/pdf"): OpenApiTypes.BINARY},
    )
    def get(self, request):
        kind = serializers.ChoiceField(editions.KINDS).run_validation(
            request.query_params.get("kind", "journal")
        )
        found, asked = self.scope(request.query_params)
        if found is None:
            return Response(status=204)
        site = request.query_params.get("establishment")
        content = editions.export(
            found,
            kind,
            unit=unit(found.currency),
            whole=not site,
            places=Establishment.objects.get(pk=site).name if site else "",
            **asked,
        )
        start, end = asked["start"], asked["end"]
        exports.keep(found, kind, exports.PDF, content, start=start, end=end, site=site)
        return pdf_response(content, f"{kind}-{start}-{end}.pdf")


# Table de correspondance.


class StatementItem(serializers.Serializer):
    statement = serializers.ChoiceField(statement_tables.STATEMENTS)
    code = serializers.CharField()
    label = serializers.CharField()
    kind = serializers.ChoiceField(statement_tables.KIND_CHOICES)
    accounts = serializers.ListField(child=serializers.CharField())
    depreciation = serializers.ListField(child=serializers.CharField())
    sum = serializers.ListField(child=serializers.CharField())


class StatementTableSerializer(serializers.ModelSerializer):
    items = StatementItem(many=True)
    prepared_by = serializers.SerializerMethodField()
    published_by = serializers.SerializerMethodField()
    prepared_by_me = serializers.SerializerMethodField()
    uncovered = serializers.SerializerMethodField(help_text="Comptes du plan sans poste")

    class Meta:
        model = StatementTable
        fields = [
            "id",
            "number",
            "status",
            "source",
            "items",
            "prepared_by",
            "prepared_by_me",
            "published_at",
            "published_by",
            "uncovered",
            "version",
        ]

    def get_prepared_by(self, row) -> str:
        return self.context["names"].get(row.prepared_by_id, "")

    def get_published_by(self, row) -> str:
        return self.context["names"].get(row.published_by_id, "")

    def get_prepared_by_me(self, row) -> bool:
        return row.prepared_by_id == self.context["user_id"]

    def get_uncovered(self, row) -> list[str]:
        return statement_tables.uncovered(row.ledger, row.items)


class StatementTablesSerializer(serializers.Serializer):
    published = StatementTableSerializer(allow_null=True)
    draft = StatementTableSerializer(allow_null=True)


class TableImportError(serializers.Serializer):
    line = serializers.IntegerField(help_text="0 : la table entière")
    message = serializers.CharField()


class TableImportSerializer(serializers.Serializer):
    errors = TableImportError(many=True, help_text="Vide : le brouillon est enregistré")


class TableImportInput(serializers.Serializer):
    file = serializers.FileField()


class TablesView(AccountingView):
    def shown(self, status=200):
        rows = {
            row.status: row
            for row in StatementTable.objects.select_related("ledger")
            .filter(ledger=ledgers.of(self.establishment_id))
            .exclude(status=StatementTable.Status.REPLACED)
        }
        people = {pk for row in rows.values() for pk in (row.prepared_by_id, row.published_by_id)}
        context = {"names": names(people), "user_id": self.request.user.pk}
        body = {"published": rows.get("publiee"), "draft": rows.get("brouillon")}
        return Response(StatementTablesSerializer(body, context=context).data, status=status)


@headers
class StatementTableListView(TablesView):
    """Préparer une table la garde en brouillon ; une autre personne la publie."""

    required = {"GET": VIEW, "POST": "posting_rule.edit"}

    @extend_schema(responses=StatementTablesSerializer)
    def get(self, request):
        return self.shown()

    @extend_schema(request=None, responses={201: StatementTablesSerializer})
    def post(self, request):
        """Nouveau brouillon, d'après la table proposée par Nodinno."""
        statement_tables.propose(self.ledger().pk)
        return self.shown(201)


@headers
class StatementTableImportView(AccountingView):
    required = {"POST": "posting_rule.edit"}
    parser_classes = [MultiPartParser]

    @extend_schema(
        request={"multipart/form-data": TableImportInput}, responses=TableImportSerializer
    )
    def post(self, request):
        data = valid(TableImportInput, request)
        _, errors = statement_tables.load(self.ledger().pk, data["file"].read())
        return Response(TableImportSerializer({"errors": errors}).data)


@headers
class StatementTableView(TablesView):
    required = {"DELETE": "posting_rule.edit"}

    @extend_schema(
        parameters=[OpenApiParameter("version", int, required=True)],
        responses=StatementTablesSerializer,
    )
    def delete(self, request, pk):
        ledger = self.owned(StatementTable, pk)
        version = serializers.IntegerField().run_validation(request.query_params.get("version"))
        statement_tables.discard(ledger.pk, pk, expected_version=version)
        return self.shown()


@headers
class StatementTablePublishView(TablesView):
    required = {"POST": "posting_rule.publish"}
    strong = True

    @extend_schema(request=VersionInput, responses=StatementTablesSerializer)
    def post(self, request, pk):
        ledger = self.owned(StatementTable, pk)
        data = valid(VersionInput, request)
        statement_tables.publish(ledger.pk, pk, expected_version=data["version"])
        return self.shown()


@headers
class StatementTableFileView(AccountingView):
    """La table en CSV, à corriger puis à réimporter."""

    required = {"GET": VIEW}

    @extend_schema(responses={(200, "text/csv"): OpenApiTypes.BINARY})
    def get(self, request, pk):
        self.owned(StatementTable, pk)
        table = StatementTable.objects.get(pk=pk)
        content = statement_tables.write(table.items)
        response = HttpResponse(content, content_type="text/csv; charset=utf-8")
        response["Content-Disposition"] = (
            f'attachment; filename="table-de-correspondance-{table.number}.csv"'
        )
        return response


# Clôtures.


class SealDeadline(serializers.Serializer):
    period = serializers.CharField()
    due_on = serializers.DateField()
    soon = serializers.BooleanField(help_text="Moins de trente jours")
    late = serializers.BooleanField()


class BookSealSerializer(serializers.ModelSerializer):
    through = serializers.SerializerMethodField(help_text="Dernier mois, « 03/2026 »")
    through_id = serializers.UUIDField()
    requested_by = serializers.SerializerMethodField()
    sealed_by = serializers.SerializerMethodField()
    requested_by_me = serializers.SerializerMethodField()
    entries = serializers.SerializerMethodField(help_text="Écritures figées")
    books = serializers.SerializerMethodField()

    class Meta:
        model = BookSeal
        fields = [
            "id",
            "through",
            "through_id",
            "status",
            "requested_at",
            "requested_by",
            "requested_by_me",
            "sealed_at",
            "sealed_by",
            "hash",
            "entries",
            "books",
            "version",
        ]

    def get_through(self, row) -> str:
        return periods.name(row.through)

    def get_requested_by(self, row) -> str:
        return self.context["names"].get(row.requested_by_id, "")

    def get_sealed_by(self, row) -> str:
        return self.context["names"].get(row.sealed_by_id, "")

    def get_requested_by_me(self, row) -> bool:
        return row.requested_by_id == self.context["user_id"]

    def get_entries(self, row) -> int:
        return row.content.get("entries", {}).get("count", 0)

    def get_books(self, row) -> list[str]:
        kept = {book.kind for book in row.books.all()}
        return [kind for kind in SealedBook.Kind.values if kind in kept]


class SealsSerializer(serializers.Serializer):
    deadline = SealDeadline(allow_null=True)
    pending = BookSealSerializer(allow_null=True)
    seals = BookSealSerializer(many=True)


class SealInput(serializers.Serializer):
    period_id = serializers.UUIDField()


class SealsView(AccountingView):
    strong = True

    def shown(self, status=200):
        ledger = ledgers.of(self.establishment_id)
        if ledger is None or not ledger.currency:
            return Response(status=204)
        rows = list(
            BookSeal.objects.filter(ledger=ledger)
            .exclude(status=BookSeal.Status.CANCELLED)
            # Une clôture annuelle demandée se prononce sur son propre écran (12.3).
            .exclude(status=BookSeal.Status.REQUESTED, through__kind=Period.Kind.INVENTORY)
            .select_related("through")
            .prefetch_related("books")
            .order_by("-through__ends_on", "-through__number")
        )
        people = {pk for row in rows for pk in (row.requested_by_id, row.sealed_by_id)}
        context = {"names": names(people), "user_id": self.request.user.pk}
        body = {
            "deadline": seals.deadline(ledger),
            "pending": next((r for r in rows if r.status == BookSeal.Status.REQUESTED), None),
            "seals": [row for row in rows if row.status == BookSeal.Status.SEALED],
        }
        return Response(SealsSerializer(body, context=context).data, status=status)

    def month(self, pk) -> Period:
        self.owned(Period, pk, "year__ledger")
        found = Period.objects.filter(pk=pk, kind=Period.Kind.MONTH).select_related("year").first()
        if found is None:
            raise NotFound
        return found


@headers
class SealListView(SealsView):
    required = {"GET": "period.view", "POST": "period.seal"}

    @extend_schema(responses=SealsSerializer)
    def get(self, request):
        return self.shown()

    @extend_schema(request=SealInput, responses={201: SealsSerializer})
    def post(self, request):
        """Demande la clôture des mois fermés jusqu'à celui-ci ; une autre personne la prononce."""
        month = self.month(valid(SealInput, request)["period_id"])
        seals.request(self.ledger().pk, period_id=month.pk)
        return self.shown(201)


@headers
class SealChecksView(SealsView):
    required = {"GET": "period.view"}

    @extend_schema(responses=LedgerCheckSerializer(many=True))
    def get(self, request, pk):
        month = self.month(pk)
        found = seals.checks(ledgers.of(self.establishment_id), month)
        return Response(LedgerCheckSerializer(found, many=True).data)


class SealActionView(SealsView):
    required = {"POST": "period.seal"}

    def act(self, call, pk):
        ledger = self.owned(BookSeal, pk)
        call(ledger.pk, pk, expected_version=valid(VersionInput, self.request)["version"])
        return self.shown()


@headers
class SealConfirmView(SealActionView):
    @extend_schema(request=VersionInput, responses=SealsSerializer)
    def post(self, request, pk):
        return self.act(seals.confirm, pk)


@headers
class SealCancelView(SealActionView):
    @extend_schema(request=VersionInput, responses=SealsSerializer)
    def post(self, request, pk):
        return self.act(seals.cancel, pk)


@headers
class SealedBookView(AccountingView):
    """Un livre conservé, tel qu'à la clôture. Il couvre toute la société."""

    required = {"GET": EXPORT}

    @extend_schema(
        parameters=[
            OpenApiParameter("kind", str, OpenApiParameter.PATH, enum=SealedBook.Kind.values)
        ],
        responses={(200, "application/pdf"): OpenApiTypes.BINARY},
    )
    def get(self, request, pk, kind):
        ledger = self.owned(BookSeal, pk)
        self.across(ledger.legal_entity_id)
        book = SealedBook.objects.select_related("file", "seal__through").get(seal_id=pk, kind=kind)
        name = f"{kind}-{book.seal.through.ends_on:%Y-%m}.pdf"
        return pdf_response(files.read(book.file), name)
