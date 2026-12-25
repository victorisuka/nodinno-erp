"""Plans d'entretien, contrats et contrôles obligatoires : /api/v1/maintenance/… (E186 et E187)."""

from django.db.models import Prefetch
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema, extend_schema_field
from rest_framework import serializers
from rest_framework.parsers import MultiPartParser
from rest_framework.response import Response

from apps.core.services import approvals, uploads
from apps.socle.services import money

from .models import (
    Contract,
    Equipment,
    Inspection,
    InspectionReport,
    ListStatus,
    Plan,
    PlanSkip,
    PlanTarget,
    Priority,
    Team,
    WorkOrder,
)
from .services import common, contracts, equipment, inspections, plans
from .views import (
    ArchivedFilter,
    MaintenanceFileInput,
    MaintenanceOptionsSerializer,
    MaintenancePersonSerializer,
    MaintenanceTeamSerializer,
    MaintenanceVersionInput,
    MaintenanceView,
    asked,
    headers,
    names,
    options,
    sent,
    team_rows,
    technicians,
    valid,
)

MANAGE = "maintenance_plan.manage"
VIEW, EDIT = "maintenance_contract.view", "maintenance_contract.edit"


class MaintenanceArchiveInput(MaintenanceVersionInput):
    archived = serializers.BooleanField()


class ForeseenOrderSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    number = serializers.CharField()
    status = serializers.ChoiceField(choices=WorkOrder.Status.choices)
    missed = serializers.IntegerField(help_text="Passages manqués depuis sa création")


def open_order(rows):
    return next((o for o in rows if o.status not in WorkOrder.ENDED), None)


# Plans.


class PlanTaskSerializer(serializers.Serializer):
    label = serializers.CharField(max_length=200)
    needs_photo = serializers.BooleanField(required=False, default=False)


class PlanTargetSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    name = serializers.SerializerMethodField()
    location = serializers.SerializerMethodField()
    next_due_on = serializers.DateField(allow_null=True)
    meter_used = serializers.SerializerMethodField(
        help_text="Compteur parcouru depuis le dernier passage ; vide : aucun relevé"
    )
    meter_unit = serializers.CharField(source="equipment.meter_unit", default="")
    order = serializers.SerializerMethodField()

    def get_name(self, row) -> str:
        item = row.equipment
        return f"{item.name} ({item.code})" if item else row.location.name

    def get_location(self, row) -> str:
        place = row.equipment.location_id if row.equipment else row.location_id
        return self.context["paths"].get(place, "")

    def get_meter_used(self, row) -> str | None:
        value = row.equipment.meter_value if row.equipment else None
        if value is None or row.meter_base is None or not row.plan.meter_step:
            return None
        return f"{(value - row.meter_base).normalize():f}"

    @extend_schema_field(ForeseenOrderSerializer(allow_null=True))
    def get_order(self, row):
        found = open_order(row.orders.all())
        return ForeseenOrderSerializer(found).data if found else None


class PlanRowSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    name = serializers.CharField()
    scope = serializers.ChoiceField(choices=Plan.Scope.choices)
    subject = serializers.SerializerMethodField(help_text="Équipement, famille ou lieu suivi")
    interval = serializers.IntegerField(allow_null=True)
    unit = serializers.ChoiceField(choices=Plan.Unit.choices, allow_blank=True)
    meter_step = serializers.DecimalField(max_digits=14, decimal_places=2, allow_null=True)
    assignee = serializers.SerializerMethodField()
    next_due_on = serializers.SerializerMethodField()
    followed = serializers.SerializerMethodField(help_text="Équipements ou lieux suivis")
    late = serializers.SerializerMethodField(help_text="Ordres ouverts avec un passage manqué")
    status = serializers.ChoiceField(choices=ListStatus.choices)
    version = serializers.IntegerField()

    def _active(self, row):
        return [t for t in row.targets.all() if t.active]

    def get_subject(self, row) -> str:
        if row.equipment_id:
            return f"{row.equipment.name} ({row.equipment.code})"
        place = self.context["paths"].get(row.location_id, "")
        if row.family_id:
            return f"{row.family.name} · {place}" if place else row.family.name
        return place

    def get_assignee(self, row) -> str:
        if row.team_id:
            return row.team.name
        if row.contract_id:
            return row.contract.supplier_name
        return row.provider_name or self.context["names"].get(row.assignee_id, "")

    @extend_schema_field(serializers.DateField(allow_null=True))
    def get_next_due_on(self, row):
        days = [t.next_due_on for t in self._active(row) if t.next_due_on]
        return min(days).isoformat() if days else None

    def get_followed(self, row) -> int:
        return len(self._active(row))

    def get_late(self, row) -> int:
        found = (open_order(t.orders.all()) for t in row.targets.all())
        return sum(1 for order in found if order and order.missed)


