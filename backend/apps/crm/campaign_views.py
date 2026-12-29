"""Modèles, campagnes et expéditeurs : /api/v1/crm/… (spécifications du CRM, 7 et 13.2)."""

import json

from django.http import HttpResponse, HttpResponseRedirect
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema, extend_schema_field
from rest_framework import serializers
from rest_framework.parsers import FormParser, MultiPartParser
from rest_framework.permissions import AllowAny
from rest_framework.response import Response

from apps.core.auth_views import BaseAPIView
from apps.core.errors import NotFound
from apps.core.services import files
from apps.core.services.uploads import MAX_BYTES
from apps.socle.services import languages

from .complaint_views import named
from .models import Campaign, Channel, MailImage, MailSender, MailTemplate, Purpose, Survey
from .services import (
    campaigns,
    letters,
    links,
    profiles,
    returns,
    senders,
    templates,
)
from .views import CONFIG, CrmView, asked, headers, valid

JPEG = "image/jpeg"
# La messagerie attend son connecteur ; l'appel ne s'automatise pas.
CHANNELS = [(code, code) for code in campaigns.CHANNELS]


# Contenu.


class MailBlockSerializer(serializers.Serializer):
    kind = serializers.ChoiceField(choices=letters.KINDS)
    text = serializers.CharField(max_length=4000, allow_blank=True)
    url = serializers.CharField(max_length=1000, required=False, allow_blank=True)
    image_id = serializers.UUIDField(required=False, allow_null=True)


class MailContentSerializer(serializers.Serializer):
    subject = serializers.CharField(max_length=150, allow_blank=True)
    blocks = MailBlockSerializer(many=True, max_length=letters.MAX_BLOCKS)
    fallbacks = serializers.DictField(
        child=serializers.CharField(max_length=60, allow_blank=True),
        required=False,
        help_text="Par champ, le texte qui le remplace quand il est vide.",
    )


class MailContentsSerializer(serializers.Serializer):
    """Une version par langue écrite."""

    fr = MailContentSerializer(required=False)
    en = MailContentSerializer(required=False)


# Modèles.


class MailTemplateRowSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    name = serializers.CharField()
    purpose = serializers.ChoiceField(choices=Purpose.choices)
    channel = serializers.ChoiceField(choices=CHANNELS)
    status = serializers.ChoiceField(choices=MailTemplate.Status.choices)
    number = serializers.SerializerMethodField(help_text="Dernière version publiée.")
    published_at = serializers.SerializerMethodField()
    version_id = serializers.SerializerMethodField()

    def _last(self, row):
        if not hasattr(row, "shown_last"):
            row.shown_last = templates.latest(row)
        return row.shown_last

    def get_number(self, row) -> int | None:
        last = self._last(row)
        return last.number if last else None

    def get_published_at(self, row) -> serializers.DateTimeField(allow_null=True):
        last = self._last(row)
        return last.created_at if last else None

    def get_version_id(self, row) -> serializers.UUIDField(allow_null=True):
        last = self._last(row)
        return last.pk if last else None


class MailTemplateSerializer(MailTemplateRowSerializer):
    version = serializers.IntegerField()
    contents = MailContentsSerializer(source="draft")
    published = serializers.SerializerMethodField(help_text="Texte de la dernière version.")

    @extend_schema_field(MailContentsSerializer(allow_null=True))
    def get_published(self, row):
        last = self._last(row)
        return MailContentsSerializer(last.contents).data if last else None


class MailTemplateInput(serializers.Serializer):
    name = serializers.CharField(max_length=80)
    purpose = serializers.ChoiceField(choices=Purpose.choices)
    channel = serializers.ChoiceField(choices=CHANNELS, required=False, default=Channel.EMAIL)
    contents = MailContentsSerializer()


class MailTemplateUpdate(serializers.Serializer):
    version = serializers.IntegerField()
    name = serializers.CharField(max_length=80)
    contents = MailContentsSerializer()


class CampaignVersionInput(serializers.Serializer):
    version = serializers.IntegerField()


@headers
class MailTemplateListView(CrmView):
    required = {"GET": campaigns.VIEW, "POST": templates.MANAGE}

    @extend_schema(responses=MailTemplateRowSerializer(many=True))
    def get(self, request):
        rows = MailTemplate.objects.filter(status=MailTemplate.Status.ACTIVE).order_by("name")
        return Response(MailTemplateRowSerializer(rows, many=True).data)

    @extend_schema(request=MailTemplateInput, responses={201: MailTemplateSerializer})
    def post(self, request):
        row = templates.create(**valid(MailTemplateInput, request))
        return Response(MailTemplateSerializer(row).data, 201)


