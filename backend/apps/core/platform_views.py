"""Console plateforme : /api/v1/platform/, sans en-tête d'organisation (spécifications 12.7).

Réservée au personnel Nodinno, double authentification obligatoire (RG-USR-09). Pour toute
autre personne, la console n'existe pas : 404.
"""

from django.core.exceptions import ObjectDoesNotExist
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import connection, transaction
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import exceptions, serializers
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from . import catalogue
from .context import platform_context, switch_context, tenant_context
from .errors import NotFound, format_error
from .errors_identity import MfaRequired, PasswordRequired, PermissionRefused
from .models import AuditLog, Organisation, SupportAccess
from .pagination import DefaultPagination
from .services import audit, mfa, platform
from .settings_views import SettingSerializer


class PlatformAPIView(APIView):
    """Base de toute route de la console : une transaction, le contexte plateforme."""

    permission_classes = [IsAuthenticated]
    required: dict[str, str | None] = {}

    def dispatch(self, request, *args, **kwargs):
        self._denied = None
        with tenant_context():
            response = super().dispatch(request, *args, **kwargs)
            if response.status_code >= 400:
                transaction.set_rollback(True)
            else:
                # SET LOCAL survit à un point de sauvegarde : on retire le drapeau soi-même.
                with connection.cursor() as cursor:
                    cursor.execute("SELECT set_config('app.platform', '', true)")
        if self._denied:  # Le refus reste dans l'audit de la plateforme malgré l'annulation.
            with platform_context(request.user.pk):
                audit.record("access.denied", request.user, after={"permission": self._denied})
        return response

    def initial(self, request, *args, **kwargs):
        super().initial(request, *args, **kwargs)
        user = request.user
        if not user.is_platform_staff:
            raise NotFound
        if user.must_change_password:
            raise PasswordRequired
        if not mfa.is_enabled(user):
            raise MfaRequired
        method = "GET" if request.method == "HEAD" else request.method
        if method == "OPTIONS":
            raise exceptions.MethodNotAllowed(method)
        code = self.required.get(method, "")
        if code == "" or (code is not None and code not in platform.staff_permissions(user)):
            self._denied = code or method
            raise PermissionRefused
        # Posé pour la seule transaction de la requête : il disparaît à sa fin.
        switch_context(user_id=user.pk)
        with connection.cursor() as cursor:
            cursor.execute("SELECT set_config('app.platform', 'on', true)")

    def handle_exception(self, exc):
        if isinstance(exc, ObjectDoesNotExist):
            exc = NotFound()
        elif isinstance(exc, DjangoValidationError):
            exc = exceptions.ValidationError(getattr(exc, "message_dict", exc.messages))
        elif isinstance(exc, ValueError):
            exc = exceptions.ValidationError({"detail": [str(exc)]})
        return format_error(super().handle_exception(exc))


def valid(serializer_class, request, **options):
    serializer = serializer_class(data=request.data, **options)
    serializer.is_valid(raise_exception=True)
    return dict(serializer.validated_data)


class OrganisationRowSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    code = serializers.CharField()
    name = serializers.CharField()
    status = serializers.CharField()
    country = serializers.CharField()
    language = serializers.CharField()
    timezone = serializers.CharField()
    base_currency = serializers.CharField()
    contact_name = serializers.CharField()
    contact_email = serializers.EmailField()
    contact_phone = serializers.CharField()
    max_establishments = serializers.IntegerField(allow_null=True)
    max_users = serializers.IntegerField(allow_null=True)
    establishments = serializers.IntegerField()
    users = serializers.IntegerField()
    modules = serializers.ListField(child=serializers.CharField())


class AdminInput(serializers.Serializer):
    email = serializers.EmailField()
    first_name = serializers.CharField(max_length=150)
    last_name = serializers.CharField(max_length=150)


class PlatformOrganisationEdit(serializers.Serializer):
    name = serializers.CharField(max_length=200)
    country = serializers.CharField(max_length=2)
    language = serializers.CharField(max_length=10, required=False)
    timezone = serializers.CharField(max_length=64)
    contact_name = serializers.CharField(max_length=200)
    contact_email = serializers.EmailField()
    contact_phone = serializers.CharField(max_length=30)
    max_establishments = serializers.IntegerField(min_value=1, required=False, allow_null=True)
    max_users = serializers.IntegerField(min_value=1, required=False, allow_null=True)


class OrganisationCreate(PlatformOrganisationEdit):
    code = serializers.CharField(max_length=20)
    base_currency = serializers.CharField(max_length=3)
    admin = AdminInput()
    modules = serializers.ListField(child=serializers.CharField(), required=False)


