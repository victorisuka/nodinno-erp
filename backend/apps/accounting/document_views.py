"""Pièces reçues et règles d'imputation : /api/v1/accounting/source-documents et /posting-rules.

Une pièce se lit avec le droit dans son établissement ; une règle vaut pour toute la société.
"""

from django.db.models import Count, Q
from drf_spectacular.utils import OpenApiParameter, extend_schema, extend_schema_field
from rest_framework import serializers
from rest_framework.response import Response

from apps.core.pagination import DefaultPagination
from apps.socle.models import PaymentMethod, SalesFamily, Tax
from apps.socle.services import money

from .entry_views import LegalAmount, unit
from .models import FiscalYear, PostingRule, RuleLine, RuleVersion, SourceDocument
from .services import chain, documents, families, ledgers, rules
from .services.kinds import KINDS, NATURES
from .views import AccountingView, VersionInput, headers, names, valid

VIEW, EDIT, PUBLISH = "posting_rule.view", "posting_rule.edit", "posting_rule.publish"
REPLAY, DISCARD = "source_document.replay", "source_document.discard"
Status = SourceDocument.Status


# Pièces.


class SourceDocumentSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    module = serializers.CharField()
    kind = serializers.CharField()
    number = serializers.CharField()
    label = serializers.CharField()
    customer = serializers.SerializerMethodField()
    establishment = serializers.CharField(source="establishment.name")
    day = serializers.DateField()
    amount = serializers.SerializerMethodField()
    currency = serializers.CharField()
    status = serializers.ChoiceField(choices=Status.choices)
    code = serializers.CharField()
    reason = serializers.CharField()
    entry_id = serializers.UUIDField(allow_null=True)
    entry_reference = serializers.SerializerMethodField()
    grouped = serializers.SerializerMethodField()
    late = serializers.SerializerMethodField(
        help_text="Mois fermé : comptée au premier jour ouvert"
    )
    received_at = serializers.DateTimeField(source="created_at")
    version = serializers.IntegerField()

    def get_customer(self, row) -> str:
        return row.event.payload.get("customer_name", "")

    def get_amount(self, row) -> str:
        return str(money.quantize(row.amount, row.currency)) if row.currency else ""

    def get_entry_reference(self, row) -> str:
        return chain.name(row.entry) if row.entry else ""

    def get_grouped(self, row) -> bool:
        return row.group_id is not None

    def get_late(self, row) -> bool:
        return bool(row.entry and row.entry.is_late)


class SourceDocumentPage(serializers.Serializer):
    count = serializers.IntegerField()
    next = serializers.CharField(allow_null=True)
    previous = serializers.CharField(allow_null=True)
    results = SourceDocumentSerializer(many=True)


class SourceDocumentFilters(serializers.Serializer):
    status = serializers.ChoiceField(choices=Status.choices, required=False)
    code = serializers.CharField(required=False)
    entry = serializers.UUIDField(required=False)
    late = serializers.BooleanField(required=False)
    search = serializers.CharField(required=False, allow_blank=True)


class DocumentsView(AccountingView):
    def documents(self):
        """Dossier et pièces des établissements où la personne a le droit demandé."""
        found = ledgers.of(self.establishment_id)
        if found is None:
            return None, SourceDocument.objects.none()
        sites = self.sites(self.required[self.request.method], found.legal_entity_id)
        return found, SourceDocument.objects.filter(ledger=found, establishment_id__in=sites)


@headers
class SourceDocumentListView(DocumentsView):
    required = {"GET": VIEW}

    @extend_schema(
        operation_id="accounting_source_documents_list",
        parameters=[SourceDocumentFilters, OpenApiParameter("page", int)],
        responses=SourceDocumentPage,
    )
    def get(self, request):
        asked = SourceDocumentFilters(data=request.query_params)
        asked.is_valid(raise_exception=True)
        asked = asked.validated_data
        _, rows = self.documents()
        for name in ("status", "code", "entry"):
            if name in asked:
                rows = rows.filter(**{name: asked[name]})
        if asked.get("late"):
            rows = rows.filter(entry__is_late=True)
        if text := asked.get("search", "").strip():
            rows = rows.filter(
                Q(number__icontains=text)
                | Q(label__icontains=text)
                | Q(event__payload__customer_name__icontains=text)
            )
        rows = rows.select_related("establishment", "event", "entry__journal", "entry__year")
        pagination = DefaultPagination()
        page = pagination.paginate_queryset(rows.order_by("-day", "-created_at"), request)
        return pagination.get_paginated_response(SourceDocumentSerializer(page, many=True).data)


