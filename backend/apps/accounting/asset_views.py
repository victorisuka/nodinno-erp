"""Immobilisations : familles, fiches, dotations, sorties et inventaire physique (12.1).

Une fiche se lit et se modifie avec le droit dans son établissement ; les familles et la dotation
du mois touchent toute la société, donc le demandent partout.
"""

from django.db.models import Q
from django.http import HttpResponse
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema, extend_schema_field
from rest_framework import serializers
from rest_framework.parsers import MultiPartParser
from rest_framework.response import Response

from apps.core.errors import NotFound
from apps.core.pagination import DefaultPagination
from apps.core.services import files, uploads

from .entry_views import LegalAmount, unit
from .models import (
    Asset,
    AssetCost,
    AssetCount,
    AssetFamily,
    AssetSighting,
    Department,
    Entry,
    Period,
)
from .services import asset_import, asset_register, assets, chain, ledgers, periods
from .views import AccountingView, VersionInput, headers, names, valid

VIEW, EDIT, DISPOSE = "fixed_asset.view", "fixed_asset.edit", "fixed_asset.dispose"
MONEY = {"max_digits": 20, "decimal_places": 4}


class AssetsView(AccountingView):
    def book(self):
        """Le dossier et les établissements où la personne détient le droit de ce geste."""
        found = ledgers.of(self.establishment_id)
        if found is None and self.kwargs:
            raise NotFound  # Un objet demandé par son adresse, sans dossier où le chercher.
        found = ledgers.required(self.establishment_id)
        return found, self.sites(self.required[self.request.method], found.legal_entity_id)

    def asset(self, pk) -> Asset:
        found, sites = self.book()
        return Asset.objects.select_related(
            "ledger", "family", "account", "establishment", "department", "exit_entry__journal",
            "exit_entry__year", "service_entry__journal", "service_entry__year",
        ).get(pk=pk, ledger=found, establishment__in=sites)  # fmt: skip

    def place_allowed(self, establishment_id) -> None:
        if establishment_id not in self.book()[1]:
            raise NotFound

    def shown(self, pk, status=200):
        found = ledgers.required(self.establishment_id)
        row = (
            Asset.objects.select_related(
                "family", "account", "establishment", "department", "exit_entry", "service_entry"
            )
            .prefetch_related(
                "costs__line__entry__journal",
                "costs__line__entry__year",
                "components__depreciation_account",
                "components__charge_account",
            )
            .get(pk=pk, ledger=found)
        )
        context = {"unit": unit(found.currency), "currency": found.currency}
        return Response(AssetSerializer(row, context=context).data, status=status)


def entry_name(entry) -> str:
    return chain.name(entry) if entry else ""


# Familles.


class AssetFamilySerializer(serializers.Serializer):
    id = serializers.UUIDField()
    label = serializers.CharField()
    method = serializers.ChoiceField(choices=AssetFamily.Method.choices)
    months = serializers.IntegerField(allow_null=True)
    asset_account_id = serializers.UUIDField()
    asset_account = serializers.CharField(source="asset_account.number")
    depreciation_account_id = serializers.UUIDField(allow_null=True)
    depreciation_account = serializers.CharField(source="depreciation_account.number", default="")
    charge_account_id = serializers.UUIDField(allow_null=True)
    charge_account = serializers.CharField(source="charge_account.number", default="")
    status = serializers.ChoiceField(choices=AssetFamily.Status.choices)
    version = serializers.IntegerField()


class PlanInput(serializers.Serializer):
    method = serializers.ChoiceField(choices=AssetFamily.Method.choices)
    months = serializers.IntegerField(
        required=False, allow_null=True, min_value=1, max_value=assets.MAX_MONTHS
    )
    depreciation_account_id = serializers.UUIDField(required=False, allow_null=True)
    charge_account_id = serializers.UUIDField(required=False, allow_null=True)


class AssetFamilyInput(PlanInput):
    label = serializers.CharField(max_length=100)
    asset_account_id = serializers.UUIDField()
    status = serializers.ChoiceField(choices=AssetFamily.Status.choices, required=False)


