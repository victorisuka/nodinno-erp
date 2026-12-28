"""Formations, séances, certificats et matrice des compétences : écran E230 (8.1)."""

from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.parsers import MultiPartParser
from rest_framework.response import Response

from apps.core.services import files, uploads
from apps.socle.models import Currency

from .contract_views import sent
from .models import (
    Certificate,
    ListStatus,
    Position,
    Training,
    TrainingRequirement,
    TrainingSession,
)
from .services import assignments, common, deadlines, scope, trainings
from .views import HrView, asked, headers, named, valid

VIEW, MANAGE = trainings.VIEW, trainings.MANAGE


# Catalogue.


class TrainingRequirementSerializer(serializers.Serializer):
    position_id = serializers.UUIDField(allow_null=True)
    department_id = serializers.UUIDField(allow_null=True)
    target = serializers.CharField(help_text="Nom de la fonction ou du service")
    effect = serializers.ChoiceField(choices=TrainingRequirement.Effect.choices)


class TrainingSerializer(serializers.ModelSerializer):
    requirements = serializers.SerializerMethodField()

    class Meta:
        model = Training
        fields = ["id", "name", "valid_months", "status", "version", "requirements"]

    def get_requirements(self, row) -> TrainingRequirementSerializer(many=True):
        found = [
            {
                "position_id": r.position_id,
                "department_id": r.department_id,
                "target": str(r.position or r.department),
                "effect": r.effect,
            }
            for r in row.requirements.all()
        ]
        return TrainingRequirementSerializer(
            sorted(found, key=lambda r: r["target"]), many=True
        ).data


class TrainingInput(serializers.Serializer):
    name = serializers.CharField(max_length=120)
    valid_months = serializers.IntegerField(required=False, allow_null=True)


class TrainingEditInput(TrainingInput):
    version = serializers.IntegerField()
    archived = serializers.BooleanField(required=False, default=False)


class TrainingRequirementInput(serializers.Serializer):
    position_id = serializers.UUIDField(required=False, allow_null=True)
    department_id = serializers.UUIDField(required=False, allow_null=True)
    effect = serializers.ChoiceField(choices=TrainingRequirement.Effect.choices)


class TrainingRequirementsInput(serializers.Serializer):
    version = serializers.IntegerField()
    requirements = TrainingRequirementInput(many=True)


def catalogue():
    rows = Training.objects.prefetch_related(
        "requirements__position", "requirements__department"
    ).order_by("status", "name")
    return Response(TrainingSerializer(rows, many=True).data)


@headers
class TrainingListView(HrView):
    required = {"GET": VIEW, "POST": MANAGE}

    @extend_schema(responses=TrainingSerializer(many=True))
    def get(self, request):
        return catalogue()

    @extend_schema(request=TrainingInput, responses={201: TrainingSerializer})
    def post(self, request):
        row = trainings.create(**valid(TrainingInput, request))
        return Response(TrainingSerializer(row).data, status=201)


@headers
class TrainingDetailView(HrView):
    required = {"PUT": MANAGE}

    @extend_schema(request=TrainingEditInput, responses=TrainingSerializer)
    def put(self, request, pk):
        data = valid(TrainingEditInput, request)
        row = trainings.update(
            pk,
            expected_version=data["version"],
            name=data["name"],
            valid_months=data.get("valid_months"),
            archived=data["archived"],
        )
        return Response(TrainingSerializer(row).data)


@headers
class TrainingRequirementsView(HrView):
    required = {"PUT": MANAGE}

    @extend_schema(request=TrainingRequirementsInput, responses=TrainingSerializer)
    def put(self, request, pk):
        data = valid(TrainingRequirementsInput, request)
        row = trainings.set_requirements(
            self.rights, pk, expected_version=data["version"], rows=data["requirements"]
        )
        return Response(TrainingSerializer(row).data)


class TrainingChoiceSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    name = serializers.CharField()


class TrainingPersonSerializer(TrainingChoiceSerializer):
    department = serializers.CharField()


class TrainingOptionsSerializer(serializers.Serializer):
    people = TrainingPersonSerializer(many=True)
    positions = TrainingChoiceSerializer(many=True)
    departments = TrainingChoiceSerializer(many=True)
    currencies = serializers.ListField(child=serializers.CharField())


@headers
class TrainingOptionsView(HrView):
    """Choix des formulaires de formation."""

    required = {"GET": MANAGE}

    @extend_schema(responses=TrainingOptionsSerializer)
    def get(self, request):
        today, people = common.today(), []
        rows = scope.employees(self.rights, MANAGE).filter(status=ListStatus.ACTIVE)
        rows = rows.prefetch_related("assignments__department")
        for row in rows.order_by("last_name", "first_name"):
            post = assignments.pick(row.assignments.all(), today)
            if post and post.establishment_id == self.establishment_id:
                people.append({"id": row.pk, "name": str(row), "department": post.department.name})
        here = scope.departments(self.rights, MANAGE).filter(
            establishment=self.establishment_id, status=ListStatus.ACTIVE
        )
        body = {
            "people": people,
            "positions": Position.objects.filter(status=ListStatus.ACTIVE).order_by("name"),
            "departments": here.order_by("name"),
            "currencies": Currency.objects.order_by("code").values_list("code", flat=True),
        }
        return Response(TrainingOptionsSerializer(body).data)