class ReasonCountSerializer(serializers.Serializer):
    code = serializers.CharField()
    reason = serializers.CharField()
    count = serializers.IntegerField()


class DocumentControlSerializer(serializers.Serializer):
    """RG-IMA-08 : ce que les modules ont publié, contre ce qui est arrivé."""

    day = serializers.DateField()
    module = serializers.CharField()
    currency = serializers.CharField()
    published = serializers.IntegerField()
    published_total = serializers.SerializerMethodField()
    received = serializers.IntegerField()
    received_total = serializers.SerializerMethodField()

    def _amount(self, row, name) -> str:
        return str(money.quantize(row[name], row["currency"])) if row["currency"] else ""

    def get_published_total(self, row) -> str:
        return self._amount(row, "published_total")

    def get_received_total(self, row) -> str:
        return self._amount(row, "received_total")


class DocumentSummarySerializer(serializers.Serializer):
    active = serializers.BooleanField()
    waiting = serializers.IntegerField()
    booked = serializers.IntegerField()
    anomalies = serializers.IntegerField()
    discarded = serializers.IntegerField()
    late = serializers.IntegerField()
    drafts = serializers.IntegerField(help_text="Règles encore à publier")
    reasons = ReasonCountSerializer(many=True, help_text="Anomalies, par motif")
    control = DocumentControlSerializer(many=True, help_text="Les sept derniers jours")


@headers
class SourceDocumentSummaryView(DocumentsView):
    required = {"GET": VIEW}

    @extend_schema(responses=DocumentSummarySerializer)
    def get(self, request):
        found, rows = self.documents()
        counts = dict(rows.values_list("status").annotate(count=Count("pk")))
        active = found is not None and found.status == "actif"
        sites = self.sites(VIEW, found.legal_entity_id) if found else set()
        data = {
            "active": active,
            "waiting": counts.get(Status.WAITING, 0),
            "booked": counts.get(Status.BOOKED, 0),
            "anomalies": counts.get(Status.ANOMALY, 0),
            "discarded": counts.get(Status.DISCARDED, 0),
            "late": rows.filter(entry__is_late=True).count(),
            "drafts": rules.missing(found),
            "reasons": rows.filter(status=Status.ANOMALY)
            .values("code", "reason")
            .annotate(count=Count("pk"))
            .order_by("-count", "reason")[:20],
            "control": documents.control(found, sites) if active else [],
        }
        return Response(DocumentSummarySerializer(data).data)


class SelectionInput(serializers.Serializer):
    ids = serializers.ListField(
        child=serializers.UUIDField(), required=False, help_text="Absente : toutes les anomalies"
    )


class DocumentDiscard(serializers.Serializer):
    reason = serializers.CharField(max_length=300)


class DocumentDiscardMany(DocumentDiscard):
    ids = serializers.ListField(child=serializers.UUIDField(), min_length=1, max_length=200)


class ReplayReportSerializer(serializers.Serializer):
    replayed = serializers.IntegerField()
    booked = serializers.IntegerField(help_text="Comptées, écartées ou en attente du jour")
    failed = serializers.IntegerField()


class DiscardReportSerializer(serializers.Serializer):
    discarded = serializers.IntegerField()


@headers
class SourceDocumentReplayAllView(DocumentsView):
    required = {"POST": REPLAY}

    @extend_schema(
        operation_id="accounting_source_documents_replay_all",
        request=SelectionInput,
        responses=ReplayReportSerializer,
    )
    def post(self, request):
        found = ledgers.required(self.establishment_id)
        data = valid(SelectionInput, request)
        _, rows = self.documents()
        rows = (
            rows.filter(pk__in=data["ids"]) if "ids" in data else rows.filter(status="en_anomalie")
        )
        return Response(documents.replay(found.pk, rows))


