"""Contrôle d'accès des routes clientes (spécifications CORE, workflow 10.6)."""

from uuid import UUID

from django.db import transaction
from django.utils import timezone
from rest_framework.permissions import IsAuthenticated
from rest_framework.views import APIView

from .context import switch_context, tenant_context
from .errors import NotFound, OrganisationSuspended, format_error
from .errors_identity import PasswordRequired
from .models import Membership, Organisation

HEADER = "X-Organisation-Id"


def enter_organisation(user, raw_organisation_id) -> None:
    """Vérifie l'adhésion puis pose le contexte. Tout échec d'appartenance donne 404."""
    try:
        organisation_id = UUID(raw_organisation_id or "")
    except ValueError:
        raise NotFound from None

    switch_context(user_id=user.pk)
    now = timezone.now()
    membership = Membership.unscoped.filter(
        organisation_id=organisation_id, user_id=user.pk, status=Membership.Status.ACTIVE
    ).first()
    if (
        membership is None
        or (membership.valid_from and membership.valid_from > now)
        or (membership.valid_to and membership.valid_to <= now)
    ):
        raise NotFound

    status = Organisation.objects.values_list("status", flat=True).get(pk=organisation_id)
    if status not in (Organisation.Status.ACTIVE, Organisation.Status.SETUP):
        raise OrganisationSuspended
    switch_context(organisation_id=organisation_id, user_id=user.pk)


class TenantAPIView(APIView):
    """Base de toute route cliente : une transaction et une organisation par requête.

    Les droits (ressource.action) arrivent au lot 3 ; d'ici là, lecture seule uniquement.
    """

    permission_classes = [IsAuthenticated]

    def dispatch(self, request, *args, **kwargs):
        with tenant_context():
            response = super().dispatch(request, *args, **kwargs)
            # DRF convertit les exceptions en réponses : sans cela, on validerait l'erreur.
            if response.status_code >= 400:
                transaction.set_rollback(True)
        return response

    def initial(self, request, *args, **kwargs):
        super().initial(request, *args, **kwargs)
        if request.user.must_change_password:
            raise PasswordRequired
        enter_organisation(request.user, request.headers.get(HEADER))

    def handle_exception(self, exc):
        return format_error(super().handle_exception(exc))
