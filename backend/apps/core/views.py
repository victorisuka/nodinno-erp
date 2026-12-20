import logging

from django.db import DatabaseError, connection
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import generics, serializers
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from .audit_views import OrganisationEdit as OrganisationEditSerializer
from .context import current
from .models import LegalEntity, Organisation
from .serializers import LegalEntitySerializer, OrganisationSerializer
from .services import legal_entities
from .tenant import HEADER, TenantAPIView

logger = logging.getLogger(__name__)


class HealthSerializer(serializers.Serializer):
    status = serializers.ChoiceField(choices=["ok", "unavailable"])


class HealthView(APIView):
    """État de l'API et de sa base, sans authentification ni détail interne."""

    authentication_classes = []
    permission_classes = [AllowAny]

    @extend_schema(responses={200: HealthSerializer, 503: HealthSerializer})
    def get(self, request):
        try:
            with connection.cursor() as cursor:
                cursor.execute("SELECT 1")
        except DatabaseError:
            logger.exception("Base de données injoignable")
            return Response({"status": "unavailable"}, status=503)
        return Response({"status": "ok"})


organisation_header = extend_schema(
    parameters=[OpenApiParameter(HEADER, str, OpenApiParameter.HEADER, required=True)]
)


@organisation_header
class OrganisationView(TenantAPIView, generics.RetrieveAPIView):
    required = {"GET": "organisation.view", "PATCH": "organisation.edit"}

    @extend_schema(request=OrganisationEditSerializer, responses=OrganisationSerializer)
    def patch(self, request):
        from .audit_views import edit_organisation

        return Response(edit_organisation(request))

    serializer_class = OrganisationSerializer

    def get_object(self):
        return Organisation.objects.get(pk=current().organisation_id)


class LegalEntityQueryset:
    serializer_class = LegalEntitySerializer

    def get_queryset(self):
        # Évalué à chaque requête : le filtre d'organisation dépend du contexte.
        return LegalEntity.objects.order_by("legal_name", "id")


class IdentifierSerializer(serializers.Serializer):
    type = serializers.CharField(max_length=50)
    value = serializers.CharField(max_length=100)


class LegalEntityInput(serializers.Serializer):
    legal_name = serializers.CharField(max_length=200)
    legal_form = serializers.CharField(max_length=100)
    legal_identifiers = IdentifierSerializer(many=True, allow_empty=False)
    head_office_address = serializers.CharField()
    accounting_currency = serializers.CharField(max_length=3)
    fiscal_year_start_month = serializers.IntegerField(min_value=1, max_value=12, required=False)
    fiscal_year_start_day = serializers.IntegerField(min_value=1, max_value=31, required=False)


class LegalEntityEdit(LegalEntityInput):
    version = serializers.IntegerField()


class VersionSerializer(serializers.Serializer):
    version = serializers.IntegerField()


def valid(serializer_class, request, **options):
    serializer = serializer_class(data=request.data, **options)
    serializer.is_valid(raise_exception=True)
    return dict(serializer.validated_data)


@organisation_header
class LegalEntityListView(LegalEntityQueryset, TenantAPIView, generics.ListAPIView):
    required = {"GET": "legal_entity.view", "POST": "legal_entity.create"}

    @extend_schema(request=LegalEntityInput, responses={201: LegalEntitySerializer})
    def post(self, request):
        data = valid(LegalEntityInput, request)
        data["legal_identifiers"] = [dict(i) for i in data["legal_identifiers"]]
        entity = legal_entities.create_legal_entity(**data)
        return Response(LegalEntitySerializer(entity).data, status=201)


@organisation_header
class LegalEntityDetailView(LegalEntityQueryset, TenantAPIView, generics.RetrieveAPIView):
    required = {"GET": "legal_entity.view", "PATCH": "legal_entity.edit"}

    @extend_schema(request=LegalEntityEdit, responses=LegalEntitySerializer)
    def patch(self, request, pk):
        data = valid(LegalEntityEdit, request, partial=True)
        version = data.pop("version", None)
        if "legal_identifiers" in data:
            data["legal_identifiers"] = [dict(i) for i in data["legal_identifiers"]]
        entity = legal_entities.update_legal_entity(pk, expected_version=version, **data)
        return Response(LegalEntitySerializer(entity).data)


@organisation_header
class LegalEntityArchiveView(TenantAPIView):
    required = {"POST": "legal_entity.archive"}

    @extend_schema(request=VersionSerializer, responses=LegalEntitySerializer)
    def post(self, request, pk):
        version = valid(VersionSerializer, request)["version"]
        entity = legal_entities.archive_legal_entity(pk, expected_version=version)
        return Response(LegalEntitySerializer(entity).data)
