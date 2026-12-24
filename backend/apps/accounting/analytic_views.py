"""Analytique et résultat de l'hôtel : clés, répartitions, reclassements (sections 11.1 à 11.3)."""

from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import serializers
from rest_framework.response import Response

from apps.core.pagination import DefaultPagination

from .entry_views import LegalAmount, unit
from .models import Allocation, AllocationKey, AnalyticEntry, Department, EntryLine, Period
from .report_views import VIEW, ReportFilters, ReportsView
from .services import analytics, chain, hotel_results, ledgers, periods
from .views import AccountingView, VersionInput, headers, names, valid

MANAGE, RESULT = "analytic_entry.manage", "management_report.view"


# Résultat de l'hôtel.


class ResultAccount(serializers.Serializer):
    account_id = serializers.UUIDField()
    number = serializers.CharField()
    label = serializers.CharField()
    amount = LegalAmount()


class ResultLine(serializers.Serializer):
    code = serializers.CharField(help_text="produits, achats, personnel, autres… ou hors service")
    amount = LegalAmount()
    previous = LegalAmount(allow_null=True)
    budget = LegalAmount(allow_null=True, help_text="Mois entiers, budget approuvé partout")
    accounts = ResultAccount(many=True)


class ResultService(serializers.Serializer):
    id = serializers.UUIDField(allow_null=True)
    code = serializers.CharField(allow_blank=True)
    label = serializers.CharField(allow_blank=True)
    section = serializers.ChoiceField(
        choices=Department.Section.choices, allow_blank=True, help_text="Vide : à classer"
    )
    lines = ResultLine(many=True)
    result = LegalAmount()
    previous = LegalAmount(allow_null=True)
    budget = LegalAmount(allow_null=True, help_text="Mois entiers, budget approuvé partout")


class ResultTotal(serializers.Serializer):
    amount = LegalAmount()
    previous = LegalAmount(allow_null=True)
    budget = LegalAmount(allow_null=True, help_text="Mois entiers, budget approuvé partout")


class ResultTotals(serializers.Serializer):
    income = ResultTotal(help_text="Produits des services exploités")
    operated = ResultTotal()
    shared = ResultTotal()
    gross = ResultTotal(help_text="Résultat brut d'exploitation")
    after = ResultTotal()
    below = ResultTotal(help_text="Comptes hors exploitation")
    unsorted = ResultTotal(help_text="Services à classer")
    net = ResultTotal()


class BridgeMove(serializers.Serializer):
    entry_id = serializers.UUIDField()
    label = serializers.CharField()
    kind = serializers.ChoiceField(choices=AnalyticEntry.Kind.choices)
    day = serializers.DateField()
    amount = LegalAmount()


class BridgeSerializer(serializers.Serializer):
    books = LegalAmount(help_text="Résultat comptable")
    moves = BridgeMove(many=True, help_text="Reçu d'autres établissements, ou envoyé")
    net = LegalAmount()


class HotelFigures(serializers.Serializer):
    """Journées clôturées du PMS, telles quelles."""

    establishment = serializers.CharField()
    currency = serializers.CharField()
    days = serializers.IntegerField()
    missing_days = serializers.IntegerField(help_text="Journées passées, pas encore clôturées")
    available = serializers.IntegerField()
    occupied = serializers.IntegerField()
    occupancy = serializers.CharField()
    adr = serializers.CharField()
    revpar = serializers.CharField()


class IndicatorsSerializer(serializers.Serializer):
    """Vide : la donnée manque."""

    income_per_available = LegalAmount(allow_null=True)
    gross_per_available = LegalAmount(allow_null=True)
    cost_per_occupied = LegalAmount(allow_null=True)
    staff_share = serializers.CharField(allow_null=True, help_text="0,3125 : 31,25 %")
    food_cost = serializers.CharField(allow_null=True)
    drink_cost = serializers.CharField(allow_null=True)


class ResultPlace(serializers.Serializer):
    id = serializers.UUIDField()
    name = serializers.CharField()


class HotelResultSerializer(serializers.Serializer):
    company = serializers.CharField()
    places = ResultPlace(many=True, help_text="Établissements que la personne peut lire")
    whole = serializers.BooleanField(help_text="Elle peut lire la société entière")
    currency = serializers.CharField()
    start = serializers.DateField()
    end = serializers.DateField()
    drafts = serializers.IntegerField(help_text="Écritures en brouillard, non comptées")
    services = ResultService(many=True)
    below = ResultLine(many=True)
    totals = ResultTotals()
    bridge = BridgeSerializer()
    hotels = HotelFigures(many=True)
    indicators = IndicatorsSerializer()


