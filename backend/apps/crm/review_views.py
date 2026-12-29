"""Questionnaires et avis : /api/v1/crm/surveys, survey-responses, reviews (section 9)."""

from django.http import HttpResponse
from django.utils.translation import get_language
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema, extend_schema_field
from rest_framework import serializers
from rest_framework.parsers import MultiPartParser
from rest_framework.response import Response

from apps.core.errors import NotFound
from apps.socle.services import languages

from .models import Complaint, Review, Survey, SurveyResponse
from .services import complaints, reviews, surveys
from .views import CrmView, PublicAPIView, asked, headers, valid

PDF = "application/pdf"


class SurveyThemeSerializer(serializers.Serializer):
    fr = serializers.CharField(max_length=60, allow_blank=True)
    en = serializers.CharField(max_length=60, allow_blank=True)


class SurveySerializer(serializers.Serializer):
    id = serializers.UUIDField()
    name = serializers.CharField()
    variant = serializers.ChoiceField(choices=Survey.Variant.choices)
    themes = SurveyThemeSerializer(many=True)
    review_url = serializers.CharField(help_text="Page d'avis proposée à tous après la réponse.")
    status = serializers.ChoiceField(choices=Survey.Status.choices)
    version = serializers.IntegerField()


class SurveyUpdate(serializers.Serializer):
    name = serializers.CharField(max_length=80)
    themes = SurveyThemeSerializer(many=True, min_length=surveys.THEMES, max_length=surveys.THEMES)
    review_url = serializers.CharField(max_length=500, required=False, allow_blank=True, default="")
    version = serializers.IntegerField()


class SurveyInput(SurveyUpdate):
    version = None
    variant = serializers.ChoiceField(choices=Survey.Variant.choices)


class SurveyVersionInput(serializers.Serializer):
    version = serializers.IntegerField()


class SurveyBase(CrmView):
    def own(self, pk) -> Survey:
        row = Survey.objects.filter(pk=pk, establishment=self.establishment_id).first()
        if row is None:
            raise NotFound
        return row


@headers
class SurveyListView(SurveyBase):
    required = {"GET": surveys.VIEW, "POST": surveys.MANAGE}

    @extend_schema(responses=SurveySerializer(many=True))
    def get(self, request):
        rows = Survey.objects.filter(establishment=self.establishment_id).order_by("-created_at")
        return Response(SurveySerializer(rows, many=True).data)

    @extend_schema(request=SurveyInput, responses={201: SurveySerializer})
    def post(self, request):
        row = surveys.create(self.establishment_id, valid(SurveyInput, request))
        return Response(SurveySerializer(row).data, 201)


@headers
class SurveyView(SurveyBase):
    required = {"GET": surveys.VIEW, "PUT": surveys.MANAGE}

    @extend_schema(responses=SurveySerializer)
    def get(self, request, pk):
        return Response(SurveySerializer(self.own(pk)).data)

    @extend_schema(request=SurveyUpdate, responses=SurveySerializer)
    def put(self, request, pk):
        self.own(pk)
        data = valid(SurveyUpdate, request)
        row = surveys.update(pk, version=data.pop("version"), data=data)
        return Response(SurveySerializer(row).data)


@headers
class SurveyActivateView(SurveyBase):
    required = {"POST": surveys.MANAGE}

    @extend_schema(request=SurveyVersionInput, responses=SurveySerializer)
    def post(self, request, pk):
        row = surveys.activate(self.own(pk).pk, **valid(SurveyVersionInput, request))
        return Response(SurveySerializer(row).data)


@headers
class SurveyArchiveView(SurveyBase):
    """Retire un questionnaire ; un brouillon, qui n'a jamais servi, s'efface."""

    required = {"POST": surveys.MANAGE}

    @extend_schema(request=SurveyVersionInput, responses={204: None})
    def post(self, request, pk):
        surveys.archive(self.own(pk).pk, **valid(SurveyVersionInput, request))
        return Response(status=204)


@headers
class SurveyCopyView(SurveyBase):
    required = {"POST": surveys.MANAGE}

    @extend_schema(request=None, responses={201: SurveySerializer})
    def post(self, request, pk):
        return Response(SurveySerializer(surveys.copy(self.own(pk).pk)).data, 201)


