"""Matériel remis, arrivées et départs : dossier du salarié et écran E231 (8.2 à 8.4)."""

from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.response import Response

from apps.core.errors_identity import Refused

from . import pdf
from .contract_views import FilledView, sent
from .models import (
    Contract,
    DocumentTemplate,
    Employee,
    IssuedItem,
    Journey,
    JourneyKind,
    JourneyStep,
    JourneyTask,
    ListStatus,
    Position,
    TaskOwner,
)
from .services import common, contracts, departures, items, journeys, scope
from .training_views import TrainingChoiceSerializer, TrainingVersionInput
from .views import EDIT, VIEW, HrView, asked, headers, named, valid

ITEMS, TERMINATE = items.MANAGE, contracts.TERMINATE


# Matériel.


class IssuedItemSerializer(serializers.ModelSerializer):
    issued_by = serializers.SerializerMethodField()

    class Meta:
        model = IssuedItem
        fields = [
            "id",
            "label",
            "reference",
            "issued_on",
            "issued_by",
            "status",
            "closed_on",
            "note",
            "version",
        ]

    def get_issued_by(self, row) -> str:
        return named(row.issued_by)


class HeldUniformSerializer(serializers.Serializer):
    label = serializers.CharField()
    establishment = serializers.CharField()
    quantity = serializers.IntegerField()
    issued_on = serializers.DateField()
    by_name = serializers.BooleanField(help_text="Reconnu au nom seul, à vérifier")


class IssuedItemListSerializer(serializers.Serializer):
    items = IssuedItemSerializer(many=True)
    laundry = serializers.BooleanField(help_text="Les uniformes sont suivis par la Blanchisserie")
    uniforms = HeldUniformSerializer(many=True)


class IssuedItemInput(serializers.Serializer):
    label = serializers.CharField(max_length=120)
    reference = serializers.CharField(max_length=80, required=False, allow_blank=True)
    issued_on = serializers.DateField()


class IssuedItemCloseInput(serializers.Serializer):
    version = serializers.IntegerField()
    returned = serializers.BooleanField()
    closed_on = serializers.DateField()
    note = serializers.CharField(max_length=300, required=False, allow_blank=True)


def items_shown(employee) -> dict:
    uniforms = items.uniforms(employee)
    return {
        "items": items.listing(employee),
        "laundry": uniforms is not None,
        "uniforms": uniforms or [],
    }


@headers
class IssuedItemListView(HrView):
    required = {"GET": ITEMS, "POST": ITEMS}

    @extend_schema(responses=IssuedItemListSerializer)
    def get(self, request, pk):
        return Response(IssuedItemListSerializer(items_shown(self.employee(pk, ITEMS))).data)

    @extend_schema(request=IssuedItemInput, responses={201: IssuedItemSerializer})
    def post(self, request, pk):
        self.employee(pk, ITEMS)
        row = items.issue(pk, **valid(IssuedItemInput, request))
        return Response(IssuedItemSerializer(row).data, status=201)


@headers
class IssuedItemCloseView(HrView):
    required = {"POST": ITEMS}

    @extend_schema(request=IssuedItemCloseInput, responses=IssuedItemSerializer)
    def post(self, request, pk):
        self.employee(IssuedItem.objects.get(pk=pk).employee_id, ITEMS)
        data = valid(IssuedItemCloseInput, request)
        row = items.close(pk, expected_version=data.pop("version"), **data)
        return Response(IssuedItemSerializer(row).data)


@headers
class IssuedItemReceiptView(HrView):
    """Bon à imprimer et à signer : ce que la personne détient."""

    required = {"GET": ITEMS}

    @extend_schema(responses={(200, "application/pdf"): OpenApiTypes.BINARY})
    def get(self, request, pk):
        employee = self.employee(pk, ITEMS)
        rows = items.listing(employee).filter(status=items.Status.HELD)
        lines = [
            f"- {row.label}{f' ({row.reference})' if row.reference else ''}, remis le "
            f"{row.issued_on:%d/%m/%Y}"
            for row in rows
        ]
        if not lines:
            raise Refused("Aucun matériel n'est à rendre.", code="MATERIEL_ABSENT")
        body = "\n".join(
            [
                f"Salarié : {employee}, matricule {employee.number}",
                f"Établi le {common.today():%d/%m/%Y}",
                "",
                *lines,
                "",
                "Signature du salarié :",
                "",
                "",
                "Signature de la personne qui remet le matériel :",
            ]
        )
        name = (f"materiel-{employee.number}.pdf", "application/pdf")
        return sent(None, pdf.render("Matériel remis", body), name)


