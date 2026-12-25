"""Pièces, coûts, bon du prestataire et indicateurs : /api/v1/maintenance/… (sections 4.4 et 5)."""

from django.http import HttpResponse
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import serializers
from rest_framework.response import Response

from apps.core.errors_identity import PermissionRefused
from apps.socle.services import money

from .models import WorkOrder
from .services import costs, parts, reports, slips
from .views import MaintenanceView, asked, headers, valid
from .work_views import CLOSE, EXECUTE, PLAN, OrderAction, OrderBase, WorkOrderSerializer

READS, ASKS = costs.READS, "purchase_request.create"
QUANTITY = {"max_digits": 18, "decimal_places": 6}


def shown(value, currency) -> str | None:
    """Montant à la précision de la devise ; vide : personne ne l'a donné."""
    return None if value is None else str(money.quantize(value, currency))


class Money(serializers.CharField):
    """Montant en texte ; vide : sans prix connu."""

    def __init__(self, **options):
        super().__init__(read_only=True, allow_null=True, **options)


# Pièces.


class PartPlaceSerializer(serializers.Serializer):
    warehouse_id = serializers.UUIDField()
    name = serializers.CharField()
    quantity = serializers.DecimalField(**QUANTITY)


class PartItemSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    code = serializers.CharField()
    name = serializers.CharField()
    unit = serializers.CharField()
    places = PartPlaceSerializer(many=True, help_text="Dépôts où il en reste")


class PartDepartmentSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    name = serializers.CharField()


class PartOptionsSerializer(serializers.Serializer):
    items = PartItemSerializer(many=True, help_text="Vide sans le module Stock")
    departments = PartDepartmentSerializer(
        many=True, help_text="Services des Achats ; vide sans ce module, ou sans le droit"
    )


class PartInput(serializers.Serializer):
    operation_id = serializers.UUIDField(
        help_text="Donné par l'appareil : renvoyée, la pièce ne sort qu'une fois"
    )
    quantity = serializers.DecimalField(**QUANTITY, min_value=0)
    item_id = serializers.UUIDField(required=False, allow_null=True, help_text="Vide : hors stock")
    warehouse_id = serializers.UUIDField(required=False, allow_null=True)
    label = serializers.CharField(max_length=150, required=False, allow_blank=True)
    unit_cost = serializers.DecimalField(
        max_digits=18, decimal_places=4, min_value=0, required=False, allow_null=True
    )

    def validate(self, data):
        if data.get("item_id") and not data.get("warehouse_id"):
            raise serializers.ValidationError({"warehouse_id": ["Choisissez le dépôt."]})
        return data


class PartUsedInput(serializers.Serializer):
    used = serializers.DecimalField(
        **QUANTITY, min_value=0, help_text="Le reste revient au dépôt ; zéro : tout"
    )


class PartRequestLine(serializers.Serializer):
    item_id = serializers.UUIDField(required=False, allow_null=True)
    label = serializers.CharField(max_length=150, required=False, allow_blank=True)
    quantity = serializers.DecimalField(**QUANTITY, min_value=0)


class PartRequestInput(serializers.Serializer):
    operation_id = serializers.UUIDField()
    department_id = serializers.UUIDField()
    needed_on = serializers.DateField()
    urgent = serializers.BooleanField(required=False, default=False)
    urgency_reason = serializers.CharField(max_length=300, required=False, allow_blank=True)
    lines = PartRequestLine(many=True, allow_empty=False, max_length=50)


@headers
class PartOptionsView(MaintenanceView):
    required = {"GET": EXECUTE}

    @extend_schema(responses=PartOptionsSerializer)
    def get(self, request):
        place = self.establishment_id
        asks = self.rights.has(ASKS, place)
        body = {
            "items": parts.choices(place),
            "departments": parts.departments(place) if asks else [],
        }
        return Response(PartOptionsSerializer(body).data)


@headers
class WorkOrderPartListView(OrderAction):
    required = {"POST": EXECUTE}

    @extend_schema(request=PartInput, responses={201: WorkOrderSerializer})
    def post(self, request, pk):
        return self.done(pk, parts.take, PartInput, worked=True, status=201)


