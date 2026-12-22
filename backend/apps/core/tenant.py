"""Contrôle d'accès des routes clientes (spécifications CORE, workflow 10.6)."""

from dataclasses import dataclass
from uuid import UUID

from django.contrib.auth import logout
from django.core.exceptions import ObjectDoesNotExist
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import transaction
from django.utils import timezone
from rest_framework import exceptions
from rest_framework.permissions import IsAuthenticated
from rest_framework.views import APIView

from .context import current, support_access_id, switch_context, tenant_context
from .errors import NotFound, OrganisationSuspended, format_error
from .errors_identity import (
    EstablishmentInactive,
    MfaRequired,
    ModuleInactive,
    ModuleReadOnly,
    PasswordRequired,
    PermissionRefused,
    Refused,
    SessionExpired,
    SupportReadOnly,
)
from .models import Establishment, Membership, Organisation, SupportAccess
from .services import audit, mfa, modules, parameters, rights, sessions
from .services.legal_entities import VersionConflict
from .services.support import active_for as active_support

HEADER = "X-Organisation-Id"
ESTABLISHMENT_HEADER = "X-Establishment-Id"
REFUSALS = {
    "MODULE_INACTIF": ModuleInactive,
    "MODULE_LECTURE_SEULE": ModuleReadOnly,
    "ETABLISSEMENT_INACTIF": EstablishmentInactive,
}


@dataclass(frozen=True)
class Access:
    """Une adhésion, ou un accès support accordé à un membre de l'équipe Nodinno."""

    membership: Membership | None
    support: SupportAccess | None

    @property
    def key(self) -> str:
        return f"support-{self.support.pk}" if self.support else str(self.membership.pk)


def enter_organisation(user, raw_organisation_id) -> Access:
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
    support = None
    if (
        membership is None
        or (membership.valid_from and membership.valid_from > now)
        or (membership.valid_to and membership.valid_to <= now)
    ):
        membership = None
        if user.is_platform_staff:
            switch_context(organisation_id=organisation_id, user_id=user.pk)
            support = active_support(user.pk)
        if support is None:
            raise NotFound

    switch_context(organisation_id=organisation_id, user_id=user.pk)
    status = Organisation.objects.values_list("status", flat=True).get(pk=organisation_id)
    if status not in (Organisation.Status.ACTIVE, Organisation.Status.SETUP):
        raise OrganisationSuspended
    return Access(membership, support)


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
    # Vrai le temps d'un contrôle dont l'échec se compte (mot de passe, PIN) : le refus garde
    # alors ses écritures. Rien d'autre ne doit avoir été écrit avant.
    keeps_refusal = False

    def dispatch(self, request, *args, **kwargs):
        self._denied = None
        self._support_token = None
        with tenant_context():
            response = super().dispatch(request, *args, **kwargs)
            # DRF convertit les exceptions en réponses : sans cela, on validerait l'erreur.
            if response.status_code >= 400 and not self.keeps_refusal:
                transaction.set_rollback(True)
        if self._denied:  # RG-PER-07 : le refus est gardé malgré l'annulation.
            organisation_id, membership, code = self._denied
            with tenant_context(organisation_id=organisation_id, user_id=request.user.pk):
                target = membership or Organisation.objects.get(pk=organisation_id)
                audit.record("access.denied", target, after={"permission": code})
        if self._support_token is not None:
            support_access_id.reset(self._support_token)
        return response

    def initial(self, request, *args, **kwargs):
        super().initial(request, *args, **kwargs)
        if request.user.must_change_password:
            raise PasswordRequired
        access = enter_organisation(request.user, request.headers.get(HEADER))
        self.check_inactivity(request)
        membership = self.membership = access.membership
        self.support = access.support
        if self.support is not None:
            # Chaque action du technicien porte la mention de l'accès dans l'audit.
            self._support_token = support_access_id.set(self.support.pk)
            self.rights = rights.for_support(self.support)
            if self.support.level == "lecture" and request.method not in ("GET", "HEAD"):
                raise SupportReadOnly
        else:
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

    def check_inactivity(self, request):
        """security.session_timeout_minutes de l'organisation (ou de l'établissement)."""
        previous = getattr(request._request, "previous_activity", None)
        if previous is None:
            return
        establishment = request.headers.get(ESTABLISHMENT_HEADER)
        try:
            establishment_id = UUID(establishment) if establishment else None
        except ValueError:
            establishment_id = None
        if establishment_id and not Establishment.objects.filter(pk=establishment_id).exists():
            establishment_id = None
        minutes = parameters.get("security.session_timeout_minutes", establishment_id)
        if timezone.now().timestamp() - previous > minutes * 60:
            sessions.close_current(request._request)
            logout(request._request)
            raise SessionExpired

    def counted(self, check):
        """Exécute un contrôle dont l'échec doit rester compté malgré le refus."""
        self.keeps_refusal = True
        result = check()
        self.keeps_refusal = False
        return result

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
