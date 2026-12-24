"""Budgets, suivi et prévision de trésorerie (sections 9.4 et 11.5)."""

from django.http import HttpResponse
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema, extend_schema_field
from rest_framework import serializers
from rest_framework.parsers import MultiPartParser
from rest_framework.response import Response

from apps.core.errors import NotFound

from .entry_views import LegalAmount, unit
from .models import Budget, CashSchedule, ExpenseInvoice, FiscalYear
from .services import assets, budgets, forecasts, ledgers, periods
from .views import AccountingView, VersionInput, headers, names, valid

VIEW, EDIT, APPROVE = "budget.view", "budget.edit", "budget.approve"
CASH, CASH_EDIT = "cash_forecast.view", "cash_forecast.edit"
MONEY = {"max_digits": 20, "decimal_places": 4}


class BudgetsView(AccountingView):
    def book(self):
        found = ledgers.of(self.establishment_id)
        if found is None and self.kwargs:
            raise NotFound  # Un objet demandé par son adresse, sans dossier où le chercher.
        found = ledgers.required(self.establishment_id)
        return found, self.sites(self.required[self.request.method], found.legal_entity_id)

    def budget(self, pk) -> Budget:
        found, sites = self.book()
        return Budget.objects.select_related("year", "establishment", "ledger").get(
            pk=pk, ledger=found, establishment__in=sites
        )

    def shown(self, pk, status=200):
        row = self.budget(pk)
        body = BudgetSerializer(row, context=self.told([row], row.ledger)).data
        return Response(body, status=status)

    def told(self, rows, ledger):
        return {
            "names": names([row.approved_by_id for row in rows]),
            "user_id": str(self.request.user.pk),
            "unit": unit(ledger.currency),
        }


class BudgetRowSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    year_id = serializers.UUIDField()
    establishment_id = serializers.UUIDField()
    establishment = serializers.CharField(source="establishment.name")
    number = serializers.IntegerField()
    status = serializers.ChoiceField(choices=Budget.Status.choices)
    note = serializers.CharField()
    approved_at = serializers.DateTimeField(allow_null=True)
    approved_by = serializers.SerializerMethodField()
    mine = serializers.SerializerMethodField(help_text="Vous y avez touché : un autre l'approuve")
    version = serializers.IntegerField()

    def get_approved_by(self, row) -> str:
        return self.context["names"].get(row.approved_by_id, "")

    def get_mine(self, row) -> bool:
        return self.context["user_id"] in row.authors


class BudgetGridRow(serializers.Serializer):
    department_id = serializers.UUIDField(allow_null=True)
    department = serializers.CharField(help_text="Vide : hors exploitation")
    prefix = serializers.CharField()
    amounts = serializers.ListField(child=LegalAmount())


class BudgetSerializer(BudgetRowSerializer):
    currency = serializers.CharField(source="ledger.currency")
    months = serializers.SerializerMethodField()
    rows = serializers.SerializerMethodField()

    def get_months(self, row) -> list[str]:
        return [month.isoformat() for month in budgets.months_of(row.year)]

    @extend_schema_field(BudgetGridRow(many=True))
    def get_rows(self, row):
        return BudgetGridRow(budgets.grid(row), many=True, context=self.context).data


class BudgetYear(serializers.Serializer):
    id = serializers.UUIDField()
    starts_on = serializers.DateField()
    ends_on = serializers.DateField()


class BudgetPlace(serializers.Serializer):
    id = serializers.UUIDField()
    name = serializers.CharField()


class BudgetListSerializer(serializers.Serializer):
    today = serializers.DateField()
    currency = serializers.CharField()
    years = BudgetYear(many=True)
    places = BudgetPlace(many=True)
    departments = serializers.SerializerMethodField()
    budgets = BudgetRowSerializer(many=True)

    @extend_schema_field(BudgetPlace(many=True))
    def get_departments(self, row):
        return BudgetPlace(row["departments"], many=True).data


class BudgetInput(serializers.Serializer):
    year_id = serializers.UUIDField()
    establishment_id = serializers.UUIDField()
    source = serializers.ChoiceField(choices=[(s, s) for s in budgets.SOURCES], required=False)
    percent = serializers.DecimalField(
        max_digits=6, decimal_places=2, min_value=-100, max_value=1000, required=False
    )
    note = serializers.CharField(max_length=300, required=False, allow_blank=True)


