"""Établissements, modules et démarrage de l'organisation (spécifications CORE, 12.3 et 12.4)."""

from django.http import HttpResponse
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import serializers
from rest_framework.parsers import MultiPartParser
from rest_framework.response import Response

from . import catalogue, manifest
from .models import Establishment
from .services import establishments, logos, modules
from .services.rights import EVERYWHERE
from .tenant import HEADER, TenantAPIView

header = extend_schema(
    parameters=[OpenApiParameter(HEADER, str, OpenApiParameter.HEADER, required=True)]
)
# Champs qui changent la structure de l'organisation : réservés à qui crée des établissements.
STRUCTURE = {"code", "type", "legal_entity_id", "parent_id"}


class EstablishmentSerializer(serializers.ModelSerializer):
    legal_entity_id = serializers.UUIDField()
    parent_id = serializers.UUIDField(allow_null=True)
    logo_id = serializers.UUIDField(allow_null=True)

    class Meta:
        model = Establishment
        fields = [
            "id",
            "code",
            "name",
            "type",
            "status",
            "legal_entity_id",
            "parent_id",
            "address",
            "phone",
            "email",
            "timezone",
            "language",
            "main_currency",
            "accepted_currencies",
            "cutover_time",
            "logo_id",
            "version",
        ]


class EstablishmentInput(serializers.Serializer):
    code = serializers.CharField(max_length=20)
    name = serializers.CharField(max_length=200)
    type = serializers.ChoiceField(choices=manifest.TYPES)
    legal_entity_id = serializers.UUIDField()
    parent_id = serializers.UUIDField(required=False, allow_null=True)
    address = serializers.CharField(required=False, allow_blank=True)
    phone = serializers.CharField(max_length=30, required=False, allow_blank=True)
    email = serializers.EmailField(required=False, allow_blank=True)
    timezone = serializers.CharField(max_length=64, required=False, allow_blank=True)
    language = serializers.CharField(max_length=10, required=False, allow_blank=True)
    main_currency = serializers.CharField(max_length=3, required=False, allow_blank=True)
    accepted_currencies = serializers.ListField(
        child=serializers.CharField(max_length=3), required=False
    )
    cutover_time = serializers.TimeField(required=False)


class EstablishmentEdit(EstablishmentInput):
    version = serializers.IntegerField()


class EstablishmentCreatedSerializer(EstablishmentSerializer):
    suggested_modules = serializers.ListField(child=serializers.CharField())

    class Meta(EstablishmentSerializer.Meta):
        fields = [*EstablishmentSerializer.Meta.fields, "suggested_modules"]


class BlockersSerializer(serializers.Serializer):
    blockers = serializers.ListField(child=serializers.CharField())


class StepSerializer(serializers.Serializer):
    code = serializers.CharField()
    done = serializers.BooleanField()


class SetupSerializer(serializers.Serializer):
    status = serializers.CharField()
    steps = StepSerializer(many=True)


class ModuleSerializer(serializers.Serializer):
    code = serializers.CharField()
    name = serializers.CharField()
    version = serializers.CharField()
    status = serializers.CharField()
    requires = serializers.ListField(child=serializers.CharField())
    optional = serializers.ListField(child=serializers.CharField())
    types = serializers.ListField(child=serializers.CharField())
    subscribed = serializers.BooleanField()
    starts_on = serializers.DateField(allow_null=True)
    ends_on = serializers.DateField(allow_null=True)


class ModuleStateSerializer(serializers.Serializer):
    code = serializers.CharField()
    state = serializers.CharField()
    subscribed = serializers.BooleanField()
    compatible = serializers.BooleanField()


class ModuleCheckSerializer(ModuleStateSerializer):
    missing = serializers.ListField(child=serializers.CharField())
    dependents = serializers.ListField(child=serializers.CharField())
    blockers = serializers.ListField(child=serializers.CharField())