class PlanSkipSerializer(serializers.Serializer):
    due_on = serializers.DateField(allow_null=True)
    reason = serializers.CharField()
    name = serializers.SerializerMethodField()
    by = serializers.SerializerMethodField()
    at = serializers.DateTimeField(source="created_at")

    def get_name(self, row) -> str:
        return PlanTargetSerializer.get_name(self, row.target)

    def get_by(self, row) -> str:
        return self.context["names"].get(row.skipped_by_id, "")


class MaintenancePlanSerializer(PlanRowSerializer):
    equipment_id = serializers.UUIDField(allow_null=True)
    family_id = serializers.UUIDField(allow_null=True)
    location_id = serializers.UUIDField(allow_null=True)
    starts_on = serializers.DateField(allow_null=True)
    anchor = serializers.ChoiceField(choices=Plan.Anchor.choices)
    lead_days = serializers.IntegerField(allow_null=True)
    avoided_months = serializers.ListField(child=serializers.IntegerField())
    priority = serializers.ChoiceField(choices=Priority.choices)
    expected_minutes = serializers.IntegerField(allow_null=True)
    parts = serializers.CharField()
    safety = serializers.CharField()
    assignee_kind = serializers.ChoiceField(choices=WorkOrder.Assignee.choices, allow_blank=True)
    user_id = serializers.UUIDField(source="assignee_id", allow_null=True)
    team_id = serializers.UUIDField(allow_null=True)
    contract_id = serializers.UUIDField(allow_null=True)
    provider_id = serializers.UUIDField(source="provider_ref", allow_null=True)
    provider_name = serializers.CharField()
    tasks = PlanTaskSerializer(many=True)
    targets = serializers.SerializerMethodField()
    skips = serializers.SerializerMethodField()

    @extend_schema_field(PlanTargetSerializer(many=True))
    def get_targets(self, row):
        return PlanTargetSerializer(self._active(row), many=True, context=self.context).data

    @extend_schema_field(PlanSkipSerializer(many=True))
    def get_skips(self, row):
        return PlanSkipSerializer(self.context["skips"], many=True, context=self.context).data


class MaintenancePlanInput(serializers.Serializer):
    name = serializers.CharField(max_length=120)
    scope = serializers.ChoiceField(choices=Plan.Scope.choices)
    equipment_id = serializers.UUIDField(required=False, allow_null=True)
    family_id = serializers.UUIDField(required=False, allow_null=True)
    location_id = serializers.UUIDField(required=False, allow_null=True)
    interval = serializers.IntegerField(
        required=False, allow_null=True, min_value=1, max_value=1000
    )
    unit = serializers.ChoiceField(choices=Plan.Unit.choices, required=False, allow_blank=True)
    starts_on = serializers.DateField(
        required=False, allow_null=True, help_text="Premier passage ; le rythme se compte de là"
    )
    meter_step = serializers.DecimalField(
        max_digits=14, decimal_places=2, required=False, allow_null=True, min_value=1
    )
    anchor = serializers.ChoiceField(choices=Plan.Anchor.choices, required=False)
    lead_days = serializers.IntegerField(
        required=False,
        allow_null=True,
        min_value=0,
        max_value=90,
        help_text="Vide : l'avance réglée pour l'établissement",
    )
    avoided_months = serializers.ListField(
        child=serializers.IntegerField(min_value=1, max_value=12), required=False
    )
    priority = serializers.ChoiceField(choices=Priority.choices, required=False)
    expected_minutes = serializers.IntegerField(
        required=False, allow_null=True, min_value=0, max_value=60000
    )
    parts = serializers.CharField(max_length=500, required=False, allow_blank=True)
    safety = serializers.CharField(max_length=2000, required=False, allow_blank=True)
    assignee_kind = serializers.ChoiceField(
        choices=WorkOrder.Assignee.choices, required=False, allow_blank=True
    )
    user_id = serializers.UUIDField(required=False, allow_null=True)
    team_id = serializers.UUIDField(required=False, allow_null=True)
    contract_id = serializers.UUIDField(required=False, allow_null=True)
    provider_id = serializers.UUIDField(required=False, allow_null=True)
    provider_name = serializers.CharField(max_length=150, required=False, allow_blank=True)
    tasks = PlanTaskSerializer(many=True, required=False)