@headers
class BudgetListView(BudgetsView):
    required = {"GET": VIEW, "POST": EDIT}

    @extend_schema(
        operation_id="accounting_budgets_list",
        responses={200: BudgetListSerializer, 204: None},
    )
    def get(self, request):
        found = ledgers.of(self.establishment_id)
        if found is None or found.status != "actif":
            return Response(status=204)
        sites = self.sites(VIEW, found.legal_entity_id)
        rows = Budget.objects.filter(ledger=found, establishment__in=sites)
        rows = list(rows.select_related("establishment").order_by("establishment__name", "-number"))
        services = found.departments.filter(status="actif").order_by("label")
        body = {
            "today": periods.today(),
            "currency": found.currency,
            "years": FiscalYear.objects.filter(ledger=found).order_by("-starts_on"),
            "places": ledgers.places(found.legal_entity_id).filter(pk__in=sites).order_by("name"),
            "departments": [{"id": row.pk, "name": row.label} for row in services],
            "budgets": rows,
        }
        return Response(BudgetListSerializer(body, context=self.told(rows, found)).data)

    @extend_schema(request=BudgetInput, responses={201: BudgetSerializer})
    def post(self, request):
        found, sites = self.book()
        data = valid(BudgetInput, request)
        if data["establishment_id"] not in sites:
            raise NotFound
        return self.shown(budgets.create(found.pk, **data).pk, 201)


class BudgetLineInput(serializers.Serializer):
    department_id = serializers.UUIDField(required=False, allow_null=True)
    prefix = serializers.CharField(max_length=12)
    amounts = serializers.ListField(child=serializers.DecimalField(**MONEY), max_length=24)


class BudgetEdit(VersionInput):
    note = serializers.CharField(max_length=300, required=False, allow_blank=True)
    rows = BudgetLineInput(many=True)


@headers
class BudgetView(BudgetsView):
    required = {"GET": VIEW, "PUT": EDIT, "DELETE": EDIT}

    @extend_schema(responses=BudgetSerializer)
    def get(self, request, pk):
        return self.shown(pk)

    @extend_schema(request=BudgetEdit, responses=BudgetSerializer)
    def put(self, request, pk):
        row = self.budget(pk)
        data = valid(BudgetEdit, request)
        budgets.save_lines(
            row.ledger_id,
            pk,
            data["rows"],
            expected_version=data["version"],
            note=data.get("note"),
        )
        return self.shown(pk)

    @extend_schema(responses={204: None})
    def delete(self, request, pk):
        budgets.discard(self.budget(pk).ledger_id, pk)
        return Response(status=204)


class BudgetFileInput(VersionInput):
    file = serializers.FileField()


@headers
class BudgetFileView(BudgetsView):
    """La grille en CSV : à remplir dans un tableur, puis à réimporter."""

    required = {"GET": VIEW, "POST": EDIT}
    parser_classes = [MultiPartParser]

    @extend_schema(responses={(200, "text/csv"): OpenApiTypes.BINARY})
    def get(self, request, pk):
        row = self.budget(pk)
        response = HttpResponse(budgets.template(row), content_type="text/csv; charset=utf-8")
        name = f"budget-{row.year.ends_on.year}-v{row.number}.csv"
        response["Content-Disposition"] = f'attachment; filename="{name}"'
        return response

    @extend_schema(request={"multipart/form-data": BudgetFileInput}, responses=BudgetSerializer)
    def post(self, request, pk):
        row = self.budget(pk)
        data = valid(BudgetFileInput, request)
        content = data["file"].read(2 * 1024 * 1024 + 1)
        budgets.import_lines(row.ledger_id, pk, content, expected_version=data["version"])
        return self.shown(pk)


@headers
class BudgetApproveView(BudgetsView):
    required = {"POST": APPROVE}
    strong = True

    @extend_schema(request=VersionInput, responses=BudgetSerializer)
    def post(self, request, pk):
        row = self.budget(pk)
        version = valid(VersionInput, request)["version"]
        budgets.approve(row.ledger_id, pk, expected_version=version)
        return self.shown(pk)


# Suivi.


class FollowupRow(serializers.Serializer):
    department_id = serializers.UUIDField(allow_null=True)
    department = serializers.CharField()
    prefix = serializers.CharField()
    label = serializers.CharField()
    gain = serializers.BooleanField(help_text="Produit ; sinon une charge")
    planned = serializers.BooleanField(help_text="Faux : hors budget")
    actual = LegalAmount()
    budget = LegalAmount()
    previous = LegalAmount(allow_null=True)
    gap = LegalAmount(help_text="Réalisé moins budget")
    percent = serializers.CharField(allow_null=True)
    previous_percent = serializers.CharField(allow_null=True)
    adverse = serializers.BooleanField(help_text="L'écart diminue le résultat")