class AssetFamilyEdit(AssetFamilyInput):
    version = serializers.IntegerField()


@headers
class AssetFamilyListView(AccountingView):
    required = {"GET": VIEW, "POST": EDIT}

    @extend_schema(
        operation_id="accounting_fixed_asset_families_list",
        responses=AssetFamilySerializer(many=True),
    )
    def get(self, request):
        rows = AssetFamily.objects.filter(ledger=ledgers.of(self.establishment_id))
        rows = rows.select_related("asset_account", "depreciation_account", "charge_account")
        return Response(AssetFamilySerializer(rows.order_by("status", "label"), many=True).data)

    @extend_schema(request=AssetFamilyInput, responses={201: AssetFamilySerializer})
    def post(self, request):
        row = assets.save_family(self.ledger().pk, valid(AssetFamilyInput, request))
        return Response(AssetFamilySerializer(row).data, status=201)


@headers
class AssetFamilyView(AccountingView):
    required = {"PUT": EDIT}

    @extend_schema(request=AssetFamilyEdit, responses=AssetFamilySerializer)
    def put(self, request, pk):
        ledger = self.owned(AssetFamily, pk)
        data = valid(AssetFamilyEdit, request)
        row = assets.save_family(
            ledger.pk, data, family_id=pk, expected_version=data.pop("version")
        )
        return Response(AssetFamilySerializer(row).data)


# Fiches.


class AssetCostSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    kind = serializers.ChoiceField(choices=AssetCost.Kind.choices)
    label = serializers.CharField()
    amount = LegalAmount()
    line_id = serializers.UUIDField(allow_null=True)
    entry_id = serializers.UUIDField(source="line.entry_id", default=None)
    entry = serializers.SerializerMethodField()

    def get_entry(self, row) -> str:
        return entry_name(row.line.entry) if row.line else ""


class ScheduleSerializer(serializers.Serializer):
    year = serializers.IntegerField()
    amount = LegalAmount(help_text="Passée ou à venir")
    booked = LegalAmount(help_text="Part déjà passée")
    total = LegalAmount()
    net = LegalAmount()


class AssetComponentSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    label = serializers.CharField()
    cost = LegalAmount()
    residual = LegalAmount()
    method = serializers.ChoiceField(choices=AssetFamily.Method.choices)
    months = serializers.IntegerField(allow_null=True)
    opening = LegalAmount(help_text="Amorti avant la tenue dans Nodinno")
    depreciated = serializers.SerializerMethodField()
    plan_from = serializers.DateField(allow_null=True)
    depreciation_account_id = serializers.UUIDField(allow_null=True)
    depreciation_account = serializers.CharField(source="depreciation_account.number", default="")
    charge_account_id = serializers.UUIDField(allow_null=True)
    charge_account = serializers.CharField(source="charge_account.number", default="")
    schedule = serializers.SerializerMethodField()

    @extend_schema_field(serializers.DecimalField(**MONEY))
    def get_depreciated(self, row):
        return str((row.opening + assets.booked(row)).quantize(self.context["unit"]))

    @extend_schema_field(ScheduleSerializer(many=True))
    def get_schedule(self, row):
        rows = assets.schedule(row, self.context["currency"])
        return ScheduleSerializer(rows, many=True, context=self.context).data


class AssetRowSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    code = serializers.CharField()
    label = serializers.CharField()
    family_id = serializers.UUIDField()
    family = serializers.CharField(source="family.label")
    establishment_id = serializers.UUIDField()
    establishment = serializers.CharField(source="establishment.name")
    department_id = serializers.UUIDField()
    department = serializers.CharField(source="department.label")
    location = serializers.CharField()
    status = serializers.ChoiceField(choices=Asset.Status.choices)
    acquired_on = serializers.DateField()
    in_service_on = serializers.DateField(allow_null=True)
    cost = LegalAmount()
    net = serializers.SerializerMethodField(help_text="Zéro après la sortie")
    version = serializers.IntegerField()

    @extend_schema_field(serializers.DecimalField(**MONEY))
    def get_net(self, row):
        left = row.cost
        if row.status == Asset.Status.DISPOSED:
            left = assets.ZERO
        else:
            for component in row.components.all():
                left -= component.opening + assets.booked(component)
        return str(left.quantize(self.context["unit"]))