@headers
class SurveyPosterView(SurveyBase):
    """Affiche à imprimer, avec le QR code."""

    required = {"GET": surveys.VIEW}

    @extend_schema(responses={(200, PDF): OpenApiTypes.BINARY})
    def get(self, request, pk):
        name, content = surveys.poster(self.own(pk).pk)
        response = HttpResponse(content, content_type=PDF)
        response["Content-Disposition"] = f'attachment; filename="{name}"'
        return response


class SurveyPeriodFilter(serializers.Serializer):
    months = serializers.IntegerField(min_value=1, max_value=36, required=False, default=12)


class SurveyThemeResultSerializer(serializers.Serializer):
    label = serializers.CharField()
    average = serializers.FloatField(allow_null=True)
    count = serializers.IntegerField()


class SurveyMonthSerializer(serializers.Serializer):
    month = serializers.DateField()
    count = serializers.IntegerField()
    score = serializers.IntegerField(allow_null=True)


class SurveyResultsSerializer(serializers.Serializer):
    count = serializers.IntegerField()
    weak = serializers.BooleanField(help_text="Moins de trente réponses : échantillon faible.")
    score = serializers.IntegerField(
        allow_null=True, help_text="% de notes 9 et 10 moins % de notes 0 à 6."
    )
    promoters = serializers.IntegerField()
    detractors = serializers.IntegerField()
    delivered = serializers.IntegerField(help_text="Questionnaires remis.")
    answered = serializers.IntegerField(help_text="Réponses à ces questionnaires-là.")
    themes = SurveyThemeResultSerializer(many=True)
    months = SurveyMonthSerializer(many=True)


@headers
class SurveyResultsView(SurveyBase):
    required = {"GET": surveys.VIEW}

    @extend_schema(parameters=[SurveyPeriodFilter], responses=SurveyResultsSerializer)
    def get(self, request, pk):
        found = surveys.results(self.own(pk), **asked(SurveyPeriodFilter, request))
        return Response(SurveyResultsSerializer(found).data)


# Réponses.


class OpinionSerializer(serializers.Serializer):
    """Ce qu'une réponse et un avis public ont en commun. Masqués, leurs mots ne sortent plus."""

    id = serializers.UUIDField()
    customer_id = serializers.UUIDField(allow_null=True)
    customer = serializers.SerializerMethodField()
    hidden = serializers.SerializerMethodField()
    hidden_reason = serializers.CharField()
    complaint_id = serializers.UUIDField(allow_null=True)
    complaint = serializers.SerializerMethodField(help_text="Numéro du dossier ouvert.")
    to_propose = serializers.SerializerMethodField(help_text="Une réclamation est proposée.")

    def get_customer(self, row) -> str:
        return row.customer.display_name if row.customer_id else ""

    def get_hidden(self, row) -> bool:
        return row.hidden_at is not None

    def get_complaint(self, row) -> str:
        return row.complaint.number if row.complaint_id else ""

    def _words(self, row, text):
        return "" if row.hidden_at else text


class ResponseThemeSerializer(serializers.Serializer):
    label = serializers.CharField()
    note = serializers.IntegerField(allow_null=True)


class SurveyResponseSerializer(OpinionSerializer):
    created_at = serializers.DateTimeField()
    survey = serializers.CharField(source="survey.name")
    score = serializers.IntegerField()
    themes = serializers.SerializerMethodField()
    comment = serializers.SerializerMethodField()
    signature = serializers.SerializerMethodField()
    by_link = serializers.SerializerMethodField(help_text="Sinon, par le QR code.")

    @extend_schema_field(ResponseThemeSerializer(many=True))
    def get_themes(self, row):
        labels = surveys.labels(row.survey, languages.code(row.survey.establishment.language))
        notes = (row.first, row.second, row.third)
        return [{"label": a, "note": b} for a, b in zip(labels, notes, strict=True)]

    def get_comment(self, row) -> str:
        return self._words(row, row.comment)

    def get_signature(self, row) -> str:
        return self._words(row, row.signature)

    def get_by_link(self, row) -> bool:
        return row.invitation_id is not None

    def get_to_propose(self, row) -> bool:
        return surveys.to_propose(row)


class ResponseFilter(serializers.Serializer):
    survey = serializers.UUIDField(required=False, default=None)
    low = serializers.BooleanField(required=False, default=False)


class HideInput(serializers.Serializer):
    reason = serializers.CharField(max_length=300)


