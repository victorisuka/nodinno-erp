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
from .errors_identity import (
    EstablishmentInactive,
    MfaRequired,
    ModuleInactive,
    ModuleReadOnly,
    PasswordRequired,
    PermissionRefused,
    Refused,
)
from .models import Establishment, Membership, Organisation
from .services import audit, mfa, modules, rights
from .services.legal_entities import VersionConflict

HEADER = "X-Organisation-Id"
ESTABLISHMENT_HEADER = "X-Establishment-Id"
REFUSALS = {
    "MODULE_INACTIF": ModuleInactive,
    "MODULE_LECTURE_SEULE": ModuleReadOnly,
    "ETABLISSEMENT_INACTIF": EstablishmentInactive,
}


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

    `module` désigne le module métier d'une route d'établissement : l'en-tête
    X-Establishment-Id devient obligatoire et l'état du module est contrôlé (6.5).
    """

    permission_classes = [IsAuthenticated]
    required: dict[str, str | None] = {}
    module: str | None = None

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
        self.membership = membership
        self.rights = rights.for_membership(membership.pk)
        if self.rights.is_admin and not mfa.is_enabled(request.user):  # RG-USR-09
            raise MfaRequired
        method = "GET" if request.method == "HEAD" else request.method
        if method == "OPTIONS":
            raise exceptions.MethodNotAllowed(method)
        code = self.required.get(method, "")
        if self.module is not None:
            self.enter_establishment(membership, code)
        elif code is not None and not self.rights.scope(code):
            self.deny(membership, code or method)

    def deny(self, membership, code):
        self._denied = (current().organisation_id, membership, code)
        raise PermissionRefused

    def enter_establishment(self, membership, code):
        """Périmètre (404), puis module et statut (403), puis permission (workflow 10.6)."""
        if not code:
            self.deny(membership, code or self.request.method)
        try:
            establishment_id = UUID(self.request.headers.get(ESTABLISHMENT_HEADER) or "")
        except ValueError:
            raise NotFound from None
        situation = modules.situation()
        perimeter = self.rights.perimeter()
        if establishment_id not in situation.places or (
            perimeter != rights.EVERYWHERE and establishment_id not in perimeter
        ):
            raise NotFound
        refusal = situation.refusal(code, establishment_id)
        if refusal:
            raise REFUSALS[refusal]
        if not self.rights.has(code, establishment_id):
            self.deny(membership, code)
        self.establishment_id = establishment_id

    def in_perimeter(self, establishment_id, code):
        """Établissement d'une route du CORE : hors périmètre 404, sans le droit 403."""
        perimeter = self.rights.perimeter()
        if perimeter != rights.EVERYWHERE and establishment_id not in perimeter:
            raise NotFound
        if not self.rights.has(code, establishment_id):
            self.deny(self.membership, code)
        return Establishment.objects.get(pk=establishment_id)

    def handle_exception(self, exc):
        if isinstance(exc, ObjectDoesNotExist):
            exc = NotFound()
        elif isinstance(exc, VersionConflict):
            exc = Refused("Modifié entre-temps : rechargez la page.", code="VERSION_DEPASSEE")
        elif isinstance(exc, DjangoValidationError):
            exc = exceptions.ValidationError(getattr(exc, "message_dict", exc.messages))
        return format_error(super().handle_exception(exc))
