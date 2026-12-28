"""Absences et compteurs de congé : écrans E226, E227 et réglages."""

import datetime

from django.db.models import Q
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.response import Response

from .config_views import CONFIG
from .models import (
    AbsenceType,
    ClosedPeriod,
    Counter,
    Holiday,
    LeaveMovement,
    LeaveRequest,
    ListStatus,
)
from .services import absences, common, contracts, leaves, scope
from .services import leave_counters as counters
from .views import HrOptionSerializer, HrView, asked, headers, named, valid

APPROVE, ADJUST = leaves.APPROVE, leaves.ADJUST
DAYS = {"max_digits": 7, "decimal_places": 2}


# Formes.


class LeaveBalanceSerializer(serializers.Serializer):
    counter = serializers.ChoiceField(choices=Counter.choices)
    earned = serializers.DecimalField(**DAYS)
    taken = serializers.DecimalField(**DAYS)
    waiting = serializers.DecimalField(**DAYS, help_text="Demandé ou accordé, pas encore pris")
    available = serializers.DecimalField(**DAYS)


class LeaveRequestSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    employee_id = serializers.UUIDField()
    employee = serializers.CharField()
    department = serializers.CharField()
    type = serializers.CharField(help_text="Vide : la personne qui lit n'a pas à le connaître")
    counter = serializers.CharField()
    starts_on = serializers.DateField()
    ends_on = serializers.DateField()
    days = serializers.DecimalField(max_digits=5, decimal_places=1)
    status = serializers.ChoiceField(choices=LeaveRequest.Status.choices)
    needs_second = serializers.BooleanField()
    first_by = serializers.CharField(help_text="Premier accord donné, le second est attendu")
    answered_by = serializers.CharField()
    answer = serializers.CharField()
    offered_starts_on = serializers.DateField(allow_null=True)
    offered_ends_on = serializers.DateField(allow_null=True)
    proof = serializers.ChoiceField(
        choices=AbsenceType.Proof.choices, allow_blank=True, help_text="Vide : rien à recevoir"
    )
    proof_on = serializers.DateField(allow_null=True, help_text="Reçu le")
    cancel_asked = serializers.BooleanField()
    can_answer = serializers.BooleanField()
    can_cancel = serializers.BooleanField()
    version = serializers.IntegerField()


class AbsentSerializer(serializers.Serializer):
    employee = serializers.CharField()
    starts_on = serializers.DateField()
    ends_on = serializers.DateField()


class LeaveDetailSerializer(LeaveRequestSerializer):
    absent = AbsentSerializer(many=True, help_text="Absents du même service, sans motif")
    shifts = serializers.IntegerField(help_text="Créneaux publiés qui seront à pourvoir")
    uncovered = serializers.IntegerField(help_text="Besoins qui manqueront de monde")
    balance = LeaveBalanceSerializer(allow_null=True)


class HolidaySerializer(serializers.ModelSerializer):
    class Meta:
        model = Holiday
        fields = ["id", "establishment_id", "day", "name"]


class ClosedPeriodSerializer(serializers.ModelSerializer):
    department = serializers.CharField(
        source="department.name", default="", help_text="Vide : chaque service"
    )

    class Meta:
        model = ClosedPeriod
        fields = ["id", "department", "starts_on", "ends_on", "max_absent", "reason"]


class AbsenceTypeOptionSerializer(serializers.ModelSerializer):
    class Meta:
        model = AbsenceType
        fields = ["id", "name", "counter", "proof", "max_days"]


class LeaveBoardSerializer(serializers.Serializer):
    month = serializers.DateField()
    today = serializers.DateField()
    can_close = serializers.BooleanField(help_text="Peut fermer une période")
    waiting = LeaveRequestSerializer(many=True)
    rows = LeaveRequestSerializer(many=True, help_text="Absences accordées ce mois-ci")
    holidays = HolidaySerializer(many=True)
    closed = ClosedPeriodSerializer(many=True, help_text="En cours ou à venir")
    departments = HrOptionSerializer(many=True)
    types = AbsenceTypeOptionSerializer(many=True)
    people = HrOptionSerializer(many=True)


