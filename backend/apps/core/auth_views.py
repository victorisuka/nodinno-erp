"""Routes d'authentification et compte personnel (spécifications CORE, 12.2)."""

from django.contrib.auth import login, logout, update_session_auth_hash
from django.middleware.csrf import get_token
from django.utils import timezone
from django.utils.decorators import method_decorator
from django.views.decorators.csrf import csrf_protect
from drf_spectacular.utils import extend_schema, inline_serializer
from rest_framework import serializers
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.views import APIView

from .context import platform_context, tenant_context
from .errors import NotFound, format_error
from .errors_identity import InvalidCode, InvalidCredentials, PasswordRequired
from .models import Membership, Organisation, SupportAccess, User
from .services import accounts, identity, mfa, platform, sessions

MFA_PENDING = "mfa_pending"
MFA_PENDING_SECONDS = 300


class Password(serializers.CharField):
    def __init__(self, **kwargs):
        kwargs.setdefault("max_length", 128)
        kwargs.setdefault("trim_whitespace", False)
        super().__init__(**kwargs)


class LoginSerializer(serializers.Serializer):
    email = serializers.CharField(required=False, allow_blank=True)
    organisation_code = serializers.CharField(required=False, allow_blank=True)
    username = serializers.CharField(required=False, allow_blank=True)
    password = Password()


class LoginResultSerializer(serializers.Serializer):
    status = serializers.ChoiceField(choices=["ok", "mfa_required", "password_change_required"])


class CodeSerializer(serializers.Serializer):
    code = serializers.CharField(max_length=32)


class EmailSerializer(serializers.Serializer):
    email = serializers.CharField(max_length=254)


class ResetSerializer(serializers.Serializer):
    token = serializers.CharField(max_length=128)
    password = Password()


class ChangeSerializer(serializers.Serializer):
    current_password = Password()
    password = Password()


class AcceptSerializer(serializers.Serializer):
    password = Password(required=False, allow_blank=True)
    first_name = serializers.CharField(required=False, allow_blank=True, max_length=150)
    last_name = serializers.CharField(required=False, allow_blank=True, max_length=150)


class InvitationSerializer(serializers.Serializer):
    organisation = serializers.CharField()
    email = serializers.EmailField()
    first_name = serializers.CharField()
    last_name = serializers.CharField()
    needs_password = serializers.BooleanField()


class MembershipSummarySerializer(serializers.Serializer):
    organisation_id = serializers.UUIDField()
    organisation_name = serializers.CharField()
    via_support = serializers.BooleanField(default=False)


class MeSerializer(serializers.Serializer):
    id = serializers.UUIDField(read_only=True)
    email = serializers.EmailField(read_only=True, allow_null=True)
    first_name = serializers.CharField(max_length=150)
    last_name = serializers.CharField(max_length=150)
    language = serializers.ChoiceField(choices=["fr"])
    mfa_enabled = serializers.BooleanField(read_only=True)
    must_change_password = serializers.BooleanField(read_only=True)
    organisations = MembershipSummarySerializer(many=True, read_only=True)
    is_platform_staff = serializers.BooleanField(default=False)
    platform_permissions = serializers.ListField(child=serializers.CharField(), default=list)


class MfaSetupSerializer(serializers.Serializer):
    password = Password(required=False)
    code = serializers.CharField(required=False, max_length=32)


MfaSetupResult = inline_serializer(
    "MfaSetupResult",
    {
        "secret": serializers.CharField(required=False),
        "uri": serializers.CharField(required=False),
        "recovery_codes": serializers.ListField(child=serializers.CharField(), required=False),
    },
)


def valid(serializer_class, request, **kwargs):
    serializer = serializer_class(data=request.data, **kwargs)
    serializer.is_valid(raise_exception=True)
    return serializer.validated_data


class BaseAPIView(APIView):
    def handle_exception(self, exc):
        return format_error(super().handle_exception(exc))


