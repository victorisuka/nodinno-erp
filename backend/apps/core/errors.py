"""Format d'erreur unique : code stable, message et identifiant de corrélation."""

from rest_framework.exceptions import APIException

from .context import get_correlation_id


class NotFound(APIException):
    status_code = 404
    default_code = "INTROUVABLE"
    default_detail = "Introuvable."


class OrganisationSuspended(APIException):
    status_code = 403
    default_code = "ORGANISATION_SUSPENDUE"
    default_detail = "Cette organisation est suspendue."


CODES = {
    "not_authenticated": "NON_AUTHENTIFIE",
    "authentication_failed": "NON_AUTHENTIFIE",
    "not_found": "INTROUVABLE",
    "permission_denied": "PERMISSION_REFUSEE",
}


def format_error(response):
    detail = response.data.get("detail") if isinstance(response.data, dict) else None
    if detail is not None:
        code = getattr(detail, "code", "ERREUR")
        response.data = {"code": CODES.get(code, code), "message": str(detail)}
    else:
        response.data = {
            "code": "DONNEES_INVALIDES",
            "message": "Données invalides.",
            "fields": response.data,
        }
    response.data["correlation_id"] = str(get_correlation_id())
    return response
