from django.contrib.auth import logout
from drf_spectacular.extensions import OpenApiAuthenticationExtension
from rest_framework.authentication import SessionAuthentication

from .services import sessions


class TrackedSessionAuthentication(SessionAuthentication):
    """Session Django, refusée si elle a été révoquée ; garde l'heure de la dernière activité."""

    def authenticate(self, request):
        result = super().authenticate(request)
        if result is None:
            return None
        django_request = request._request
        if not sessions.track(django_request, result[0]):
            logout(django_request)
            return None
        # Le délai d'inactivité dépend de l'organisation : il est contrôlé dans TenantAPIView.
        django_request.previous_activity = django_request.session.get("last_activity")
        django_request.session["last_activity"] = sessions.timezone.now().timestamp()
        return result


class TrackedSessionScheme(OpenApiAuthenticationExtension):
    """Décrit la session par cookie dans le schéma OpenAPI."""

    target_class = "apps.core.authentication.TrackedSessionAuthentication"
    name = "cookieAuth"

    def get_security_definition(self, auto_schema):
        return {"type": "apiKey", "in": "cookie", "name": "sessionid"}