@headers
class SourceDocumentReplayView(DocumentsView):
    required = {"POST": REPLAY}

    @extend_schema(request=None, responses=ReplayReportSerializer)
    def post(self, request, pk):
        _, rows = self.documents()
        row = rows.get(pk=pk)
        return Response(documents.replay(row.ledger_id, rows.filter(pk=pk)))


@headers
class SourceDocumentDiscardAllView(DocumentsView):
    required = {"POST": DISCARD}

    @extend_schema(
        operation_id="accounting_source_documents_discard_all",
        request=DocumentDiscardMany,
        responses=DiscardReportSerializer,
    )
    def post(self, request):
        found = ledgers.required(self.establishment_id)
        data = valid(DocumentDiscardMany, request)
        _, rows = self.documents()
        rows = rows.filter(pk__in=data["ids"])
        return Response({"discarded": documents.discard(found.pk, rows, reason=data["reason"])})


@headers
class SourceDocumentDiscardView(DocumentsView):
    required = {"POST": DISCARD}

    @extend_schema(request=DocumentDiscard, responses=DiscardReportSerializer)
    def post(self, request, pk):
        _, rows = self.documents()
        row = rows.get(pk=pk)
        reason = valid(DocumentDiscard, request)["reason"]
        count = documents.discard(row.ledger_id, rows.filter(pk=pk), reason=reason)
        return Response({"discarded": count})


# Règles.


class RuleLineSerializer(serializers.Serializer):
    side = serializers.ChoiceField(choices=RuleLine.Side.choices)
    source = serializers.ChoiceField(choices=RuleLine.Source.choices)
    account_id = serializers.UUIDField(allow_null=True)
    account_number = serializers.CharField(source="account.number", default="")
    account_label = serializers.CharField(source="account.label", default="")
    wanted = serializers.CharField(help_text="Compte proposé, absent du plan")
    amount = serializers.ChoiceField(choices=RuleLine.Amount.choices)
    department_id = serializers.UUIDField(allow_null=True)
    department = serializers.CharField(source="department.label", default="")
    third_party_id = serializers.UUIDField(allow_null=True)
    third_party = serializers.CharField(source="third_party.name", default="")


class RuleVersionSerializer(serializers.Serializer):
    number = serializers.IntegerField()
    status = serializers.ChoiceField(choices=RuleVersion.Status.choices)
    valid_from = serializers.DateField()
    valid_to = serializers.DateField(allow_null=True)
    edited_by = serializers.SerializerMethodField()
    mine = serializers.SerializerMethodField(help_text="Vous l'avez écrite : un autre la publie")
    published_by = serializers.SerializerMethodField()
    published_at = serializers.DateTimeField(allow_null=True)
    incomplete = serializers.SerializerMethodField(help_text="Une ligne attend son compte")
    lines = RuleLineSerializer(many=True)
    version = serializers.IntegerField()

    def get_edited_by(self, row) -> str:
        return self.context["names"].get(row.edited_by_id, "")

    def get_published_by(self, row) -> str:
        return self.context["names"].get(row.published_by_id, "")

    def get_mine(self, row) -> bool:
        return row.edited_by_id == self.context["user_id"]

    def get_incomplete(self, row) -> bool:
        return any(
            line.source == RuleLine.Source.FIXED
            and (
                line.account_id is None
                or (line.account.number[0] in "67" and line.department_id is None)
            )
            for line in row.lines.all()
        )


class PostingRuleSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    kind = serializers.CharField()
    kind_label = serializers.SerializerMethodField()
    establishment_id = serializers.UUIDField(allow_null=True)
    establishment = serializers.CharField(source="establishment.name", default="")
    family = serializers.CharField()
    tax = serializers.CharField()
    method = serializers.CharField()
    versions = serializers.SerializerMethodField(help_text="La plus récente d'abord")

    def get_kind_label(self, row) -> str:
        return KINDS[row.kind].label

    @extend_schema_field(RuleVersionSerializer(many=True))
    def get_versions(self, row):
        rows = sorted(row.versions.all(), key=lambda version: -version.number)
        return RuleVersionSerializer(rows, many=True, context=self.context).data