class LeaveBoardFilter(serializers.Serializer):
    month = serializers.DateField(required=False, help_text="Un jour du mois ; ce mois sinon")
    department = serializers.UUIDField(required=False)


class LeaveDatesInput(serializers.Serializer):
    type_id = serializers.UUIDField()
    starts_on = serializers.DateField()
    ends_on = serializers.DateField()


class LeaveEntryInput(LeaveDatesInput):
    employee_id = serializers.UUIDField()


class LeaveVersionInput(serializers.Serializer):
    version = serializers.IntegerField()


class LeaveRefuseInput(LeaveVersionInput):
    reason = serializers.CharField(max_length=300, allow_blank=True)


class LeaveOfferInput(LeaveVersionInput):
    starts_on = serializers.DateField()
    ends_on = serializers.DateField()
    reason = serializers.CharField(max_length=300, required=False, allow_blank=True)


class LeaveCancelInput(LeaveVersionInput):
    back_on = serializers.DateField(
        required=False, allow_null=True, help_text="Retour anticipé : premier jour de travail"
    )


class LeaveProofInput(LeaveVersionInput):
    received_on = serializers.DateField()


def balances_shown(lines) -> list[dict]:
    return [{"counter": code, **line} for code, line in lines.items()]


def request_shown(row, rights) -> dict:
    """Sans le droit de le lire, le type et tout ce qui le trahit sont vides."""
    known, waited = leaves.reads_type(rights, row), row.type.proof
    if not known or waited in (AbsenceType.Proof.NONE, AbsenceType.Proof.FINDING):
        waited = ""
    return {
        "id": row.pk,
        "employee_id": row.employee_id,
        "employee": str(row.employee),
        "department": row.department.name,
        "type": row.type.name if known else "",
        "counter": row.type.counter,
        "starts_on": row.starts_on,
        "ends_on": row.ends_on,
        "days": row.days,
        "status": row.status,
        "needs_second": row.needs_second,
        "first_by": named(row.first_by),
        "answered_by": named(row.closed_by),
        "answer": row.answer,
        "offered_starts_on": row.offered_starts_on,
        "offered_ends_on": row.offered_ends_on,
        "proof": waited,
        "proof_on": row.proof_on if waited else None,
        "cancel_asked": row.cancel_asked,
        "can_answer": leaves.can_answer(rights, row),
        "can_cancel": leaves.can_cancel(rights, row),
        "version": row.version,
    }


class LeaveView(HrView):
    def shown(self, row, status=200):
        return Response(LeaveRequestSerializer(request_shown(row, self.rights)).data, status=status)

    def found(self, pk) -> LeaveRequest:
        return leaves.visible(self.rights).get(pk=pk)


# Demandes.


