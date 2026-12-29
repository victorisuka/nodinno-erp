"""Accords de contact : /api/v1/crm/… (spécifications du CRM, 13.2 ; lot CRM-L1)."""

from django.http import HttpResponse
from django.utils.translation import get_language
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema, extend_schema_field
from rest_framework import serializers
from rest_framework.parsers import MultiPartParser
from rest_framework.response import Response

from apps.core.auth_views import PublicAPIView
from apps.core.models import Establishment, User
from apps.core.pagination import DefaultPagination
from apps.core.services import audit, files
from apps.core.services.uploads import MAX_BYTES
from apps.core.tenant import ESTABLISHMENT_HEADER, HEADER, TenantAPIView
from apps.socle.models import Customer, CustomerContact
from apps.socle.services import customers as customer_files
from apps.socle.services import languages

from .models import (
    ANSWERS,
    Channel,
    ConsentEvent,
    ConsentText,
    Decision,
    Method,
    Purpose,
    Suppression,
)
from .services import consents, contacts, imports, links, texts

headers = extend_schema(
    parameters=[
        OpenApiParameter(HEADER, str, OpenApiParameter.HEADER, required=True),
        OpenApiParameter(ESTABLISHMENT_HEADER, str, OpenApiParameter.HEADER, required=True),
    ]
)
VIEW, CREATE, CONFIG = "contact_consent.view", "contact_consent.create", "crm_config.manage"


def valid(serializer_class, request) -> dict:
    serializer = serializer_class(data=request.data)
    serializer.is_valid(raise_exception=True)
    return dict(serializer.validated_data)


def asked(serializer_class, request) -> dict:
    serializer = serializer_class(data=request.query_params)
    serializer.is_valid(raise_exception=True)
    return dict(serializer.validated_data)


class CrmView(TenantAPIView):
    module = "crm"

    @property
    def place(self) -> Establishment:
        return Establishment.objects.get(pk=self.establishment_id)

    def paged(self, request, rows, show):
        paginator = DefaultPagination()
        page = paginator.paginate_queryset(rows, request, view=self)
        return paginator.get_paginated_response(show(page))


# Accords d'un client.


class ConsentLineSerializer(serializers.Serializer):
    channel = serializers.ChoiceField(choices=Channel.choices)
    purpose = serializers.ChoiceField(choices=Purpose.choices)
    state = serializers.ChoiceField(choices=consents.STATES)
    since = serializers.DateTimeField(allow_null=True)
    method = serializers.CharField()


class ContactConsentsSerializer(serializers.Serializer):
    contact_id = serializers.UUIDField()
    value = serializers.CharField()
    lines = ConsentLineSerializer(many=True)


class ConsentOverviewSerializer(serializers.Serializer):
    contacts = ContactConsentsSerializer(many=True)
    to_ask = serializers.BooleanField(help_text="Aucune réponse connue : la question se pose.")


class ConsentVisitFilter(serializers.Serializer):
    source_module = serializers.CharField(max_length=30, required=False, default="")
    source_ref = serializers.CharField(max_length=100, required=False, default="")


class ConsentAnswerInput(serializers.Serializer):
    contact_id = serializers.UUIDField()
    text_id = serializers.UUIDField()
    channel = serializers.ChoiceField(choices=Channel.choices)
    decision = serializers.ChoiceField(choices=ANSWERS)


class ConsentRecordInput(serializers.Serializer):
    method = serializers.ChoiceField(choices=[Method.TABLET, Method.PAPER, Method.PHONE])
    paper_id = serializers.UUIDField(required=False, allow_null=True)
    answers = ConsentAnswerInput(many=True, allow_empty=False, max_length=60)


@headers
class CustomerConsentView(CrmView):
    required = {"GET": VIEW, "POST": CREATE}

    def shown(self, customer, visit):
        place = self.place
        known = consents.overview(customer, place)
        if self.support is not None:  # Le support ne lit pas les contacts (15.3).
            for row in known:
                row["value"] = contacts.masked(row["value"])
        return Response(
            ConsentOverviewSerializer(
                {
                    "contacts": known,
                    "to_ask": consents.to_ask(customer, place, **visit),
                }
            ).data
        )

    @extend_schema(parameters=[ConsentVisitFilter], responses=ConsentOverviewSerializer)
    def get(self, request, pk):
        return self.shown(customer_files.resolve(pk), asked(ConsentVisitFilter, request))

    @extend_schema(request=ConsentRecordInput, responses=ConsentOverviewSerializer)
    def post(self, request, pk):
        customer = customer_files.resolve(pk)
        consents.record(
            customer.pk,
            establishment_id=self.establishment_id,
            user_id=request.user.pk,
            **valid(ConsentRecordInput, request),
        )
        return self.shown(customer, {})