class ActivateInput(serializers.Serializer):
    with_dependencies = serializers.BooleanField(required=False, default=False)


class ActivatedSerializer(serializers.Serializer):
    activated = serializers.ListField(child=serializers.CharField())


def valid(serializer_class, request, **options):
    serializer = serializer_class(data=request.data, **options)
    serializer.is_valid(raise_exception=True)
    return serializer.validated_data


@header
class SetupStatusView(TenantAPIView):
    required = {"GET": "organisation.view"}

    @extend_schema(responses=SetupSerializer)
    def get(self, request):
        return Response(SetupSerializer(establishments.setup_status()).data)


@header
class EstablishmentListView(TenantAPIView):
    required = {"GET": "establishment.view", "POST": "establishment.create"}

    @extend_schema(
        parameters=[OpenApiParameter("type", str), OpenApiParameter("status", str)],
        responses=EstablishmentSerializer(many=True),
    )
    def get(self, request):
        scope = self.rights.scope("establishment.view")
        queryset = Establishment.objects.order_by("name", "id")
        if scope != EVERYWHERE:
            queryset = queryset.filter(pk__in=scope)
        for name in ("type", "status"):
            if request.query_params.get(name):
                queryset = queryset.filter(**{name: request.query_params[name]})
        return Response(EstablishmentSerializer(queryset, many=True).data)

    @extend_schema(request=EstablishmentInput, responses={201: EstablishmentCreatedSerializer})
    def post(self, request):
        establishment = establishments.create(**valid(EstablishmentInput, request))
        data = {
            **EstablishmentSerializer(establishment).data,
            "suggested_modules": establishments.suggested_modules(establishment),
        }
        return Response(data, status=201)


@header
class EstablishmentDetailView(TenantAPIView):
    required = {
        "GET": "establishment.view",
        "PATCH": "establishment.edit",
        "DELETE": "establishment.create",
    }

    @extend_schema(responses=EstablishmentSerializer)
    def get(self, request, pk):
        return Response(EstablishmentSerializer(self.in_perimeter(pk, "establishment.view")).data)

    @extend_schema(request=EstablishmentEdit, responses=EstablishmentSerializer)
    def patch(self, request, pk):
        current = self.in_perimeter(pk, "establishment.edit")
        changes = valid(EstablishmentEdit, request, partial=True)
        version = changes.pop("version", None)
        structural = {k for k in changes if k in STRUCTURE and changes[k] != getattr(current, k)}
        if structural and self.rights.scope("establishment.create") != EVERYWHERE:
            self.deny(self.membership, "establishment.create")
        # Sans version, la modification est refusée comme une version dépassée.
        establishment = establishments.update(
            pk, expected_version=-1 if version is None else version, **changes
        )
        return Response(EstablishmentSerializer(establishment).data)

    @extend_schema(responses={204: None})
    def delete(self, request, pk):
        establishments.delete(pk)
        return Response(status=204)


class LogoInput(serializers.Serializer):
    file = serializers.FileField()


@header
class EstablishmentLogoView(TenantAPIView):
    """Logo imprimé sur les documents de l'établissement (décision 0044)."""

    required = {
        "GET": "establishment.view",
        "POST": "establishment.edit",
        "DELETE": "establishment.edit",
    }
    parser_classes = [MultiPartParser]

    @extend_schema(responses={(200, "image/png"): OpenApiTypes.BINARY, 204: None})
    def get(self, request, pk):
        content = logos.read(self.in_perimeter(pk, "establishment.view").logo_id)
        if content is None:
            return Response(status=204)  # Pas encore de logo.
        return HttpResponse(content, content_type="image/png")

    @extend_schema(request={"multipart/form-data": LogoInput}, responses=EstablishmentSerializer)
    def post(self, request, pk):
        self.in_perimeter(pk, "establishment.edit")
        upload = valid(LogoInput, request)["file"]
        establishment = logos.save(pk, upload.read(logos.MAX_BYTES + 1))
        return Response(EstablishmentSerializer(establishment).data)

    @extend_schema(responses=EstablishmentSerializer)
    def delete(self, request, pk):
        self.in_perimeter(pk, "establishment.edit")
        return Response(EstablishmentSerializer(logos.remove(pk)).data)