class AssetSerializer(AssetRowSerializer):
    account_id = serializers.UUIDField()
    account = serializers.CharField(source="account.number")
    serial_number = serializers.CharField()
    note = serializers.CharField()
    has_photo = serializers.SerializerMethodField()
    started = serializers.SerializerMethodField(help_text="Une dotation est passée : valeur figée")
    service_entry_id = serializers.UUIDField(allow_null=True)
    exit_kind = serializers.ChoiceField(choices=Asset.Exit.choices, allow_blank=True)
    exit_on = serializers.DateField(allow_null=True)
    exit_price = LegalAmount(allow_null=True)
    exit_reason = serializers.CharField()
    exit_entry_id = serializers.UUIDField(allow_null=True)
    exit_draft = serializers.SerializerMethodField(help_text="La sortie peut encore s'annuler ici")
    costs = AssetCostSerializer(many=True)
    components = AssetComponentSerializer(many=True)

    def get_has_photo(self, row) -> bool:
        return row.photo_id is not None

    def get_started(self, row) -> bool:
        return assets.started(row)

    def get_exit_draft(self, row) -> bool:
        return bool(row.exit_entry and row.exit_entry.status in Entry.DRAFTS)


class AssetPage(serializers.Serializer):
    count = serializers.IntegerField()
    next = serializers.CharField(allow_null=True)
    previous = serializers.CharField(allow_null=True)
    results = AssetRowSerializer(many=True)


class AssetFilters(serializers.Serializer):
    status = serializers.ChoiceField(choices=Asset.Status.choices, required=False)
    family = serializers.UUIDField(required=False)
    establishment = serializers.UUIDField(required=False)
    search = serializers.CharField(required=False, allow_blank=True)


class AssetCostInput(serializers.Serializer):
    kind = serializers.ChoiceField(choices=AssetCost.Kind.choices, required=False)
    label = serializers.CharField(max_length=200, required=False, allow_blank=True)
    amount = serializers.DecimalField(**MONEY)
    line_id = serializers.UUIDField(required=False, allow_null=True)


class AssetComponentInput(PlanInput):
    label = serializers.CharField(max_length=200, required=False, allow_blank=True)
    cost = serializers.DecimalField(**MONEY)
    residual = serializers.DecimalField(**MONEY, required=False, allow_null=True)
    opening = serializers.DecimalField(
        **MONEY, required=False, allow_null=True, help_text="Bien déjà en service avant Nodinno"
    )


class AssetPlaceInput(serializers.Serializer):
    label = serializers.CharField(max_length=200)
    establishment_id = serializers.UUIDField()
    department_id = serializers.UUIDField()
    location = serializers.CharField(max_length=100, required=False, allow_blank=True)
    serial_number = serializers.CharField(max_length=100, required=False, allow_blank=True)
    note = serializers.CharField(max_length=500, required=False, allow_blank=True)


class AssetInput(AssetPlaceInput):
    code = serializers.CharField(
        max_length=40, required=False, allow_blank=True, help_text="Vide : numéro automatique"
    )
    family_id = serializers.UUIDField()
    account_id = serializers.UUIDField(
        required=False, allow_null=True, help_text="Compte d'en cours ; sinon celui de la famille"
    )
    acquired_on = serializers.DateField()
    in_service_on = serializers.DateField(required=False, allow_null=True)
    costs = AssetCostInput(many=True)
    components = AssetComponentInput(many=True)


class AssetEdit(AssetInput):
    version = serializers.IntegerField()


class AssetPlaceEdit(AssetPlaceInput):
    version = serializers.IntegerField()