@headers
class LeaveRequestListView(LeaveView):
    required = {"GET": APPROVE, "POST": APPROVE}

    @extend_schema(
        operation_id="hr_leave_board",
        parameters=[LeaveBoardFilter],
        responses=LeaveBoardSerializer,
    )
    def get(self, request):
        data = asked(LeaveBoardFilter, request)
        today = common.today()
        month = (data.get("month") or today).replace(day=1)
        last = contracts.add_months(month, 1) - datetime.timedelta(days=1)
        rows = leaves.visible(self.rights).filter(
            status=LeaveRequest.Status.APPROVED, starts_on__lte=last, ends_on__gte=month
        )
        waiting = leaves.waiting(self.rights)
        if data.get("department"):
            rows = rows.filter(department=data["department"])
            waiting = waiting.filter(department=data["department"])
        here = self.establishment_id
        off = Holiday.objects.filter(day__range=(month, last))
        closed = ClosedPeriod.objects.filter(establishment=here).select_related("department")
        body = {
            "month": month,
            "today": today,
            "can_close": self.rights.has(scope.VIEW_ALL, here),
            "waiting": [request_shown(row, self.rights) for row in waiting.order_by("starts_on")],
            "rows": [
                request_shown(row, self.rights)
                for row in rows.order_by("employee__last_name", "starts_on")
            ],
            "holidays": off.filter(Q(establishment=None) | Q(establishment=here)).order_by("day"),
            "closed": closed.filter(Q(ends_on=None) | Q(ends_on__gte=today)).order_by("starts_on"),
            "departments": scope.departments(self.rights, APPROVE)
            .filter(status=ListStatus.ACTIVE)
            .order_by("name"),
            "types": absences.types().filter(status=ListStatus.ACTIVE),
            "people": [
                {"id": row.pk, "name": str(row)}
                for row in leaves.employed(self.rights)
                .exclude(membership__isnull=False, membership=self.membership)
                .distinct()
                .order_by("last_name", "first_name")
            ],
        }
        return Response(LeaveBoardSerializer(body).data)

    @extend_schema(request=LeaveEntryInput, responses={201: LeaveRequestSerializer})
    def post(self, request):
        return self.shown(leaves.enter(self.rights, **valid(LeaveEntryInput, request)), 201)


@headers
class LeaveRequestDetailView(LeaveView):
    required = {"GET": APPROVE}

    @extend_schema(responses=LeaveDetailSerializer)
    def get(self, request, pk):
        row = self.found(pk)
        balance = None
        if row.type.counter:
            line = counters.balance(row.employee_id, row.type.counter)
            balance = {"counter": row.type.counter, **line}
        body = {
            **request_shown(row, self.rights),
            **leaves.surroundings(row),
            "balance": balance,
        }
        return Response(LeaveDetailSerializer(body).data)


class LeaveActionView(LeaveView):
    """Une réponse à une demande : elle existe d'abord pour la personne, puis le corps se lit."""

    required = {"POST": APPROVE}
    form, action = LeaveVersionInput, None

    def answer(self, request, pk):
        self.found(pk)
        data = valid(self.form, request)
        run = getattr(leaves, self.action)
        return self.shown(run(self.rights, pk, expected_version=data.pop("version"), **data))


@headers
class LeaveApproveView(LeaveActionView):
    action = "approve"

    @extend_schema(request=LeaveVersionInput, responses=LeaveRequestSerializer)
    def post(self, request, pk):
        return self.answer(request, pk)


@headers
class LeaveRefuseView(LeaveActionView):
    form, action = LeaveRefuseInput, "refuse"

    @extend_schema(request=LeaveRefuseInput, responses=LeaveRequestSerializer)
    def post(self, request, pk):
        return self.answer(request, pk)


@headers
class LeaveOfferView(LeaveActionView):
    form, action = LeaveOfferInput, "offer"

    @extend_schema(request=LeaveOfferInput, responses=LeaveRequestSerializer)
    def post(self, request, pk):
        return self.answer(request, pk)


@headers
class LeaveCancelView(LeaveActionView):
    form, action = LeaveCancelInput, "cancel"

    @extend_schema(request=LeaveCancelInput, responses=LeaveRequestSerializer)
    def post(self, request, pk):
        return self.answer(request, pk)


@headers
class LeaveProofView(LeaveActionView):
    form, action = LeaveProofInput, "receive"

    @extend_schema(request=LeaveProofInput, responses=LeaveRequestSerializer)
    def post(self, request, pk):
        return self.answer(request, pk)


# Périodes fermées.


class ClosedPeriodInput(serializers.Serializer):
    department_id = serializers.UUIDField(required=False, allow_null=True)
    starts_on = serializers.DateField()
    ends_on = serializers.DateField(allow_null=True, help_text="Vide : sans fin")
    max_absent = serializers.IntegerField(min_value=0, max_value=500, default=0)
    reason = serializers.CharField(max_length=120, allow_blank=True)