@headers
class ContractEndDocumentView(FilledView):
    """Certificat de fin de contrat, d'après le modèle du pays (8.4)."""

    required = {"GET": contracts.VIEW}

    @extend_schema(responses={(200, "application/pdf"): OpenApiTypes.BINARY})
    def get(self, request, pk):
        contract = self.contract(pk)
        if contract.signed_on is None or contract.ended_on is None:
            raise Refused("Aucune fin n'est enregistrée pour ce contrat.", code="FIN_ABSENTE")
        version = contracts.terms(contract, contract.ended_on)
        return self.filled(contract, version, DocumentTemplate.Target.END)


# Tâches types.


class JourneyStepSerializer(serializers.ModelSerializer):
    position_id = serializers.UUIDField(allow_null=True)
    person_id = serializers.UUIDField(source="assignee_id", allow_null=True)

    class Meta:
        model = JourneyStep
        fields = [
            "id",
            "kind",
            "position_id",
            "label",
            "owner",
            "person_id",
            "offset_days",
            "status",
            "version",
        ]


class JourneyStepsSerializer(serializers.Serializer):
    steps = JourneyStepSerializer(many=True)
    positions = TrainingChoiceSerializer(many=True)
    people = TrainingChoiceSerializer(many=True, help_text="Salariés qui ont un compte actif")
    proposed = serializers.ListField(
        child=serializers.ChoiceField(choices=JourneyKind.choices),
        help_text="Listes dont il reste des tâches proposées à reprendre",
    )


class JourneyStepEditInput(serializers.Serializer):
    label = serializers.CharField(max_length=200)
    position_id = serializers.UUIDField(required=False, allow_null=True)
    owner = serializers.ChoiceField(choices=TaskOwner.choices)
    person_id = serializers.UUIDField(required=False, allow_null=True)
    offset_days = serializers.IntegerField(min_value=-365, max_value=365)


class JourneyStepInput(JourneyStepEditInput):
    kind = serializers.ChoiceField(choices=JourneyKind.choices)


class JourneyStepChangeInput(JourneyStepEditInput):
    version = serializers.IntegerField()
    archived = serializers.BooleanField(required=False, default=False)


class JourneyAdoptInput(serializers.Serializer):
    kind = serializers.ChoiceField(choices=JourneyKind.choices)


def people_shown(rows):
    return [{"id": row.pk, "name": str(row)} for row in rows]


def steps_shown(status=200):
    rows = list(JourneyStep.objects.order_by("kind", "status", "offset_days", "created_at"))
    known = {(row.kind, row.label) for row in rows}
    body = {
        "steps": rows,
        "positions": Position.objects.filter(status=ListStatus.ACTIVE).order_by("name"),
        "people": people_shown(journeys.helpers()),
        "proposed": [
            kind
            for kind, found in journeys.PROPOSED.items()
            if any((kind, label) not in known for label, _, _ in found)
        ],
    }
    return Response(JourneyStepsSerializer(body).data, status=status)


@headers
class JourneyStepListView(HrView):
    required = {"GET": "hr_config.manage", "POST": "hr_config.manage"}

    @extend_schema(responses=JourneyStepsSerializer)
    def get(self, request):
        return steps_shown()

    @extend_schema(request=JourneyStepInput, responses={201: JourneyStepsSerializer})
    def post(self, request):
        journeys.add_step(**valid(JourneyStepInput, request))
        return steps_shown(201)