@headers
class MailTemplateView(CrmView):
    required = {"GET": campaigns.VIEW, "PUT": templates.MANAGE}

    @extend_schema(responses=MailTemplateSerializer)
    def get(self, request, pk):
        return Response(MailTemplateSerializer(MailTemplate.objects.get(pk=pk)).data)

    @extend_schema(request=MailTemplateUpdate, responses=MailTemplateSerializer)
    def put(self, request, pk):
        row = templates.update(pk, **valid(MailTemplateUpdate, request))
        return Response(MailTemplateSerializer(row).data)


@headers
class MailTemplatePublishView(CrmView):
    required = {"POST": templates.MANAGE}

    @extend_schema(request=CampaignVersionInput, responses=MailTemplateSerializer)
    def post(self, request, pk):
        row = templates.publish(pk, user_id=request.user.pk, **valid(CampaignVersionInput, request))
        return Response(MailTemplateSerializer(row).data)


@headers
class MailTemplateArchiveView(CrmView):
    required = {"POST": templates.MANAGE}

    @extend_schema(request=CampaignVersionInput, responses=MailTemplateSerializer)
    def post(self, request, pk):
        row = templates.archive(pk, **valid(CampaignVersionInput, request))
        return Response(MailTemplateSerializer(row).data)


class MailImageInput(serializers.Serializer):
    file = serializers.FileField(max_length=200)


class MailImageSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    name = serializers.CharField()
    size = serializers.IntegerField(help_text="Octets, une fois allégée.")


@headers
class MailImageListView(CrmView):
    required = {"POST": campaigns.CREATE}
    parser_classes = [MultiPartParser]

    @extend_schema(
        request={"multipart/form-data": MailImageInput}, responses={201: MailImageSerializer}
    )
    def post(self, request):
        upload = valid(MailImageInput, request)["file"]
        row = templates.add_image(upload.read(MAX_BYTES + 1), name=upload.name)
        return Response(MailImageSerializer(row).data, 201)


@headers
class MailImageView(CrmView):
    required = {"GET": campaigns.VIEW}

    @extend_schema(responses={(200, JPEG): OpenApiTypes.BINARY})
    def get(self, request, pk):
        image = MailImage.objects.select_related("file").get(pk=pk)
        response = HttpResponse(files.read(image.file), content_type=JPEG)
        response["Cache-Control"] = "private, max-age=86400"
        return response


# Campagnes.


class SmsEstimateSerializer(serializers.Serializer):
    """Ce que coûterait l'envoi, compté personne par personne (7.4, 15.1)."""

    parts = serializers.IntegerField(help_text="SMS facturés, en tout.")
    longest = serializers.IntegerField(help_text="Pour la personne au texte le plus long.")
    culprits = serializers.CharField(help_text="Lettres qui réduisent la limite.")
    example = serializers.CharField(required=False, help_text="Le cas le plus long.")
    price = serializers.CharField(allow_null=True, help_text="Vide : prix inconnu.")
    cost = serializers.CharField(allow_null=True)
    currency = serializers.CharField()


class CampaignAudienceSerializer(serializers.Serializer):
    """Le décompte (7.1)."""

    vises = serializers.IntegerField()
    joignables = serializers.IntegerField()
    avec_accord = serializers.IntegerField()
    sous_plafond = serializers.IntegerField()
    retenus = serializers.IntegerField()
    sms = SmsEstimateSerializer(required=False)


class CampaignRowSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    name = serializers.CharField()
    code = serializers.CharField()
    purpose = serializers.ChoiceField(choices=Purpose.choices)
    channel = serializers.ChoiceField(choices=CHANNELS)
    status = serializers.ChoiceField(choices=Campaign.Status.choices)
    note = serializers.CharField(help_text="Pourquoi elle est revenue ou s'est arrêtée seule.")
    segment = serializers.SerializerMethodField()
    scheduled_at = serializers.DateTimeField(allow_null=True)
    launched_at = serializers.DateTimeField(allow_null=True)
    finished_at = serializers.DateTimeField(allow_null=True)
    reached = serializers.IntegerField(help_text="Messages remis.")
    waiting = serializers.IntegerField(help_text="Messages en file.")

    def get_segment(self, row) -> str:
        return row.segment.name if row.segment_id else ""