class _Lifecycle(TenantAPIView):
    action_name: str

    @extend_schema(request=None, responses=EstablishmentSerializer)
    def post(self, request, pk):
        self.in_perimeter(pk, self.required["POST"])
        result = getattr(establishments, self.action_name)(pk)
        return Response(EstablishmentSerializer(result).data)


@header
class ActivateEstablishmentView(_Lifecycle):
    required = {"POST": "establishment.edit"}
    action_name = "activate"


@header
class SuspendEstablishmentView(_Lifecycle):
    required = {"POST": "establishment.suspend"}
    action_name = "suspend"


@header
class CloseEstablishmentView(_Lifecycle):
    required = {"POST": "establishment.close"}
    action_name = "close"


@header
class ClosureCheckView(TenantAPIView):
    required = {"GET": "establishment.close"}

    @extend_schema(responses=BlockersSerializer)
    def get(self, request, pk):
        establishment = self.in_perimeter(pk, "establishment.close")
        return Response({"blockers": establishments.closure_blockers(establishment)})


@header
class ModuleCatalogueView(TenantAPIView):
    required = {"GET": "module.view"}

    @extend_schema(responses=ModuleSerializer(many=True))
    def get(self, request):
        from django.utils import timezone

        now = modules.situation()
        rows = []
        for module in catalogue.MODULES.values():
            subscription = now.subscriptions.get(module.code)
            rows.append(
                {
                    "code": module.code,
                    "name": module.name,
                    "version": module.version,
                    "status": module.status,
                    "requires": list(module.requires),
                    "optional": list(module.optional),
                    "types": list(module.types),
                    "subscribed": modules.is_subscribed(subscription, timezone.localdate()),
                    "starts_on": subscription[0] if subscription else None,
                    "ends_on": subscription[1] if subscription else None,
                }
            )
        return Response(ModuleSerializer(rows, many=True).data)


@header
class EstablishmentModulesView(TenantAPIView):
    required = {"GET": "module.view"}

    @extend_schema(responses=ModuleStateSerializer(many=True))
    def get(self, request, pk):
        establishment = self.in_perimeter(pk, "module.view")
        rows = [modules.check(establishment, code) for code in catalogue.MODULES]
        return Response(ModuleStateSerializer(rows, many=True).data)


@header
class ModuleCheckView(TenantAPIView):
    required = {"GET": "module.view"}

    @extend_schema(responses=ModuleCheckSerializer)
    def get(self, request, pk, code):
        establishment = self.in_perimeter(pk, "module.view")
        return Response(ModuleCheckSerializer(modules.check(establishment, code)).data)


@header
class ActivateModuleView(TenantAPIView):
    required = {"POST": "module.activate"}

    @extend_schema(request=ActivateInput, responses=ActivatedSerializer)
    def post(self, request, pk, code):
        self.in_perimeter(pk, "module.activate")
        options = valid(ActivateInput, request)
        activated = modules.activate(pk, code, **options)
        return Response({"activated": activated})


@header
class ReadOnlyModuleView(TenantAPIView):
    required = {"POST": "module.deactivate"}

    @extend_schema(request=None, responses={204: None})
    def post(self, request, pk, code):
        self.in_perimeter(pk, "module.deactivate")
        modules.read_only(pk, code)
        return Response(status=204)


@header
class DeactivateModuleView(TenantAPIView):
    required = {"POST": "module.deactivate"}

    @extend_schema(request=None, responses={204: None})
    def post(self, request, pk, code):
        self.in_perimeter(pk, "module.deactivate")
        modules.deactivate(pk, code)
        return Response(status=204)
