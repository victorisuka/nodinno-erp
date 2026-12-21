"""Journal d'audit, accès support et fiche organisation (spécifications CORE, 12.3 et 12.6)."""

import csv
import io

from django.http import HttpResponse
from drf_spectacular.utils import OpenApiParameter, OpenApiTypes, extend_schema
from rest_framework import serializers
from rest_framework.response import Response

from .context import current
from .errors_identity import Refused
from .models import AuditLog, DomainEvent, Organisation, SupportAccess, User
from .pagination import DefaultPagination
from .serializers import OrganisationSerializer
from .services import audit, support
from .services.rights import EVERYWHERE
from .tenant import HEADER, TenantAPIView

header = extend_schema(
    parameters=[OpenApiParameter(HEADER, str, OpenApiParameter.HEADER, required=True)]
)
EXPORT_LIMIT = 10_000
FILTERS = [
    OpenApiParameter("action", str),
    OpenApiParameter("object_type", str),
    OpenApiParameter("actor", str),
    OpenApiParameter("from", str),
    OpenApiParameter("to", str),
    OpenApiParameter("page", int),
]


class AuditSerializer(serializers.ModelSerializer):
    actor = serializers.SerializerMethodField()

    class Meta:
        model = AuditLog
        fields = [
            "id",
            "action",
            "object_type",
            "object_id",
            "actor_id",
            "actor",
            "before",
            "after",
            "support_access_id",
            "ip_address",
            "correlation_id",
            "created_at",
        ]

    def get_actor(self, row) -> str:
        if row.support_access_id:
            return "Équipe Nodinno (accès support)"
        names = self.context.get("names", {})
        return names.get(row.actor_id, "")


class SupportAccessSerializer(serializers.ModelSerializer):
    active = serializers.SerializerMethodField()

    class Meta:
        model = SupportAccess
        fields = [
            "id",
            "reason",
            "level",
            "duration_hours",
            "status",
            "granted_at",
            "ends_at",
            "created_at",
            "active",
        ]

    def get_active(self, row) -> bool:
        from django.utils import timezone

        return row.status == "accordee" and row.ends_at is not None and row.ends_at > timezone.now()


class OrganisationEdit(serializers.Serializer):
    name = serializers.CharField(max_length=200)
    language = serializers.CharField(max_length=10)
    timezone = serializers.CharField(max_length=64)
    contact_name = serializers.CharField(max_length=200)
    contact_email = serializers.EmailField()
    contact_phone = serializers.CharField(max_length=30)


class AuditQuery(TenantAPIView):
    """Le journal couvre toute l'organisation : il exige audit.view sur toute l'organisation."""

    def logs(self, code):
        if self.rights.scope(code) != EVERYWHERE:
            self.deny(self.membership, code)
        queryset = AuditLog.objects.filter(organisation_id=current().organisation_id)
        params = self.request.query_params
        for name, lookup in (
            ("action", "action__startswith"),
            ("object_type", "object_type"),
            ("actor", "actor_id"),
            ("from", "created_at__date__gte"),
            ("to", "created_at__date__lte"),
        ):
            if params.get(name):
                queryset = queryset.filter(**{lookup: params[name]})
        return queryset.order_by("-created_at", "id")

    def names(self, rows):
        ids = {row.actor_id for row in rows if row.actor_id}
        return {u.pk: f"{u.first_name} {u.last_name}" for u in User.objects.filter(pk__in=ids)}


@header
class AuditListView(AuditQuery):
    required = {"GET": "audit.view"}

    @extend_schema(parameters=FILTERS, responses=AuditSerializer(many=True))
    def get(self, request):
        paginator = DefaultPagination()
        page = paginator.paginate_queryset(self.logs("audit.view"), request, view=self)
        data = AuditSerializer(page, many=True, context={"names": self.names(page)}).data
        return paginator.get_paginated_response(data)


@header
class AuditDetailView(AuditQuery):
    required = {"GET": "audit.view"}

    @extend_schema(responses=AuditSerializer)
    def get(self, request, pk):
        row = self.logs("audit.view").get(pk=pk)
        return Response(AuditSerializer(row, context={"names": self.names([row])}).data)


