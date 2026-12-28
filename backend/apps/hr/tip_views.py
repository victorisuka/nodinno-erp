"""Pourboires (E229) et rapports (E231)."""

from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.response import Response

from apps.socle.models import Currency

from . import pdf
from .contract_views import sent
from .models import (
    Assignment,
    ContractKind,
    Department,
    ListStatus,
    Position,
    TipMethod,
    TipPool,
)
from .services import deadlines, forecasts, reports, tips
from .swap_views import HrRowVersionFilter
from .views import HrOptionSerializer, HrView, asked, headers, named, valid

MANAGE = tips.MANAGE
MONEY = {"max_digits": 16, "decimal_places": 2}


# Pourboires.


class TipWeightSerializer(serializers.Serializer):
    position_id = serializers.UUIDField()
    position = serializers.CharField(source="position.name")
    weight = serializers.DecimalField(5, 2)


class TipRuleSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    outlet_id = serializers.UUIDField(source="outlet_ref", allow_null=True)
    outlet = serializers.CharField(source="outlet_name", help_text="Vide : saisis à la main")
    method = serializers.ChoiceField(choices=TipMethod.choices)
    valid_from = serializers.DateField()
    departments = serializers.SerializerMethodField()
    weights = TipWeightSerializer(many=True)

    def get_departments(self, row) -> list[str]:
        return sorted(d.department.name for d in row.departments.all())


class TipPendingSerializer(serializers.Serializer):
    outlet_id = serializers.UUIDField()
    outlet = serializers.CharField()
    currency = serializers.CharField()
    first = serializers.DateField()
    last = serializers.DateField()
    amount = serializers.DecimalField(**MONEY)


class TipPoolRowSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    outlet = serializers.CharField(source="outlet_name")
    starts_on = serializers.DateField()
    ends_on = serializers.DateField()
    amount = serializers.DecimalField(**MONEY)
    currency = serializers.CharField()
    status = serializers.ChoiceField(choices=TipPool.Status.choices)
    version = serializers.IntegerField()


class TipOptionsSerializer(serializers.Serializer):
    outlets = HrOptionSerializer(many=True)
    departments = HrOptionSerializer(many=True)
    positions = HrOptionSerializer(many=True)
    people = HrOptionSerializer(many=True)
    currencies = serializers.ListField(child=serializers.CharField())


class TipDeskSerializer(serializers.Serializer):
    pending = TipPendingSerializer(many=True, help_text="Encaissés, pas encore répartis")
    pools = TipPoolRowSerializer(many=True)
    rules = TipRuleSerializer(many=True)
    options = TipOptionsSerializer()


class TipShareSerializer(serializers.Serializer):
    employee = serializers.CharField()
    minutes = serializers.IntegerField()
    parts = serializers.DecimalField(14, 4)
    amount = serializers.DecimalField(**MONEY)


class TipLineSerializer(serializers.Serializer):
    day = serializers.DateField()
    server = serializers.CharField(source="server_name")
    amount = serializers.DecimalField(**MONEY, help_text="Négatif : repris au client")


class TipPoolSerializer(TipPoolRowSerializer):
    manual = serializers.SerializerMethodField(help_text="Saisi à la main")
    methods = serializers.SerializerMethodField()
    created_by = serializers.SerializerMethodField()
    distributed_by = serializers.SerializerMethodField()
    distributed_at = serializers.DateTimeField(allow_null=True)
    waiting = serializers.SerializerMethodField(help_text="Journées encore sans validation")
    mine = serializers.SerializerMethodField(help_text="La personne y a une part")
    shares = serializers.SerializerMethodField()
    lines = serializers.SerializerMethodField()

    def get_manual(self, row) -> bool:
        return row.outlet_ref is None

    def get_methods(self, row) -> list[str]:
        return tips.methods(row)

    def get_created_by(self, row) -> str:
        return named(row.created_by)

    def get_distributed_by(self, row) -> str:
        return named(row.distributed_by)

    def get_waiting(self, row) -> int:
        return tips.waiting(row) if row.status == TipPool.Status.COMPUTED else 0

    def get_mine(self, row) -> bool:
        return tips.is_own(self.context["rights"], row)

    def get_shares(self, row) -> TipShareSerializer(many=True):
        return TipShareSerializer(tips.shares(row), many=True).data

    def get_lines(self, row) -> TipLineSerializer(many=True):
        return TipLineSerializer(row.lines.order_by("day", "server_name"), many=True).data


class TipManualLineInput(serializers.Serializer):
    day = serializers.DateField()
    employee_id = serializers.UUIDField(required=False, allow_null=True)
    amount = serializers.DecimalField(**MONEY)