@headers
class WorkOrderPartView(OrderBase):
    required = {"PUT": EXECUTE}

    @extend_schema(request=PartUsedInput, responses=WorkOrderSerializer)
    def put(self, request, pk, part_id):
        self.here(WorkOrder, pk)
        parts.set_used(pk, part_id, manager=self.manager(), **valid(PartUsedInput, request))
        return self.shown(pk)


@headers
class WorkOrderPartRequestView(OrderAction):
    """Demande d'achat pour cet ordre : il faut aussi le droit d'en créer une."""

    required = {"POST": EXECUTE}

    @extend_schema(request=PartRequestInput, responses={201: WorkOrderSerializer})
    def post(self, request, pk):
        self.here(WorkOrder, pk)
        if not self.rights.has(ASKS, self.establishment_id):
            raise PermissionRefused
        return self.done(pk, parts.ask, PartRequestInput, worked=True, status=201)


# Coûts.


class CostPartSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    label = serializers.CharField()
    unit = serializers.CharField()
    used = serializers.DecimalField(**QUANTITY)
    unit_cost = Money()
    total = Money()


class CostExpenseSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    label = serializers.CharField()
    amount = Money()
    invoiced = serializers.BooleanField(help_text="Part d'une facture des Achats")


class WorkOrderCostSerializer(serializers.Serializer):
    currency = serializers.CharField()
    final = serializers.BooleanField(help_text="Arrêté à la clôture")
    minutes = serializers.IntegerField()
    hourly_rate = Money()
    labour = Money()
    parts = Money()
    provider = Money()
    total = Money()
    missing = serializers.ListField(
        child=serializers.ChoiceField(choices=costs.MISSING),
        help_text="Parts sans prix : le total est alors incomplet",
    )
    part_lines = CostPartSerializer(many=True)
    expenses = CostExpenseSerializer(many=True)


class OrderExpenseInput(serializers.Serializer):
    amount = serializers.DecimalField(max_digits=18, decimal_places=4, min_value=0)
    label = serializers.CharField(max_length=200, required=False, allow_blank=True)
    invoice_id = serializers.UUIDField(required=False, allow_null=True)


class ProviderInvoiceSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    number = serializers.CharField()
    supplier = serializers.CharField()
    invoiced_on = serializers.DateField()
    currency = serializers.CharField()
    amount = Money(help_text="Hors taxe récupérable, dans la devise de l'établissement")
    left = Money(help_text="Encore sur aucun ordre")


@headers
class WorkOrderCostView(MaintenanceView):
    required = {"GET": READS}

    @extend_schema(responses=WorkOrderCostSerializer)
    def get(self, request, pk):
        order = self.here(WorkOrder, pk)
        found = costs.of(order)
        code = found.currency
        names = ("hourly_rate", "labour", "parts", "provider", "total")
        body = {
            "currency": code,
            "final": found.final,
            "minutes": found.minutes,
            "missing": found.missing,
            **{name: shown(getattr(found, name), code) for name in names},
            "part_lines": [
                {
                    "id": part.pk,
                    "label": part.label,
                    "unit": part.unit,
                    "used": part.used,
                    "unit_cost": shown(part.unit_cost, code),
                    "total": None
                    if part.unit_cost is None
                    else shown(part.used * part.unit_cost, code),
                }
                for part in order.parts.order_by("created_at")
            ],
            "expenses": [
                {
                    "id": row.pk,
                    "label": row.label,
                    "amount": shown(row.amount, code),
                    "invoiced": row.invoice_ref is not None,
                }
                for row in order.expenses.order_by("created_at")
            ],
        }
        return Response(WorkOrderCostSerializer(body).data)


@headers
class WorkOrderExpenseListView(OrderAction):
    required = {"POST": CLOSE}

    @extend_schema(request=OrderExpenseInput, responses={201: WorkOrderSerializer})
    def post(self, request, pk):
        return self.done(pk, costs.add_expense, OrderExpenseInput, status=201)


@headers
class WorkOrderExpenseView(OrderBase):
    required = {"DELETE": CLOSE}

    @extend_schema(responses=WorkOrderSerializer)
    def delete(self, request, pk, expense_id):
        self.here(WorkOrder, pk)
        costs.remove_expense(pk, expense_id)
        return self.shown(pk)