@method_decorator(csrf_protect, name="dispatch")
class PublicAPIView(BaseAPIView):
    """Accessible sans session : CSRF exigé et débit limité par adresse IP."""

    permission_classes = [AllowAny]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "auth"


class PersonalAPIView(BaseAPIView):
    """N'agit que sur la personne connectée ; aucun identifiant d'autrui n'est accepté."""

    permission_classes = [IsAuthenticated]
    allows_provisional_password = False

    def initial(self, request, *args, **kwargs):
        super().initial(request, *args, **kwargs)
        if request.user.must_change_password and not self.allows_provisional_password:
            raise PasswordRequired


def open_session(request, user) -> str:
    login(request, user)
    identity.complete_login(user)
    sessions.track(request, user)
    return "password_change_required" if user.must_change_password else "ok"


class CsrfView(BaseAPIView):
    authentication_classes = []
    permission_classes = [AllowAny]

    @extend_schema(responses={204: None})
    def get(self, request):
        get_token(request)
        return Response(status=204)


class LoginView(PublicAPIView):
    @extend_schema(request=LoginSerializer, responses=LoginResultSerializer)
    def post(self, request):
        data = valid(LoginSerializer, request)
        if data.get("email"):
            found = identity.find_by_email(data["email"])
        else:
            found = identity.find_local(data.get("organisation_code", ""), data.get("username", ""))
        user = identity.authenticate(found, data["password"])
        request.session.pop(MFA_PENDING, None)
        if mfa.is_enabled(user):
            logout(request)
            request.session[MFA_PENDING] = [str(user.pk), timezone.now().timestamp()]
            return Response({"status": "mfa_required"})
        return Response({"status": open_session(request, user)})


class MfaVerifyView(PublicAPIView):
    @extend_schema(request=CodeSerializer, responses=LoginResultSerializer)
    def post(self, request):
        code = valid(CodeSerializer, request)["code"]
        user_id, since = request.session.get(MFA_PENDING, [None, 0])
        if not user_id or timezone.now().timestamp() - since > MFA_PENDING_SECONDS:
            raise InvalidCredentials
        with tenant_context(user_id=user_id):
            user = User.objects.filter(pk=user_id).first()
        if user is None or not user.is_active or identity.is_locked(user):
            raise InvalidCredentials
        if not mfa.verify(user, code):
            identity.register_failure(user)
            raise InvalidCode
        del request.session[MFA_PENDING]
        return Response({"status": open_session(request, user)})


class LogoutView(BaseAPIView):
    permission_classes = [IsAuthenticated]

    @extend_schema(request=None, responses={204: None})
    def post(self, request):
        sessions.close_current(request)
        logout(request)
        return Response(status=204)


class ForgotPasswordView(PublicAPIView):
    @extend_schema(request=EmailSerializer, responses={204: None})
    def post(self, request):
        identity.request_password_reset(valid(EmailSerializer, request)["email"])
        return Response(status=204)


class ResetPasswordView(PublicAPIView):
    @extend_schema(request=ResetSerializer, responses={204: None})
    def post(self, request):
        data = valid(ResetSerializer, request)
        identity.reset_password(data["token"], data["password"])
        return Response(status=204)


class ChangePasswordView(PersonalAPIView):
    allows_provisional_password = True
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "auth"

    @extend_schema(request=ChangeSerializer, responses={204: None})
    def post(self, request):
        data = valid(ChangeSerializer, request)
        identity.change_password(request.user, data["current_password"], data["password"])
        update_session_auth_hash(request, request.user)
        return Response(status=204)


class InvitationView(PublicAPIView):
    @extend_schema(responses=InvitationSerializer)
    def get(self, request, token):
        return Response(accounts.read_invitation(token))

    @extend_schema(request=AcceptSerializer, responses={204: None})
    def post(self, request, token):
        accounts.accept_invitation(token, **valid(AcceptSerializer, request))
        return Response(status=204)