class CampaignSerializer(CampaignRowSerializer):
    version = serializers.IntegerField()
    segment_id = serializers.UUIDField(allow_null=True)
    list_id = serializers.UUIDField(allow_null=True)
    list = serializers.SerializerMethodField()
    template_version_id = serializers.UUIDField(allow_null=True)
    contents = MailContentsSerializer()
    offer = serializers.CharField()
    offer_conditions = serializers.CharField()
    offer_until = serializers.DateField(allow_null=True)
    author = serializers.SerializerMethodField()
    approved = serializers.SerializerMethodField()
    approval_over = serializers.SerializerMethodField(help_text="Au-delà, un accord est demandé.")
    in_outage = serializers.SerializerMethodField(help_text="Le serveur d'envoi ne répond pas.")
    language = serializers.SerializerMethodField(help_text="Langue de l'établissement.")

    def get_list(self, row) -> str:
        return row.list.name if row.list_id else ""

    def get_author(self, row) -> str:
        return named(row.author)

    def get_approved(self, row) -> bool:
        return row.approved_rule is not None

    def get_approval_over(self, row) -> int:
        return campaigns.approval_over(row.establishment_id)

    def get_in_outage(self, row) -> bool:
        return row.status == Campaign.Status.RUNNING and row.outage_since is not None

    @extend_schema_field(serializers.ChoiceField(choices=languages.CHOICES))
    def get_language(self, row):
        return languages.code(row.establishment.language)


class CampaignInput(serializers.Serializer):
    name = serializers.CharField(max_length=80)
    purpose = serializers.ChoiceField(choices=Purpose.choices)
    channel = serializers.ChoiceField(choices=CHANNELS, required=False, default=Channel.EMAIL)
    segment_id = serializers.UUIDField(required=False, allow_null=True, default=None)
    list_id = serializers.UUIDField(required=False, allow_null=True, default=None)
    template_version_id = serializers.UUIDField(required=False, allow_null=True, default=None)
    contents = MailContentsSerializer()
    offer = serializers.CharField(max_length=200, required=False, allow_blank=True, default="")
    offer_conditions = serializers.CharField(
        max_length=500, required=False, allow_blank=True, default=""
    )
    offer_until = serializers.DateField(required=False, allow_null=True, default=None)


class CampaignUpdate(CampaignInput):
    version = serializers.IntegerField()


class CampaignFilter(serializers.Serializer):
    status = serializers.ChoiceField(choices=Campaign.Status.choices, required=False, default="")


class CampaignBase(CrmView):
    def own(self, pk):
        rows = Campaign.objects.filter(establishment=self.establishment_id, trigger="")
        if not rows.filter(pk=pk).exists():
            raise NotFound
        return pk

    def shown(self, pk, status=200):
        return Response(CampaignSerializer(campaigns.one(self.establishment_id, pk)).data, status)


@headers
class CampaignListView(CampaignBase):
    required = {"GET": campaigns.VIEW, "POST": campaigns.CREATE}

    @extend_schema(parameters=[CampaignFilter], responses=CampaignRowSerializer(many=True))
    def get(self, request):
        rows = campaigns.listing(self.establishment_id, **asked(CampaignFilter, request))
        return self.paged(request, rows, lambda page: CampaignRowSerializer(page, many=True).data)

    @extend_schema(request=CampaignInput, responses={201: CampaignSerializer})
    def post(self, request):
        row = campaigns.create(self.rights, self.establishment_id, valid(CampaignInput, request))
        return self.shown(row.pk, 201)


class CampaignListChoiceSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    name = serializers.CharField()
    size = serializers.IntegerField()


class CampaignSegmentChoiceSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    name = serializers.CharField()
    size = serializers.IntegerField(allow_null=True)
    lists = CampaignListChoiceSerializer(many=True)


class CampaignTemplateChoiceSerializer(serializers.Serializer):
    version_id = serializers.UUIDField()
    name = serializers.CharField()
    purpose = serializers.ChoiceField(choices=Purpose.choices)
    channel = serializers.ChoiceField(choices=CHANNELS)
    contents = MailContentsSerializer()


class SurveyChoiceSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    name = serializers.CharField()
    variant = serializers.ChoiceField(choices=Survey.Variant.choices)