class MaintenancePlanEdit(MaintenancePlanInput, MaintenanceVersionInput):
    pass


class PlanSkipInput(MaintenanceVersionInput):
    reason = serializers.CharField(max_length=300)
    target_ids = serializers.ListField(
        child=serializers.UUIDField(), required=False, help_text="Vide : tout ce que le plan suit"
    )


class ContractChoiceSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    name = serializers.CharField()
    supplier_name = serializers.CharField()


class PlanOptionsSerializer(MaintenanceOptionsSerializer):
    technicians = MaintenancePersonSerializer(many=True)
    teams = MaintenanceTeamSerializer(many=True)
    suppliers = MaintenancePersonSerializer(many=True)
    contracts = ContractChoiceSerializer(many=True)


class LoadRowSerializer(serializers.Serializer):
    assignee_kind = serializers.ChoiceField(choices=WorkOrder.Assignee.choices, allow_blank=True)
    name = serializers.CharField(allow_blank=True)
    minutes = serializers.ListField(child=serializers.IntegerField())
    orders = serializers.ListField(child=serializers.IntegerField())


class PlanLoadSerializer(serializers.Serializer):
    weeks = serializers.ListField(child=serializers.DateField(), help_text="Lundis")
    rows = LoadRowSerializer(many=True)


class PlanRunSerializer(serializers.Serializer):
    created = serializers.IntegerField(help_text="Ordres créés")


class PlanBase(MaintenanceView):
    def loaded(self, rows):
        targets = PlanTarget.objects.select_related("equipment", "location", "plan").order_by(
            "equipment__name", "location__name", "pk"
        )
        opened = WorkOrder.objects.exclude(status__in=WorkOrder.ENDED)
        return rows.select_related("equipment", "family", "team", "contract").prefetch_related(
            Prefetch("targets", targets.prefetch_related(Prefetch("orders", opened)))
        )

    def shown(self, pk, status=200):
        rows = self.loaded(plans.of_place(self.establishment_id)).prefetch_related("tasks")
        row = rows.get(pk=pk)
        skips = list(
            PlanSkip.objects.filter(target__plan=row)
            .select_related("target__equipment", "target__location")
            .order_by("-created_at")[:20]
        )
        context = {
            "paths": self.paths(),
            "names": names({row.assignee_id, *(skip.skipped_by_id for skip in skips)}),
            "skips": skips,
        }
        return Response(MaintenancePlanSerializer(row, context=context).data, status=status)


@headers
class PlanListView(PlanBase):
    required = {"GET": MANAGE, "POST": MANAGE}

    @extend_schema(
        operation_id="maintenance_plans_list",
        parameters=[ArchivedFilter],
        responses=PlanRowSerializer(many=True),
    )
    def get(self, request):
        rows = plans.of_place(self.establishment_id)
        if not asked(ArchivedFilter, request)["archived"]:
            rows = rows.filter(status=ListStatus.ACTIVE)
        rows = list(self.loaded(rows).order_by("name"))
        context = {"paths": self.paths(), "names": names({r.assignee_id for r in rows})}
        return Response(PlanRowSerializer(rows, many=True, context=context).data)

    @extend_schema(request=MaintenancePlanInput, responses={201: MaintenancePlanSerializer})
    def post(self, request):
        row = plans.create(self.establishment_id, **valid(MaintenancePlanInput, request))
        return self.shown(row.pk, 201)