@headers
class AssetListView(AssetsView):
    required = {"GET": VIEW, "POST": EDIT}

    @extend_schema(
        operation_id="accounting_fixed_assets_list",
        parameters=[AssetFilters, OpenApiParameter("page", int)],
        responses=AssetPage,
    )
    def get(self, request):
        serializer = AssetFilters(data=request.query_params)
        serializer.is_valid(raise_exception=True)
        asked, found = serializer.validated_data, ledgers.of(self.establishment_id)
        rows = Asset.objects.none()
        if found:
            rows = Asset.objects.filter(
                ledger=found, establishment__in=self.sites(VIEW, found.legal_entity_id)
            )
        for name in ("status", "family", "establishment"):
            if name in asked:
                rows = rows.filter(**{name: asked[name]})
        if text := asked.get("search", "").strip():
            rows = rows.filter(
                Q(code__icontains=text)
                | Q(label__icontains=text)
                | Q(serial_number__icontains=text)
                | Q(location__icontains=text)
            )
        pagination = DefaultPagination()
        page = pagination.paginate_queryset(
            rows.select_related("family", "establishment", "department")
            .prefetch_related("components")
            .order_by("code"),
            request,
        )
        context = {"unit": unit(found.currency if found else "")}
        return pagination.get_paginated_response(
            AssetRowSerializer(page, many=True, context=context).data
        )

    @extend_schema(request=AssetInput, responses={201: AssetSerializer})
    def post(self, request):
        data = valid(AssetInput, request)
        self.place_allowed(data["establishment_id"])
        row = assets.create(ledgers.required(self.establishment_id).pk, data)
        return self.shown(row.pk, 201)


@headers
class AssetView(AssetsView):
    required = {"GET": VIEW, "PUT": EDIT, "PATCH": EDIT, "DELETE": EDIT}

    @extend_schema(responses=AssetSerializer)
    def get(self, request, pk):
        return self.shown(self.asset(pk).pk)

    @extend_schema(request=AssetEdit, responses=AssetSerializer)
    def put(self, request, pk):
        """Toute la fiche, tant que rien n'est passé en comptabilité."""
        row = self.asset(pk)
        data = valid(AssetEdit, request)
        self.place_allowed(data["establishment_id"])
        assets.update(row.ledger_id, pk, data, expected_version=data.pop("version"))
        return self.shown(pk)

    @extend_schema(request=AssetPlaceEdit, responses=AssetSerializer)
    def patch(self, request, pk):
        """Nom, service, lieu et numéro de série, même après des dotations."""
        row = self.asset(pk)
        data = valid(AssetPlaceEdit, request)
        assets.describe(row.ledger_id, pk, data, expected_version=data.pop("version"))
        return self.shown(pk)

    @extend_schema(responses={204: None})
    def delete(self, request, pk):
        assets.remove(self.asset(pk).ledger_id, pk)
        return Response(status=204)


class AssetFileInput(serializers.Serializer):
    file = serializers.FileField()


@headers
class AssetPhotoView(AssetsView):
    required = {"GET": VIEW, "POST": EDIT}
    parser_classes = [MultiPartParser]

    @extend_schema(responses={(200, "image/jpeg"): OpenApiTypes.BINARY, 204: None})
    def get(self, request, pk):
        photo = self.asset(pk).photo
        if photo is None:
            return Response(status=204)
        response = HttpResponse(files.read(photo), content_type=photo.content_type)
        response["X-Content-Type-Options"] = "nosniff"
        return response

    @extend_schema(request={"multipart/form-data": AssetFileInput}, responses=AssetSerializer)
    def post(self, request, pk):
        row = self.asset(pk)
        content = valid(AssetFileInput, request)["file"].read(uploads.MAX_BYTES + 1)
        assets.set_photo(row.ledger_id, pk, content)
        return self.shown(pk)


class AssetServiceInput(VersionInput):
    day = serializers.DateField()
    account_id = serializers.UUIDField(required=False, allow_null=True)