# Séances.


class TrainingAttendeeSerializer(serializers.Serializer):
    employee_id = serializers.UUIDField()
    name = serializers.CharField(source="employee")
    present = serializers.BooleanField(allow_null=True)


class TrainingSessionSerializer(serializers.ModelSerializer):
    training_id = serializers.UUIDField()
    training = serializers.CharField(source="training.name")
    people = TrainingAttendeeSerializer(many=True)

    class Meta:
        model = TrainingSession
        fields = [
            "id",
            "training_id",
            "training",
            "held_on",
            "trainer",
            "place",
            "cost",
            "currency",
            "status",
            "version",
            "people",
        ]


class TrainingSessionInput(serializers.Serializer):
    held_on = serializers.DateField()
    trainer = serializers.CharField(max_length=150)
    place = serializers.CharField(max_length=150, required=False, allow_blank=True)
    cost = serializers.DecimalField(
        max_digits=16, decimal_places=2, required=False, allow_null=True
    )
    currency = serializers.CharField(max_length=3, required=False, allow_blank=True)
    employee_ids = serializers.ListField(child=serializers.UUIDField(), max_length=500)


class TrainingSessionCreateInput(TrainingSessionInput):
    training_id = serializers.UUIDField()


class TrainingSessionEditInput(TrainingSessionInput):
    version = serializers.IntegerField()


class TrainingHoldInput(serializers.Serializer):
    version = serializers.IntegerField()
    present_ids = serializers.ListField(child=serializers.UUIDField(), max_length=500)


class TrainingVersionInput(serializers.Serializer):
    version = serializers.IntegerField()


class SessionView(HrView):
    def shown(self, row, status=200):
        row = self.rows().get(pk=row.pk)
        return Response(TrainingSessionSerializer(row).data, status=status)

    def rows(self):
        return (
            TrainingSession.objects.filter(establishment=self.establishment_id)
            .select_related("training")
            .prefetch_related("people__employee")
            .order_by("-held_on", "-created_at")
        )


@headers
class TrainingSessionListView(SessionView):
    required = {"GET": MANAGE, "POST": MANAGE}

    @extend_schema(responses=TrainingSessionSerializer(many=True))
    def get(self, request):
        """Les cent séances les plus récentes de l'établissement."""
        return Response(TrainingSessionSerializer(self.rows()[:100], many=True).data)

    @extend_schema(request=TrainingSessionCreateInput, responses={201: TrainingSessionSerializer})
    def post(self, request):
        data = valid(TrainingSessionCreateInput, request)
        return self.shown(trainings.plan(self.rights, self.establishment_id, **data), 201)


@headers
class TrainingSessionDetailView(SessionView):
    required = {"PUT": MANAGE}

    @extend_schema(request=TrainingSessionEditInput, responses=TrainingSessionSerializer)
    def put(self, request, pk):
        data = valid(TrainingSessionEditInput, request)
        version = data.pop("version")
        return self.shown(
            trainings.replan(
                self.rights, self.establishment_id, pk, expected_version=version, **data
            )
        )


@headers
class TrainingSessionHoldView(SessionView):
    required = {"POST": MANAGE}

    @extend_schema(request=TrainingHoldInput, responses=TrainingSessionSerializer)
    def post(self, request, pk):
        data = valid(TrainingHoldInput, request)
        return self.shown(
            trainings.hold(
                self.establishment_id,
                pk,
                expected_version=data["version"],
                present_ids=data["present_ids"],
            )
        )


@headers
class TrainingSessionCancelView(SessionView):
    required = {"POST": MANAGE}

    @extend_schema(request=TrainingVersionInput, responses=TrainingSessionSerializer)
    def post(self, request, pk):
        version = valid(TrainingVersionInput, request)["version"]
        return self.shown(trainings.cancel(self.establishment_id, pk, expected_version=version))


# Certificats.


class CertificateSerializer(serializers.ModelSerializer):
    training_id = serializers.UUIDField()
    training = serializers.CharField(source="training.name")
    state = serializers.SerializerMethodField()
    has_file = serializers.SerializerMethodField()
    added_by = serializers.SerializerMethodField()

    class Meta:
        model = Certificate
        fields = [
            "id",
            "training_id",
            "training",
            "issued_on",
            "expires_on",
            "issuer",
            "state",
            "has_file",
            "withdrawn_reason",
            "added_by",
        ]

    def get_state(self, row) -> serializers.ChoiceField(choices=trainings.STATES):
        return trainings.state(row, self.context["today"], self.context["horizon"])

    def get_has_file(self, row) -> bool:
        return row.file_id is not None

    def get_added_by(self, row) -> str:
        return named(row.added_by)