class CampaignOptionsSerializer(serializers.Serializer):
    segments = CampaignSegmentChoiceSerializer(many=True)
    templates = CampaignTemplateChoiceSerializer(many=True)
    replaceable = serializers.DictField(
        child=serializers.BooleanField(), help_text="Champ → un remplacement est obligatoire."
    )
    language = serializers.ChoiceField(choices=languages.CHOICES)
    sender = serializers.CharField(help_text="Vide : le domaine d'envoi n'est pas vérifié.")
    approval_over = serializers.IntegerField()
    sms_sender = serializers.CharField(help_text="Vide : les SMS ne peuvent pas partir.")
    surveys = SurveyChoiceSerializer(many=True)


@headers
class CampaignOptionsView(CrmView):
    required = {"GET": campaigns.CREATE}

    @extend_schema(responses=CampaignOptionsSerializer)
    def get(self, request):
        found = campaigns.offered(self.rights, self.place)
        return Response(CampaignOptionsSerializer(found).data)


class MailPreviewInput(serializers.Serializer):
    purpose = serializers.ChoiceField(choices=Purpose.choices)
    channel = serializers.ChoiceField(choices=CHANNELS, required=False, default=Channel.EMAIL)
    trigger = serializers.ChoiceField(
        choices=Campaign.Trigger.choices, required=False, allow_blank=True, default=""
    )
    language = serializers.ChoiceField(choices=languages.CHOICES)
    content = MailContentSerializer()
    offer = serializers.CharField(max_length=200, required=False, allow_blank=True, default="")
    offer_conditions = serializers.CharField(
        max_length=500, required=False, allow_blank=True, default=""
    )
    offer_until = serializers.DateField(required=False, allow_null=True, default=None)
    code = serializers.CharField(max_length=20, required=False, allow_blank=True, default="")


class SmsPreviewSerializer(serializers.Serializer):
    text = serializers.CharField()
    characters = serializers.IntegerField()
    parts = serializers.IntegerField(help_text="SMS facturés.")
    limit = serializers.IntegerField(help_text="Caractères par partie.")
    culprits = serializers.CharField(help_text="Lettres hors de l'alphabet de base.")


class MailPreviewSerializer(serializers.Serializer):
    subject = serializers.CharField()
    html = serializers.CharField()
    sms = SmsPreviewSerializer(allow_null=True)


@headers
class MailPreviewView(CrmView):
    """Le message tel qu'il sera lu, avec les mentions ajoutées ; rien n'est gardé."""

    required = {"POST": campaigns.VIEW}

    @extend_schema(request=MailPreviewInput, responses=MailPreviewSerializer)
    def post(self, request):
        found = campaigns.preview(self.place, request.user, **valid(MailPreviewInput, request))
        return Response(MailPreviewSerializer(found).data)


@headers
class CampaignView(CampaignBase):
    required = {"GET": campaigns.VIEW, "PUT": campaigns.CREATE, "DELETE": campaigns.CREATE}

    @extend_schema(responses=CampaignSerializer)
    def get(self, request, pk):
        return self.shown(self.own(pk))

    @extend_schema(request=CampaignUpdate, responses=CampaignSerializer)
    def put(self, request, pk):
        self.own(pk)
        data = valid(CampaignUpdate, request)
        campaigns.update(self.rights, pk, data.pop("version"), data)
        return self.shown(pk)

    @extend_schema(request=CampaignVersionInput, responses={204: None})
    def delete(self, request, pk):
        campaigns.discard(self.own(pk), **valid(CampaignVersionInput, request))
        return Response(status=204)


@headers
class CampaignAudienceView(CampaignBase):
    required = {"GET": campaigns.VIEW}

    @extend_schema(responses=CampaignAudienceSerializer)
    def get(self, request, pk):
        return Response(CampaignAudienceSerializer(campaigns.audience(self.own(pk))).data)


class CampaignSubmitInput(CampaignVersionInput):
    scheduled_at = serializers.DateTimeField(
        required=False, allow_null=True, default=None, help_text="Vide : tout de suite."
    )


class CampaignActionView(CampaignBase):
    """Un geste sur une campagne ; la réponse est la campagne."""

    required = {"POST": campaigns.CREATE}
    act = None
    fields = CampaignVersionInput

    def post(self, request, pk):
        type(self).act(self.own(pk), **valid(self.fields, request))
        return self.shown(pk)


@headers
class CampaignSubmitView(CampaignActionView):
    act, fields = staticmethod(campaigns.submit), CampaignSubmitInput

    @extend_schema(request=CampaignSubmitInput, responses=CampaignSerializer)
    def post(self, request, pk):
        return super().post(request, pk)


