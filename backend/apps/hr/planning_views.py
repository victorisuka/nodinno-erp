"""Planning du personnel : écrans E220 et E221."""

from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.response import Response

from . import pdf
from .contract_views import sent
from .models import ListStatus, NeedSource, Position, Schedule, ShiftPattern
from .services import planning, planning_checks, publishing
from .views import (
    HrOptionSerializer,
    HrVersionFilter,
    HrView,
    asked,
    headers,
    named,
    valid,
)

VIEW, PLAN, PUBLISH, OVERRIDE = (
    planning.VIEW,
    planning.PLAN,
    planning.PUBLISH,
    planning.OVERRIDE,
)
CLOCK = {"format": "%H:%M"}


# Formes.


class ShiftPartSerializer(serializers.Serializer):
    starts = serializers.TimeField(**CLOCK)
    ends = serializers.TimeField(**CLOCK, help_text="Avant le début : le lendemain")
    break_minutes = serializers.IntegerField(min_value=0, max_value=720, default=0)


class ShiftPatternSerializer(serializers.ModelSerializer):
    segments = ShiftPartSerializer(many=True)

    class Meta:
        model = ShiftPattern
        fields = ["id", "establishment_id", "name", "letter", "segments", "status", "version"]


class ShiftPatternInput(serializers.Serializer):
    name = serializers.CharField(max_length=40)
    letter = serializers.CharField(max_length=3)
    segments = ShiftPartSerializer(many=True)


class ShiftPatternEditInput(ShiftPatternInput):
    version = serializers.IntegerField()
    archived = serializers.BooleanField(required=False, default=False)


class PlanningDepartmentSerializer(HrOptionSerializer):
    establishment_id = serializers.UUIDField()
    establishment = serializers.CharField()
    can_plan = serializers.BooleanField()


class PlanningOptionsSerializer(serializers.Serializer):
    departments = PlanningDepartmentSerializer(many=True)
    positions = HrOptionSerializer(many=True)
    patterns = ShiftPatternSerializer(many=True)


class HrShiftSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    employee_id = serializers.UUIDField(allow_null=True, help_text="Vide : à pourvoir")
    position_id = serializers.UUIDField()
    position = serializers.CharField()
    day = serializers.DateField(help_text="Jour où il commence")
    starts = serializers.TimeField(**CLOCK)
    ends = serializers.TimeField(**CLOCK)
    break_minutes = serializers.IntegerField()
    minutes = serializers.IntegerField(help_text="Travail prévu, pause déduite")
    letter = serializers.CharField()
    waits_agreement = serializers.BooleanField(help_text="Renfort sans l'accord de son chef")


class PlanningPersonSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    name = serializers.CharField()
    position_id = serializers.UUIDField(allow_null=True)
    position = serializers.CharField()
    department = serializers.CharField(help_text="Son service, s'il est différent")
    away = serializers.ListField(child=serializers.DateField(), help_text="Absent, sans motif")
    minutes = serializers.IntegerField()


class StaffingNeedSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    day = serializers.DateField()
    starts = serializers.TimeField(**CLOCK)
    ends = serializers.TimeField(**CLOCK)
    position_id = serializers.UUIDField(allow_null=True)
    position = serializers.CharField()
    required = serializers.IntegerField()
    covered = serializers.IntegerField()
    source = serializers.ChoiceField(
        choices=NeedSource.choices, allow_blank=True, help_text="Vide : saisi à la main"
    )
    suggested = serializers.IntegerField(allow_null=True, help_text="Nombre calculé")


class ScheduleVersionSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    number = serializers.IntegerField()
    status = serializers.ChoiceField(choices=Schedule.Status.choices)
    published_at = serializers.DateTimeField(allow_null=True)
    published_by = serializers.CharField()
    override_reason = serializers.CharField()
    version = serializers.IntegerField()


class UnseenNoticeSerializer(serializers.Serializer):
    employee = serializers.CharField()
    has_account = serializers.BooleanField(help_text="Sinon, à prévenir de vive voix")


class PlanningBoardSerializer(serializers.Serializer):
    department_id = serializers.UUIDField()
    department = serializers.CharField()
    establishment = serializers.CharField()
    week = serializers.DateField()
    can_plan = serializers.BooleanField()
    can_publish = serializers.BooleanField()
    shown = ScheduleVersionSerializer(allow_null=True)
    versions = ScheduleVersionSerializer(many=True, help_text="La plus récente d'abord")
    people = PlanningPersonSerializer(many=True)
    others = PlanningPersonSerializer(
        many=True, help_text="Renforts possibles, pour qui prépare un brouillon"
    )
    shifts = HrShiftSerializer(many=True)
    needs = StaffingNeedSerializer(many=True)
    unseen = UnseenNoticeSerializer(many=True, help_text="Changement tardif non confirmé")