class CertificateInput(serializers.Serializer):
    training_id = serializers.UUIDField()
    issued_on = serializers.DateField()
    expires_on = serializers.DateField(
        required=False, allow_null=True, help_text="Vide : selon la durée de la formation"
    )
    issuer = serializers.CharField(max_length=150)
    file = serializers.FileField(required=False)


class CertificateFileInput(serializers.Serializer):
    file = serializers.FileField()


class CertificateWithdrawInput(serializers.Serializer):
    reason = serializers.CharField(max_length=300)


def certificates_shown(employee, establishment_id):
    rows = employee.certificates.select_related("training", "added_by")
    context = {"today": common.today(), "horizon": deadlines.steps(establishment_id)[-1]}
    return CertificateSerializer(
        rows.order_by("withdrawn_reason", "training__name", "-issued_on"),
        many=True,
        context=context,
    ).data


class CertificateBase(HrView):
    parser_classes = [MultiPartParser]

    def certificate(self, pk, code) -> Certificate:
        row = Certificate.objects.select_related("employee", "file").get(pk=pk)
        self.employee(row.employee_id, code)
        return row


@headers
class CertificateListView(CertificateBase):
    required = {"GET": VIEW, "POST": MANAGE}

    @extend_schema(responses=CertificateSerializer(many=True))
    def get(self, request, pk):
        return Response(certificates_shown(self.employee(pk, VIEW), self.establishment_id))

    @extend_schema(
        request={"multipart/form-data": CertificateInput},
        responses={201: CertificateSerializer(many=True)},
    )
    def post(self, request, pk):
        employee = self.employee(pk, MANAGE)
        data = valid(CertificateInput, request)
        file = data.pop("file", None)
        content = file.read(uploads.MAX_BYTES + 1) if file else None
        trainings.certify(pk, content=content, **data)
        return Response(certificates_shown(employee, self.establishment_id), status=201)


@headers
class CertificateFileView(CertificateBase):
    required = {"GET": VIEW, "POST": MANAGE}

    @extend_schema(responses={(200, "application/pdf"): OpenApiTypes.BINARY, 204: None})
    def get(self, request, pk):
        return certificate_file(self.certificate(pk, VIEW))

    @extend_schema(request={"multipart/form-data": CertificateFileInput}, responses={204: None})
    def post(self, request, pk):
        self.certificate(pk, MANAGE)
        file = valid(CertificateFileInput, request)["file"]
        trainings.attach(pk, content=file.read(uploads.MAX_BYTES + 1))
        return Response(status=204)


def certificate_file(row):
    if row.file is None:
        return Response(status=204)
    extension = uploads.EXTENSIONS[row.file.content_type]
    return sent(row.file, files.read(row.file), f"certificat{extension}")


@headers
class CertificateWithdrawView(HrView):
    required = {"POST": MANAGE}

    @extend_schema(request=CertificateWithdrawInput, responses={204: None})
    def post(self, request, pk):
        self.employee(Certificate.objects.get(pk=pk).employee_id, MANAGE)
        trainings.withdraw(pk, **valid(CertificateWithdrawInput, request))
        return Response(status=204)


# Matrice.


class SkillsFilter(serializers.Serializer):
    day = serializers.DateField(required=False, help_text="Aujourd'hui par défaut")
    department = serializers.UUIDField(required=False)
    working = serializers.BooleanField(
        required=False, default=False, help_text="Seulement les personnes au planning ce jour"
    )


class SkillCellSerializer(serializers.Serializer):
    training_id = serializers.UUIDField()
    state = serializers.ChoiceField(choices=trainings.STATES)
    expires_on = serializers.DateField(allow_null=True)
    required = serializers.BooleanField(help_text="Exigée par le poste ou le service")


class SkillPersonSerializer(serializers.Serializer):
    employee_id = serializers.UUIDField()
    employee = serializers.CharField()
    department = serializers.CharField()
    position = serializers.CharField()
    cells = SkillCellSerializer(many=True)


class SkillsMatrixSerializer(serializers.Serializer):
    day = serializers.DateField()
    departments = TrainingChoiceSerializer(many=True)
    trainings = TrainingChoiceSerializer(many=True)
    people = SkillPersonSerializer(many=True)


@headers
class SkillsMatrixView(HrView):
    required = {"GET": VIEW}

    @extend_schema(parameters=[SkillsFilter], responses=SkillsMatrixSerializer)
    def get(self, request):
        data = asked(SkillsFilter, request)
        body = trainings.matrix(
            self.rights,
            self.establishment_id,
            day=data.get("day") or common.today(),
            horizon=deadlines.steps(self.establishment_id)[-1],
            department_id=data.get("department"),
            working=data["working"],
        )
        here = scope.departments(self.rights, VIEW).filter(
            establishment=self.establishment_id, status=ListStatus.ACTIVE
        )
        body["departments"] = here.order_by("name")
        return Response(SkillsMatrixSerializer(body).data)
