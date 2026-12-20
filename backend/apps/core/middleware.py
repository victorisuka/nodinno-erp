from uuid import UUID, uuid4

from .context import client_ip, correlation_id


class CorrelationIdMiddleware:
    """Relie une requête, ses traces d'audit et ses tâches par un même identifiant."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        try:
            value = UUID(request.headers.get("X-Correlation-Id", ""))
        except ValueError:
            value = uuid4()
        id_token = correlation_id.set(value)
        ip_token = client_ip.set(request.META.get("REMOTE_ADDR") or None)
        try:
            response = self.get_response(request)
        finally:
            correlation_id.reset(id_token)
            client_ip.reset(ip_token)
        response["X-Correlation-Id"] = str(value)
        return response