@headers
class JourneyStepDetailView(HrView):
    required = {"PUT": "hr_config.manage"}

    @extend_schema(request=JourneyStepChangeInput, responses=JourneyStepsSerializer)
    def put(self, request, pk):
        data = valid(JourneyStepChangeInput, request)
        journeys.edit_step(pk, expected_version=data.pop("version"), **data)
        return steps_shown()


@headers
class JourneyAdoptView(HrView):
    """Reprend les tâches proposées par les spécifications."""

    required = {"POST": "hr_config.manage"}

    @extend_schema(request=JourneyAdoptInput, responses=JourneyStepsSerializer)
    def post(self, request):
        journeys.adopt(valid(JourneyAdoptInput, request)["kind"])
        return steps_shown()


# Arrivées et départs.


class JourneyRowSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    kind = serializers.ChoiceField(choices=JourneyKind.choices)
    status = serializers.ChoiceField(choices=Journey.Status.choices)
    employee_id = serializers.UUIDField()
    employee = serializers.CharField()
    day = serializers.DateField(help_text="Premier ou dernier jour de travail")
    tasks_done = serializers.IntegerField()
    tasks_total = serializers.IntegerField()
    tasks_late = serializers.IntegerField()


class JourneyTaskSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    label = serializers.CharField()
    owner = serializers.ChoiceField(choices=TaskOwner.choices)
    person = serializers.CharField(help_text="Personne désignée ou chef du service, ou vide")
    due_on = serializers.DateField()
    closed_at = serializers.DateTimeField(allow_null=True)
    closed_by = serializers.CharField()
    waived_reason = serializers.CharField()
    can_do = serializers.BooleanField()
    version = serializers.IntegerField()


class JourneySerializer(JourneyRowSerializer):
    version = serializers.IntegerField()
    reason = serializers.ChoiceField(
        choices=Contract.EndReason.choices,
        allow_blank=True,
        help_text="Vide pour qui ne lit pas les contrats",
    )
    announced_on = serializers.DateField(allow_null=True)
    access = serializers.ChoiceField(choices=Journey.Access.choices, allow_blank=True)
    has_account = serializers.BooleanField()
    closed_by = serializers.CharField()
    closed_at = serializers.DateTimeField(allow_null=True)
    can_run = serializers.BooleanField(help_text="Conduit la liste : ajoute, écarte une tâche")
    can_change = serializers.BooleanField(help_text="Change ou annule ce départ")
    can_complete = serializers.BooleanField()
    people = TrainingChoiceSerializer(many=True, help_text="À qui confier une tâche")
    to_return = IssuedItemListSerializer(allow_null=True)
    tasks = JourneyTaskSerializer(many=True)


class JourneyFilter(serializers.Serializer):
    closed = serializers.BooleanField(required=False, default=False)
    employee = serializers.UUIDField(required=False)


class JourneyArrivalInput(serializers.Serializer):
    day = serializers.DateField()


class JourneyTaskInput(serializers.Serializer):
    label = serializers.CharField(max_length=200)
    owner = serializers.ChoiceField(choices=TaskOwner.choices)
    person_id = serializers.UUIDField(required=False, allow_null=True)
    due_on = serializers.DateField()


class JourneySettleInput(serializers.Serializer):
    version = serializers.IntegerField()
    done = serializers.BooleanField(help_text="Faux sans motif : la tâche est rouverte")
    waived_reason = serializers.CharField(max_length=300, required=False, allow_blank=True)


class DepartureEditInput(serializers.Serializer):
    day = serializers.DateField(help_text="Dernier jour de travail")
    reason = serializers.ChoiceField(choices=Contract.EndReason.choices)
    access = serializers.ChoiceField(choices=Journey.Access.choices)


class DepartureInput(DepartureEditInput):
    announced_on = serializers.DateField()


class DepartureChangeInput(DepartureEditInput):
    version = serializers.IntegerField()


class DeparturePreviewFilter(serializers.Serializer):
    day = serializers.DateField()
    reason = serializers.ChoiceField(choices=Contract.EndReason.choices)
    announced_on = serializers.DateField()