class FollowupTotal(serializers.Serializer):
    code = serializers.CharField(help_text="produits, charges ou resultat")
    actual = LegalAmount()
    budget = LegalAmount()
    previous = LegalAmount()
    gap = LegalAmount()
    percent = serializers.CharField(allow_null=True)


class FollowupSerializer(serializers.Serializer):
    currency = serializers.CharField()
    number = serializers.IntegerField(source="budget.number")
    has_previous = serializers.BooleanField()
    rows = FollowupRow(many=True)
    totals = FollowupTotal(many=True)


class FollowupFilters(serializers.Serializer):
    establishment = serializers.UUIDField(required=False)
    start = serializers.DateField(required=False, help_text="Premier jour d'un mois")
    end = serializers.DateField(required=False, help_text="Dernier jour d'un mois")


@headers
class BudgetReportView(BudgetsView):
    required = {"GET": VIEW}

    @extend_schema(parameters=[FollowupFilters], responses={200: FollowupSerializer, 204: None})
    def get(self, request):
        """L'établissement actif et le mois courant, sauf demande contraire."""
        serializer = FollowupFilters(data=request.query_params)
        serializer.is_valid(raise_exception=True)
        asked, today = serializer.validated_data, periods.today()
        if ledgers.of(self.establishment_id) is None:
            return Response(status=204)
        found, sites = self.book()
        place = asked.get("establishment", self.establishment_id)
        if place not in sites:
            raise NotFound
        start = asked.get("start", assets.first_of(today))
        shown = budgets.followup(
            found, establishment_id=place, start=start, end=asked.get("end", assets.end_of(today))
        )
        body = {**shown, "currency": found.currency}
        return Response(FollowupSerializer(body, context={"unit": unit(found.currency)}).data)


class ExpenseBudgetRow(serializers.Serializer):
    department = serializers.CharField()
    prefix = serializers.CharField()
    label = serializers.CharField()
    month = serializers.DateField()
    planned = serializers.BooleanField()
    budget = LegalAmount()
    spent = LegalAmount(help_text="Déjà compté ce mois-ci, sans cette facture")
    amount = LegalAmount(help_text="Cette facture")
    left = LegalAmount()


class ExpenseBudgetSerializer(serializers.Serializer):
    currency = serializers.CharField()
    rows = ExpenseBudgetRow(many=True, help_text="Vide : aucun budget approuvé")


@headers
class ExpenseBudgetView(AccountingView):
    """Ce que la facture laisse au budget : une information pour l'approbateur (RG-ANA-05)."""

    required = {"GET": "expense_invoice.view"}

    @extend_schema(responses=ExpenseBudgetSerializer)
    def get(self, request, pk):
        row = ExpenseInvoice.objects.select_related("ledger", "entry").get(
            pk=pk, establishment_id=self.establishment_id
        )
        body = {"currency": row.ledger.currency, "rows": budgets.hint(row.ledger, row)}
        context = {"unit": unit(row.ledger.currency)}
        return Response(ExpenseBudgetSerializer(body, context=context).data)


# Prévision de trésorerie : la société entière.


class CashAmount(serializers.DecimalField):
    """Montant à la précision de la devise de son tableau."""

    def __init__(self, **options):
        super().__init__(max_digits=24, decimal_places=4, **options)

    def to_representation(self, value):
        return str(value)


class CashWeek(serializers.Serializer):
    start = serializers.DateField()
    end = serializers.DateField()


class CashAccount(serializers.Serializer):
    account_id = serializers.UUIDField()
    number = serializers.CharField()
    label = serializers.CharField()
    currency = serializers.CharField()
    amount = CashAmount()
    moving = serializers.BooleanField(help_text="En chemin : à encaisser, ou virement interne")


class CashRow(serializers.Serializer):
    source = serializers.CharField(
        help_text="en_chemin, clients, fournisseurs, commandes ou echeances"
    )
    amounts = serializers.ListField(child=CashAmount())


class CashTable(serializers.Serializer):
    currency = serializers.CharField()
    opening = CashAmount()
    late = CashAmount(help_text="Clients en retard, non comptés")
    rows = CashRow(many=True)
    closing = serializers.ListField(child=CashAmount())
    possible = serializers.ListField(child=CashAmount(), help_text="Réservations, non comptées")
    floor = CashAmount()
    low = serializers.ListField(
        child=serializers.IntegerField(), help_text="Rangs des semaines sous le solde minimal"
    )