class SubscriptionSerializer(serializers.Serializer):
    module = serializers.CharField()
    name = serializers.CharField()
    status = serializers.CharField()
    starts_on = serializers.DateField(allow_null=True)
    ends_on = serializers.DateField(allow_null=True)
    subscribed = serializers.BooleanField()


class SubscriptionInput(serializers.Serializer):
    module = serializers.ChoiceField(choices=sorted(catalogue.MODULES))
    starts_on = serializers.DateField()
    ends_on = serializers.DateField(required=False, allow_null=True)


class SupportRequestInput(serializers.Serializer):
    reason = serializers.CharField(max_length=1000)
    level = serializers.ChoiceField(choices=SupportAccess.Level.values)
    duration_hours = serializers.IntegerField(min_value=1, max_value=24, default=4)


class SupportCreatedSerializer(serializers.Serializer):
    id = serializers.UUIDField()


class CatalogueModuleSerializer(serializers.Serializer):
    code = serializers.CharField()
    name = serializers.CharField()
    version = serializers.CharField()
    status = serializers.CharField()
    requires = serializers.ListField(child=serializers.CharField())
    optional = serializers.ListField(child=serializers.CharField())
    types = serializers.ListField(child=serializers.CharField())
    permissions = serializers.ListField(child=serializers.CharField())


class StaffSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    email = serializers.EmailField(allow_null=True)
    first_name = serializers.CharField()
    last_name = serializers.CharField()
    status = serializers.CharField()
    permissions = serializers.ListField(child=serializers.CharField())


class StaffInput(serializers.Serializer):
    email = serializers.EmailField()
    first_name = serializers.CharField(max_length=150)
    last_name = serializers.CharField(max_length=150)
    permissions = serializers.ListField(child=serializers.CharField())


class StaffEdit(serializers.Serializer):
    permissions = serializers.ListField(child=serializers.CharField())


class StaffCreatedSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    provisional_password = serializers.CharField()


class PlatformPermissionSerializer(serializers.Serializer):
    code = serializers.CharField()
    label = serializers.CharField()


class AuditRowSerializer(serializers.ModelSerializer):
    class Meta:
        model = AuditLog
        fields = [
            "id",
            "action",
            "object_type",
            "object_id",
            "actor_id",
            "before",
            "after",
            "support_access_id",
            "created_at",
        ]


class PlatformSettingsInput(serializers.Serializer):
    values = serializers.DictField(child=serializers.JSONField(allow_null=True), required=False)
    locks = serializers.DictField(child=serializers.BooleanField(), required=False)


class PlatformHealthSerializer(serializers.Serializer):
    database = serializers.CharField()
    cache = serializers.CharField()
    organisations = serializers.IntegerField()
    date = serializers.CharField()


class OrganisationListView(PlatformAPIView):
    required = {"GET": "platform_organisation.view", "POST": "platform_organisation.manage"}

    @extend_schema(responses=OrganisationRowSerializer(many=True))
    def get(self, request):
        rows = [platform.organisation_summary(o) for o in Organisation.objects.order_by("name")]
        return Response(OrganisationRowSerializer(rows, many=True).data)

    @extend_schema(request=OrganisationCreate, responses={201: OrganisationRowSerializer})
    def post(self, request):
        data = valid(OrganisationCreate, request)
        organisation = platform.create(
            admin=dict(data.pop("admin")), modules_codes=data.pop("modules", []), **data
        )
        return Response(
            OrganisationRowSerializer(platform.organisation_summary(organisation)).data,
            status=201,
        )


class OrganisationDetailView(PlatformAPIView):
    required = {"GET": "platform_organisation.view", "PATCH": "platform_organisation.manage"}

    @extend_schema(responses=OrganisationRowSerializer)
    def get(self, request, pk):
        organisation = Organisation.objects.get(pk=pk)
        return Response(OrganisationRowSerializer(platform.organisation_summary(organisation)).data)

    @extend_schema(request=PlatformOrganisationEdit, responses=OrganisationRowSerializer)
    def patch(self, request, pk):
        organisation = platform.update(pk, **valid(PlatformOrganisationEdit, request, partial=True))
        return Response(OrganisationRowSerializer(platform.organisation_summary(organisation)).data)


class _StatusView(PlatformAPIView):
    required = {"POST": "platform_organisation.manage"}
    action_name: str

    @extend_schema(request=None, responses=OrganisationRowSerializer)
    def post(self, request, pk):
        organisation = platform.change_status(pk, self.action_name)
        return Response(OrganisationRowSerializer(platform.organisation_summary(organisation)).data)