class OpinionComplaintSerializer(serializers.Serializer):
    complaint_id = serializers.UUIDField(source="pk")
    number = serializers.CharField()


@headers
class SurveyResponseListView(CrmView):
    required = {"GET": surveys.VIEW}

    @extend_schema(parameters=[ResponseFilter], responses=SurveyResponseSerializer(many=True))
    def get(self, request):
        wanted = asked(ResponseFilter, request)
        rows = surveys.listing(self.establishment_id, survey_id=wanted["survey"], low=wanted["low"])
        return self.paged(
            request, rows, lambda page: SurveyResponseSerializer(page, many=True).data
        )


class OwnResponseView(CrmView):
    def own(self, pk) -> SurveyResponse:
        row = surveys.listing(self.establishment_id).filter(pk=pk).first()
        if row is None:
            raise NotFound
        return row


@headers
class SurveyResponseHideView(OwnResponseView):
    required = {"POST": surveys.MANAGE}

    @extend_schema(request=HideInput, responses=SurveyResponseSerializer)
    def post(self, request, pk):
        surveys.hide(SurveyResponse, self.own(pk).pk, **valid(HideInput, request))
        return Response(SurveyResponseSerializer(self.own(pk)).data)


@headers
class SurveyResponseComplaintView(OwnResponseView):
    """Le responsable confirme : la note basse devient un dossier (9.4)."""

    required = {"POST": complaints.HANDLE}

    @extend_schema(request=None, responses={201: OpinionComplaintSerializer})
    def post(self, request, pk):
        row = self.own(pk)
        found = surveys.complain(
            SurveyResponse,
            pk,
            establishment_id=self.establishment_id,
            origin=Complaint.Origin.SURVEY,
            body=row.comment,
            place=row.survey.name,
            who=row.signature or "Réponse anonyme",
        )
        return Response(OpinionComplaintSerializer(found).data, 201)


# Avis publics.


class GuestReviewSerializer(OpinionSerializer):
    platform = serializers.CharField()
    published_on = serializers.DateField()
    rating = serializers.FloatField()
    scale = serializers.IntegerField()
    author = serializers.SerializerMethodField()
    body = serializers.SerializerMethodField()
    url = serializers.CharField()
    answer = serializers.CharField()
    answered_on = serializers.DateField(allow_null=True)

    def get_author(self, row) -> str:
        return self._words(row, row.author)

    def get_body(self, row) -> str:
        return self._words(row, row.body)

    def get_to_propose(self, row) -> bool:
        return reviews.negative(row)


class GuestReviewInput(serializers.Serializer):
    platform = serializers.CharField(max_length=40)
    published_on = serializers.DateField()
    rating = serializers.DecimalField(max_digits=3, decimal_places=1, min_value=0, max_value=10)
    scale = serializers.ChoiceField(choices=reviews.SCALES)
    author = serializers.CharField(max_length=100, required=False, allow_blank=True, default="")
    body = serializers.CharField(max_length=4000, required=False, allow_blank=True, default="")
    url = serializers.CharField(max_length=500, required=False, allow_blank=True, default="")
    customer_id = serializers.UUIDField(
        required=False, allow_null=True, default=None, help_text="Seulement si c'est certain."
    )


class ReviewFilter(serializers.Serializer):
    platform = serializers.CharField(required=False, allow_blank=True, default="")
    waiting = serializers.BooleanField(required=False, default=False)


class ReviewAnswerInput(serializers.Serializer):
    body = serializers.CharField(max_length=4000)
    answered_on = serializers.DateField()


class ReviewPlatformSerializer(serializers.Serializer):
    platform = serializers.CharField()
    scale = serializers.IntegerField()
    count = serializers.IntegerField()
    average = serializers.FloatField()


class ReviewImportInput(serializers.Serializer):
    file = serializers.FileField(max_length=200)
    confirm = serializers.BooleanField(required=False, default=False)


class ReviewImportLineSerializer(serializers.Serializer):
    line = serializers.IntegerField()
    platform = serializers.CharField()
    status = serializers.ChoiceField(choices=reviews.STATUSES)
    message = serializers.CharField()


class ReviewBase(CrmView):
    def own(self, pk) -> Review:
        row = reviews.listing(self.establishment_id).filter(pk=pk).first()
        if row is None:
            raise NotFound
        return row