class CashDetail(serializers.Serializer):
    source = serializers.CharField()
    week = serializers.IntegerField()
    day = serializers.DateField()
    currency = serializers.CharField()
    amount = CashAmount()
    label = serializers.CharField()


class ForecastSerializer(serializers.Serializer):
    today = serializers.DateField()
    weeks = CashWeek(many=True)
    delay = serializers.IntegerField(help_text="Retard moyen des clients, en jours")
    accounts = CashAccount(many=True)
    tables = CashTable(many=True)
    details = CashDetail(many=True)


def rounded(found) -> dict:
    units = {}

    def cut(value, currency):
        if currency not in units:
            units[currency] = unit(currency)
        return value.quantize(units[currency])

    for row in (*found["accounts"], *found["details"]):
        row["amount"] = cut(row["amount"], row["currency"])
    for table in found["tables"]:
        code = table["currency"]
        for name in ("opening", "late", "floor"):
            table[name] = cut(table[name], code)
        for name in ("closing", "possible"):
            table[name] = [cut(value, code) for value in table[name]]
        for row in table["rows"]:
            row["amounts"] = [cut(value, code) for value in row["amounts"]]
    return found


@headers
class CashForecastView(AccountingView):
    required = {"GET": CASH}

    @extend_schema(
        parameters=[OpenApiParameter("weeks", int)],
        responses={200: ForecastSerializer, 204: None},
    )
    def get(self, request):
        found = ledgers.of(self.establishment_id)
        if found is None or found.status != "actif":
            return Response(status=204)
        self.across(found.legal_entity_id)
        weeks = serializers.IntegerField().run_validation(request.query_params.get("weeks", "13"))
        return Response(ForecastSerializer(rounded(forecasts.show(found, weeks=weeks))).data)


class CashScheduleInput(serializers.Serializer):
    kind = serializers.ChoiceField(choices=CashSchedule.Kind.choices)
    label = serializers.CharField(max_length=200)
    incoming = serializers.BooleanField(required=False, default=False)
    amount = serializers.DecimalField(**MONEY)
    currency = serializers.CharField(max_length=3)
    frequency = serializers.ChoiceField(choices=CashSchedule.Frequency.choices)
    first_on = serializers.DateField()
    last_on = serializers.DateField(required=False, allow_null=True)


class CashScheduleEdit(CashScheduleInput):
    version = serializers.IntegerField()


class CashScheduleSerializer(CashScheduleInput):
    id = serializers.UUIDField()
    amount = serializers.SerializerMethodField()
    version = serializers.IntegerField()

    @extend_schema_field(serializers.DecimalField(**MONEY))
    def get_amount(self, row):
        return str(row.amount.quantize(unit(row.currency)))


@headers
class CashScheduleListView(AccountingView):
    required = {"GET": CASH, "POST": CASH_EDIT}

    @extend_schema(
        operation_id="accounting_cash_schedules_list",
        responses=CashScheduleSerializer(many=True),
    )
    def get(self, request):
        found = ledgers.of(self.establishment_id)
        if found:
            self.across(found.legal_entity_id)
        rows = CashSchedule.objects.filter(ledger=found).order_by("kind", "label")
        return Response(CashScheduleSerializer(rows, many=True).data)

    @extend_schema(request=CashScheduleInput, responses={201: CashScheduleSerializer})
    def post(self, request):
        data = valid(CashScheduleInput, request)
        row = forecasts.save_schedule(self.ledger().pk, data)
        return Response(CashScheduleSerializer(row).data, status=201)


@headers
class CashScheduleView(AccountingView):
    required = {"PUT": CASH_EDIT, "DELETE": CASH_EDIT}

    @extend_schema(request=CashScheduleEdit, responses=CashScheduleSerializer)
    def put(self, request, pk):
        ledger = self.owned(CashSchedule, pk)
        data = valid(CashScheduleEdit, request)
        row = forecasts.save_schedule(
            ledger.pk, data, schedule_id=pk, expected_version=data.pop("version")
        )
        return Response(CashScheduleSerializer(row).data)

    @extend_schema(responses={204: None})
    def delete(self, request, pk):
        forecasts.remove_schedule(self.owned(CashSchedule, pk).pk, pk)
        return Response(status=204)