class RuleKindSerializer(serializers.Serializer):
    code = serializers.CharField()
    label = serializers.CharField()
    conditions = serializers.ListField(child=serializers.CharField())
    uses_method = serializers.BooleanField()
    uses_counter = serializers.BooleanField()
    natures = serializers.BooleanField(
        help_text="Sa famille est une nature d'articles, pas une famille de vente"
    )
    single = serializers.BooleanField()


class RuleChoiceSerializer(serializers.Serializer):
    code = serializers.CharField()
    name = serializers.CharField()


class RuleSetupSerializer(serializers.Serializer):
    kinds = RuleKindSerializer(many=True)
    families = RuleChoiceSerializer(many=True)
    natures = serializers.ListField(child=serializers.CharField())
    unsorted = serializers.IntegerField(help_text="Familles d'articles encore sans nature")
    taxes = RuleChoiceSerializer(many=True)
    methods = serializers.ListField(child=serializers.ChoiceField(PaymentMethod.Kind.choices))
    start = serializers.DateField(allow_null=True, help_text="Premier jour tenu ici")


class RuleLineInput(serializers.Serializer):
    side = serializers.ChoiceField(choices=RuleLine.Side.choices)
    source = serializers.ChoiceField(choices=RuleLine.Source.choices, required=False)
    account_id = serializers.UUIDField(required=False, allow_null=True)
    amount = serializers.ChoiceField(choices=RuleLine.Amount.choices, required=False)
    department_id = serializers.UUIDField(required=False, allow_null=True)
    third_party_id = serializers.UUIDField(required=False, allow_null=True)


class RuleInput(serializers.Serializer):
    kind = serializers.CharField(max_length=30)
    establishment_id = serializers.UUIDField(required=False, allow_null=True)
    family = serializers.CharField(max_length=40, required=False, allow_blank=True)
    tax = serializers.CharField(max_length=40, required=False, allow_blank=True)
    method = serializers.CharField(max_length=20, required=False, allow_blank=True)
    valid_from = serializers.DateField(required=False)
    lines = RuleLineInput(many=True, help_text="Vide : ce fait n'a pas d'effet comptable")


class RuleEdit(serializers.Serializer):
    version = serializers.IntegerField(help_text="Du brouillon ; zéro s'il n'y en a pas")
    valid_from = serializers.DateField()
    lines = RuleLineInput(many=True)


class RuleProposalSerializer(serializers.Serializer):
    created = serializers.IntegerField()
    completed = serializers.IntegerField(help_text="Lignes dont le compte est arrivé au plan")


class RuleReportSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    name = serializers.CharField()
    message = serializers.CharField(help_text="Vide : accepté")


class TrialLineSerializer(serializers.Serializer):
    account_number = serializers.CharField()
    account_label = serializers.CharField()
    department = serializers.CharField()
    third_party = serializers.CharField()
    debit = LegalAmount()
    credit = LegalAmount()


class TrialSideSerializer(serializers.Serializer):
    lines = TrialLineSerializer(many=True)
    message = serializers.CharField(help_text="Pourquoi la pièce ne se compte pas")


class RuleTrialSerializer(serializers.Serializer):
    document_id = serializers.UUIDField()
    label = serializers.CharField()
    day = serializers.DateField()
    before = TrialSideSerializer()
    after = TrialSideSerializer()
    changed = serializers.BooleanField()


class RulesView(AccountingView):
    def shown(self, rows, *, many=False, status=200):
        rows = rows.select_related("establishment").prefetch_related(
            "versions__lines__account",
            "versions__lines__department",
            "versions__lines__third_party",
        )
        found = list(rows) if many else rows.get()
        people = [
            pk
            for rule in (found if many else [found])
            for version in rule.versions.all()
            for pk in (version.edited_by_id, version.published_by_id)
        ]
        context = {"names": names(people), "user_id": self.request.user.pk}
        return Response(
            PostingRuleSerializer(found, many=many, context=context).data, status=status
        )

    def one(self, pk, status=200):
        return self.shown(PostingRule.objects.filter(pk=pk), status=status)