@headers
class AssetServiceView(AssetsView):
    required = {"POST": EDIT}

    @extend_schema(request=AssetServiceInput, responses=AssetSerializer)
    def post(self, request, pk):
        row = self.asset(pk)
        data = valid(AssetServiceInput, request)
        assets.put_in_service(row.ledger_id, pk, expected_version=data.pop("version"), **data)
        return self.shown(pk)


class AssetPlanInput(VersionInput):
    component_id = serializers.UUIDField()
    months = serializers.IntegerField(min_value=1, help_text="Durée totale, mois écoulés compris")
    residual = serializers.DecimalField(**MONEY)
    reason = serializers.CharField(max_length=300)


@headers
class AssetPlanView(AssetsView):
    required = {"POST": EDIT}

    @extend_schema(request=AssetPlanInput, responses=AssetSerializer)
    def post(self, request, pk):
        row = self.asset(pk)
        data = valid(AssetPlanInput, request)
        assets.replan(
            row.ledger_id,
            pk,
            data.pop("component_id"),
            expected_version=data.pop("version"),
            **data,
        )
        return self.shown(pk)


# Sortie.


class AccountChoice(serializers.Serializer):
    id = serializers.UUIDField()
    number = serializers.CharField()
    label = serializers.CharField()


class ExitPreviewSerializer(serializers.Serializer):
    """Ce que la sortie passerait, et les comptes proposés."""

    complement = LegalAmount(help_text="Dotation jusqu'à la sortie")
    depreciated = LegalAmount()
    net = LegalAmount()
    value = AccountChoice(allow_null=True)
    income = AccountChoice(allow_null=True)
    receivable = AccountChoice(allow_null=True)
    current_value = AccountChoice(allow_null=True)
    current_income = AccountChoice(allow_null=True)
    current_receivable = AccountChoice(allow_null=True)


class DisposeInput(VersionInput):
    kind = serializers.ChoiceField(choices=Asset.Exit.choices)
    day = serializers.DateField()
    reason = serializers.CharField(max_length=300)
    price = serializers.DecimalField(
        **MONEY, required=False, allow_null=True, help_text="Hors taxe ; la taxe suit la facture"
    )
    value_account_id = serializers.UUIDField()
    income_account_id = serializers.UUIDField(required=False, allow_null=True)
    receivable_account_id = serializers.UUIDField(required=False, allow_null=True)
    third_party_id = serializers.UUIDField(required=False, allow_null=True)


@headers
class AssetDisposeView(AssetsView):
    required = {"GET": DISPOSE, "POST": DISPOSE}
    strong = True

    @extend_schema(parameters=[OpenApiParameter("day", str)], responses=ExitPreviewSerializer)
    def get(self, request, pk):
        row = self.asset(pk)
        day = periods.today()
        if text := request.query_params.get("day"):
            day = serializers.DateField().run_validation(text)
        found = assets.preview_exit(row.ledger, row, day)
        context = {"unit": unit(row.ledger.currency)}
        return Response(ExitPreviewSerializer(found, context=context).data)

    @extend_schema(request=DisposeInput, responses=AssetSerializer)
    def post(self, request, pk):
        row = self.asset(pk)
        data = valid(DisposeInput, request)
        assets.dispose(row.ledger_id, pk, expected_version=data.pop("version"), **data)
        return self.shown(pk)


@headers
class AssetDisposeCancelView(AssetsView):
    required = {"POST": DISPOSE}
    strong = True

    @extend_schema(request=VersionInput, responses=AssetSerializer)
    def post(self, request, pk):
        row = self.asset(pk)
        version = valid(VersionInput, request)["version"]
        assets.cancel_exit(row.ledger_id, pk, expected_version=version)
        return self.shown(pk)


# Reprise et contrôle.


class AssetImportInput(serializers.Serializer):
    file = serializers.FileField()
    confirm = serializers.BooleanField(required=False, default=False)


class AssetImportRow(serializers.Serializer):
    line = serializers.IntegerField()
    code = serializers.CharField()
    label = serializers.CharField()
    message = serializers.CharField(help_text="Vide : la ligne convient")