@headers
class CampaignReopenView(CampaignActionView):
    act = staticmethod(campaigns.reopen)

    @extend_schema(request=CampaignVersionInput, responses=CampaignSerializer)
    def post(self, request, pk):
        return super().post(request, pk)


@headers
class CampaignPauseView(CampaignActionView):
    act = staticmethod(campaigns.pause)

    @extend_schema(request=CampaignVersionInput, responses=CampaignSerializer)
    def post(self, request, pk):
        return super().post(request, pk)


@headers
class CampaignResumeView(CampaignActionView):
    act = staticmethod(campaigns.resume)

    @extend_schema(request=CampaignVersionInput, responses=CampaignSerializer)
    def post(self, request, pk):
        return super().post(request, pk)


@headers
class CampaignStopView(CampaignActionView):
    act = staticmethod(campaigns.stop)

    @extend_schema(request=CampaignVersionInput, responses=CampaignSerializer)
    def post(self, request, pk):
        return super().post(request, pk)


@headers
class CampaignCopyView(CampaignBase):
    required = {"POST": campaigns.CREATE}

    @extend_schema(request=None, responses={201: CampaignSerializer})
    def post(self, request, pk):
        return self.shown(campaigns.copy(self.rights, self.own(pk)).pk, 201)


class CampaignTestInput(serializers.Serializer):
    language = serializers.ChoiceField(choices=languages.CHOICES)


class CampaignTestSerializer(serializers.Serializer):
    sent_to = serializers.CharField(help_text="Adresse ou numéro du compte.")


@headers
class CampaignTestView(CampaignBase):
    required = {"POST": campaigns.CREATE}

    @extend_schema(
        request=CampaignTestInput,
        responses=CampaignTestSerializer,
    )
    def post(self, request, pk):
        language = valid(CampaignTestInput, request)["language"]
        return Response({"sent_to": campaigns.try_out(self.own(pk), language, request.user)})


class CampaignSkippedSerializer(serializers.Serializer):
    reason = serializers.CharField()
    count = serializers.IntegerField()


class SmsSpentSerializer(serializers.Serializer):
    parts = serializers.IntegerField()
    cost = serializers.CharField(allow_null=True, help_text="Vide : prix inconnu.")
    currency = serializers.CharField()


class CampaignFiguresSerializer(serializers.Serializer):
    sent = serializers.IntegerField()
    delivered = serializers.IntegerField()
    bounced = serializers.IntegerField()
    queued = serializers.IntegerField()
    dropped = serializers.IntegerField()
    skipped = CampaignSkippedSerializer(many=True)
    clicks = serializers.IntegerField()
    complaints = serializers.IntegerField()
    withdrawals = serializers.IntegerField(help_text="Reçus dans les sept jours.")
    bookings = serializers.IntegerField(help_text="Réservations portant le code.")
    sms = SmsSpentSerializer(allow_null=True)


class CampaignReportSerializer(CampaignFiguresSerializer):
    audience = CampaignAudienceSerializer()


@headers
class CampaignReportView(CampaignBase):
    required = {"GET": campaigns.VIEW}

    @extend_schema(responses=CampaignReportSerializer)
    def get(self, request, pk):
        row = campaigns.one(self.establishment_id, self.own(pk))
        if row.launched_at is None:
            raise NotFound
        return Response(CampaignReportSerializer(campaigns.report(row)).data)


class CampaignOfferSerializer(serializers.Serializer):
    name = serializers.CharField()
    code = serializers.CharField()
    establishment = serializers.CharField(source="establishment.name")
    offer = serializers.CharField()
    offer_conditions = serializers.CharField()
    offer_until = serializers.DateField(allow_null=True)


class CampaignCodeFilter(serializers.Serializer):
    code = serializers.CharField(max_length=20)


@headers
class CampaignOfferView(CrmView):
    """Le geste promis, pour qui prend la réservation (RG-CAM-08)."""

    required = {"GET": profiles.SUMMARY}

    @extend_schema(parameters=[CampaignCodeFilter], responses=CampaignOfferSerializer)
    def get(self, request):
        row = campaigns.by_code(asked(CampaignCodeFilter, request)["code"])
        if row is None:
            raise NotFound
        return Response(CampaignOfferSerializer(row).data)


# Expéditeur.


class MailRecordSerializer(serializers.Serializer):
    check = serializers.ChoiceField(choices=senders.CHECKS)
    name = serializers.CharField()
    value = serializers.CharField(help_text="Vide : donné par le prestataire d'envoi.")
    ok = serializers.BooleanField()


