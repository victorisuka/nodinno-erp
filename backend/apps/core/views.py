import logging

from django.db import DatabaseError, connection
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import generics, serializers
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from .context import current
from .models import LegalEntity, Organisation
from .serializers import LegalEntitySerializer, OrganisationSerializer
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
    required = {"GET": "organisation.view"}
    serializer_class = OrganisationSerializer

    def get_object(self):
        return Organisation.objects.get(pk=current().organisation_id)


class LegalEntityQueryset:
    serializer_class = LegalEntitySerializer

    def get_queryset(self):
        # Évalué à chaque requête : le filtre d'organisation dépend du contexte.
        return LegalEntity.objects.order_by("legal_name", "id")


@organisation_header
class LegalEntityListView(LegalEntityQueryset, TenantAPIView, generics.ListAPIView):
    required = {"GET": "legal_entity.view"}


@organisation_header
class LegalEntityDetailView(LegalEntityQueryset, TenantAPIView, generics.RetrieveAPIView):
    required = {"GET": "legal_entity.view"}