class SuspendOrganisationView(_StatusView):
    action_name = "suspend"


class ReactivateOrganisationView(_StatusView):
    action_name = "reactivate"


class TerminateOrganisationView(_StatusView):
    action_name = "terminate"


class SubscriptionsView(PlatformAPIView):
    required = {"GET": "platform_organisation.view", "PUT": "platform_subscription.manage"}

    @extend_schema(responses=SubscriptionSerializer(many=True))
    def get(self, request, pk):
        Organisation.objects.get(pk=pk)
        return Response(SubscriptionSerializer(platform.subscriptions(pk), many=True).data)

    @extend_schema(
        request=SubscriptionInput(many=True), responses=SubscriptionSerializer(many=True)
    )
    def put(self, request, pk):
        Organisation.objects.get(pk=pk)
        serializer = SubscriptionInput(data=request.data, many=True)
        serializer.is_valid(raise_exception=True)
        platform.set_subscriptions(pk, [dict(row) for row in serializer.validated_data])
        return Response(SubscriptionSerializer(platform.subscriptions(pk), many=True).data)


class SupportRequestView(PlatformAPIView):
    required = {"POST": "platform_support.request"}

    @extend_schema(request=SupportRequestInput, responses={201: SupportCreatedSerializer})
    def post(self, request, pk):
        Organisation.objects.get(pk=pk)
        access = platform.request_support(pk, **valid(SupportRequestInput, request))
        return Response({"id": access.pk}, status=201)


class CatalogueModulesView(PlatformAPIView):
    required = {"GET": None}

    @extend_schema(responses=CatalogueModuleSerializer(many=True))
    def get(self, request):
        rows = [
            {
                "code": m.code,
                "name": m.name,
                "version": m.version,
                "status": m.status,
                "requires": list(m.requires),
                "optional": list(m.optional),
                "types": list(m.types),
                "permissions": [p.code for p in m.permissions],
            }
            for m in catalogue.MODULES.values()
        ]
        return Response(CatalogueModuleSerializer(rows, many=True).data)


class CataloguePermissionsView(PlatformAPIView):
    required = {"GET": None}

    @extend_schema(responses=PlatformPermissionSerializer(many=True))
    def get(self, request):
        rows = [{"code": c, "label": label} for c, label in catalogue.PLATFORM_PERMISSIONS.items()]
        return Response(PlatformPermissionSerializer(rows, many=True).data)


class StaffListView(PlatformAPIView):
    required = {"GET": "platform_staff.manage", "POST": "platform_staff.manage"}

    @extend_schema(responses=StaffSerializer(many=True))
    def get(self, request):
        return Response(StaffSerializer(platform.staff_rows(), many=True).data)

    @extend_schema(request=StaffInput, responses={201: StaffCreatedSerializer})
    def post(self, request):
        user, password = platform.create_staff(**valid(StaffInput, request))
        return Response({"id": user.pk, "provisional_password": password}, status=201)


class StaffDetailView(PlatformAPIView):
    required = {"PATCH": "platform_staff.manage"}

    @extend_schema(request=StaffEdit, responses=StaffSerializer(many=True))
    def patch(self, request, pk):
        platform.update_staff(pk, **valid(StaffEdit, request))
        return Response(StaffSerializer(platform.staff_rows(), many=True).data)


class DisableUserView(PlatformAPIView):
    required = {"POST": "platform_user.disable"}

    @extend_schema(request=None, responses={204: None})
    def post(self, request, pk):
        platform.disable_user(pk)
        return Response(status=204)


class PlatformSettingsView(PlatformAPIView):
    required = {"GET": None, "PATCH": "platform_setting.manage"}

    @extend_schema(responses=SettingSerializer(many=True))
    def get(self, request):
        return Response(platform.platform_settings())

    @extend_schema(request=PlatformSettingsInput, responses=SettingSerializer(many=True))
    def patch(self, request):
        platform.update_platform_settings(**valid(PlatformSettingsInput, request))
        return Response(platform.platform_settings())


class PlatformAuditView(PlatformAPIView):
    required = {"GET": "platform_audit.view"}

    @extend_schema(
        parameters=[OpenApiParameter("page", int)], responses=AuditRowSerializer(many=True)
    )
    def get(self, request):
        paginator = DefaultPagination()
        page = paginator.paginate_queryset(platform.audit_logs(), request, view=self)
        return paginator.get_paginated_response(AuditRowSerializer(page, many=True).data)


class PlatformHealthView(PlatformAPIView):
    required = {"GET": None}

    @extend_schema(responses=PlatformHealthSerializer)
    def get(self, request):
        return Response(platform.health())
