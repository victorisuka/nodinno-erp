"""« Mon espace » : écran E213. Aucune permission, seulement un compte lié à un dossier.

Ces routes ne demandent pas d'établissement : un salarié sans rôle n'en voit aucun. Elles ne
reçoivent jamais l'identifiant d'un salarié.
"""

from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import serializers
from rest_framework.response import Response

from apps.core.errors_identity import ModuleInactive
from apps.core.services import files, uploads
from apps.core.tenant import HEADER, TenantAPIView

from .contract_views import (
    HrContractRowSerializer,
    HrContractVersionSerializer,
    HrSalaryShownSerializer,
    sent,
)
from .models import Employee, EmployeeBank, EmployeeDocument, IssuedItem, JourneyKind, JourneyTask
from .planning_views import CLOCK, HrShiftSerializer, shift_shown
from .services import (
    assignments,
    bank,
    common,
    contracts,
    journeys,
    own,
    papers,
    planning,
    private,
    tips,
    trainings,
)
from .training_views import TrainingVersionInput, certificate_file
from .views import EmployeePlaceSerializer, EmployeePrivateSerializer, asked, place_shown

own_headers = extend_schema(
    parameters=[OpenApiParameter(HEADER, str, OpenApiParameter.HEADER, required=True)]
)


class OwnShiftSerializer(HrShiftSerializer):
    department = serializers.CharField()
    establishment = serializers.CharField()


class OwnNoticeSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    department = serializers.CharField()
    week = serializers.DateField()


class OwnContractSerializer(HrContractRowSerializer):
    versions = serializers.SerializerMethodField(help_text="Conditions signées")

    class Meta(HrContractRowSerializer.Meta):
        fields = [*HrContractRowSerializer.Meta.fields, "versions"]

    def get_versions(self, row) -> HrContractVersionSerializer(many=True):
        rows = sorted((v for v in row.versions.all() if v.signed_on), key=lambda v: v.number)
        return HrContractVersionSerializer(rows, many=True).data


class OwnDocumentSerializer(serializers.ModelSerializer):
    class Meta:
        model = EmployeeDocument
        fields = ["id", "category", "name", "issued_on", "expires_on"]


class OwnBankSerializer(serializers.Serializer):
    kind = serializers.ChoiceField(choices=EmployeeBank.Kind.choices)
    hint = serializers.CharField()
    status = serializers.ChoiceField(choices=EmployeeBank.Status.choices)


class OwnCertificateSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    training = serializers.CharField(source="training.name")
    issued_on = serializers.DateField()
    expires_on = serializers.DateField(allow_null=True)
    has_file = serializers.BooleanField(source="file_id")


class OwnItemSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    label = serializers.CharField()
    reference = serializers.CharField()
    issued_on = serializers.DateField()


class OwnTaskSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    label = serializers.CharField()
    kind = serializers.ChoiceField(source="journey.kind", choices=JourneyKind.choices)
    employee = serializers.CharField(source="journey.employee")
    day = serializers.DateField(source="journey.day")
    due_on = serializers.DateField()
    version = serializers.IntegerField()


class OwnTipSerializer(serializers.Serializer):
    outlet = serializers.CharField(source="pool.outlet_name")
    starts_on = serializers.DateField(source="pool.starts_on")
    ends_on = serializers.DateField(source="pool.ends_on")
    minutes = serializers.IntegerField()
    amount = serializers.DecimalField(max_digits=16, decimal_places=2)
    currency = serializers.CharField(source="pool.currency")