class DepartureNoticeSerializer(serializers.Serializer):
    applies = serializers.BooleanField()
    days = serializers.IntegerField(
        allow_null=True, help_text="Vide : aucune règle validée dans le profil social"
    )
    earliest = serializers.DateField(allow_null=True)


class DepartureBalanceSerializer(serializers.Serializer):
    counter = serializers.CharField()
    available = serializers.DecimalField(max_digits=8, decimal_places=2)


class DeparturePreviewSerializer(serializers.Serializer):
    notice = DepartureNoticeSerializer()
    contracts = serializers.ListField(child=serializers.CharField())
    shifts = serializers.IntegerField()
    leaves = serializers.IntegerField()
    items = IssuedItemSerializer(many=True)
    uniforms = HeldUniformSerializer(many=True)
    has_account = serializers.BooleanField()
    last_admin = serializers.BooleanField()
    leads = serializers.ListField(child=serializers.CharField())
    balances = DepartureBalanceSerializer(many=True)


def row_of(journey, today) -> dict:
    tasks = journey.tasks.all()
    return {
        "id": journey.pk,
        "kind": journey.kind,
        "status": journey.status,
        "employee_id": journey.employee_id,
        "employee": str(journey.employee),
        "day": journey.day,
        "tasks_done": sum(t.closed_at is not None for t in tasks),
        "tasks_total": len(tasks),
        "tasks_late": sum(t.closed_at is None and t.due_on < today for t in tasks),
    }


class JourneyView(HrView):
    def journey(self, pk, code=VIEW) -> Journey:
        return journeys.visible(self.rights, code).get(pk=pk)

    def shown(self, pk, status=200):
        row = self.journey(pk)
        rights, today, Status = self.rights, common.today(), Journey.Status
        leader, runs = journeys.chief(row), journeys.can_run(rights, row)
        leaving = row.kind == JourneyKind.DEPARTURE
        ends = (
            leaving
            and Employee.objects.filter(
                pk__in=scope.whole(rights, TERMINATE).values("pk"), pk=row.employee_id
            ).exists()
        )
        # Le chef récupère le matériel : il voit donc ce qui reste à rendre.
        keeps = runs or scope.employees(rights, ITEMS).filter(pk=row.employee_id).exists()
        names = {TaskOwner.CHIEF: str(leader or "")}
        open_ = row.status in journeys.OPEN
        tasks = row.tasks.select_related("assignee", "closed_by")
        body = {
            **row_of(row, today),
            "version": row.version,
            "reason": row.reason if rights.has(contracts.VIEW, self.establishment_id) else "",
            "announced_on": row.announced_on,
            "access": row.access,
            "has_account": row.employee.membership_id is not None,
            "closed_by": named(row.closed_by),
            "closed_at": row.closed_at,
            "can_run": runs and open_,
            "can_change": ends and row.status == Status.ANNOUNCED and row.day >= today,
            "can_complete": ends and row.status == Status.RUNNING,
            "people": people_shown(journeys.helpers()) if runs and open_ else [],
            "to_return": items_shown(row.employee) if leaving and keeps else None,
            "tasks": [
                {
                    "id": t.pk,
                    "label": t.label,
                    "owner": t.owner,
                    "person": str(t.assignee or "") or names.get(t.owner, ""),
                    "due_on": t.due_on,
                    "closed_at": t.closed_at,
                    "closed_by": named(t.closed_by),
                    "waived_reason": t.waived_reason,
                    "can_do": open_ and journeys.can_do(rights, t),
                    "version": t.version,
                }
                for t in tasks.order_by("due_on", "created_at")
            ],
        }
        return Response(JourneySerializer(body).data, status=status)


@headers
class JourneyListView(JourneyView):
    required = {"GET": VIEW}

    @extend_schema(parameters=[JourneyFilter], responses=JourneyRowSerializer(many=True))
    def get(self, request):
        """En cours, les plus proches d'abord ; ou les cent dernières listes closes."""
        data, today = asked(JourneyFilter, request), common.today()
        rows = journeys.visible(self.rights).prefetch_related("tasks")
        if data.get("employee"):
            rows = rows.filter(employee=data["employee"])
        if data["closed"]:
            rows = rows.exclude(status__in=journeys.OPEN).order_by("-day", "-created_at")[:100]
        else:
            rows = rows.filter(status__in=journeys.OPEN).order_by("day", "created_at")
        found = [row_of(row, today) for row in rows]
        return Response(JourneyRowSerializer(found, many=True).data)