class PlanningIssueSerializer(serializers.Serializer):
    code = serializers.CharField()
    level = serializers.ChoiceField(choices=planning_checks.LEVELS)
    message = serializers.CharField()
    employee_id = serializers.UUIDField(allow_null=True)
    day = serializers.DateField(allow_null=True)


class PlanningCheckSerializer(serializers.Serializer):
    issues = PlanningIssueSerializer(many=True)
    can_override = serializers.BooleanField()


class PlanningFilter(serializers.Serializer):
    department = serializers.UUIDField()
    week = serializers.DateField(help_text="Le lundi")
    schedule = serializers.UUIDField(required=False, help_text="Une version précise")


class SchedulePrepareInput(serializers.Serializer):
    department_id = serializers.UUIDField()
    week = serializers.DateField()
    copy_from = serializers.DateField(
        required=False, allow_null=True, help_text="Lundi d'une semaine à copier"
    )


class SchedulePublishInput(serializers.Serializer):
    version = serializers.IntegerField()
    override_reason = serializers.CharField(max_length=300, required=False, allow_blank=True)


class ShiftInput(serializers.Serializer):
    employee_id = serializers.UUIDField(allow_null=True)
    position_id = serializers.UUIDField()
    day = serializers.DateField()
    starts = serializers.TimeField(required=False, **CLOCK)
    ends = serializers.TimeField(required=False, **CLOCK)
    break_minutes = serializers.IntegerField(min_value=0, max_value=720, required=False, default=0)
    letter = serializers.CharField(max_length=3, required=False, allow_blank=True)


class ShiftCreateInput(ShiftInput):
    pattern_id = serializers.UUIDField(
        required=False, allow_null=True, help_text="Remplace les heures"
    )


class ShiftFillInput(serializers.Serializer):
    department_id = serializers.UUIDField()
    employee_id = serializers.UUIDField()
    position_id = serializers.UUIDField()
    pattern_id = serializers.UUIDField()
    first_day = serializers.DateField()
    until = serializers.DateField()
    work_days = serializers.IntegerField(min_value=1, max_value=14)
    rest_days = serializers.IntegerField(min_value=0, max_value=14)


class ShiftFillSerializer(serializers.Serializer):
    placed = serializers.IntegerField()
    skipped = serializers.IntegerField(help_text="Jours déjà occupés ou impossibles")


class NeedRowInput(serializers.Serializer):
    starts = serializers.TimeField(**CLOCK)
    ends = serializers.TimeField(**CLOCK)
    position_id = serializers.UUIDField(required=False, allow_null=True)
    required = serializers.IntegerField(min_value=1, max_value=500)


class NeedDayInput(serializers.Serializer):
    department_id = serializers.UUIDField()
    days = serializers.ListField(
        child=serializers.DateField(), min_length=1, max_length=7, help_text="Le même besoin"
    )
    needs = NeedRowInput(many=True, max_length=50)


class LoanSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    employee = serializers.CharField()
    department = serializers.CharField(help_text="Service qui demande")
    establishment = serializers.CharField()
    position = serializers.CharField()
    day = serializers.DateField()
    starts = serializers.TimeField(**CLOCK)
    ends = serializers.TimeField(**CLOCK)


class LoanAnswerInput(serializers.Serializer):
    accepted = serializers.BooleanField()


# Réponses.


def shift_shown(row, tz) -> dict:
    return {
        "id": row.pk,
        "employee_id": row.employee_id,
        "position_id": row.position_id,
        "position": row.position.name,
        "day": row.work_date,
        "starts": row.starts_at.astimezone(tz).time(),
        "ends": row.ends_at.astimezone(tz).time(),
        "break_minutes": row.break_minutes,
        "minutes": planning.minutes(row),
        "letter": row.letter,
        "waits_agreement": row.borrowed and row.agreed_by_id is None,
    }


def version_shown(row) -> dict:
    return {
        "id": row.pk,
        "number": row.number,
        "status": row.status,
        "published_at": row.published_at,
        "published_by": named(row.published_by),
        "override_reason": row.override_reason,
        "version": row.version,
    }