@header
class AuditExportView(AuditQuery):
    """Export CSV, synchrone et plafonné : la tâche de fond suivra avec le stockage de fichiers."""

    required = {"POST": "audit.export"}

    @extend_schema(
        parameters=FILTERS, request=None, responses={(200, "text/csv"): OpenApiTypes.STR}
    )
    def post(self, request):
        rows = list(self.logs("audit.export")[: EXPORT_LIMIT + 1])
        if len(rows) > EXPORT_LIMIT:
            raise Refused(f"Plus de {EXPORT_LIMIT} lignes : resserrez les filtres.")
        organisation = Organisation.objects.get(pk=current().organisation_id)
        audit.record(
            "audit.export", organisation, after={"rows": len(rows), **request.query_params.dict()}
        )
        names = self.names(rows)
        buffer = io.StringIO()
        writer = csv.writer(buffer, delimiter=";")
        writer.writerow(
            ["date", "action", "objet", "identifiant", "auteur", "support", "avant", "après"]
        )
        for row in rows:
            writer.writerow(
                [
                    row.created_at.isoformat(),
                    row.action,
                    row.object_type,
                    row.object_id,
                    names.get(row.actor_id, ""),
                    row.support_access_id or "",
                    row.before or "",
                    row.after or "",
                ]
            )
        response = HttpResponse(buffer.getvalue(), content_type="text/csv; charset=utf-8")
        response["Content-Disposition"] = 'attachment; filename="audit.csv"'
        return response


@header
class SupportAccessListView(TenantAPIView):
    required = {"GET": "support_access.grant"}

    @extend_schema(responses=SupportAccessSerializer(many=True))
    def get(self, request):
        rows = SupportAccess.objects.order_by("-created_at", "id")[:100]
        return Response(SupportAccessSerializer(rows, many=True).data)


@header
class SupportGrantView(TenantAPIView):
    required = {"POST": "support_access.grant"}

    @extend_schema(request=None, responses=SupportAccessSerializer)
    def post(self, request, pk):
        return Response(SupportAccessSerializer(support.grant(pk)).data)


@header
class SupportRevokeView(TenantAPIView):
    required = {"POST": "support_access.revoke"}

    @extend_schema(request=None, responses=SupportAccessSerializer)
    def post(self, request, pk):
        return Response(SupportAccessSerializer(support.revoke(pk)).data)


def edit_organisation(request) -> dict:
    serializer = OrganisationEdit(data=request.data, partial=True)
    serializer.is_valid(raise_exception=True)
    organisation = Organisation.objects.select_for_update().get(pk=current().organisation_id)
    before = {k: getattr(organisation, k) for k in serializer.validated_data}
    for name, value in serializer.validated_data.items():
        setattr(organisation, name, value)
    organisation.full_clean(validate_unique=False, validate_constraints=False)
    organisation.save()
    audit.record(
        "organisation.edit", organisation, before=before, after=dict(serializer.validated_data)
    )
    return OrganisationSerializer(organisation).data


# Événements métier publiés (Socle, 11.3) : lecture seule, avec l'état de leurs livraisons.


class DeliverySerializer(serializers.Serializer):
    reader = serializers.CharField()
    acknowledged_at = serializers.DateTimeField(allow_null=True)
    attempts = serializers.IntegerField()
    next_attempt_at = serializers.DateTimeField()
    last_error = serializers.CharField()


class DomainEventSerializer(serializers.ModelSerializer):
    deliveries = DeliverySerializer(many=True)

    class Meta:
        model = DomainEvent
        fields = [
            "id",
            "kind",
            "schema_version",
            "producer",
            "occurred_at",
            "correlation_id",
            "payload",
            "deliveries",
        ]


class EventQuery(TenantAPIView):
    def events(self):
        if self.rights.scope("audit.view") != EVERYWHERE:
            self.deny(self.membership, "audit.view")
        rows = DomainEvent.objects.prefetch_related("deliveries")
        params = self.request.query_params
        if params.get("kind"):
            rows = rows.filter(kind__startswith=params["kind"])
        if params.get("pending") in ("1", "true"):
            rows = rows.filter(deliveries__acknowledged_at=None).distinct()
        return rows.order_by("-occurred_at", "id")


@header
class DomainEventListView(EventQuery):
    required = {"GET": "audit.view"}

    @extend_schema(
        parameters=[
            OpenApiParameter("kind", str),
            OpenApiParameter("pending", bool),
            OpenApiParameter("page", int),
        ],
        responses=DomainEventSerializer(many=True),
    )
    def get(self, request):
        paginator = DefaultPagination()
        page = paginator.paginate_queryset(self.events(), request, view=self)
        return paginator.get_paginated_response(DomainEventSerializer(page, many=True).data)


@header
class DomainEventDetailView(EventQuery):
    required = {"GET": "audit.view"}

    @extend_schema(responses=DomainEventSerializer)
    def get(self, request, pk):
        return Response(DomainEventSerializer(self.events().get(pk=pk)).data)