@headers
class HotelResultView(ReportsView):
    """Un directeur ne lit que ses établissements ; la société entière exige le droit partout."""

    required = {"GET": RESULT}

    @extend_schema(parameters=[ReportFilters], responses=HotelResultSerializer)
    def get(self, request):
        """Le mois en cours, si aucune date n'est donnée."""
        params = request.query_params.dict()
        params.setdefault("end", periods.today().isoformat())
        params.setdefault("start", f"{params['end'][:7]}-01")
        found, asked = self.scope(params)
        if found is None:
            return Response(status=204)
        everywhere = ledgers.places(found.legal_entity_id)
        readable = self.sites(RESULT, found.legal_entity_id)
        places = [place for place in everywhere.order_by("name") if place.pk in readable]
        body = {
            **hotel_results.show(found, **asked),
            "company": found.legal_entity.legal_name,
            "places": places,
            "whole": len(places) == everywhere.count(),
            "currency": found.currency,
            "start": asked["start"],
            "end": asked["end"],
        }
        return Response(HotelResultSerializer(body, context={"unit": unit(found.currency)}).data)


# Clés.


class KeyShareSerializer(serializers.Serializer):
    establishment_id = serializers.UUIDField()
    establishment = serializers.CharField(source="establishment.name")
    department_id = serializers.UUIDField(allow_null=True, help_text="Vide : garde son service")
    department = serializers.CharField(source="department.label", default="")
    value = serializers.DecimalField(max_digits=14, decimal_places=4, allow_null=True)


class AllocationKeySerializer(serializers.ModelSerializer):
    shares = KeyShareSerializer(many=True)

    class Meta:
        model = AllocationKey
        fields = ["id", "label", "basis", "status", "version", "shares"]


class ShareInput(serializers.Serializer):
    establishment_id = serializers.UUIDField()
    department_id = serializers.UUIDField(required=False, allow_null=True)
    value = serializers.DecimalField(
        max_digits=14, decimal_places=4, required=False, allow_null=True, min_value=0
    )


class AllocationKeyInput(serializers.Serializer):
    label = serializers.CharField(max_length=100)
    basis = serializers.ChoiceField(choices=AllocationKey.Basis.choices)
    shares = ShareInput(many=True)


class AllocationKeyEdit(VersionInput):
    label = serializers.CharField(max_length=100, required=False)
    basis = serializers.ChoiceField(choices=AllocationKey.Basis.choices, required=False)
    shares = ShareInput(many=True, required=False)
    status = serializers.ChoiceField(choices=AllocationKey.Status.choices, required=False)


class KeysView(AccountingView):
    def shown(self, status=200):
        rows = AllocationKey.objects.filter(ledger=ledgers.of(self.establishment_id))
        rows = rows.prefetch_related("shares__establishment", "shares__department")
        rows = rows.order_by("status", "label")
        return Response(AllocationKeySerializer(rows, many=True).data, status=status)


@headers
class AllocationKeyListView(KeysView):
    required = {"GET": VIEW, "POST": MANAGE}

    @extend_schema(responses=AllocationKeySerializer(many=True))
    def get(self, request):
        return self.shown()

    @extend_schema(request=AllocationKeyInput, responses={201: AllocationKeySerializer(many=True)})
    def post(self, request):
        analytics.create_key(self.ledger().pk, **valid(AllocationKeyInput, request))
        return self.shown(201)


@headers
class AllocationKeyView(KeysView):
    required = {"PATCH": MANAGE}

    @extend_schema(request=AllocationKeyEdit, responses=AllocationKeySerializer(many=True))
    def patch(self, request, pk):
        ledger = self.owned(AllocationKey, pk)
        data = valid(AllocationKeyEdit, request)
        analytics.update_key(ledger.pk, pk, expected_version=data.pop("version"), **data)
        return self.shown()


# Répartitions.


class CostAllocationSerializer(serializers.ModelSerializer):
    establishment = serializers.CharField(source="establishment.name")
    department = serializers.CharField(source="department.label")
    key = serializers.CharField(source="key.label")
    accounts = serializers.ListField(child=serializers.CharField(), help_text="Vide : toutes")

    class Meta:
        model = Allocation
        fields = [
            "id",
            "label",
            "establishment_id",
            "establishment",
            "department_id",
            "department",
            "accounts",
            "key_id",
            "key",
            "status",
            "version",
        ]