class ConsentChoiceSerializer(serializers.Serializer):
    contact_id = serializers.UUIDField()
    value = serializers.CharField()
    channel = serializers.ChoiceField(choices=Channel.choices)
    state = serializers.ChoiceField(choices=consents.STATES)


class ConsentQuestionSerializer(serializers.Serializer):
    purpose = serializers.ChoiceField(choices=Purpose.choices)
    text_id = serializers.UUIDField()
    language = serializers.CharField()
    body = serializers.CharField()
    choices = ConsentChoiceSerializer(many=True)


class ConsentQuestionFilter(serializers.Serializer):
    language = serializers.ChoiceField(choices=languages.CHOICES, required=False)


@headers
class ConsentQuestionView(CrmView):
    """Ce qu'on montre au client, sur la tablette ou à voix haute."""

    required = {"GET": CREATE}

    @extend_schema(
        parameters=[ConsentQuestionFilter], responses=ConsentQuestionSerializer(many=True)
    )
    def get(self, request, pk):
        customer, place = contacts.reachable(pk), self.place
        language = asked(ConsentQuestionFilter, request).get("language") or languages.of(
            customer, place
        )
        rows = consents.questions(customer, place, language)
        return Response(ConsentQuestionSerializer(rows, many=True).data)


class ConsentTargetInput(serializers.Serializer):
    contact_id = serializers.UUIDField()
    channel = serializers.ChoiceField(choices=Channel.choices)
    purpose = serializers.ChoiceField(choices=Purpose.choices)


class ConsentWithdrawInput(serializers.Serializer):
    """Sans ligne citée, tout est retiré."""

    targets = ConsentTargetInput(many=True, required=False, max_length=60)


@headers
class ConsentWithdrawView(CrmView):
    required = {"POST": CREATE}

    @extend_schema(request=ConsentWithdrawInput, responses={204: None})
    def post(self, request, pk):
        customer = customer_files.resolve(pk)
        targets = valid(ConsentWithdrawInput, request).get("targets")
        consents.withdraw(
            customer.pk,
            establishment_id=self.establishment_id,
            method=Method.DESK,
            user_id=request.user.pk,
            targets=[(t["contact_id"], t["channel"], t["purpose"]) for t in targets]
            if targets
            else None,
        )
        return Response(status=204)


class ConsentVisitInput(serializers.Serializer):
    source_module = serializers.CharField(max_length=30)
    source_ref = serializers.CharField(max_length=100)


@headers
class ConsentPassView(CrmView):
    required = {"POST": CREATE}

    @extend_schema(request=ConsentVisitInput, responses={204: None})
    def post(self, request, pk):
        consents.skip(pk, user_id=request.user.pk, **valid(ConsentVisitInput, request))
        return Response(status=204)


class PreferenceLinkSentSerializer(serializers.Serializer):
    email = serializers.CharField()


@headers
class PreferenceLinkView(CrmView):
    required = {"POST": CREATE}

    @extend_schema(request=None, responses=PreferenceLinkSentSerializer)
    def post(self, request, pk):
        email = links.send(pk, establishment_id=self.establishment_id)
        return Response(PreferenceLinkSentSerializer({"email": email}).data)


class ConsentPaperInput(serializers.Serializer):
    file = serializers.FileField()


class ConsentPaperSerializer(serializers.Serializer):
    id = serializers.UUIDField()


@headers
class ConsentPaperView(CrmView):
    required = {"POST": CREATE}
    parser_classes = [MultiPartParser]

    @extend_schema(
        request={"multipart/form-data": ConsentPaperInput}, responses={201: ConsentPaperSerializer}
    )
    def post(self, request, pk):
        customer = customer_files.resolve(pk)
        content = valid(ConsentPaperInput, request)["file"].read(MAX_BYTES + 1)
        paper = consents.add_paper(customer.pk, content, user_id=request.user.pk)
        return Response(ConsentPaperSerializer(paper).data, status=201)


# Journal et liste d'opposition.


def values_of(hashes, customer_ids) -> dict:
    """{empreinte: contact} pour ceux que ces clients portent encore."""
    rows = CustomerContact.objects.filter(customer_id__in=customer_ids).values_list(
        "value", flat=True
    )
    known = {contacts.digest(value): value for value in rows}
    return {hashed: known[hashed] for hashed in hashes if hashed in known}