@headers
class PostingRuleListView(RulesView):
    required = {"GET": VIEW, "POST": EDIT}

    @extend_schema(
        operation_id="accounting_posting_rules_list", responses=PostingRuleSerializer(many=True)
    )
    def get(self, request):
        found = ledgers.of(self.establishment_id)
        rows = PostingRule.objects.filter(ledger=found) if found else PostingRule.objects.none()
        return self.shown(rows.order_by("kind", "family", "tax", "method"), many=True)

    @extend_schema(request=RuleInput, responses={201: PostingRuleSerializer})
    def post(self, request):
        row = rules.create(self.ledger().pk, **valid(RuleInput, request))
        return self.one(row.pk, 201)


@headers
class PostingRuleSetupView(RulesView):
    required = {"GET": VIEW}

    @extend_schema(responses=RuleSetupSerializer)
    def get(self, request):
        found = ledgers.of(self.establishment_id)
        year = FiscalYear.objects.filter(ledger=found).order_by("starts_on").first()
        data = {
            "kinds": KINDS.values(),
            "families": SalesFamily.objects.order_by("name"),
            "natures": NATURES,
            "unsorted": sum(not row["nature"] for row in families.listing(found)) if found else 0,
            "taxes": Tax.objects.order_by("code"),
            "methods": PaymentMethod.Kind.values,
            "start": year and year.kept_from,
        }
        return Response(RuleSetupSerializer(data).data)


@headers
class PostingRuleDefaultsView(RulesView):
    required = {"POST": EDIT}

    @extend_schema(request=None, responses=RuleProposalSerializer)
    def post(self, request):
        return Response(rules.propose(self.ledger().pk))


@headers
class PostingRuleTestAllView(RulesView):
    required = {"POST": EDIT}

    @extend_schema(
        operation_id="accounting_posting_rules_test_all",
        request=None,
        responses=RuleReportSerializer(many=True),
    )
    def post(self, request):
        return Response(rules.many(self.ledger().pk, "test"))


@headers
class PostingRulePublishAllView(RulesView):
    required = {"POST": PUBLISH}
    strong = True  # Elle engage toutes les pièces à venir (18.5).

    @extend_schema(
        operation_id="accounting_posting_rules_publish_all",
        request=None,
        responses=RuleReportSerializer(many=True),
    )
    def post(self, request):
        return Response(rules.many(self.ledger().pk, "publish"))


@headers
class PostingRuleView(RulesView):
    required = {"PATCH": EDIT, "DELETE": EDIT}

    @extend_schema(request=RuleEdit, responses=PostingRuleSerializer)
    def patch(self, request, pk):
        found = self.owned(PostingRule, pk)
        data = valid(RuleEdit, request)
        rules.save(found.pk, pk, expected_version=data.pop("version"), **data)
        return self.one(pk)

    @extend_schema(request=VersionInput, responses={204: None})
    def delete(self, request, pk):
        found = self.owned(PostingRule, pk)
        rules.remove(found.pk, pk, expected_version=valid(VersionInput, request)["version"])
        return Response(status=204)


@headers
class PostingRuleTestView(RulesView):
    required = {"POST": EDIT}

    @extend_schema(request=None, responses=RuleTrialSerializer(many=True))
    def post(self, request, pk):
        found = self.owned(PostingRule, pk)
        examples = rules.test(found.pk, pk)
        context = {"unit": unit(ledgers.currency(found))}
        return Response(RuleTrialSerializer(examples, many=True, context=context).data)


@headers
class PostingRulePublishView(RulesView):
    required = {"POST": PUBLISH}
    strong = True

    @extend_schema(request=None, responses=PostingRuleSerializer)
    def post(self, request, pk):
        rules.publish(self.owned(PostingRule, pk).pk, pk)
        return self.one(pk)