class TipPoolInput(serializers.Serializer):
    """Avec un point de vente, l'ERP lit ses encaissements ; sinon, les montants sont saisis."""

    outlet_id = serializers.UUIDField(required=False, allow_null=True)
    label = serializers.CharField(max_length=100, required=False, allow_blank=True)
    currency = serializers.CharField(max_length=3)
    starts_on = serializers.DateField()
    ends_on = serializers.DateField()
    lines = TipManualLineInput(many=True, required=False, max_length=500)


class TipWeightInput(serializers.Serializer):
    position_id = serializers.UUIDField()
    weight = serializers.DecimalField(5, 2, min_value=0)


class TipRuleInput(serializers.Serializer):
    outlet_id = serializers.UUIDField(required=False, allow_null=True)
    method = serializers.ChoiceField(choices=TipMethod.choices)
    valid_from = serializers.DateField()
    department_ids = serializers.ListField(
        child=serializers.UUIDField(), required=False, max_length=50
    )
    weights = TipWeightInput(many=True, required=False, max_length=200)


class TipView(HrView):
    def shown(self, pool, status=200):
        row = tips.visible(self.establishment_id).get(pk=pool.pk)
        data = TipPoolSerializer(row, context={"rights": self.rights}).data
        return Response(data, status=status)


@headers
class TipDeskView(TipView):
    required = {"GET": MANAGE, "POST": MANAGE}

    @extend_schema(responses=TipDeskSerializer)
    def get(self, request):
        place = self.establishment_id
        people = {
            a.employee_id: {"id": a.employee_id, "name": str(a.employee)}
            for a in Assignment.objects.filter(
                establishment=place, employee__status=ListStatus.ACTIVE
            )
            .select_related("employee")
            .order_by("employee__last_name", "employee__first_name")
        }
        data = {
            "pending": tips.pending(place),
            "pools": tips.visible(place)[:100],
            "rules": tips.rules(place),
            "options": {
                "outlets": forecasts.outlets(place),
                "departments": Department.objects.filter(
                    establishment=place, status=ListStatus.ACTIVE
                ).order_by("name"),
                "positions": Position.objects.filter(status=ListStatus.ACTIVE).order_by("name"),
                "people": list(people.values()),
                "currencies": Currency.objects.order_by("code").values_list("code", flat=True),
            },
        }
        return Response(TipDeskSerializer(data).data)

    @extend_schema(request=TipPoolInput, responses={201: TipPoolSerializer})
    def post(self, request):
        values = valid(TipPoolInput, request)
        lines, label = values.pop("lines", []), values.pop("label", "")
        if values.get("outlet_id"):
            pool = tips.compute(self.establishment_id, **values)
        else:
            values.pop("outlet_id", None)
            pool = tips.enter(self.establishment_id, label=label, lines=lines, **values)
        return self.shown(pool, 201)


@headers
class TipPoolView(TipView):
    required = {"GET": MANAGE, "DELETE": MANAGE}

    @extend_schema(operation_id="hr_tip_pool_read", responses=TipPoolSerializer)
    def get(self, request, pk):
        return self.shown(tips.visible(self.establishment_id).get(pk=pk))

    @extend_schema(parameters=[HrRowVersionFilter], responses={204: None})
    def delete(self, request, pk):
        tips.visible(self.establishment_id).get(pk=pk)
        version = asked(HrRowVersionFilter, request)["version"]
        tips.discard(self.establishment_id, pk, expected_version=version)
        return Response(status=204)


@headers
class TipPoolComputeView(TipView):
    required = {"POST": MANAGE}

    @extend_schema(request=HrRowVersionFilter, responses=TipPoolSerializer)
    def post(self, request, pk):
        version = valid(HrRowVersionFilter, request)["version"]
        return self.shown(tips.recompute(self.establishment_id, pk, expected_version=version))


@headers
class TipPoolDistributeView(TipView):
    required = {"POST": MANAGE}

    @extend_schema(request=HrRowVersionFilter, responses=TipPoolSerializer)
    def post(self, request, pk):
        version = valid(HrRowVersionFilter, request)["version"]
        return self.shown(
            tips.distribute(self.rights, self.establishment_id, pk, expected_version=version)
        )


@headers
class TipPoolDocumentView(TipView):
    required = {"GET": MANAGE}

    @extend_schema(responses={(200, "application/pdf"): OpenApiTypes.BINARY})
    def get(self, request, pk):
        pool = tips.visible(self.establishment_id).get(pk=pk)
        name = f"pourboires-{pool.starts_on}-{pool.ends_on}.pdf"
        body = pdf.tips(pool, tips.shares(pool), tips.methods(pool))
        return sent(None, body, (name, "application/pdf"))


@headers
class TipRuleListView(HrView):
    required = {"POST": MANAGE}

    @extend_schema(request=TipRuleInput, responses={204: None})
    def post(self, request):
        tips.add_rule(self.establishment_id, **valid(TipRuleInput, request))
        return Response(status=204)


@headers
class TipRuleDetailView(HrView):
    required = {"DELETE": MANAGE}

    @extend_schema(responses={204: None})
    def delete(self, request, pk):
        tips.drop_rule(self.establishment_id, pk)
        return Response(status=204)