class CostAllocationInput(serializers.Serializer):
    label = serializers.CharField(max_length=100)
    establishment_id = serializers.UUIDField()
    department_id = serializers.UUIDField()
    accounts = serializers.ListField(
        child=serializers.RegexField(r"^\d{1,12}$"), required=False, max_length=50
    )
    key_id = serializers.UUIDField()


class CostAllocationEdit(VersionInput):
    label = serializers.CharField(max_length=100, required=False)
    establishment_id = serializers.UUIDField(required=False)
    department_id = serializers.UUIDField(required=False)
    accounts = serializers.ListField(
        child=serializers.RegexField(r"^\d{1,12}$"), required=False, max_length=50
    )
    key_id = serializers.UUIDField(required=False)
    status = serializers.ChoiceField(choices=AllocationKey.Status.choices, required=False)


class AllocationsView(AccountingView):
    def shown(self, status=200):
        rows = Allocation.objects.filter(ledger=ledgers.of(self.establishment_id))
        rows = rows.select_related("establishment", "department", "key")
        rows = rows.order_by("status", "label")
        return Response(CostAllocationSerializer(rows, many=True).data, status=status)


@headers
class AllocationListView(AllocationsView):
    required = {"GET": VIEW, "POST": MANAGE}

    @extend_schema(responses=CostAllocationSerializer(many=True))
    def get(self, request):
        return self.shown()

    @extend_schema(
        request=CostAllocationInput, responses={201: CostAllocationSerializer(many=True)}
    )
    def post(self, request):
        analytics.create_allocation(self.ledger().pk, **valid(CostAllocationInput, request))
        return self.shown(201)


@headers
class AllocationView(AllocationsView):
    required = {"PATCH": MANAGE}

    @extend_schema(request=CostAllocationEdit, responses=CostAllocationSerializer(many=True))
    def patch(self, request, pk):
        ledger = self.owned(Allocation, pk)
        data = valid(CostAllocationEdit, request)
        analytics.update_allocation(ledger.pk, pk, expected_version=data.pop("version"), **data)
        return self.shown()


class MonthAllocation(serializers.Serializer):
    id = serializers.UUIDField(source="allocation.pk")
    label = serializers.CharField(source="allocation.label")
    entry_id = serializers.UUIDField(source="entry.pk", allow_null=True, default=None)
    planned = LegalAmount(help_text="À déplacer d'après les écritures de maintenant")
    written = LegalAmount(help_text="Déjà déplacé")
    problem = serializers.CharField(allow_blank=True)
    state = serializers.ChoiceField(choices=["a_faire", "a_refaire", "a_jour"])


class AllocationMonthSerializer(serializers.Serializer):
    currency = serializers.CharField()
    period_id = serializers.UUIDField(source="period.pk")
    name = serializers.CharField()
    open = serializers.BooleanField(help_text="Un mois fermé ne se répartit plus")
    rows = MonthAllocation(many=True)


@headers
class AllocationMonthView(AccountingView):
    """Les répartitions d'un mois : où elles en sont, puis les passer toutes."""

    required = {"GET": VIEW, "POST": MANAGE}

    def shown(self, ledger, pk):
        found = analytics.situation(ledger, pk)
        body = {
            **found,
            "currency": ledger.currency,
            "name": periods.name(found["period"]),
            "open": found["period"].status == Period.Status.OPEN,
        }
        context = {"unit": unit(ledger.currency)}
        return Response(AllocationMonthSerializer(body, context=context).data)

    @extend_schema(responses=AllocationMonthSerializer)
    def get(self, request, pk):
        ledger = self.owned(Period, pk, "year__ledger")
        self.across(ledger.legal_entity_id)
        return self.shown(ledger, pk)

    @extend_schema(request=None, responses=AllocationMonthSerializer)
    def post(self, request, pk):
        ledger = self.owned(Period, pk, "year__ledger")
        analytics.run(ledger.pk, pk)
        return self.shown(ledger, pk)


# Écritures analytiques.