@headers
class ClosedPeriodListView(HrView):
    """Fermer une période engage l'établissement : un chef de service la lit seulement."""

    required = {"POST": APPROVE}

    @extend_schema(request=ClosedPeriodInput, responses={201: ClosedPeriodSerializer})
    def post(self, request):
        self.allowed(scope.VIEW_ALL)
        row = absences.close(self.establishment_id, **valid(ClosedPeriodInput, request))
        return Response(ClosedPeriodSerializer(row).data, status=201)


@headers
class ClosedPeriodDetailView(HrView):
    required = {"DELETE": APPROVE}

    @extend_schema(responses={204: None})
    def delete(self, request, pk):
        self.allowed(scope.VIEW_ALL)
        absences.remove(ClosedPeriod, pk, establishment=self.establishment_id)
        return Response(status=204)


# Compteurs.


class LeaveBalanceRowSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    number = serializers.CharField()
    name = serializers.CharField()
    balances = LeaveBalanceSerializer(many=True)


class LeaveBalanceListSerializer(serializers.Serializer):
    ready = serializers.BooleanField(help_text="Une règle d'acquisition est validée aujourd'hui")
    today = serializers.DateField()
    rows = LeaveBalanceRowSerializer(many=True)


class LeaveMovementSerializer(serializers.Serializer):
    id = serializers.UUIDField(source="row.pk")
    kind = serializers.ChoiceField(choices=LeaveMovement.Kind.choices, source="row.kind")
    effective_on = serializers.DateField(source="row.effective_on")
    days = serializers.DecimalField(**DAYS, source="row.days")
    balance = serializers.DecimalField(**DAYS)
    reason = serializers.CharField(source="row.reason")
    by = serializers.SerializerMethodField(help_text="Vide : l'ERP")

    def get_by(self, line) -> str:
        return named(line["row"].created_by)


class LeaveMovementInput(serializers.Serializer):
    employee_id = serializers.UUIDField()
    counter = serializers.ChoiceField(choices=Counter.choices)
    kind = serializers.ChoiceField(choices=counters.MANUAL)
    days = serializers.DecimalField(max_digits=5, decimal_places=2)
    effective_on = serializers.DateField()
    reason = serializers.CharField(max_length=300, allow_blank=True)


class LeaveCounterFilter(serializers.Serializer):
    counter = serializers.ChoiceField(choices=Counter.choices, default=Counter.ANNUAL)


@headers
class LeaveBalanceListView(HrView):
    required = {"GET": ADJUST}

    @extend_schema(responses=LeaveBalanceListSerializer)
    def get(self, request):
        people = list(
            scope.employees(self.rights, ADJUST)
            .filter(status=ListStatus.ACTIVE)
            .order_by("last_name", "first_name")
        )
        found = counters.balances(row.pk for row in people)
        body = {
            "ready": counters.ready(),
            "today": common.today(),
            "rows": [
                {
                    "id": row.pk,
                    "number": row.number,
                    "name": str(row),
                    "balances": balances_shown(found[row.pk]),
                }
                for row in people
            ],
        }
        return Response(LeaveBalanceListSerializer(body).data)


@headers
class LeaveBalanceDetailView(HrView):
    required = {"GET": ADJUST}

    @extend_schema(parameters=[LeaveCounterFilter], responses=LeaveMovementSerializer(many=True))
    def get(self, request, pk):
        self.employee(pk, ADJUST)
        rows = counters.listing(pk, asked(LeaveCounterFilter, request)["counter"])
        return Response(LeaveMovementSerializer(rows, many=True).data)


