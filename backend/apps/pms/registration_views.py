"""Fiche d'enregistrement : /api/v1/pms/… (spécifications du PMS, 7.1)."""

from django.http import HttpResponse
from drf_spectacular.utils import OpenApiTypes, extend_schema

from .reservation_views import scoped
from .services import registration
from .views import PmsView, headers


@headers
class RegistrationCardView(PmsView):
    """Un POST : l'impression lit l'identité, et chaque lecture écrit au journal."""

    required = {"POST": "stay.check_in"}

    @extend_schema(request=None, responses={(200, "application/pdf"): OpenApiTypes.BINARY})
    def post(self, request, pk):
        scoped(self).get(pk=pk)
        name, content = registration.produce(
            pk, sensitive=self.rights.has("customer.sensitive", self.establishment_id)
        )
        response = HttpResponse(content, content_type="application/pdf")
        response["Content-Disposition"] = f'inline; filename="{name}"'
        response["Cache-Control"] = "no-store"
        return response