@headers
class JourneyDetailView(JourneyView):
    required = {"GET": VIEW, "PUT": TERMINATE}

    @extend_schema(responses=JourneySerializer)
    def get(self, request, pk):
        return self.shown(pk)

    @extend_schema(request=DepartureChangeInput, responses=JourneySerializer)
    def put(self, request, pk):
        """Change la date, le motif ou la coupure d'accès d'un départ à venir."""
        data = valid(DepartureChangeInput, request)
        departures.change(self.rights, pk, expected_version=data.pop("version"), **data)
        return self.shown(pk)


@headers
class JourneyCancelView(JourneyView):
    """Annule un départ avant sa date, ou une arrivée."""

    required = {"POST": EDIT}

    @extend_schema(request=TrainingVersionInput, responses=JourneySerializer)
    def post(self, request, pk):
        version = valid(TrainingVersionInput, request)["version"]
        if self.journey(pk, EDIT).kind == JourneyKind.DEPARTURE:
            self.allowed(TERMINATE)
            departures.cancel(self.rights, pk, expected_version=version)
        else:
            journeys.stop(self.rights, pk, expected_version=version)
        return self.shown(pk)


@headers
class JourneyCompleteView(JourneyView):
    required = {"POST": TERMINATE}

    @extend_schema(request=TrainingVersionInput, responses=JourneySerializer)
    def post(self, request, pk):
        version = valid(TrainingVersionInput, request)["version"]
        departures.complete(self.rights, pk, expected_version=version)
        return self.shown(pk)


@headers
class JourneyTaskListView(JourneyView):
    required = {"POST": EDIT}

    @extend_schema(request=JourneyTaskInput, responses={201: JourneySerializer})
    def post(self, request, pk):
        journeys.add_task(self.rights, pk, **valid(JourneyTaskInput, request))
        return self.shown(pk, 201)


@headers
class JourneyTaskView(JourneyView):
    required = {"POST": VIEW}

    @extend_schema(request=JourneySettleInput, responses=JourneySerializer)
    def post(self, request, pk):
        journey = self.journey(JourneyTask.objects.get(pk=pk).journey_id)
        data = valid(JourneySettleInput, request)
        journeys.settle(self.rights, pk, expected_version=data.pop("version"), **data)
        return self.shown(journey.pk)


@headers
class ArrivalView(JourneyView):
    required = {"POST": EDIT}

    @extend_schema(request=JourneyArrivalInput, responses={201: JourneySerializer})
    def post(self, request, pk):
        employee = self.employee(pk, EDIT)
        if employee.membership_id and employee.membership_id == self.rights.membership_id:
            raise Refused("Une autre personne suit votre arrivée.", code="APPROBATION_PROPRE")
        row = journeys.arrive(pk, valid(JourneyArrivalInput, request)["day"])
        return self.shown(row.pk, 201)


@headers
class DepartureView(JourneyView):
    required = {"GET": TERMINATE, "POST": TERMINATE}

    @extend_schema(parameters=[DeparturePreviewFilter], responses=DeparturePreviewSerializer)
    def get(self, request, pk):
        """Ce que ce départ changerait ; rien n'est enregistré."""
        employee = self.employee(pk, TERMINATE)
        body = departures.preview(employee, **asked(DeparturePreviewFilter, request))
        body["balances"] = [
            {"counter": counter, "available": line["available"]}
            for counter, line in body["balances"].items()
        ]
        return Response(DeparturePreviewSerializer(body).data)

    @extend_schema(request=DepartureInput, responses={201: JourneySerializer})
    def post(self, request, pk):
        self.employee(pk, TERMINATE)
        row = departures.announce(self.rights, pk, **valid(DepartureInput, request))
        return self.shown(row.pk, 201)