@headers
class LeaveMovementView(HrView):
    required = {"POST": ADJUST}

    @extend_schema(request=LeaveMovementInput, responses={201: LeaveBalanceSerializer(many=True)})
    def post(self, request):
        data = valid(LeaveMovementInput, request)
        pk = self.employee(data.pop("employee_id"), ADJUST).pk
        counters.adjust(pk, **data)
        body = balances_shown(counters.balances([pk])[pk])
        return Response(LeaveBalanceSerializer(body, many=True).data, status=201)


# Réglages : types et jours fériés.


class AbsenceTypeSerializer(serializers.ModelSerializer):
    built_in = serializers.SerializerMethodField()

    class Meta:
        model = AbsenceType
        fields = [
            "id",
            "name",
            "counter",
            "proof",
            "discreet",
            "limited",
            "max_days",
            "pay",
            "status",
            "version",
            "built_in",
        ]

    def get_built_in(self, row) -> bool:
        return bool(row.code)


class AbsenceProposalSerializer(serializers.Serializer):
    name = serializers.CharField()
    max_days = serializers.IntegerField()
    source = serializers.CharField()


class AbsenceSettingsSerializer(serializers.Serializer):
    types = AbsenceTypeSerializer(many=True)
    proposals = AbsenceProposalSerializer(many=True, help_text="À vérifier avant de les créer")
    holidays = HolidaySerializer(many=True)


class AbsenceTypeInput(serializers.Serializer):
    name = serializers.CharField(max_length=60, allow_blank=True)
    max_days = serializers.IntegerField(min_value=1, max_value=365, required=False, allow_null=True)
    pay = serializers.ChoiceField(choices=AbsenceType.Pay.choices, required=False)


class AbsenceTypeCreateInput(AbsenceTypeInput):
    family = serializers.BooleanField(
        default=False, help_text="Événement familial : justificatif, et type caché au chef"
    )


class AbsenceTypeEditInput(AbsenceTypeInput):
    version = serializers.IntegerField()
    archived = serializers.BooleanField(required=False, default=False)


class HolidayInput(serializers.Serializer):
    day = serializers.DateField()
    name = serializers.CharField(max_length=80, allow_blank=True)
    here = serializers.BooleanField(default=False, help_text="Cet établissement seulement")


@headers
class AbsenceTypeListView(HrView):
    required = {"GET": CONFIG, "POST": CONFIG}

    @extend_schema(responses=AbsenceSettingsSerializer)
    def get(self, request):
        here = Q(establishment=None) | Q(establishment=self.establishment_id)
        body = {
            "types": absences.types(),
            "proposals": absences.proposals(),
            "holidays": Holiday.objects.filter(here).order_by("-day"),
        }
        return Response(AbsenceSettingsSerializer(body).data)

    @extend_schema(request=AbsenceTypeCreateInput, responses={201: AbsenceTypeSerializer})
    def post(self, request):
        row = absences.create_type(**valid(AbsenceTypeCreateInput, request))
        return Response(AbsenceTypeSerializer(row).data, status=201)


@headers
class AbsenceTypeDetailView(HrView):
    required = {"PATCH": CONFIG}

    @extend_schema(request=AbsenceTypeEditInput, responses=AbsenceTypeSerializer)
    def patch(self, request, pk):
        AbsenceType.objects.get(pk=pk)
        data = valid(AbsenceTypeEditInput, request)
        row = absences.update_type(pk, expected_version=data.pop("version"), **data)
        return Response(AbsenceTypeSerializer(row).data)


@headers
class HolidayListView(HrView):
    required = {"POST": CONFIG}

    @extend_schema(request=HolidayInput, responses={201: HolidaySerializer})
    def post(self, request):
        data = valid(HolidayInput, request)
        place = self.establishment_id if data.pop("here") else None
        row = absences.add_holiday(establishment_id=place, **data)
        return Response(HolidaySerializer(row).data, status=201)


@headers
class HolidayDetailView(HrView):
    required = {"DELETE": CONFIG}

    @extend_schema(responses={204: None})
    def delete(self, request, pk):
        absences.remove(Holiday, pk)
        return Response(status=204)