def board(rights, department, week, wanted=None) -> dict:
    """La semaine d'un service : le brouillon pour qui le prépare, sinon la version publiée."""
    pk = department.pk
    can = {c: planning.departments(rights, c).filter(pk=pk).exists() for c in (PLAN, PUBLISH)}
    versions = list(
        planning.visible(rights).filter(department=department, week=week).order_by("-number")
    )
    if wanted:
        shown = next((v for v in versions if v.pk == wanted), None)
        if shown is None:
            raise Schedule.DoesNotExist
    else:
        shown = next((v for v in versions if v.status != Schedule.Status.REPLACED), None)
    shifts = (
        list(shown.shifts.select_related("employee", "position").order_by("starts_at"))
        if shown
        else []
    )
    last = week + 6 * planning.DAY
    team, others, everyone = {}, {}, planning.staff(department, week, last)
    for row in everyone:
        (team if row.department_id == pk else others).setdefault(row.employee_id, row)
    planned = {}
    for shift in shifts:
        if shift.employee_id:
            planned[shift.employee_id] = planned.get(shift.employee_id, 0) + planning.minutes(shift)
    known = planning.People({*team, *others, *planned}, week, last)

    def person(row, own):
        return {
            "id": row.employee_id,
            "name": str(row.employee),
            "position_id": row.position_id,
            "position": row.position.name,
            "department": "" if own else row.department.name,
            "away": [
                day
                for day in (week + n * planning.DAY for n in range(7))
                if known.away(row.employee_id, day)
            ],
            "minutes": planned.get(row.employee_id, 0),
        }

    people = [person(row, True) for row in team.values()]
    people += [
        person(row, False) for who, row in others.items() if who in planned and who not in team
    ]
    listed = {row["id"] for row in people}
    # Parti depuis : le créneau d'une ancienne version garde son nom.
    for shift in shifts:
        if shift.employee_id and shift.employee_id not in listed:
            listed.add(shift.employee_id)
            people.append(
                {
                    "id": shift.employee_id,
                    "name": str(shift.employee),
                    "position_id": None,
                    "position": "",
                    "department": "",
                    "away": [],
                    "minutes": planned[shift.employee_id],
                }
            )
    editing = can[PLAN] and shown and shown.status == Schedule.Status.DRAFT
    tz = planning.zone(department.establishment)
    return {
        "department_id": pk,
        "department": department.name,
        "establishment": department.establishment.name,
        "week": week,
        "can_plan": can[PLAN],
        "can_publish": can[PUBLISH],
        "shown": shown and version_shown(shown),
        "versions": [version_shown(v) for v in versions],
        "people": people,
        "others": [person(row, False) for who, row in others.items() if who not in listed]
        if editing
        else [],
        "shifts": [shift_shown(row, tz) for row in shifts],
        "needs": planning.needs(department, week, shifts),
        "unseen": [
            {"employee": str(n.employee), "has_account": n.employee.membership_id is not None}
            for n in publishing.unseen(department, week)
        ]
        if can[PUBLISH]
        else [],
    }


class PlanningView(HrView):
    def board(self, schedule, status=200):
        shown = board(self.rights, schedule.department, schedule.week)
        return Response(PlanningBoardSerializer(shown).data, status=status)

    def schedule(self, pk):
        return planning.visible(self.rights).get(pk=pk)


# Routes.


@headers
class PlanningOptionsView(HrView):
    required = {"GET": VIEW}

    @extend_schema(responses=PlanningOptionsSerializer)
    def get(self, request):
        places = planning.active_places(self.rights)
        rows = planning.departments(self.rights).filter(establishment__in=places)
        mine = set(planning.departments(self.rights, PLAN).values_list("pk", flat=True))
        data = {
            "departments": [
                {
                    "id": row.pk,
                    "name": row.name,
                    "establishment_id": row.establishment_id,
                    "establishment": row.establishment.name,
                    "can_plan": row.pk in mine,
                }
                for row in rows.select_related("establishment").order_by(
                    "establishment__name", "name"
                )
            ],
            "positions": Position.objects.filter(status=ListStatus.ACTIVE).order_by("name"),
            "patterns": planning.patterns([p.pk for p in places]),
        }
        return Response(PlanningOptionsSerializer(data).data)


@headers
class ShiftPatternListView(HrView):
    """Horaires types de l'établissement actif."""

    required = {"GET": VIEW, "POST": PLAN}

    @extend_schema(responses=ShiftPatternSerializer(many=True))
    def get(self, request):
        rows = planning.patterns([self.establishment_id])
        return Response(ShiftPatternSerializer(rows, many=True).data)

    @extend_schema(request=ShiftPatternInput, responses={201: ShiftPatternSerializer})
    def post(self, request):
        row = planning.create_pattern(self.establishment_id, **valid(ShiftPatternInput, request))
        return Response(ShiftPatternSerializer(row).data, status=201)


@headers
class ShiftPatternDetailView(HrView):
    required = {"PATCH": PLAN}

    @extend_schema(request=ShiftPatternEditInput, responses=ShiftPatternSerializer)
    def patch(self, request, pk):
        row = ShiftPattern.objects.get(pk=pk, establishment_id=self.establishment_id)
        values = valid(ShiftPatternEditInput, request)
        row = planning.update_pattern(row, expected_version=values.pop("version"), **values)
        return Response(ShiftPatternSerializer(row).data)