class OwnFileSerializer(serializers.Serializer):
    name = serializers.CharField()
    number = serializers.CharField(help_text="Matricule")
    phone = serializers.CharField()
    place = EmployeePlaceSerializer(allow_null=True)
    today = serializers.DateField()
    coming = OwnShiftSerializer(many=True, help_text="Prochains créneaux publiés")
    to_confirm = OwnNoticeSerializer(many=True, help_text="Changements tardifs à confirmer")
    contracts = OwnContractSerializer(many=True)
    documents = OwnDocumentSerializer(many=True)
    bank = OwnBankSerializer(many=True)
    certificates = OwnCertificateSerializer(many=True)
    items = OwnItemSerializer(many=True, help_text="Matériel à rendre")
    tips = OwnTipSerializer(many=True, help_text="Parts de pourboires réparties")
    tasks = OwnTaskSerializer(many=True, help_text="Tâches confiées pour une arrivée, un départ")


class OwnSpaceSerializer(serializers.Serializer):
    employee = OwnFileSerializer(allow_null=True, help_text="Vide : compte lié à aucun dossier")


class TeamShiftSerializer(serializers.Serializer):
    day = serializers.DateField()
    starts = serializers.TimeField(**CLOCK)
    ends = serializers.TimeField(**CLOCK)
    letter = serializers.CharField()


class TeamPersonSerializer(serializers.Serializer):
    name = serializers.CharField()
    shifts = TeamShiftSerializer(many=True)


class TeamSerializer(serializers.Serializer):
    department = serializers.CharField()
    establishment = serializers.CharField()
    people = TeamPersonSerializer(many=True)


class OwnWeekSerializer(serializers.Serializer):
    week = serializers.DateField()
    shifts = OwnShiftSerializer(many=True)
    teams = TeamSerializer(many=True, help_text="Planning affiché de ses services")


class OwnWeekFilter(serializers.Serializer):
    week = serializers.DateField(required=False, help_text="Cette semaine par défaut")


def suffix(row) -> str:
    return uploads.EXTENSIONS[row.file.content_type]


def own_shift(row) -> dict:
    place = row.schedule.department.establishment
    return {
        **shift_shown(row, planning.zone(place)),
        "department": row.schedule.department.name,
        "establishment": place.name,
    }


class OwnView(TenantAPIView):
    def initial(self, request, *args, **kwargs):
        super().initial(request, *args, **kwargs)
        if not own.active(writing=request.method == "POST"):
            raise ModuleInactive

    def found(self) -> Employee | None:
        return own.file_of(self.membership and self.membership.pk)

    def me(self) -> Employee:
        row = self.found()
        if row is None:
            raise Employee.DoesNotExist
        return row


@own_headers
class OwnSpaceView(OwnView):
    required = {"GET": None}

    @extend_schema(responses=OwnSpaceSerializer)
    def get(self, request):
        me, data = self.found(), None
        if me:
            rows = me.assignments.select_related("department", "position", "establishment")
            today = common.today()
            data = {
                "name": str(me),
                "number": me.number,
                "phone": me.phone,
                "place": place_shown(assignments.pick(rows, today)),
                "today": today,
                "coming": [own_shift(row) for row in own.coming(me)],
                "to_confirm": [
                    {
                        "id": n.pk,
                        "department": n.schedule.department.name,
                        "week": n.schedule.week,
                    }
                    for n in own.to_confirm(me)
                ],
                "contracts": own.signed_contracts(me).order_by("-starts_on"),
                "documents": own.documents(me),
                "certificates": trainings.of_person(me),
                "items": me.items.filter(status=IssuedItem.Status.HELD).order_by("issued_on"),
                "tips": tips.of_person(me)[:12],
                "tasks": journeys.of_member(me.membership_id),
                "bank": bank.rows(me).filter(
                    status__in=(EmployeeBank.Status.ACTIVE, EmployeeBank.Status.PENDING)
                ),
            }
        return Response(OwnSpaceSerializer({"employee": data}).data)


