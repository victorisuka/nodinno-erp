"""Messages automatiques : /api/v1/crm/automations (spécifications du CRM, 7.5)."""

from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.response import Response

from apps.core.errors import NotFound

from .campaign_views import (
    CHANNELS,
    CampaignFiguresSerializer,
    CampaignSerializer,
    CampaignTestInput,
    CampaignTestSerializer,
    CampaignVersionInput,
    MailContentsSerializer,
)
from .models import Campaign, Channel
from .services import automations, campaigns, templates
from .views import CrmView, headers, valid


class AutomationSerializer(CampaignSerializer):
    trigger = serializers.ChoiceField(choices=Campaign.Trigger.choices)
    number = serializers.SerializerMethodField(help_text="Version de ce message.")
    survey_id = serializers.UUIDField(allow_null=True)
    survey = serializers.SerializerMethodField()
    repeat_days = serializers.IntegerField(allow_null=True)

    def get_number(self, row) -> int:
        return automations.number(row)

    def get_survey(self, row) -> str:
        return row.survey.name if row.survey_id else ""


class AutomationInput(serializers.Serializer):
    name = serializers.CharField(max_length=80)
    trigger = serializers.ChoiceField(choices=Campaign.Trigger.choices)
    channel = serializers.ChoiceField(choices=CHANNELS, required=False, default=Channel.EMAIL)
    survey_id = serializers.UUIDField(required=False, allow_null=True, default=None)
    segment_id = serializers.UUIDField(required=False, allow_null=True, default=None)
    repeat_days = serializers.IntegerField(
        required=False,
        allow_null=True,
        default=None,
        min_value=automations.MIN_REPEAT,
        max_value=automations.MAX_REPEAT,
    )
    template_version_id = serializers.UUIDField(required=False, allow_null=True, default=None)
    contents = MailContentsSerializer()
    offer = serializers.CharField(max_length=200, required=False, allow_blank=True, default="")
    offer_conditions = serializers.CharField(
        max_length=500, required=False, allow_blank=True, default=""
    )
    offer_until = serializers.DateField(required=False, allow_null=True, default=None)


class AutomationUpdate(AutomationInput):
    """Le déclencheur d'un brouillon ne change pas : on en crée un autre."""

    trigger = None
    version = serializers.IntegerField()


class AutomationActivateInput(CampaignVersionInput):
    starts_at = serializers.DateTimeField(
        required=False, allow_null=True, default=None, help_text="Vide : tout de suite."
    )


class AutomationBase(CrmView):
    def own(self, pk):
        rows = Campaign.objects.filter(establishment=self.establishment_id).exclude(trigger="")
        if not rows.filter(pk=pk).exists():
            raise NotFound
        return pk

    def shown(self, pk, status=200):
        row = campaigns.one(self.establishment_id, pk)
        return Response(AutomationSerializer(row).data, status)


@headers
class AutomationListView(AutomationBase):
    required = {"GET": campaigns.VIEW, "POST": templates.MANAGE}

    @extend_schema(responses=AutomationSerializer(many=True))
    def get(self, request):
        """Ceux qui écrivent, ceux qui se préparent et les anciennes versions."""
        rows = campaigns.automatic(self.establishment_id)
        return Response(AutomationSerializer(rows, many=True).data)

    @extend_schema(request=AutomationInput, responses={201: AutomationSerializer})
    def post(self, request):
        row = campaigns.create(self.rights, self.establishment_id, valid(AutomationInput, request))
        return self.shown(row.pk, 201)


@headers
class AutomationView(AutomationBase):
    required = {"GET": campaigns.VIEW, "PUT": templates.MANAGE, "DELETE": templates.MANAGE}

    @extend_schema(responses=AutomationSerializer)
    def get(self, request, pk):
        return self.shown(self.own(pk))

    @extend_schema(request=AutomationUpdate, responses=AutomationSerializer)
    def put(self, request, pk):
        self.own(pk)
        data = valid(AutomationUpdate, request)
        campaigns.update(self.rights, pk, data.pop("version"), data)
        return self.shown(pk)

    @extend_schema(request=CampaignVersionInput, responses={204: None})
    def delete(self, request, pk):
        campaigns.discard(self.own(pk), **valid(CampaignVersionInput, request))
        return Response(status=204)


class AutomationActionView(AutomationBase):
    required = {"POST": templates.MANAGE}
    act = None
    fields = CampaignVersionInput

    def post(self, request, pk):
        type(self).act(self.own(pk), **valid(self.fields, request))
        return self.shown(pk)


@headers
class AutomationActivateView(AutomationActionView):
    act, fields = staticmethod(campaigns.activate), AutomationActivateInput

    @extend_schema(request=AutomationActivateInput, responses=AutomationSerializer)
    def post(self, request, pk):
        return super().post(request, pk)


@headers
class AutomationReopenView(AutomationActionView):
    act = staticmethod(campaigns.reopen)

    @extend_schema(request=CampaignVersionInput, responses=AutomationSerializer)
    def post(self, request, pk):
        return super().post(request, pk)


@headers
class AutomationPauseView(AutomationActionView):
    act = staticmethod(campaigns.pause)

    @extend_schema(request=CampaignVersionInput, responses=AutomationSerializer)
    def post(self, request, pk):
        return super().post(request, pk)


@headers
class AutomationResumeView(AutomationActionView):
    act = staticmethod(campaigns.resume)

    @extend_schema(request=CampaignVersionInput, responses=AutomationSerializer)
    def post(self, request, pk):
        return super().post(request, pk)


@headers
class AutomationStopView(AutomationActionView):
    act = staticmethod(campaigns.stop)

    @extend_schema(request=CampaignVersionInput, responses=AutomationSerializer)
    def post(self, request, pk):
        return super().post(request, pk)


@headers
class AutomationCopyView(AutomationBase):
    """La version suivante, en brouillon ; l'actuelle écrit jusqu'à son activation."""

    required = {"POST": templates.MANAGE}

    @extend_schema(request=None, responses={201: AutomationSerializer})
    def post(self, request, pk):
        return self.shown(campaigns.copy(self.rights, self.own(pk)).pk, 201)


@headers
class AutomationTestView(AutomationBase):
    required = {"POST": templates.MANAGE}

    @extend_schema(request=CampaignTestInput, responses=CampaignTestSerializer)
    def post(self, request, pk):
        language = valid(CampaignTestInput, request)["language"]
        return Response({"sent_to": campaigns.try_out(self.own(pk), language, request.user)})


@headers
class AutomationReportView(AutomationBase):
    required = {"GET": campaigns.VIEW}

    @extend_schema(responses=CampaignFiguresSerializer)
    def get(self, request, pk):
        row = campaigns.one(self.establishment_id, self.own(pk))
        if row.launched_at is None:
            raise NotFound
        return Response(CampaignFiguresSerializer(campaigns.report(row)).data)