@headers
class PlanView(PlanBase):
    required = {"GET": MANAGE, "PUT": MANAGE}

    @extend_schema(responses=MaintenancePlanSerializer)
    def get(self, request, pk):
        return self.shown(pk)

    @extend_schema(request=MaintenancePlanEdit, responses=MaintenancePlanSerializer)
    def put(self, request, pk):
        self.here(Plan, pk)
        data = valid(MaintenancePlanEdit, request)
        plans.update(pk, expected_version=data.pop("version"), **data)
        return self.shown(pk)


@headers
class PlanArchiveView(PlanBase):
    required = {"POST": MANAGE}

    @extend_schema(request=MaintenanceArchiveInput, responses=MaintenancePlanSerializer)
    def post(self, request, pk):
        self.here(Plan, pk)
        data = valid(MaintenanceArchiveInput, request)
        plans.archive(pk, expected_version=data["version"], archived=data["archived"])
        return self.shown(pk)


@headers
class PlanSkipView(PlanBase):
    required = {"POST": MANAGE}

    @extend_schema(request=PlanSkipInput, responses=MaintenancePlanSerializer)
    def post(self, request, pk):
        self.here(Plan, pk)
        data = valid(PlanSkipInput, request)
        plans.skip(pk, expected_version=data.pop("version"), **data)
        return self.shown(pk)


@headers
class PlanOptionsView(MaintenanceView):
    required = {"GET": MANAGE}

    @extend_schema(responses=PlanOptionsSerializer)
    def get(self, request):
        place = self.establishment_id
        teams = Team.objects.filter(establishment_id=place, status=ListStatus.ACTIVE)
        body = {
            **options(place),
            "technicians": technicians(place),
            "teams": team_rows(teams),
            "suppliers": equipment.suppliers(place),
            "contracts": contracts.of_place(place)
            .filter(status=ListStatus.ACTIVE)
            .order_by("name"),
        }
        return Response(PlanOptionsSerializer(body).data)


@headers
class PlanLoadView(MaintenanceView):
    required = {"GET": MANAGE}

    @extend_schema(responses=PlanLoadSerializer)
    def get(self, request):
        found = plans.load(self.establishment_id)
        people = names({row["assignee_id"] for row in found["rows"]})
        for row in found["rows"]:
            row["name"] = row["name"] or people.get(row["assignee_id"], "")
        found["rows"].sort(key=lambda row: (row["assignee_kind"] == "", row["name"]))
        return Response(PlanLoadSerializer(found).data)


@headers
class PlanRunView(MaintenanceView):
    """Crée tout de suite ce que la tâche planifiée créerait ; sans effet la seconde fois."""

    required = {"POST": MANAGE}

    @extend_schema(request=None, responses=PlanRunSerializer)
    def post(self, request):
        place = self.establishment_id
        return Response({"created": plans.run(place) + inspections.run(place)})


# Contrats.


class CoveredSerializer(serializers.Serializer):
    id = serializers.UUIDField(source="equipment.id")
    code = serializers.CharField(source="equipment.code")
    name = serializers.CharField(source="equipment.name")


class MaintenanceContractSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    name = serializers.CharField()
    reference = serializers.CharField()
    supplier_id = serializers.UUIDField(source="supplier_ref", allow_null=True)
    supplier_name = serializers.CharField()
    contact = serializers.CharField()
    starts_on = serializers.DateField()
    ends_on = serializers.DateField(allow_null=True)
    days_left = serializers.SerializerMethodField(help_text="Négatif : la fin est passée")
    tacit_renewal = serializers.BooleanField()
    visits_per_year = serializers.IntegerField(allow_null=True)
    response_hours = serializers.IntegerField(allow_null=True)
    amount = serializers.SerializerMethodField()
    currency = serializers.CharField()
    note = serializers.CharField()
    has_file = serializers.SerializerMethodField()
    equipment = CoveredSerializer(source="covered", many=True)
    status = serializers.ChoiceField(choices=ListStatus.choices)
    version = serializers.IntegerField()

    def get_days_left(self, row) -> int | None:
        return (row.ends_on - self.context["today"]).days if row.ends_on else None

    def get_amount(self, row) -> str | None:
        return None if row.amount is None else str(money.quantize(row.amount, row.currency))

    def get_has_file(self, row) -> bool:
        return row.file_id is not None