@own_headers
class OwnWeekView(OwnView):
    required = {"GET": None}

    @extend_schema(parameters=[OwnWeekFilter], responses=OwnWeekSerializer)
    def get(self, request):
        me = self.found()
        week = planning.monday(asked(OwnWeekFilter, request).get("week") or common.today())
        if me is None:
            data = {"week": week, "shifts": [], "teams": []}
            return Response(OwnWeekSerializer(data).data)
        mine = own.shifts(me).filter(work_date__range=(week, week + 6 * planning.DAY))
        data = {
            "week": week,
            "shifts": [own_shift(row) for row in mine],
            "teams": [self.team(row) for row in own.teams(me, week)],
        }
        return Response(OwnWeekSerializer(data).data)

    def team(self, schedule) -> dict:
        """Ce que montre la feuille affichée au mur : des noms et des heures."""
        people, tz = {}, planning.zone(schedule.department.establishment)
        for row in schedule.shifts.select_related("employee").order_by("starts_at"):
            if row.employee_id is None:
                continue
            person = people.setdefault(row.employee_id, {"name": str(row.employee), "shifts": []})
            person["shifts"].append(
                {
                    "day": row.work_date,
                    "starts": row.starts_at.astimezone(tz).time(),
                    "ends": row.ends_at.astimezone(tz).time(),
                    "letter": row.letter,
                }
            )
        return {
            "department": schedule.department.name,
            "establishment": schedule.department.establishment.name,
            "people": sorted(people.values(), key=lambda p: p["name"]),
        }


@own_headers
class OwnNoticeView(OwnView):
    """« J'ai vu ce changement. »"""

    required = {"POST": None}

    @extend_schema(request=None, responses={204: None})
    def post(self, request, pk):
        own.confirm(self.me(), pk)
        return Response(status=204)


@own_headers
class OwnPrivateView(OwnView):
    """Ce qui est gardé sur la personne ; elle demande une correction au service RH."""

    required = {"GET": None}

    @extend_schema(responses={200: EmployeePrivateSerializer, 204: None})
    def get(self, request):
        me = self.found()
        if me is None:
            return Response(status=204)
        return Response(EmployeePrivateSerializer(private.read(me)).data)


@own_headers
class OwnDocumentView(OwnView):
    required = {"GET": None}

    @extend_schema(responses={(200, "application/octet-stream"): OpenApiTypes.BINARY})
    def get(self, request, pk):
        row = own.documents(self.me()).select_related("file", "employee").get(pk=pk)
        return sent(row.file, papers.read(row), f"{row.category}{suffix(row)}")


@own_headers
class OwnTermsFileView(OwnView):
    """Version signée de son propre contrat ; vide si elle n'est pas encore jointe."""

    required = {"GET": None}

    @extend_schema(responses={(200, "application/octet-stream"): OpenApiTypes.BINARY, 204: None})
    def get(self, request, pk):
        row = own.terms(self.me(), pk)
        if row.file is None:
            return Response(status=204)
        return sent(row.file, files.read(row.file), f"contrat-{row.number}{suffix(row)}")


@own_headers
class OwnSalaryView(OwnView):
    required = {"POST": None}

    @extend_schema(request=None, responses=HrSalaryShownSerializer)
    def post(self, request, pk):
        row = own.terms(self.me(), pk)
        return Response(HrSalaryShownSerializer({"salary": contracts.salary(row)}).data)


@own_headers
class OwnTaskView(OwnView):
    """« C'est fait. »"""

    required = {"POST": None}

    @extend_schema(request=TrainingVersionInput, responses={204: None})
    def post(self, request, pk):
        mine = {task.pk for task in journeys.of_member(self.me().membership_id)}
        if pk not in mine:
            raise JourneyTask.DoesNotExist
        version = TrainingVersionInput(data=request.data)
        version.is_valid(raise_exception=True)
        journeys.settle(
            self.rights, pk, expected_version=version.validated_data["version"], done=True
        )
        return Response(status=204)


@own_headers
class OwnCertificateFileView(OwnView):
    required = {"GET": None}

    @extend_schema(responses={(200, "application/pdf"): OpenApiTypes.BINARY, 204: None})
    def get(self, request, pk):
        return certificate_file(self.me().certificates.select_related("file").get(pk=pk))
