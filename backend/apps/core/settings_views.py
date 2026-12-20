"""Paramètres, numérotation et notifications (spécifications CORE, 12.2, 12.3 et 12.6)."""

from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import serializers
from rest_framework.response import Response

from .manifest import ESTABLISHMENT_LEVEL, ORGANISATION_LEVEL
from .models import Notification
from .pagination import DefaultPagination
from .services import notifications, parameters, sequences
from .tenant import HEADER, TenantAPIView

header = extend_schema(
    parameters=[OpenApiParameter(HEADER, str, OpenApiParameter.HEADER, required=True)]
)


class SettingSerializer(serializers.Serializer):
    key = serializers.CharField()
    module = serializers.CharField()
    label = serializers.CharField()
    type = serializers.CharField()
    default = serializers.JSONField(allow_null=True)
    minimum = serializers.IntegerField(allow_null=True)
    maximum = serializers.IntegerField(allow_null=True)
    choices = serializers.ListField(child=serializers.CharField())
    stricter = serializers.CharField(allow_null=True)
    levels = serializers.ListField(child=serializers.CharField())
    value = serializers.JSONField(allow_null=True)
    origin = serializers.CharField()
    own = serializers.JSONField(allow_null=True)
    locked = serializers.BooleanField()
    locked_above = serializers.BooleanField()


class SettingsInput(serializers.Serializer):
    values = serializers.DictField(child=serializers.JSONField(allow_null=True), required=False)
    locks = serializers.DictField(child=serializers.BooleanField(), required=False)


class SequenceSerializer(serializers.Serializer):
    document_type = serializers.CharField()
    label = serializers.CharField()
    fiscal = serializers.BooleanField()
    period = serializers.CharField()
    pattern = serializers.CharField()
    padding = serializers.IntegerField()
    last_number = serializers.IntegerField()
    next = serializers.CharField()


class SequenceInput(serializers.Serializer):
    document_type = serializers.CharField()
    pattern = serializers.CharField(max_length=60)
    padding = serializers.IntegerField(min_value=1, max_value=12)


class NotificationSerializer(serializers.ModelSerializer):
    class Meta:
        model = Notification
        fields = ["id", "kind", "params", "read_at", "created_at"]


class NotificationPageSerializer(serializers.Serializer):
    count = serializers.IntegerField()
    next = serializers.CharField(allow_null=True)
    previous = serializers.CharField(allow_null=True)
    unread = serializers.IntegerField()
    results = NotificationSerializer(many=True)


class ReadInput(serializers.Serializer):
    ids = serializers.ListField(child=serializers.UUIDField(), required=False)


def valid(serializer_class, request):
    serializer = serializer_class(data=request.data)
    serializer.is_valid(raise_exception=True)
    return serializer.validated_data


@header
class OrganisationSettingsView(TenantAPIView):
    required = {"GET": "organisation_setting.view", "PATCH": "organisation_setting.edit"}

    @extend_schema(responses=SettingSerializer(many=True))
    def get(self, request):
        return Response(SettingSerializer(parameters.listing(ORGANISATION_LEVEL), many=True).data)

    @extend_schema(request=SettingsInput, responses=SettingSerializer(many=True))
    def patch(self, request):
        parameters.update(ORGANISATION_LEVEL, **valid(SettingsInput, request))
        return Response(SettingSerializer(parameters.listing(ORGANISATION_LEVEL), many=True).data)


@header
class EstablishmentSettingsView(TenantAPIView):
    required = {"GET": "setting.view", "PATCH": "setting.edit"}

    @extend_schema(responses=SettingSerializer(many=True))
    def get(self, request, pk):
        establishment = self.in_perimeter(pk, "setting.view")
        rows = parameters.listing(ESTABLISHMENT_LEVEL, establishment)
        return Response(SettingSerializer(rows, many=True).data)

    @extend_schema(request=SettingsInput, responses=SettingSerializer(many=True))
    def patch(self, request, pk):
        establishment = self.in_perimeter(pk, "setting.edit")
        parameters.update(
            ESTABLISHMENT_LEVEL, establishment=establishment, **valid(SettingsInput, request)
        )
        rows = parameters.listing(ESTABLISHMENT_LEVEL, establishment)
        return Response(SettingSerializer(rows, many=True).data)


@header
class SequencesView(TenantAPIView):
    required = {"GET": "sequence.view", "PATCH": "sequence.edit"}

    @extend_schema(responses=SequenceSerializer(many=True))
    def get(self, request, pk):
        establishment = self.in_perimeter(pk, "sequence.view")
        return Response(SequenceSerializer(sequences.listing(establishment), many=True).data)

    @extend_schema(request=SequenceInput, responses=SequenceSerializer(many=True))
    def patch(self, request, pk):
        establishment = self.in_perimeter(pk, "sequence.edit")
        data = valid(SequenceInput, request)
        sequences.update(
            establishment, data["document_type"], pattern=data["pattern"], padding=data["padding"]
        )
        return Response(SequenceSerializer(sequences.listing(establishment), many=True).data)


@header
class NotificationListView(TenantAPIView):
    """Notifications de la personne dans l'organisation du contexte."""

    required = {"GET": None}

    @extend_schema(parameters=[OpenApiParameter("page", int)], responses=NotificationPageSerializer)
    def get(self, request):
        # Un technicien en accès support n'a pas de notifications dans l'organisation.
        queryset = Notification.objects.filter(
            membership_id=self.membership.pk if self.membership else None
        )
        paginator = DefaultPagination()
        page = paginator.paginate_queryset(
            queryset.order_by("-created_at", "id"), request, view=self
        )
        response = paginator.get_paginated_response(NotificationSerializer(page, many=True).data)
        response.data["unread"] = queryset.filter(read_at=None).count()
        return response


@header
class NotificationReadView(TenantAPIView):
    required = {"POST": None}

    @extend_schema(request=ReadInput, responses={204: None})
    def post(self, request):
        ids = valid(ReadInput, request).get("ids")
        if self.membership:
            notifications.mark_read(self.membership.pk, ids)
        return Response(status=204)