def profile(user) -> dict:
    with tenant_context(user_id=user.pk):
        memberships = Membership.unscoped.filter(status=Membership.Status.ACTIVE)
        organisations = Organisation.objects.filter(
            id__in=[m.organisation_id for m in memberships],
            status__in=[Organisation.Status.ACTIVE, Organisation.Status.SETUP],
        ).order_by("name")
        summaries = [
            {"organisation_id": o.id, "organisation_name": o.name, "via_support": False}
            for o in organisations
        ]
    staff = platform.staff_permissions(user)
    if user.is_platform_staff:
        # Organisations ouvertes par un accès support en cours (spécifications 4.4).
        with platform_context(user.pk):
            granted = SupportAccess.unscoped.filter(
                requested_by=user, status="accordee", ends_at__gt=timezone.now()
            ).values_list("organisation_id", flat=True)
            known = {s["organisation_id"] for s in summaries}
            for organisation in Organisation.objects.filter(id__in=list(granted)).order_by("name"):
                if organisation.id not in known:
                    summaries.append(
                        {
                            "organisation_id": organisation.id,
                            "organisation_name": organisation.name,
                            "via_support": True,
                        }
                    )
    return MeSerializer(
        {
            "id": user.pk,
            "email": user.email,
            "first_name": user.first_name,
            "last_name": user.last_name,
            "language": user.language,
            "mfa_enabled": mfa.is_enabled(user),
            "must_change_password": user.must_change_password,
            "organisations": summaries,
            "is_platform_staff": user.is_platform_staff,
            "platform_permissions": sorted(staff),
        }
    ).data


class MeView(PersonalAPIView):
    allows_provisional_password = True

    @extend_schema(responses=MeSerializer)
    def get(self, request):
        return Response(profile(request.user))

    @extend_schema(request=MeSerializer, responses=MeSerializer)
    def patch(self, request):
        if request.user.must_change_password:
            raise PasswordRequired
        changes = valid(MeSerializer, request, partial=True)
        with tenant_context(user_id=request.user.pk):
            for name, value in changes.items():
                setattr(request.user, name, value)
            request.user.save()
        return Response(profile(request.user))


class MfaView(PersonalAPIView):
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "auth"

    @extend_schema(request=MfaSetupSerializer, responses=MfaSetupResult)
    def post(self, request):
        """Avec le mot de passe : prépare le secret. Avec un code : active."""
        data = valid(MfaSetupSerializer, request)
        if data.get("code"):
            return Response({"recovery_codes": mfa.confirm_setup(request.user, data["code"])})
        identity.authenticate(request.user, data.get("password", ""))
        secret, uri = mfa.start_setup(request.user)
        return Response({"secret": secret, "uri": uri})

    @extend_schema(request=MfaSetupSerializer, responses={204: None})
    def delete(self, request):
        identity.authenticate(request.user, valid(MfaSetupSerializer, request).get("password", ""))
        mfa.disable(request.user)
        return Response(status=204)


class SessionSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    user_agent = serializers.CharField()
    ip_address = serializers.IPAddressField(allow_null=True)
    created_at = serializers.DateTimeField()
    last_seen_at = serializers.DateTimeField()
    current = serializers.BooleanField()


class MySessionsView(PersonalAPIView):
    """E08 : appareils connectés."""

    @extend_schema(responses=SessionSerializer(many=True))
    def get(self, request):
        with tenant_context(user_id=request.user.pk):
            rows = sessions.listing(request.user.pk, request.session.session_key)
        return Response(SessionSerializer(rows, many=True).data)


class MySessionView(PersonalAPIView):
    @extend_schema(responses={204: None})
    def delete(self, request, pk):
        with tenant_context(user_id=request.user.pk):
            if not sessions.revoke(request.user.pk, [pk]):
                raise NotFound
            sessions.announce(request.user.pk)
        if sessions.is_revoked_for(request.user.pk, request.session.session_key):
            logout(request)
        return Response(status=204)