class MaintenanceContractInput(serializers.Serializer):
    name = serializers.CharField(max_length=120)
    reference = serializers.CharField(max_length=60, required=False, allow_blank=True)
    supplier_id = serializers.UUIDField(required=False, allow_null=True)
    supplier_name = serializers.CharField(max_length=150, required=False, allow_blank=True)
    contact = serializers.CharField(max_length=200, required=False, allow_blank=True)
    starts_on = serializers.DateField()
    ends_on = serializers.DateField(required=False, allow_null=True)
    tacit_renewal = serializers.BooleanField(required=False, default=False)
    visits_per_year = serializers.IntegerField(
        required=False, allow_null=True, min_value=0, max_value=366
    )
    response_hours = serializers.IntegerField(
        required=False, allow_null=True, min_value=0, max_value=8784
    )
    amount = serializers.DecimalField(
        max_digits=18, decimal_places=4, required=False, allow_null=True, min_value=0
    )
    note = serializers.CharField(max_length=500, required=False, allow_blank=True)
    equipment_ids = serializers.ListField(child=serializers.UUIDField(), required=False)


class MaintenanceContractEdit(MaintenanceContractInput, MaintenanceVersionInput):
    pass


class ContractOptionsSerializer(MaintenanceOptionsSerializer):
    suppliers = MaintenancePersonSerializer(many=True)
    currency = serializers.CharField()


@headers
class ContractOptionsView(MaintenanceView):
    """Lieux, équipements et prestataires, pour un contrat ou un contrôle."""

    required = {"GET": EDIT}

    @extend_schema(responses=ContractOptionsSerializer)
    def get(self, request):
        place = self.establishment_id
        body = {
            **options(place),
            "suppliers": equipment.suppliers(place),
            "currency": approvals.currency_of(place),
        }
        return Response(ContractOptionsSerializer(body).data)


class ContractBase(MaintenanceView):
    def rows(self):
        return contracts.of_place(self.establishment_id).prefetch_related("covered__equipment")

    def context(self) -> dict:
        return {"today": common.today(self.establishment_id)}

    def shown(self, pk, status=200):
        row = self.rows().get(pk=pk)
        data = MaintenanceContractSerializer(row, context=self.context()).data
        return Response(data, status=status)


@headers
class ContractListView(ContractBase):
    required = {"GET": VIEW, "POST": EDIT}

    @extend_schema(
        operation_id="maintenance_contracts_list",
        parameters=[ArchivedFilter],
        responses=MaintenanceContractSerializer(many=True),
    )
    def get(self, request):
        rows = self.rows()
        if not asked(ArchivedFilter, request)["archived"]:
            rows = rows.filter(status=ListStatus.ACTIVE)
        return Response(
            MaintenanceContractSerializer(
                rows.order_by("name", "pk"), many=True, context=self.context()
            ).data
        )

    @extend_schema(request=MaintenanceContractInput, responses={201: MaintenanceContractSerializer})
    def post(self, request):
        row = contracts.create(self.establishment_id, **valid(MaintenanceContractInput, request))
        return self.shown(row.pk, 201)


@headers
class ContractView(ContractBase):
    required = {"GET": VIEW, "PUT": EDIT}

    @extend_schema(responses=MaintenanceContractSerializer)
    def get(self, request, pk):
        return self.shown(pk)

    @extend_schema(request=MaintenanceContractEdit, responses=MaintenanceContractSerializer)
    def put(self, request, pk):
        self.here(Contract, pk)
        data = valid(MaintenanceContractEdit, request)
        contracts.update(pk, expected_version=data.pop("version"), **data)
        return self.shown(pk)