@headers
class ScheduleListView(PlanningView):
    """La semaine d'un service, et la préparation d'une nouvelle version."""

    required = {"GET": VIEW, "POST": PLAN}

    @extend_schema(parameters=[PlanningFilter], responses=PlanningBoardSerializer)
    def get(self, request):
        values = asked(PlanningFilter, request)
        department = planning.departments(self.rights).select_related("establishment")
        week = planning.monday(values["week"])
        found = department.get(pk=values["department"])
        shown = board(self.rights, found, week, values.get("schedule"))
        return Response(PlanningBoardSerializer(shown).data)

    @extend_schema(request=SchedulePrepareInput, responses={201: PlanningBoardSerializer})
    def post(self, request):
        row = planning.prepare(self.rights, **valid(SchedulePrepareInput, request))
        return self.board(row, 201)


@headers
class ScheduleDetailView(PlanningView):
    required = {"DELETE": PLAN}

    @extend_schema(parameters=[HrVersionFilter], responses={204: None})
    def delete(self, request, pk):
        self.schedule(pk)
        version = asked(HrVersionFilter, request)["version"]
        planning.discard(self.rights, pk, expected_version=version)
        return Response(status=204)


@headers
class ScheduleCheckView(PlanningView):
    required = {"GET": VIEW}

    @extend_schema(responses=PlanningCheckSerializer)
    def get(self, request, pk):
        row = self.schedule(pk)
        data = {
            "issues": planning_checks.review(row) if row.status == Schedule.Status.DRAFT else [],
            "can_override": self.rights.has(OVERRIDE, row.department.establishment_id),
        }
        return Response(PlanningCheckSerializer(data).data)


@headers
class SchedulePublishView(PlanningView):
    required = {"POST": PUBLISH}

    @extend_schema(request=SchedulePublishInput, responses=PlanningBoardSerializer)
    def post(self, request, pk):
        self.schedule(pk)
        values = valid(SchedulePublishInput, request)
        version = values.pop("version")
        return self.board(publishing.publish(self.rights, pk, expected_version=version, **values))


@headers
class ScheduleDocumentView(PlanningView):
    """À afficher au mur ; un brouillon le dit en grand (14.2)."""

    required = {"GET": VIEW}

    @extend_schema(responses={(200, "application/pdf"): OpenApiTypes.BINARY})
    def get(self, request, pk):
        row = self.schedule(pk)
        shown = board(self.rights, row.department, row.week, row.pk)
        content = pdf.schedule(shown)
        return sent(None, content, (f"planning-{row.week}.pdf", "application/pdf"))


@headers
class ScheduleShiftsView(PlanningView):
    required = {"POST": PLAN}

    @extend_schema(request=ShiftCreateInput, responses={201: PlanningBoardSerializer})
    def post(self, request, pk):
        self.schedule(pk)
        rows = planning.add(self.rights, pk, **valid(ShiftCreateInput, request))
        return self.board(rows[0].schedule, 201)


@headers
class ShiftDetailView(PlanningView):
    required = {"PATCH": PLAN, "DELETE": PLAN}

    @extend_schema(request=ShiftInput, responses=PlanningBoardSerializer)
    def patch(self, request, pk):
        planning.readable_shift(self.rights, pk)
        row = planning.edit(self.rights, pk, **valid(ShiftInput, request))
        return self.board(row.schedule)

    @extend_schema(responses={204: None})
    def delete(self, request, pk):
        planning.remove(self.rights, pk)
        return Response(status=204)


@headers
class ShiftFillView(PlanningView):
    """Répéter un horaire selon un cycle, sur plusieurs semaines."""

    required = {"POST": PLAN}

    @extend_schema(request=ShiftFillInput, responses=ShiftFillSerializer)
    def post(self, request):
        result = planning.fill(self.rights, **valid(ShiftFillInput, request))
        return Response(ShiftFillSerializer(result).data)


@headers
class StaffingNeedView(PlanningView):
    required = {"PUT": PLAN}

    @extend_schema(request=NeedDayInput, responses={204: None})
    def put(self, request):
        values = valid(NeedDayInput, request)
        planning.set_needs(self.rights, values["department_id"], values["days"], values["needs"])
        return Response(status=204)


@headers
class LoanListView(PlanningView):
    required = {"GET": PLAN}

    @extend_schema(responses=LoanSerializer(many=True))
    def get(self, request):
        data = []
        for row in planning.loans(self.rights):
            department = row.schedule.department
            shown = shift_shown(row, planning.zone(department.establishment))
            data.append(
                {
                    **shown,
                    "employee": str(row.employee),
                    "department": department.name,
                    "establishment": department.establishment.name,
                }
            )
        return Response(LoanSerializer(data, many=True).data)


@headers
class LoanAnswerView(PlanningView):
    required = {"POST": PLAN}

    @extend_schema(request=LoanAnswerInput, responses={204: None})
    def post(self, request, pk):
        planning.answer(self.rights, pk, **valid(LoanAnswerInput, request))
        return Response(status=204)
