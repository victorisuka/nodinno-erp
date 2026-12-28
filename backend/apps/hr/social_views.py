"""Profil social et modèles de documents : écran E232, Paramètres RH."""

from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.response import Response

from apps.core.models import LegalEntity

from .config_views import CONFIG
from .models import DocumentTemplate, SocialRule
from .services import hours, social, templates
from .views import HrView, headers, named, valid


class SocialRuleSerializer(serializers.ModelSerializer):
    legal_entity = serializers.SerializerMethodField(help_text="Vide : tout le pays")
    validated_by = serializers.SerializerMethodField()

    class Meta:
        model = SocialRule
        fields = [
            "id",
            "legal_entity",
            "value",
            "valid_from",
            "valid_to",
            "source",
            "validated_by",
            "created_at",
            "withdrawn",
        ]

    def get_legal_entity(self, row) -> str:
        return row.legal_entity.legal_name if row.legal_entity_id else ""

    def get_validated_by(self, row) -> str:
        return named(row.validated_by)


class SocialProposalSerializer(serializers.Serializer):
    value = serializers.IntegerField()
    source = serializers.CharField()


class SocialTopicSerializer(serializers.Serializer):
    code = serializers.ChoiceField(choices=social.CODES)
    theme = serializers.ChoiceField(choices=social.THEMES)
    minimum = serializers.IntegerField()
    maximum = serializers.IntegerField()
    proposal = SocialProposalSerializer(allow_null=True, help_text="Sans effet avant validation")
    rows = SocialRuleSerializer(many=True)


class SocialEntitySerializer(serializers.Serializer):
    id = serializers.UUIDField()
    name = serializers.CharField(source="legal_name")


class SocialProfileSerializer(serializers.Serializer):
    country = serializers.CharField()
    legal_entities = SocialEntitySerializer(many=True)
    rules = SocialTopicSerializer(many=True)


class SocialRuleInput(serializers.Serializer):
    code = serializers.ChoiceField(choices=social.CODES)
    value = serializers.IntegerField(min_value=0)
    valid_from = serializers.DateField()
    source = serializers.CharField(max_length=300)
    legal_entity_id = serializers.UUIDField(required=False, allow_null=True)


def profile(status=200):
    body = {
        "country": social.country(),
        "legal_entities": LegalEntity.objects.order_by("legal_name"),
        "rules": social.listing(),
    }
    return Response(SocialProfileSerializer(body).data, status=status)


@headers
class SocialProfileView(HrView):
    required = {"GET": CONFIG, "POST": CONFIG}

    @extend_schema(responses=SocialProfileSerializer)
    def get(self, request):
        return profile()

    @extend_schema(request=SocialRuleInput, responses={201: SocialProfileSerializer})
    def post(self, request):
        hours.adopt(**valid(SocialRuleInput, request))
        return profile(201)


@headers
class SocialRuleWithdrawView(HrView):
    required = {"POST": CONFIG}

    @extend_schema(request=None, responses=SocialProfileSerializer)
    def post(self, request, pk):
        hours.withdraw(pk)
        return profile()


class HrTemplateSerializer(serializers.Serializer):
    target = serializers.ChoiceField(choices=DocumentTemplate.Target.choices)
    title = serializers.CharField(allow_blank=True)
    body = serializers.CharField(allow_blank=True)
    version = serializers.IntegerField(help_text="0 : pas encore écrit")
    fields_known = serializers.ListField(
        child=serializers.CharField(), help_text="Champs remplaçables, écrits {{champ}}"
    )


class HrTemplateInput(serializers.Serializer):
    target = serializers.ChoiceField(choices=DocumentTemplate.Target.choices)
    title = serializers.CharField(max_length=120)
    body = serializers.CharField(max_length=60_000, trim_whitespace=False)
    version = serializers.IntegerField()


@headers
class HrTemplateListView(HrView):
    required = {"GET": CONFIG, "PUT": CONFIG}

    def shown(self):
        rows = DocumentTemplate.objects.filter(country=social.country())
        written = {row.target: row for row in rows}
        body = []
        for target in DocumentTemplate.Target.values:
            row = written.get(target)
            body.append(
                {
                    "target": target,
                    "title": row.title if row else "",
                    "body": row.body if row else "",
                    "version": row.version if row else 0,
                    "fields_known": templates.fields(target),
                }
            )
        return Response(HrTemplateSerializer(body, many=True).data)

    @extend_schema(responses=HrTemplateSerializer(many=True))
    def get(self, request):
        return self.shown()

    @extend_schema(request=HrTemplateInput, responses=HrTemplateSerializer(many=True))
    def put(self, request):
        data = valid(HrTemplateInput, request)
        templates.save(expected_version=data.pop("version"), **data)
        return self.shown()