@headers
class AssetImportView(AssetsView):
    required = {"POST": EDIT}
    parser_classes = [MultiPartParser]

    @extend_schema(
        request={"multipart/form-data": AssetImportInput}, responses=AssetImportRow(many=True)
    )
    def post(self, request):
        found, sites = self.book()
        data = valid(AssetImportInput, request)
        content = data["file"].read(asset_import.MAX_BYTES + 1)
        rows = asset_import.run(found.pk, content, sites=sites, confirm=data["confirm"])
        return Response(AssetImportRow(rows, many=True).data)


class AssetCandidateSerializer(serializers.Serializer):
    line_id = serializers.UUIDField()
    entry_id = serializers.UUIDField()
    entry = serializers.CharField()
    day = serializers.DateField()
    account_id = serializers.UUIDField()
    account = serializers.CharField()
    establishment_id = serializers.UUIDField()
    establishment = serializers.CharField()
    label = serializers.CharField()
    amount = LegalAmount(help_text="Ce qu'aucune fiche ne reprend encore")


class GapSerializer(serializers.Serializer):
    number = serializers.CharField()
    books = LegalAmount()
    cards = LegalAmount()
    gap = LegalAmount()


class AssetControlSerializer(serializers.Serializer):
    """Ce qui attend une fiche, et l'écart avec les comptes (RG-IMM-03)."""

    currency = serializers.CharField()
    today = serializers.DateField()
    kept_from = serializers.DateField(allow_null=True)
    candidates = AssetCandidateSerializer(many=True)
    gaps = GapSerializer(many=True, allow_null=True, help_text="Vide sans le droit partout")


@headers
class AssetControlView(AssetsView):
    required = {"GET": VIEW}

    @extend_schema(responses={200: AssetControlSerializer, 204: None})
    def get(self, request):
        found = ledgers.of(self.establishment_id)
        if found is None or not found.years.exists():
            return Response(status=204)
        sites, today = self.sites(VIEW, found.legal_entity_id), periods.today()
        everywhere = {place.pk for place in ledgers.places(found.legal_entity_id)}
        body = {
            "currency": found.currency,
            "today": today,
            "kept_from": found.years.order_by("starts_on").first().kept_from,
            "candidates": [
                {
                    "line_id": line.pk,
                    "entry_id": line.entry_id,
                    "entry": entry_name(line.entry),
                    "day": line.entry.entry_date,
                    "account_id": line.account_id,
                    "account": line.account.number,
                    "establishment_id": line.establishment_id,
                    "establishment": line.establishment.name,
                    "label": line.label or line.entry.label,
                    "amount": left,
                }
                for line, left in asset_register.candidates(found, sites)
            ],
            "gaps": asset_register.gaps(found, today) if everywhere <= sites else None,
        }
        context = {"unit": unit(found.currency)}
        return Response(AssetControlSerializer(body, context=context).data)


# Dotations.


class DepreciationRow(serializers.Serializer):
    asset_id = serializers.UUIDField()
    code = serializers.CharField()
    label = serializers.CharField()
    component = serializers.CharField()
    amount = LegalAmount()


class DepreciationEntry(serializers.Serializer):
    id = serializers.UUIDField()
    name = serializers.CharField()
    status = serializers.ChoiceField(choices=Entry.Status.choices)
    total = LegalAmount()
    assets = serializers.IntegerField()


class DepreciationMonthSerializer(serializers.Serializer):
    currency = serializers.CharField()
    period_id = serializers.UUIDField()
    status = serializers.ChoiceField(choices=Period.Status.choices)
    waiting = DepreciationRow(many=True, help_text="À passer")
    waiting_total = LegalAmount()
    entries = DepreciationEntry(many=True)


class DepreciationRunInput(serializers.Serializer):
    period_id = serializers.UUIDField()


