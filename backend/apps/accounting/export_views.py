"""Exports : fichiers, historique et modèles de colonnes (section 13.5)."""

import hashlib

from django.http import HttpResponse
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import serializers
from rest_framework.response import Response

from apps.core.pagination import DefaultPagination

from .entry_views import unit
from .models import AccountingExport, ExportTemplate
from .report_views import EXPORT, ReportFilters, ReportsView
from .services import exports, ledgers, reports
from .views import AccountingView, VersionInput, headers, names, valid


def file_response(content, name, mime) -> HttpResponse:
    response = HttpResponse(content, content_type=mime)
    response["Content-Disposition"] = f'attachment; filename="{name}"'
    response["X-Content-SHA256"] = hashlib.sha256(content).hexdigest()
    return response


@headers
class ExportView(ReportsView):
    """Un livre en CSV, d'un clic."""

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
        site = request.query_params.get("establishment")
        return file_response(
            *exports.run(found, kind, "csv", site=site, unit=unit(found.currency), **asked)
        )


class ExportInput(ReportFilters):
    kind = serializers.ChoiceField(choices=exports.KINDS)
    format = serializers.ChoiceField(choices=["csv", "xlsx", "zip"], default="csv")
    template = serializers.UUIDField(required=False, help_text="Modèle de colonnes des écritures")
    note = serializers.CharField(required=False, allow_blank=True, max_length=1000)


class ExportSerializer(serializers.ModelSerializer):
    establishment = serializers.CharField(source="establishment.name", default="")
    created_by = serializers.SerializerMethodField()
    later = serializers.SerializerMethodField(
        help_text="Écritures validées depuis, dans la même période"
    )

    class Meta:
        model = AccountingExport
        fields = [
            "id",
            "kind",
            "format",
            "template",
            "starts_on",
            "ends_on",
            "establishment",
            "sha256",
            "size",
            "note",
            "created_at",
            "created_by",
            "later",
        ]

    def get_created_by(self, row) -> str:
        return self.context["names"].get(row.created_by_id, "")

    def get_later(self, row) -> int:
        return exports.later(row)


class ExportPage(serializers.Serializer):
    count = serializers.IntegerField()
    next = serializers.CharField(allow_null=True)
    previous = serializers.CharField(allow_null=True)
    results = ExportSerializer(many=True)


@headers
class ExportFilesView(ReportsView):
    required = {"GET": EXPORT, "POST": EXPORT}

    @extend_schema(parameters=[OpenApiParameter("page", int)], responses=ExportPage)
    def get(self, request):
        """Les fichiers déjà remis, et ce qui a changé depuis."""
        ledger = ledgers.of(self.establishment_id)
        if ledger:
            self.across(ledger.legal_entity_id)
        pagination = DefaultPagination()
        rows = AccountingExport.objects.filter(ledger=ledger).select_related("establishment")
        page = pagination.paginate_queryset(rows.order_by("-created_at"), request)
        context = {"names": names(row.created_by_id for row in page)}
        return pagination.get_paginated_response(
            ExportSerializer(page, many=True, context=context).data
        )

    @extend_schema(
        request=ExportInput,
        responses={(200, "application/octet-stream"): OpenApiTypes.BINARY, 204: None},
    )
    def post(self, request):
        data = valid(ExportInput, request)
        found, asked = self.scope(request.data)
        if found is None:
            return Response(status=204)
        return file_response(
            *exports.run(
                found,
                data["kind"],
                data["format"],
                unit=unit(found.currency),
                site=data.get("establishment"),
                template_id=data.get("template"),
                note=data.get("note", ""),
                **asked,
            )
        )


# Modèles de colonnes.


class ExportColumn(serializers.Serializer):
    title = serializers.CharField(max_length=60)
    field = serializers.ChoiceField(choices=list(exports.FIELDS))


class ExportTemplateSerializer(serializers.ModelSerializer):
    columns = ExportColumn(many=True)

    class Meta:
        model = ExportTemplate
        fields = [
            "id",
            "name",
            "columns",
            "delimiter",
            "decimal_comma",
            "date_format",
            "with_titles",
            "version",
        ]


class ExportTemplateInput(serializers.Serializer):
    name = serializers.CharField(max_length=100)
    columns = ExportColumn(many=True, max_length=60)
    delimiter = serializers.ChoiceField(choices=ExportTemplate.Delimiter.choices)
    decimal_comma = serializers.BooleanField()
    date_format = serializers.ChoiceField(choices=ExportTemplate.DateFormat.choices)
    with_titles = serializers.BooleanField()


class ExportTemplateEdit(ExportTemplateInput, VersionInput):
    """Le modèle entier est remplacé."""


class ExportTemplatesSerializer(serializers.Serializer):
    fields_known = serializers.ListField(
        child=serializers.CharField(), help_text="Champs qu'une colonne peut porter"
    )
    starter = ExportTemplateInput(help_text="Point de départ d'un nouveau modèle")
    rows = ExportTemplateSerializer(many=True)


class TemplatesView(AccountingView):
    def shown(self, status=200):
        rows = ExportTemplate.objects.filter(ledger=ledgers.of(self.establishment_id))
        body = {
            "fields_known": list(exports.FIELDS),
            "starter": exports.starter(),
            "rows": rows.order_by("name"),
        }
        return Response(ExportTemplatesSerializer(body).data, status=status)


@headers
class ExportTemplateListView(TemplatesView):
    required = {"GET": EXPORT, "POST": EXPORT}

    @extend_schema(responses=ExportTemplatesSerializer)
    def get(self, request):
        return self.shown()

    @extend_schema(request=ExportTemplateInput, responses={201: ExportTemplatesSerializer})
    def post(self, request):
        exports.create_template(self.ledger().pk, **valid(ExportTemplateInput, request))
        return self.shown(201)


@headers
class ExportTemplateView(TemplatesView):
    required = {"PATCH": EXPORT, "DELETE": EXPORT}

    @extend_schema(request=ExportTemplateEdit, responses=ExportTemplatesSerializer)
    def patch(self, request, pk):
        ledger = self.owned(ExportTemplate, pk)
        data = valid(ExportTemplateEdit, request)
        exports.update_template(ledger.pk, pk, expected_version=data.pop("version"), **data)
        return self.shown()

    @extend_schema(responses=ExportTemplatesSerializer)
    def delete(self, request, pk):
        exports.remove_template(self.owned(ExportTemplate, pk).pk, pk)
        return self.shown()