class AnalyticLineSerializer(serializers.Serializer):
    account_number = serializers.CharField(source="account.number")
    account_label = serializers.CharField(source="account.label")
    establishment = serializers.CharField(source="establishment.name")
    department = serializers.CharField(source="department.label")
    amount = LegalAmount(help_text="Positif au débit")
    reference = serializers.SerializerMethodField(help_text="Écriture reclassée")
    source_entry_id = serializers.UUIDField(source="source.entry_id", default=None, allow_null=True)

    def get_reference(self, line) -> str:
        return chain.name(line.source.entry) if line.source else ""


class KeyWeight(serializers.Serializer):
    establishment = serializers.CharField()
    department = serializers.CharField(allow_blank=True)
    weight = serializers.CharField()


class AnalyticEntrySerializer(serializers.ModelSerializer):
    lines = AnalyticLineSerializer(many=True)
    weights = KeyWeight(many=True, help_text="La clé telle qu'elle a servi")
    created_by = serializers.SerializerMethodField()
    undone_by = serializers.SerializerMethodField()

    class Meta:
        model = AnalyticEntry
        fields = [
            "id",
            "kind",
            "day",
            "label",
            "reason",
            "weights",
            "lines",
            "created_at",
            "created_by",
            "undone_at",
            "undone_by",
            "undone_reason",
        ]

    def get_created_by(self, row) -> str:
        return self.context["names"].get(row.created_by_id, "")

    def get_undone_by(self, row) -> str:
        return self.context["names"].get(row.undone_by_id, "")


class AnalyticEntryPage(serializers.Serializer):
    count = serializers.IntegerField()
    next = serializers.CharField(allow_null=True)
    previous = serializers.CharField(allow_null=True)
    results = AnalyticEntrySerializer(many=True)


class ReclassInput(serializers.Serializer):
    line_id = serializers.UUIDField()
    establishment_id = serializers.UUIDField()
    department_id = serializers.UUIDField()
    amount = serializers.DecimalField(
        max_digits=20, decimal_places=4, required=False, min_value=0, help_text="Vide : le reste"
    )
    reason = serializers.CharField(max_length=300)


class UndoAnalyticInput(serializers.Serializer):
    reason = serializers.CharField(max_length=300)


class AnalyticsView(AccountingView):
    def rows(self, ledger):
        return AnalyticEntry.objects.filter(ledger=ledger).prefetch_related(
            "lines__account",
            "lines__establishment",
            "lines__department",
            "lines__source__entry__journal",
            "lines__source__entry__year",
        )

    def data(self, ledger, rows):
        people = {pk for row in rows for pk in (row.created_by_id, row.undone_by_id)}
        context = {"names": names(people), "unit": unit(ledger.currency) if ledger else None}
        return AnalyticEntrySerializer(rows, many=True, context=context).data


@headers
class AnalyticEntryListView(AnalyticsView):
    required = {"GET": VIEW, "POST": MANAGE}

    @extend_schema(
        parameters=[OpenApiParameter("page", int), OpenApiParameter("live", bool)],
        responses=AnalyticEntryPage,
    )
    def get(self, request):
        """Les plus récentes d'abord ; `live` : sans les annulées."""
        ledger = ledgers.of(self.establishment_id)
        if ledger:
            self.across(ledger.legal_entity_id)
        rows = self.rows(ledger).order_by("-day", "-created_at")
        if request.query_params.get("live") == "true":
            rows = rows.filter(undone_at__isnull=True)
        pagination = DefaultPagination()
        page = pagination.paginate_queryset(rows, request)
        return pagination.get_paginated_response(self.data(ledger, page))

    @extend_schema(request=ReclassInput, responses={201: AnalyticEntrySerializer})
    def post(self, request):
        """Reclasse une ligne validée, en tout ou partie."""
        data = valid(ReclassInput, request)
        ledger = self.owned(EntryLine, data["line_id"], "entry__ledger")
        made = analytics.reclassify(ledger.pk, **data)
        return Response(self.data(ledger, [self.rows(ledger).get(pk=made.pk)])[0], status=201)


@headers
class AnalyticEntryUndoView(AnalyticsView):
    required = {"POST": MANAGE}

    @extend_schema(request=UndoAnalyticInput, responses=AnalyticEntrySerializer)
    def post(self, request, pk):
        ledger = self.owned(AnalyticEntry, pk)
        analytics.undo(ledger.pk, pk, **valid(UndoAnalyticInput, request))
        return Response(self.data(ledger, [self.rows(ledger).get(pk=pk)])[0])