# Rapports.


class HrReportFilter(serializers.Serializer):
    first = serializers.DateField()
    last = serializers.DateField()
    department = serializers.UUIDField(required=False)


class HeadcountRowSerializer(serializers.Serializer):
    department = serializers.CharField()
    kind = serializers.ChoiceField(
        choices=ContractKind.choices, allow_blank=True, help_text="Vide : aucun contrat signé"
    )
    count = serializers.IntegerField()


class HeadcountSerializer(serializers.Serializer):
    total = serializers.IntegerField()
    rows = HeadcountRowSerializer(many=True)


class HrMovesSerializer(serializers.Serializer):
    arrivals = serializers.IntegerField()
    departures = serializers.IntegerField()
    average = serializers.DecimalField(8, 1, help_text="Effectif moyen")
    rate = serializers.DecimalField(8, 4, allow_null=True)


class HrTimeRowSerializer(serializers.Serializer):
    department = serializers.CharField()
    planned = serializers.IntegerField(help_text="Minutes")
    worked = serializers.IntegerField(help_text="Minutes validées")
    absent = serializers.IntegerField(help_text="Minutes")
    rate = serializers.DecimalField(8, 4, allow_null=True, help_text="Absentéisme")
    unvalidated = serializers.IntegerField(help_text="Journées prévues sans validation")


class HrAbsenceReasonSerializer(serializers.Serializer):
    name = serializers.CharField()
    minutes = serializers.IntegerField()


class HrAbsencesSerializer(serializers.Serializer):
    few = serializers.BooleanField(help_text="Moins de cinq personnes : aucun motif montré")
    unknown = serializers.IntegerField(help_text="Absences sans durée de semaine connue")
    reasons = HrAbsenceReasonSerializer(many=True)


class HrOvertimeRowSerializer(serializers.Serializer):
    department = serializers.CharField()
    first = serializers.IntegerField()
    second = serializers.IntegerField()
    rest = serializers.IntegerField()
    holiday = serializers.IntegerField()


class HrOvertimeDaySerializer(serializers.Serializer):
    employee = serializers.CharField()
    department = serializers.CharField()
    day = serializers.DateField()
    minutes = serializers.IntegerField()
    note = serializers.CharField()


class HrOvertimeSerializer(serializers.Serializer):
    rows = HrOvertimeRowSerializer(many=True)
    detail = HrOvertimeDaySerializer(many=True)
    more = serializers.IntegerField(help_text="Journées non listées")
    unsorted = serializers.IntegerField(help_text="Minutes qu'aucune règle ne classe")


class HrRoomsSerializer(serializers.Serializer):
    departures = serializers.IntegerField()
    stayovers = serializers.IntegerField()
    points = serializers.DecimalField(12, 2)
    minutes = serializers.IntegerField()
    per_hour = serializers.DecimalField(10, 2, allow_null=True)


class HrCoversSerializer(serializers.Serializer):
    department = serializers.CharField()
    covers = serializers.IntegerField()
    minutes = serializers.IntegerField()
    per_hour = serializers.DecimalField(10, 2, allow_null=True)


class HrLeaveLeftRowSerializer(serializers.Serializer):
    employee = serializers.CharField()
    days = serializers.DecimalField(8, 2)


class HrLeavesLeftSerializer(serializers.Serializer):
    total = serializers.DecimalField(10, 2)
    rows = HrLeaveLeftRowSerializer(many=True)


class HrCertificateCountSerializer(serializers.Serializer):
    position = serializers.CharField()
    training = serializers.CharField()
    valable = serializers.IntegerField()
    bientot = serializers.IntegerField()
    expiree = serializers.IntegerField()
    manquante = serializers.IntegerField()


class HrReportSerializer(serializers.Serializer):
    first = serializers.DateField()
    last = serializers.DateField()
    until = serializers.DateField(help_text="Dernier jour des heures : hier au plus tard")
    headcount = HeadcountSerializer()
    moves = HrMovesSerializer()
    time = HrTimeRowSerializer(many=True)
    absences = HrAbsencesSerializer()
    overtime = HrOvertimeSerializer()
    rooms = HrRoomsSerializer(allow_null=True)
    covers = HrCoversSerializer(many=True)
    leaves = HrLeavesLeftSerializer()
    certificates = HrCertificateCountSerializer(many=True)


@headers
class HrReportView(HrView):
    required = {"GET": reports.VIEW}

    @extend_schema(parameters=[HrReportFilter], responses=HrReportSerializer)
    def get(self, request):
        values = asked(HrReportFilter, request)
        found = reports.build(
            self.rights,
            self.establishment_id,
            first=values["first"],
            last=values["last"],
            department_id=values.get("department"),
            horizon=deadlines.steps(self.establishment_id)[-1],
        )
        return Response(HrReportSerializer(found).data)