@headers
class ReviewListView(ReviewBase):
    required = {"GET": surveys.VIEW, "POST": surveys.MANAGE}

    @extend_schema(parameters=[ReviewFilter], responses=GuestReviewSerializer(many=True))
    def get(self, request):
        rows = reviews.listing(self.establishment_id, **asked(ReviewFilter, request))
        return self.paged(request, rows, lambda page: GuestReviewSerializer(page, many=True).data)

    @extend_schema(request=GuestReviewInput, responses={201: GuestReviewSerializer})
    def post(self, request):
        row = reviews.create(self.establishment_id, valid(GuestReviewInput, request))
        return Response(GuestReviewSerializer(self.own(row.pk)).data, 201)


@headers
class ReviewSummaryView(ReviewBase):
    required = {"GET": surveys.VIEW}

    @extend_schema(responses=ReviewPlatformSerializer(many=True))
    def get(self, request):
        found = reviews.summary(self.establishment_id)
        return Response(ReviewPlatformSerializer(found, many=True).data)


@headers
class ReviewImportView(ReviewBase):
    required = {"POST": surveys.MANAGE}
    parser_classes = [MultiPartParser]

    @extend_schema(
        request={"multipart/form-data": ReviewImportInput},
        responses=ReviewImportLineSerializer(many=True),
    )
    def post(self, request):
        data = valid(ReviewImportInput, request)
        report = reviews.load(
            self.establishment_id,
            data["file"].read(reviews.MAX_BYTES + 1),
            confirm=data["confirm"],
        )
        return Response(ReviewImportLineSerializer(report, many=True).data)


@headers
class ReviewAnswerView(ReviewBase):
    required = {"POST": surveys.MANAGE}

    @extend_schema(request=ReviewAnswerInput, responses=GuestReviewSerializer)
    def post(self, request, pk):
        reviews.answer(self.own(pk).pk, **valid(ReviewAnswerInput, request))
        return Response(GuestReviewSerializer(self.own(pk)).data)


@headers
class ReviewHideView(ReviewBase):
    required = {"POST": surveys.MANAGE}

    @extend_schema(request=HideInput, responses=GuestReviewSerializer)
    def post(self, request, pk):
        surveys.hide(Review, self.own(pk).pk, **valid(HideInput, request))
        return Response(GuestReviewSerializer(self.own(pk)).data)


@headers
class ReviewComplaintView(ReviewBase):
    required = {"POST": complaints.HANDLE}

    @extend_schema(request=None, responses={201: OpinionComplaintSerializer})
    def post(self, request, pk):
        row = self.own(pk)
        found = surveys.complain(
            Review,
            pk,
            establishment_id=self.establishment_id,
            origin=Complaint.Origin.REVIEW,
            body=row.body,
            place=row.platform,
            who=row.author or "Avis public",
        )
        return Response(OpinionComplaintSerializer(found).data, 201)


# Côté client, sans compte.


class PublicSurveySerializer(serializers.Serializer):
    hotel = serializers.CharField()
    variant = serializers.ChoiceField(choices=Survey.Variant.choices)
    themes = serializers.ListField(child=serializers.CharField())
    personal = serializers.BooleanField(help_text="Faux : le QR code, réponse anonyme.")
    answered = serializers.BooleanField()


class PublicAnswerInput(serializers.Serializer):
    score = serializers.IntegerField(min_value=0, max_value=10)
    notes = serializers.ListField(
        child=serializers.IntegerField(min_value=1, max_value=5, allow_null=True),
        min_length=surveys.THEMES,
        max_length=surveys.THEMES,
    )
    comment = serializers.CharField(max_length=2000, required=False, allow_blank=True, default="")
    signature = serializers.CharField(max_length=150, required=False, allow_blank=True, default="")


class PublicThanksSerializer(serializers.Serializer):
    review_url = serializers.CharField(help_text="La même pour tous, quelle que soit la note.")


class PublicSurveyView(PublicAPIView):
    @extend_schema(responses=PublicSurveySerializer)
    def get(self, request, token):
        found = surveys.public_view(token, languages.code(get_language()))
        response = Response(PublicSurveySerializer(found).data)
        response["Cache-Control"] = "no-store"
        return response

    @extend_schema(request=PublicAnswerInput, responses={201: PublicThanksSerializer})
    def post(self, request, token):
        found = surveys.answer(
            token, language=languages.code(get_language()), **valid(PublicAnswerInput, request)
        )
        return Response(PublicThanksSerializer(found).data, 201)