class RunsView(AccountingView):
    def month(self, period_id, status=200):
        found = self.owned(Period, period_id, path="year__ledger")
        shown = assets.situation(found, period_id)
        entries = {}
        for row in shown["made"]:
            entry = entries.setdefault(
                row.entry_id,
                {
                    "id": row.entry_id,
                    "name": entry_name(row.entry),
                    "status": row.entry.status,
                    "total": row.entry.total,
                    "codes": set(),
                },
            )
            entry["codes"].add(row.component.asset_id)
        body = {
            "currency": found.currency,
            "period_id": period_id,
            "status": shown["period"].status,
            "waiting": [
                {
                    "asset_id": component.asset_id,
                    "code": component.asset.code,
                    "label": component.asset.label,
                    "component": component.label,
                    "amount": amount,
                }
                for component, amount in shown["waiting"]
            ],
            "waiting_total": sum((amount for _, amount in shown["waiting"]), assets.ZERO),
            "entries": [{**e, "assets": len(e["codes"])} for e in entries.values()],
        }
        context = {"unit": unit(found.currency)}
        return Response(DepreciationMonthSerializer(body, context=context).data, status=status)


@headers
class DepreciationRunView(RunsView):
    required = {"GET": VIEW, "POST": EDIT}

    @extend_schema(
        parameters=[OpenApiParameter("period", str)],
        responses={200: DepreciationMonthSerializer, 204: None},
    )
    def get(self, request):
        """Le mois demandé, sinon le mois courant."""
        found, asked = ledgers.of(self.establishment_id), request.query_params.get("period")
        if found is None:
            return Response(status=204)
        self.across(found.legal_entity_id)
        if asked:
            return self.month(serializers.UUIDField().run_validation(asked))
        rows = Period.objects.filter(year__ledger=found, starts_on__lte=periods.today())
        period = rows.order_by("-starts_on").first()
        return self.month(period.pk) if period else Response(status=204)

    @extend_schema(request=DepreciationRunInput, responses={201: DepreciationMonthSerializer})
    def post(self, request):
        period = valid(DepreciationRunInput, request)["period_id"]
        assets.run(self.ledger().pk, period)
        return self.month(period, 201)


@headers
class DepreciationCancelView(AccountingView):
    required = {"POST": EDIT}

    @extend_schema(request=None, responses={204: None})
    def post(self, request, pk):
        assets.cancel_run(self.owned(Entry, pk).pk, pk)
        return Response(status=204)


# Inventaire physique.


class AssetCountRow(serializers.Serializer):
    id = serializers.UUIDField()
    establishment_id = serializers.UUIDField()
    establishment = serializers.CharField(source="establishment.name")
    started_on = serializers.DateField()
    closed_at = serializers.DateTimeField(allow_null=True)
    closed_by = serializers.SerializerMethodField()
    seen = serializers.SerializerMethodField()

    def get_closed_by(self, row) -> str:
        return self.context["names"].get(row.closed_by_id, "")

    def get_seen(self, row) -> int:
        return row.sightings.count()


class CountedAsset(serializers.Serializer):
    asset_id = serializers.UUIDField()
    code = serializers.CharField()
    label = serializers.CharField()
    location = serializers.CharField()
    state = serializers.ChoiceField(
        choices=AssetSighting.State.choices, allow_blank=True, help_text="Vide : pas encore vu"
    )
    note = serializers.CharField()


class AssetCountSerializer(AssetCountRow):
    assets = serializers.SerializerMethodField()

    @extend_schema_field(CountedAsset(many=True))
    def get_assets(self, row):
        seen = {s.asset_id: s for s in row.sightings.select_related("asset")}
        rows = {asset.pk: asset for asset in asset_register.expected(row)}
        rows |= {pk: sighting.asset for pk, sighting in seen.items()}
        return CountedAsset(
            [
                {
                    "asset_id": asset.pk,
                    "code": asset.code,
                    "label": asset.label,
                    "location": seen[pk].location if pk in seen else asset.location,
                    "state": seen[pk].state if pk in seen else "",
                    "note": seen[pk].note if pk in seen else "",
                }
                for pk, asset in sorted(rows.items(), key=lambda item: item[1].code)
            ],
            many=True,
        ).data