class MailSenderSerializer(serializers.Serializer):
    address = serializers.EmailField(allow_blank=True)
    reply_to = serializers.EmailField(allow_blank=True)
    dkim_selector = serializers.CharField()
    checked_at = serializers.DateTimeField(allow_null=True)
    verified_at = serializers.DateTimeField(allow_null=True)
    version = serializers.IntegerField()
    records = serializers.SerializerMethodField()

    @extend_schema_field(MailRecordSerializer(many=True))
    def get_records(self, row):
        rows = senders.records(row) if row.address else []
        return MailRecordSerializer(rows, many=True).data


class MailSenderInput(serializers.Serializer):
    address = serializers.EmailField()
    reply_to = serializers.EmailField(required=False, allow_blank=True, default="")
    dkim_selector = serializers.RegexField(
        r"^[A-Za-z0-9]([A-Za-z0-9-]*[A-Za-z0-9])?$", max_length=63
    )
    version = serializers.IntegerField(min_value=0)


@headers
class MailSenderView(CrmView):
    required = {"GET": CONFIG, "PUT": CONFIG}

    @extend_schema(responses=MailSenderSerializer)
    def get(self, request):
        # Version 0 : rien n'est encore réglé.
        row = senders.of(self.establishment_id) or MailSender(version=0)
        return Response(MailSenderSerializer(row).data)

    @extend_schema(request=MailSenderInput, responses=MailSenderSerializer)
    def put(self, request):
        row = senders.save(self.establishment_id, **valid(MailSenderInput, request))
        return Response(MailSenderSerializer(row).data)


@headers
class MailSenderVerifyView(CrmView):
    required = {"POST": CONFIG}

    @extend_schema(request=None, responses=MailSenderSerializer)
    def post(self, request):
        return Response(MailSenderSerializer(senders.verify(self.establishment_id)).data)


# Sans session : le destinataire et le prestataire.


class OutsideView(BaseAPIView):
    """Appelée par une messagerie ou un prestataire : ni session, ni cookie, ni jeton CSRF."""

    authentication_classes = []
    permission_classes = [AllowAny]


class PublicUnsubscribeView(OutsideView):
    """Désinscription en un clic (RFC 8058). Pas de GET : une messagerie ouvre les liens seule."""

    throttle_scope = "mail"
    parser_classes = [FormParser, MultiPartParser]

    @extend_schema(request=None, responses={204: None})
    def post(self, request, token):
        links.unsubscribe(token)
        return Response(status=204)


class PublicClickView(OutsideView):
    """Suit un bouton, puis mène à son adresse, prise dans la campagne."""

    throttle_scope = "mail"

    @extend_schema(responses={302: None})
    def get(self, request, token, language, rank):
        response = HttpResponseRedirect(links.follow(token, language, rank))
        # L'adresse contient un jeton : le site visité ne doit pas la recevoir.
        response["Referrer-Policy"] = "no-referrer"
        response["Cache-Control"] = "no-store"
        return response


class MessageReturnSerializer(serializers.Serializer):
    id = serializers.CharField(max_length=150, help_text="Identifiant du retour chez lui.")
    ref = serializers.CharField(
        max_length=65,
        required=False,
        allow_blank=True,
        default="",
        help_text="Notre en-tête X-Nodinno-Ref ; vide pour un STOP.",
    )
    kind = serializers.ChoiceField(choices=[*returns.FROM_PROVIDER, returns.STOP])
    at = serializers.DateTimeField()
    from_number = serializers.CharField(
        max_length=30,
        required=False,
        allow_blank=True,
        default="",
        help_text="Numéro international qui répond STOP.",
    )


class MessageReturnsInput(serializers.Serializer):
    events = MessageReturnSerializer(many=True, max_length=500)


class MessagingWebhookView(OutsideView):
    """Retours d'envoi. La signature est lue avant le contenu."""

    throttle_classes = []

    @extend_schema(request=MessageReturnsInput, responses={204: None})
    def post(self, request, adapter):
        body = request.body
        returns.signed(
            adapter,
            body,
            request.headers.get("X-Nodinno-Timestamp", ""),
            request.headers.get("X-Nodinno-Signature", ""),
        )
        try:
            serializer = MessageReturnsInput(data=json.loads(body))
        except ValueError:
            raise serializers.ValidationError("JSON attendu.") from None
        serializer.is_valid(raise_exception=True)
        returns.receive(serializer.validated_data["events"])
        return Response(status=204)