class ConsentJournalSerializer(serializers.ModelSerializer):
    customer_id = serializers.SerializerMethodField()
    customer_name = serializers.SerializerMethodField()
    contact = serializers.SerializerMethodField(help_text="Vide : le client ne le porte plus.")
    text_version = serializers.IntegerField(source="text.version", default=None)
    text_language = serializers.CharField(source="text.language", default="")
    text_body = serializers.CharField(source="text.body", default="")
    establishment_name = serializers.CharField(source="establishment.name", default="")
    collected_by = serializers.SerializerMethodField()
    has_paper = serializers.SerializerMethodField()

    class Meta:
        model = ConsentEvent
        fields = [
            "id",
            "customer_id",
            "customer_name",
            "contact",
            "channel",
            "purpose",
            "decision",
            "method",
            "note",
            "occurred_at",
            "text_version",
            "text_language",
            "text_body",
            "establishment_name",
            "collected_by",
            "has_paper",
        ]

    def _holder(self, row) -> Customer:
        return self.context["holders"][row.customer_id]

    @extend_schema_field(OpenApiTypes.UUID)
    def get_customer_id(self, row):
        return str(self._holder(row).pk)

    def get_customer_name(self, row) -> str:
        return self._holder(row).display_name

    def get_contact(self, row) -> str:
        return self.context["contacts"].get(row.contact_hash, "")

    def get_collected_by(self, row) -> str:
        return self.context["people"].get(row.collected_by_id, "")

    def get_has_paper(self, row) -> bool:
        return row.paper_id is not None


def journal(rows) -> list[dict]:
    rows = list(rows)
    # Une ligne écrite avant une fusion se lit sous la fiche conservée.
    holders = {pk: customer_files.resolve(pk) for pk in {row.customer_id for row in rows}}
    people = User.objects.filter(pk__in={row.collected_by_id for row in rows} - {None})
    context = {
        "holders": holders,
        "contacts": values_of(
            {row.contact_hash for row in rows}, {holder.pk for holder in holders.values()}
        ),
        "people": {user.pk: f"{user.first_name} {user.last_name}".strip() for user in people},
    }
    return ConsentJournalSerializer(rows, many=True, context=context).data


class JournalFilter(serializers.Serializer):
    customer = serializers.UUIDField(required=False)
    q = serializers.CharField(required=False, max_length=100, help_text="Nom du client.")
    channel = serializers.ChoiceField(choices=Channel.choices, required=False)
    purpose = serializers.ChoiceField(choices=Purpose.choices, required=False)
    decision = serializers.ChoiceField(choices=Decision.choices, required=False)
    method = serializers.ChoiceField(choices=Method.choices, required=False)


@headers
class JournalView(CrmView):
    """Décisions données à la société de l'hôtel, les plus récentes en tête."""

    required = {"GET": VIEW}

    @extend_schema(
        parameters=[JournalFilter, OpenApiParameter("page", int)],
        responses=ConsentJournalSerializer(many=True),
    )
    def get(self, request):
        wanted = asked(JournalFilter, request)
        rows = ConsentEvent.objects.filter(legal_entity_id=self.place.legal_entity_id)
        for field in ("channel", "purpose", "decision", "method"):
            if field in wanted:
                rows = rows.filter(**{field: wanted[field]})
        if "customer" in wanted:
            customer = customer_files.resolve(wanted["customer"])
            rows = rows.filter(customer_id__in=contacts.family(customer))
        if wanted.get("q"):
            found = customer_files.search(wanted["q"], include_archived=True)
            rows = rows.filter(customer__in=found)
        rows = rows.select_related("text", "establishment").order_by("-occurred_at", "-created_at")
        return self.paged(request, rows, journal)


@headers
class JournalPaperView(CrmView):
    """Fiche signée ; chaque lecture est journalisée."""

    required = {"GET": VIEW}

    @extend_schema(responses={(200, "application/octet-stream"): OpenApiTypes.BINARY})
    def get(self, request, pk):
        row = ConsentEvent.objects.select_related("paper__file", "customer").get(
            pk=pk, legal_entity_id=self.place.legal_entity_id, paper__isnull=False
        )
        audit.record("contact_consent.paper_view", row.customer, after={"event": str(row.pk)})
        response = HttpResponse(
            files.read(row.paper.file), content_type=row.paper.file.content_type
        )
        response["Content-Disposition"] = f'inline; filename="{row.paper.file.name}"'
        response["Cache-Control"] = "no-store"
        return response


class SuppressionSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    contact = serializers.CharField(help_text="Vide : seule l'empreinte est gardée.")
    channel = serializers.ChoiceField(choices=Channel.choices)
    purpose = serializers.ChoiceField(choices=Purpose.choices)
    reason = serializers.ChoiceField(choices=Method.choices)
    created_at = serializers.DateTimeField()


class SuppressionFilter(serializers.Serializer):
    contact = serializers.CharField(required=False, max_length=254)


@headers
class SuppressionView(CrmView):
    required = {"GET": VIEW}

    @extend_schema(
        parameters=[SuppressionFilter, OpenApiParameter("page", int)],
        responses=SuppressionSerializer(many=True),
    )
    def get(self, request):
        rows = Suppression.objects.filter(
            lifted_at=None, legal_entity_id=self.place.legal_entity_id
        ).order_by("-created_at", "id")
        contact = asked(SuppressionFilter, request).get("contact", "").strip()
        if contact:
            rows = rows.filter(contact_hash=contacts.digest(contacts.normalised(contact)))
        return self.paged(request, rows, self.show)

    def show(self, rows):
        hashes = {row.contact_hash for row in rows}
        owners = ConsentEvent.objects.filter(contact_hash__in=hashes).values_list(
            "customer_id", flat=True
        )
        holders = {customer_files.resolve(pk).pk for pk in set(owners)}
        known = values_of(hashes, holders)
        shown = [
            {
                "id": row.pk,
                "contact": known.get(row.contact_hash, ""),
                "channel": row.channel,
                "purpose": row.purpose,
                "reason": row.reason,
                "created_at": row.created_at,
            }
            for row in rows
        ]
        return SuppressionSerializer(shown, many=True).data


# Textes d'accord et reprise d'un ancien fichier.


class TextSenderSerializer(serializers.Serializer):
    id = serializers.UUIDField(source="legal_entity_id")
    name = serializers.CharField(source="legal_entity.legal_name")


class ConsentTextSerializer(serializers.ModelSerializer):
    senders = TextSenderSerializer(many=True)
    state = serializers.SerializerMethodField()

    class Meta:
        model = ConsentText
        fields = [
            "id",
            "purpose",
            "language",
            "body",
            "version",
            "published_at",
            "withdrawn_at",
            "revision",
            "senders",
            "state",
        ]

    @extend_schema_field(serializers.ChoiceField(choices=texts.STATES))
    def get_state(self, row):
        if row.published_at is None:
            return "brouillon"
        if row.withdrawn_at:
            return "retire"
        return "presente" if row.pk in self.context["presented"] else "remplace"


class CrmEntitySerializer(serializers.Serializer):
    id = serializers.UUIDField(source="pk")
    name = serializers.CharField(source="legal_name")


class CrmTextsSerializer(serializers.Serializer):
    texts = ConsentTextSerializer(many=True)
    entities = CrmEntitySerializer(many=True, help_text="Sociétés que vous pouvez citer.")


class ConsentTextInput(serializers.Serializer):
    body = serializers.CharField(max_length=2000)
    legal_entity_ids = serializers.ListField(
        child=serializers.UUIDField(), allow_empty=False, max_length=100
    )


class ConsentTextCreateInput(ConsentTextInput):
    purpose = serializers.ChoiceField(choices=Purpose.choices)
    language = serializers.ChoiceField(choices=languages.CHOICES)


class ConsentTextEditInput(ConsentTextInput):
    revision = serializers.IntegerField()


class ConsentTextRevisionInput(serializers.Serializer):
    revision = serializers.IntegerField()


def shown_text(text) -> dict:
    text = ConsentText.objects.prefetch_related("senders__legal_entity").get(pk=text.pk)
    return ConsentTextSerializer(text, context={"presented": presented([text])}).data


def presented(rows) -> set:
    """Textes encore présentés pour au moins une des sociétés qu'ils citent."""
    entities = {sender.legal_entity_id for row in rows for sender in row.senders.all()}
    return {text.pk for entity in entities for text in texts.presented(entity).values()}


@headers
class ConsentTextListView(CrmView):
    required = {"GET": CONFIG, "POST": CONFIG}

    @extend_schema(responses=CrmTextsSerializer)
    def get(self, request):
        rows = list(
            ConsentText.objects.prefetch_related("senders__legal_entity").order_by(
                "purpose", "language", "-version", "-created_at"
            )
        )
        body = {"texts": rows, "entities": texts.entities(self.rights)}
        return Response(CrmTextsSerializer(body, context={"presented": presented(rows)}).data)

    @extend_schema(request=ConsentTextCreateInput, responses={201: ConsentTextSerializer})
    def post(self, request):
        text = texts.create(self.rights, **valid(ConsentTextCreateInput, request))
        return Response(shown_text(text), status=201)