class AssetCountInput(serializers.Serializer):
    establishment_id = serializers.UUIDField()


class SightingInput(serializers.Serializer):
    code = serializers.CharField(max_length=40)
    state = serializers.ChoiceField(choices=AssetSighting.State.choices)
    location = serializers.CharField(max_length=100, required=False, allow_blank=True)
    note = serializers.CharField(max_length=300, required=False, allow_blank=True)


class CountsView(AssetsView):
    def count(self, pk) -> AssetCount:
        found, sites = self.book()
        return AssetCount.objects.select_related("establishment").get(
            pk=pk, ledger=found, establishment__in=sites
        )

    def told(self, pk, status=200):
        row = self.count(pk)
        context = {"names": names([row.closed_by_id])}
        return Response(AssetCountSerializer(row, context=context).data, status=status)


@headers
class AssetCountListView(CountsView):
    required = {"GET": VIEW, "POST": EDIT}

    @extend_schema(operation_id="accounting_asset_counts_list", responses=AssetCountRow(many=True))
    def get(self, request):
        """Les vingt derniers, celui en cours d'abord."""
        found, sites = ledgers.of(self.establishment_id), set()
        if found:
            sites = self.sites(VIEW, found.legal_entity_id)
        rows = AssetCount.objects.filter(ledger=found, establishment__in=sites)
        rows = list(rows.select_related("establishment").order_by("-started_on", "-pk")[:20])
        context = {"names": names([row.closed_by_id for row in rows])}
        return Response(AssetCountRow(rows, many=True, context=context).data)

    @extend_schema(request=AssetCountInput, responses={201: AssetCountSerializer})
    def post(self, request):
        place = valid(AssetCountInput, request)["establishment_id"]
        self.place_allowed(place)
        row = asset_register.start_count(ledgers.required(self.establishment_id).pk, place)
        return self.told(row.pk, 201)


@headers
class AssetCountView(CountsView):
    required = {"GET": VIEW}

    @extend_schema(responses=AssetCountSerializer)
    def get(self, request, pk):
        return self.told(pk)


@headers
class AssetSightingView(CountsView):
    required = {"POST": EDIT}

    @extend_schema(request=SightingInput, responses=AssetCountSerializer)
    def post(self, request, pk):
        row = self.count(pk)
        asset_register.sight(row.ledger_id, pk, **valid(SightingInput, request))
        return self.told(pk)


@headers
class AssetCountCloseView(CountsView):
    required = {"POST": EDIT}

    @extend_schema(request=None, responses=AssetCountSerializer)
    def post(self, request, pk):
        asset_register.close_count(self.count(pk).ledger_id, pk)
        return self.told(pk)


class AssetSetupSerializer(serializers.Serializer):
    """Ce qu'il faut pour remplir une fiche."""

    today = serializers.DateField()
    currency = serializers.CharField()
    kept_from = serializers.DateField(allow_null=True)
    places = AccountChoice(many=True, help_text="Établissements où la personne peut écrire")
    departments = AccountChoice(many=True)


@headers
class AssetSetupView(AssetsView):
    required = {"GET": VIEW}

    @extend_schema(responses={200: AssetSetupSerializer, 204: None})
    def get(self, request):
        found = ledgers.of(self.establishment_id)
        if found is None or found.status != "actif":
            return Response(status=204)
        writable = self.sites(EDIT, found.legal_entity_id)
        places = ledgers.places(found.legal_entity_id).filter(pk__in=writable).order_by("name")
        services = Department.objects.filter(ledger=found, status="actif").order_by("label")
        body = {
            "today": periods.today(),
            "currency": found.currency,
            "kept_from": found.years.order_by("starts_on").first().kept_from,
            "places": [{"id": p.pk, "number": p.code, "label": p.name} for p in places],
            "departments": [{"id": s.pk, "number": s.code, "label": s.label} for s in services],
        }
        return Response(AssetSetupSerializer(body).data)