@headers
class ProviderInvoiceView(MaintenanceView):
    """Factures à rattacher ; vide sans le module Achats."""

    required = {"GET": READS}

    @extend_schema(
        operation_id="maintenance_provider_invoices_list",
        parameters=[OpenApiParameter("search", str)],
        responses=ProviderInvoiceSerializer(many=True),
    )
    def get(self, request):
        found = costs.invoices(self.establishment_id, request.query_params.get("search", ""))
        for row in found:
            row |= {name: shown(row[name], row["currency"]) for name in ("amount", "left")}
        return Response(ProviderInvoiceSerializer(found, many=True).data)


@headers
class WorkOrderSlipView(MaintenanceView):
    """Bon d'intervention du prestataire, sans prix ni nom de client."""

    required = {"GET": PLAN}

    @extend_schema(responses={(200, "application/pdf"): OpenApiTypes.BINARY})
    def get(self, request, pk):
        slip = slips.render(self.here(WorkOrder, pk))
        response = HttpResponse(slip["pdf"], content_type="application/pdf")
        response["Content-Disposition"] = f'inline; filename="{slip["name"]}"'
        return response


# Indicateurs (E188).


class CostReportFilters(serializers.Serializer):
    start = serializers.DateField(required=False, help_text="Vide : 90 jours jusqu'à la fin")
    end = serializers.DateField(required=False, help_text="Vide : aujourd'hui")


class CostTotalSerializer(serializers.Serializer):
    labour = Money()
    parts = Money()
    provider = Money()
    total = Money()
    orders = serializers.IntegerField()
    incomplete = serializers.IntegerField(help_text="Ordres dont une part n'a pas de prix")


class CostKindSerializer(CostTotalSerializer):
    kind = serializers.ChoiceField(choices=WorkOrder.Kind.choices)


class LostNightsSerializer(serializers.Serializer):
    name = serializers.CharField()
    nights = serializers.IntegerField()


class EquipmentCostSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    code = serializers.CharField()
    name = serializers.CharField()
    orders = serializers.IntegerField()
    cost = Money(help_text="Dans la période")
    total = Money(help_text="Depuis le début")
    purchase_value = Money()
    incomplete = serializers.IntegerField()


class RepeatedFailureSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    code = serializers.CharField()
    name = serializers.CharField()
    failures = serializers.IntegerField()


class CapitaliseSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    number = serializers.CharField()
    title = serializers.CharField()
    total = Money()


class MaintenanceReportSerializer(serializers.Serializer):
    start = serializers.DateField()
    end = serializers.DateField()
    currency = serializers.CharField()
    takeup_minutes = serializers.IntegerField(
        allow_null=True, help_text="Moyenne du signalement au début du travail ; vide : aucun"
    )
    takeup_count = serializers.IntegerField()
    repair_minutes = serializers.IntegerField(
        allow_null=True, help_text="Moyenne du début à la fin, hors attente"
    )
    repair_count = serializers.IntegerField()
    preventive_due = serializers.IntegerField()
    preventive_on_time = serializers.IntegerField()
    preventive_skipped = serializers.IntegerField(help_text="Sautés avec un motif, à part")
    lost_nights = serializers.IntegerField()
    rooms = LostNightsSerializer(many=True)
    costs = CostTotalSerializer(help_text="Ordres clôturés dans la période")
    kinds = CostKindSerializer(many=True)
    equipment = EquipmentCostSerializer(many=True)
    repeated = RepeatedFailureSerializer(
        many=True, help_text="Trois pannes ou plus dans les 90 jours avant la fin"
    )
    to_capitalise = CapitaliseSerializer(many=True)


@headers
class MaintenanceReportView(MaintenanceView):
    required = {"GET": READS}

    @extend_schema(parameters=[CostReportFilters], responses=MaintenanceReportSerializer)
    def get(self, request):
        found = reports.of_period(self.establishment_id, **asked(CostReportFilters, request))
        code = found["currency"]

        def priced(row, names=reports.PARTS):
            return {**row, **{name: shown(row[name], code) for name in names}}

        found["costs"] = priced(found["costs"])
        found["kinds"] = [priced(row) for row in found["kinds"]]
        found["equipment"] = [
            priced(row, ("cost", "total", "purchase_value")) for row in found["equipment"]
        ]
        found["to_capitalise"] = [
            {
                "id": row.pk,
                "number": row.number,
                "title": row.title,
                "total": shown(row.total_cost, row.cost_currency),
            }
            for row in found["to_capitalise"]
        ]
        return Response(MaintenanceReportSerializer(found).data)
