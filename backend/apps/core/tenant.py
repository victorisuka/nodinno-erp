"""Contrôle d'accès des routes clientes (spécifications CORE, workflow 10.6)."""

from uuid import UUID

from django.core.exceptions import ObjectDoesNotExist
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import transaction
from django.utils import timezone
from rest_framework import exceptions
from rest_framework.permissions import IsAuthenticated
from rest_framework.views import APIView

from .context import current, switch_context, tenant_context
from .errors import NotFound, OrganisationSuspended, format_error
from .errors_identity import MfaRequired, PasswordRequired, PermissionRefused
from .models import Membership, Organisation
from .services import audit, mfa, rights

HEADER = "X-Organisation-Id"


def enter_organisation(user, raw_organisation_id) -> Membership:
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
    return membership


class TenantAPIView(APIView):
    """Base de toute route cliente : une transaction et une organisation par requête.

    `required` associe à chaque méthode HTTP sa permission. Une méthode sans déclaration est
    refusée. La valeur None n'exige que l'adhésion (contexte de la personne elle-même).
    """

    permission_classes = [IsAuthenticated]
    required: dict[str, str | None] = {}

    def dispatch(self, request, *args, **kwargs):
        self._denied = None
        with tenant_context():
            response = super().dispatch(request, *args, **kwargs)
            # DRF convertit les exceptions en réponses : sans cela, on validerait l'erreur.
            if response.status_code >= 400:
                transaction.set_rollback(True)
        if self._denied:  # RG-PER-07 : le refus est gardé malgré l'annulation.
            organisation_id, membership, code = self._denied
            with tenant_context(organisation_id=organisation_id, user_id=membership.user_id):
                audit.record("access.denied", membership, after={"permission": code})
        return response

    def initial(self, request, *args, **kwargs):
        super().initial(request, *args, **kwargs)
        if request.user.must_change_password:
            raise PasswordRequired
        membership = enter_organisation(request.user, request.headers.get(HEADER))
        self.rights = rights.for_membership(membership.pk)
        if self.rights.is_admin and not mfa.is_enabled(request.user):  # RG-USR-09
            raise MfaRequired
        method = "GET" if request.method == "HEAD" else request.method
        if method == "OPTIONS":
            raise exceptions.MethodNotAllowed(method)
        code = self.required.get(method, "")
        if code is not None and not self.rights.scope(code):
            self._denied = (current().organisation_id, membership, code or method)
            raise PermissionRefused

    def handle_exception(self, exc):
        if isinstance(exc, ObjectDoesNotExist):
            exc = NotFound()
        elif isinstance(exc, DjangoValidationError):
            exc = exceptions.ValidationError(getattr(exc, "message_dict", exc.messages))
        return format_error(super().handle_exception(exc))