@headers
class ContractArchiveView(ContractBase):
    required = {"POST": EDIT}

    @extend_schema(request=MaintenanceArchiveInput, responses=MaintenanceContractSerializer)
    def post(self, request, pk):
        self.here(Contract, pk)
        data = valid(MaintenanceArchiveInput, request)
        contracts.archive(pk, expected_version=data["version"], archived=data["archived"])
        return self.shown(pk)


@headers
class ContractFileView(ContractBase):
    required = {"GET": VIEW, "POST": EDIT}
    parser_classes = [MultiPartParser]

    @extend_schema(responses={(200, "application/pdf"): OpenApiTypes.BINARY, 204: None})
    def get(self, request, pk):
        return sent(self.here(Contract, pk).file)

    @extend_schema(
        request={"multipart/form-data": MaintenanceFileInput},
        responses=MaintenanceContractSerializer,
    )
    def post(self, request, pk):
        self.here(Contract, pk)
        contracts.attach(pk, MaintenanceFileInput.content(request))
        return self.shown(pk)


# Contrôles obligatoires.


class InspectionReportSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    due_on = serializers.DateField()
    done_on = serializers.DateField()
    next_due_on = serializers.DateField()
    body_name = serializers.CharField()
    outcome = serializers.ChoiceField(choices=InspectionReport.Outcome.choices)
    remarks = serializers.CharField()
    added_by = serializers.SerializerMethodField()
    added_at = serializers.DateTimeField(source="created_at")

    def get_added_by(self, row) -> str:
        return self.context["names"].get(row.added_by_id, "")


class InspectionSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    name = serializers.CharField()
    equipment = serializers.SerializerMethodField()
    equipment_out = serializers.SerializerMethodField(
        help_text="Équipement sorti du parc : le contrôle ne compte plus"
    )
    location = serializers.SerializerMethodField()
    body_id = serializers.UUIDField(source="body_ref", allow_null=True)
    body_name = serializers.CharField()
    interval_months = serializers.IntegerField()
    next_due_on = serializers.DateField()
    days_left = serializers.SerializerMethodField(help_text="Négatif : contrôle dépassé")
    note = serializers.CharField()
    order = serializers.SerializerMethodField(help_text="Ordre ouvert pour ce contrôle")
    reports = serializers.SerializerMethodField()
    status = serializers.ChoiceField(choices=ListStatus.choices)
    archive_reason = serializers.CharField()
    version = serializers.IntegerField()

    def get_equipment(self, row) -> str:
        return f"{row.equipment.name} ({row.equipment.code})" if row.equipment else ""

    def get_equipment_out(self, row) -> bool:
        return row.equipment is not None and row.equipment.status == Equipment.Status.OUT

    def get_location(self, row) -> str:
        place = row.equipment.location_id if row.equipment else row.location_id
        return self.context["paths"].get(place, "")

    def get_days_left(self, row) -> int:
        return (row.next_due_on - self.context["today"]).days

    @extend_schema_field(ForeseenOrderSerializer(allow_null=True))
    def get_order(self, row):
        found = open_order(row.orders.all())
        return ForeseenOrderSerializer(found).data if found else None

    @extend_schema_field(InspectionReportSerializer(many=True))
    def get_reports(self, row):
        return InspectionReportSerializer(row.reports.all(), many=True, context=self.context).data


class InspectionText(serializers.Serializer):
    name = serializers.CharField(max_length=120)
    interval_months = serializers.IntegerField(min_value=1, max_value=240)
    next_due_on = serializers.DateField()
    body_id = serializers.UUIDField(required=False, allow_null=True)
    body_name = serializers.CharField(max_length=150, required=False, allow_blank=True)
    note = serializers.CharField(max_length=500, required=False, allow_blank=True)


class InspectionInput(InspectionText):
    equipment_id = serializers.UUIDField(required=False, allow_null=True)
    location_id = serializers.UUIDField(required=False, allow_null=True)