@headers
class ConsentTextView(CrmView):
    required = {"PUT": CONFIG, "DELETE": CONFIG}

    @extend_schema(request=ConsentTextEditInput, responses=ConsentTextSerializer)
    def put(self, request, pk):
        data = valid(ConsentTextEditInput, request)
        text = texts.update(self.rights, pk, expected_revision=data.pop("revision"), **data)
        return Response(shown_text(text))

    @extend_schema(
        parameters=[OpenApiParameter("revision", int, required=True)], responses={204: None}
    )
    def delete(self, request, pk):
        ConsentText.objects.get(pk=pk)
        revision = asked(ConsentTextRevisionInput, request)["revision"]
        texts.remove(self.rights, pk, expected_revision=revision)
        return Response(status=204)


@headers
class ConsentTextPublishView(CrmView):
    required = {"POST": CONFIG}

    @extend_schema(request=ConsentTextRevisionInput, responses=ConsentTextSerializer)
    def post(self, request, pk):
        revision = valid(ConsentTextRevisionInput, request)["revision"]
        text = texts.publish(self.rights, pk, expected_revision=revision, user_id=request.user.pk)
        return Response(shown_text(text))


@headers
class ConsentTextWithdrawView(CrmView):
    required = {"POST": CONFIG}

    @extend_schema(request=ConsentTextRevisionInput, responses=ConsentTextSerializer)
    def post(self, request, pk):
        revision = valid(ConsentTextRevisionInput, request)["revision"]
        return Response(shown_text(texts.withdraw(self.rights, pk, expected_revision=revision)))


class ConsentImportInput(serializers.Serializer):
    file = serializers.FileField()
    confirm = serializers.BooleanField(required=False, default=False)


class ConsentImportLineSerializer(serializers.Serializer):
    line = serializers.IntegerField()
    contact = serializers.CharField()
    status = serializers.ChoiceField(choices=imports.STATUSES)
    message = serializers.CharField()


@headers
class ConsentImportView(CrmView):
    required = {"POST": CONFIG}
    parser_classes = [MultiPartParser]

    @extend_schema(
        request={"multipart/form-data": ConsentImportInput},
        responses=ConsentImportLineSerializer(many=True),
    )
    def post(self, request):
        data = valid(ConsentImportInput, request)
        report = imports.run(
            data["file"].read(imports.MAX_BYTES + 1),
            establishment_id=self.establishment_id,
            user_id=request.user.pk,
            confirm=data["confirm"],
        )
        return Response(ConsentImportLineSerializer(report, many=True).data)


# Centre de préférences, sans session.


class PublicConsentTextSerializer(serializers.Serializer):
    purpose = serializers.ChoiceField(choices=Purpose.choices)
    text_id = serializers.UUIDField()
    body = serializers.CharField()


class PublicConsentLineSerializer(serializers.Serializer):
    channel = serializers.ChoiceField(choices=Channel.choices)
    purpose = serializers.ChoiceField(choices=Purpose.choices)
    state = serializers.ChoiceField(choices=consents.STATES)
    may_accept = serializers.BooleanField()


class PublicConsentContactSerializer(serializers.Serializer):
    contact_id = serializers.UUIDField()
    label = serializers.CharField()
    lines = PublicConsentLineSerializer(many=True)


class PublicPreferencesSerializer(serializers.Serializer):
    hotel = serializers.CharField()
    texts = PublicConsentTextSerializer(many=True)
    contacts = PublicConsentContactSerializer(many=True)


class PublicAcceptInput(serializers.Serializer):
    contact_id = serializers.UUIDField()
    text_id = serializers.UUIDField()
    channel = serializers.ChoiceField(choices=Channel.choices)


class PublicPreferencesInput(serializers.Serializer):
    answers = PublicAcceptInput(many=True, required=False, max_length=60)
    withdrawals = ConsentTargetInput(many=True, required=False, max_length=60)
    everything = serializers.BooleanField(required=False, default=False)


class PublicPreferencesView(PublicAPIView):
    """L'ouvrir ne change rien ; seul un POST donne ou retire un accord (13.2)."""

    @extend_schema(responses=PublicPreferencesSerializer)
    def get(self, request, token):
        view = links.public_view(token, languages.code(get_language()))
        response = Response(PublicPreferencesSerializer(view).data)
        response["Cache-Control"] = "no-store"
        return response

    @extend_schema(request=PublicPreferencesInput, responses={204: None})
    def post(self, request, token):
        links.submit(token, **valid(PublicPreferencesInput, request))
        return Response(status=204)