class InspectionEdit(InspectionText, MaintenanceVersionInput):
    pass


class InspectionArchiveInput(MaintenanceArchiveInput):
    reason = serializers.CharField(max_length=300, required=False, allow_blank=True)


class InspectionReportInput(MaintenanceVersionInput):
    file = serializers.FileField()
    done_on = serializers.DateField()
    outcome = serializers.ChoiceField(choices=InspectionReport.Outcome.choices)
    body_name = serializers.CharField(max_length=150, required=False, allow_blank=True)
    next_due_on = serializers.DateField(
        required=False, help_text="Vide : la date du contrôle plus la fréquence"
    )
    remarks = serializers.CharField(max_length=2000, required=False, allow_blank=True)


class InspectionBase(MaintenanceView):
    def lines(self, rows):
        opened = WorkOrder.objects.exclude(status__in=WorkOrder.ENDED)
        rows = list(
            rows.select_related("equipment").prefetch_related(
                Prefetch("orders", opened),
                Prefetch("reports", InspectionReport.objects.order_by("-done_on", "-created_at")),
            )
        )
        context = {
            "today": common.today(self.establishment_id),
            "paths": self.paths(),
            "names": names({report.added_by_id for row in rows for report in row.reports.all()}),
        }
        return InspectionSerializer(rows, many=True, context=context).data

    def shown(self, pk, status=200):
        self.here(Inspection, pk)
        rows = inspections.of_place(self.establishment_id).filter(pk=pk)
        return Response(self.lines(rows)[0], status=status)


@headers
class InspectionListView(InspectionBase):
    required = {"GET": VIEW, "POST": EDIT}

    @extend_schema(
        operation_id="maintenance_inspections_list",
        parameters=[ArchivedFilter],
        responses=InspectionSerializer(many=True),
    )
    def get(self, request):
        rows = inspections.of_place(self.establishment_id)
        if not asked(ArchivedFilter, request)["archived"]:
            rows = rows.filter(status=ListStatus.ACTIVE)
        return Response(self.lines(rows.order_by("next_due_on", "name")))

    @extend_schema(request=InspectionInput, responses={201: InspectionSerializer})
    def post(self, request):
        row = inspections.create(self.establishment_id, **valid(InspectionInput, request))
        return self.shown(row.pk, 201)


@headers
class InspectionView(InspectionBase):
    required = {"GET": VIEW, "PUT": EDIT}

    @extend_schema(responses=InspectionSerializer)
    def get(self, request, pk):
        return self.shown(pk)

    @extend_schema(request=InspectionEdit, responses=InspectionSerializer)
    def put(self, request, pk):
        self.here(Inspection, pk)
        data = valid(InspectionEdit, request)
        inspections.update(pk, expected_version=data.pop("version"), **data)
        return self.shown(pk)


@headers
class InspectionArchiveView(InspectionBase):
    required = {"POST": EDIT}

    @extend_schema(request=InspectionArchiveInput, responses=InspectionSerializer)
    def post(self, request, pk):
        self.here(Inspection, pk)
        data = valid(InspectionArchiveInput, request)
        inspections.archive(pk, expected_version=data.pop("version"), **data)
        return self.shown(pk)


@headers
class InspectionReportsView(InspectionBase):
    required = {"POST": EDIT}
    parser_classes = [MultiPartParser]

    @extend_schema(
        request={"multipart/form-data": InspectionReportInput},
        responses={201: InspectionSerializer},
    )
    def post(self, request, pk):
        self.here(Inspection, pk)
        data = valid(InspectionReportInput, request)
        content = data.pop("file").read(uploads.MAX_BYTES + 1)
        inspections.report(pk, content, expected_version=data.pop("version"), **data)
        return self.shown(pk, 201)


@headers
class InspectionReportView(MaintenanceView):
    required = {"GET": VIEW}

    @extend_schema(responses={(200, "application/pdf"): OpenApiTypes.BINARY})
    def get(self, request, pk):
        found = InspectionReport.objects.select_related("file").get(
            pk=pk, inspection__establishment_id=self.establishment_id
        )
        return sent(found.file)
