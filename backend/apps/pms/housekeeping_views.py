"""Ménage et signalements : /api/v1/pms/… (spécifications du PMS, section 10 ; lot P-L7).

Le personnel du ménage ne voit que chambres, consignes et tâches (RG-HSK-04) : aucune de
ces réponses ne porte de nom de client, de folio ni de pièce d'identité.
"""

from drf_spectacular.utils import OpenApiParameter, OpenApiTypes, extend_schema
from rest_framework import serializers
from rest_framework.response import Response

from .models import HousekeepingTask, Reservation, Room, RoomIssue, Stay
from .services import health, housekeeping, rooms
from .views import PmsView, headers, valid


def _context(room):
    """Consignes et souhait de service du client de la chambre (10.2, EF-PMS-37)."""
    reservation = (
        Reservation.objects.filter(room=room, status=Reservation.Status.CHECKED_IN).first()
        or Reservation.objects.filter(
            room=room,
            status__in=[Reservation.Status.CONFIRMED, Reservation.Status.OPTION],
            arrival=rooms.today(room.establishment_id),
        ).first()
    )
    stay = Stay.objects.filter(reservation=reservation).first() if reservation else None
    return {
        "requests": health.requests_of(reservation),
        "service_request": stay.service_request if stay else None,
    }


class TaskSerializer(serializers.ModelSerializer):
    room_id = serializers.UUIDField()
    room_number = serializers.CharField(source="room.number")
    floor = serializers.CharField(source="room.floor")
    room_type_code = serializers.CharField(source="room.room_type.code")
    cleanliness = serializers.CharField(source="room.cleanliness")
    assignee_id = serializers.UUIDField(allow_null=True)
    assignee_name = serializers.SerializerMethodField()
    requests = serializers.SerializerMethodField()
    service_request = serializers.SerializerMethodField()

    class Meta:
        model = HousekeepingTask
        fields = [
            "id",
            "day",
            "room_id",
            "room_number",
            "floor",
            "room_type_code",
            "cleanliness",
            "reason",
            "priority",
            "status",
            "assignee_id",
            "assignee_name",
            "started_at",
            "finished_at",
            "requests",
            "service_request",
        ]

    def get_assignee_name(self, task) -> str:
        user = task.assignee.user if task.assignee_id else None
        return f"{user.first_name} {user.last_name}".strip() if user else ""

    def get_requests(self, task) -> str:
        return _context(task.room)["requests"]

    def get_service_request(self, task) -> str | None:
        return _context(task.room)["service_request"]


class BoardRoomSerializer(serializers.Serializer):
    id = serializers.UUIDField(source="room.id")
    number = serializers.CharField(source="room.number")
    floor = serializers.CharField(source="room.floor")
    building = serializers.CharField(source="room.building")
    room_type_code = serializers.CharField(source="room.room_type.code")
    cleanliness = serializers.CharField(source="room.cleanliness")
    out_of_service = serializers.BooleanField()
    occupied = serializers.BooleanField()
    departure_today = serializers.BooleanField()
    arrival_today = serializers.BooleanField()
    service_request = serializers.CharField(allow_null=True)
    requests = serializers.CharField()
    open_issues = serializers.IntegerField()
    task = TaskSerializer(allow_null=True)


class BoardSerializer(serializers.Serializer):
    day = serializers.DateField()
    inspection_required = serializers.BooleanField()
    rooms = BoardRoomSerializer(many=True)


class HousekeeperSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    name = serializers.SerializerMethodField()

    def get_name(self, membership) -> str:
        return f"{membership.user.first_name} {membership.user.last_name}".strip()


class IssueSerializer(serializers.ModelSerializer):
    room_number = serializers.CharField(source="room.number")
    block_id = serializers.UUIDField(allow_null=True)
    followed = serializers.SerializerMethodField(help_text="Réglée par la maintenance, pas ici")

    def get_followed(self, issue) -> bool:
        return housekeeping.followed(issue)

    class Meta:
        model = RoomIssue
        fields = [
            "id",
            "room_id",
            "room_number",
            "description",
            "blocking",
            "block_id",
            "status",
            "maintenance_reference",
            "followed",
            "created_at",
            "resolved_at",
            "resolution",
        ]


class DayInput(serializers.Serializer):
    date = serializers.DateField(required=False)


class ProposeInput(DayInput):
    member_ids = serializers.ListField(child=serializers.UUIDField())


class AssignTaskInput(serializers.Serializer):
    member_id = serializers.UUIDField(allow_null=True)


class InspectInput(serializers.Serializer):
    passed = serializers.BooleanField()
    reason = serializers.CharField(max_length=200, required=False, allow_blank=True)


class CleanlinessInput(serializers.Serializer):
    state = serializers.ChoiceField(choices=Room.Cleanliness.choices)
    reason = serializers.CharField(max_length=200, required=False, allow_blank=True)


class RoomServiceInput(serializers.Serializer):
    request = serializers.ChoiceField(choices=Stay.Service.choices)


class RoomIssueInput(serializers.Serializer):
    description = serializers.CharField(max_length=500)
    blocking = serializers.BooleanField(required=False, default=False)


class ResolveInput(serializers.Serializer):
    resolution = serializers.CharField(max_length=200, required=False, allow_blank=True)


def _room(view, pk) -> Room:
    return Room.objects.get(pk=pk, establishment_id=view.establishment_id)


def _task(view, pk) -> HousekeepingTask:
    return HousekeepingTask.objects.get(pk=pk, establishment_id=view.establishment_id)


def _tasks(view, day):
    rows = housekeeping.tasks(view.establishment_id, day)
    return Response(TaskSerializer(rows, many=True).data)


DATE = OpenApiParameter("date", OpenApiTypes.DATE)


@headers
class BoardView(PmsView):
    """E78 : plan des chambres par état, tâches et pannes."""

    required = {"GET": "housekeeping.manage"}

    @extend_schema(parameters=[DATE], responses=BoardSerializer)
    def get(self, request):
        day = request.query_params.get("date")
        day = serializers.DateField().to_internal_value(day) if day else None
        return Response(BoardSerializer(housekeeping.board(self.establishment_id, day)).data)


@headers
class PlanView(PmsView):
    """Produit la liste du jour ; la relancer ne crée pas de doublon."""

    required = {"POST": "housekeeping.manage"}

    @extend_schema(request=DayInput, responses=TaskSerializer(many=True))
    def post(self, request):
        day = valid(DayInput, request).get("date") or rooms.today(self.establishment_id)
        housekeeping.plan(self.establishment_id, day)
        return _tasks(self, day)


@headers
class StaffView(PmsView):
    required = {"GET": "housekeeping.manage"}

    @extend_schema(responses=HousekeeperSerializer(many=True))
    def get(self, request):
        return Response(
            HousekeeperSerializer(housekeeping.staff(self.establishment_id), many=True).data
        )


@headers
class ProposeView(PmsView):
    """Répartition équilibrée des tâches à faire entre les personnes choisies."""

    required = {"POST": "housekeeping.manage"}

    @extend_schema(request=ProposeInput, responses=TaskSerializer(many=True))
    def post(self, request):
        data = valid(ProposeInput, request)
        day = data.get("date") or rooms.today(self.establishment_id)
        housekeeping.propose(self.establishment_id, day, data["member_ids"])
        return _tasks(self, day)


@headers
class AssignTaskView(PmsView):
    required = {"POST": "housekeeping.manage"}

    @extend_schema(request=AssignTaskInput, responses=TaskSerializer)
    def post(self, request, pk):
        _task(self, pk)
        task = housekeeping.assign(pk, valid(AssignTaskInput, request)["member_id"])
        return Response(TaskSerializer(task).data)


class MyTaskSerializer(TaskSerializer):
    asks_linen = serializers.BooleanField(
        help_text="Dire si le linge a été remplacé : la blanchisserie le déplace"
    )

    class Meta(TaskSerializer.Meta):
        fields = [*TaskSerializer.Meta.fields, "asks_linen"]


@headers
class MyTasksView(PmsView):
    """E79 : les tâches du jour de la personne connectée."""

    required = {"GET": "housekeeping.execute"}

    @extend_schema(responses=MyTaskSerializer(many=True))
    def get(self, request):
        day = rooms.today(self.establishment_id)
        member = self.membership.pk if self.membership else None
        rows = housekeeping.tasks(self.establishment_id, day, assignee_id=member)
        asks = housekeeping.asks_linen(self.establishment_id)
        for row in rows:
            row.asks_linen = asks
        return Response(MyTaskSerializer(rows, many=True).data)


class _TaskStep(PmsView):
    required = {"POST": "housekeeping.execute"}

    def run(self, step, pk, **values):
        _task(self, pk)
        task = step(
            pk,
            membership_id=self.membership.pk if self.membership else None,
            may_manage=self.rights.has("housekeeping.manage", self.establishment_id),
            **values,
        )
        return Response(TaskSerializer(task).data)


@headers
class StartTaskView(_TaskStep):
    @extend_schema(request=None, responses=TaskSerializer)
    def post(self, request, pk):
        return self.run(housekeeping.start, pk)


class FinishTaskInput(serializers.Serializer):
    linen_changed = serializers.BooleanField(
        required=False,
        allow_null=True,
        help_text="Linge remplacé ; vide : oui, sauf quand le client reste",
    )


@headers
class FinishTaskView(_TaskStep):
    @extend_schema(request=FinishTaskInput, responses=TaskSerializer)
    def post(self, request, pk):
        return self.run(housekeeping.finish, pk, **valid(FinishTaskInput, request))


@headers
class InspectRoomView(PmsView):
    """Contrôle de la gouvernante : inspectée, ou refusée avec motif et remise à faire."""

    required = {"POST": "housekeeping.manage"}

    @extend_schema(request=InspectInput, responses={204: None})
    def post(self, request, pk):
        _room(self, pk)
        data = valid(InspectInput, request)
        housekeeping.inspect(pk, passed=data["passed"], reason=data.get("reason", ""))
        return Response(status=204)


@headers
class RoomCleanlinessView(PmsView):
    required = {"POST": "housekeeping.manage"}

    @extend_schema(request=CleanlinessInput, responses={204: None})
    def post(self, request, pk):
        _room(self, pk)
        data = valid(CleanlinessInput, request)
        housekeeping.set_cleanliness(pk, data["state"], reason=data.get("reason", ""))
        return Response(status=204)


@headers
class RoomServiceView(PmsView):
    """« Ne pas déranger » ou « à nettoyer » pour une chambre occupée."""

    required = {"POST": "housekeeping.execute"}

    @extend_schema(request=RoomServiceInput, responses={204: None})
    def post(self, request, pk):
        _room(self, pk)
        housekeeping.set_service(pk, valid(RoomServiceInput, request)["request"])
        return Response(status=204)


@headers
class IssueListView(PmsView):
    required = {"GET": "room_issue.report"}

    @extend_schema(
        parameters=[OpenApiParameter("status", str)], responses=IssueSerializer(many=True)
    )
    def get(self, request):
        rows = RoomIssue.objects.filter(
            room__establishment_id=self.establishment_id
        ).select_related("room")
        if request.query_params.get("status"):
            rows = rows.filter(status=request.query_params["status"])
        return Response(IssueSerializer(rows.order_by("-created_at")[:200], many=True).data)


@headers
class ReportIssueView(PmsView):
    """Signalement (10.3) ; bloquant, il met la chambre hors service avec la permission."""

    required = {"POST": "room_issue.report"}

    @extend_schema(request=RoomIssueInput, responses={201: IssueSerializer})
    def post(self, request, pk):
        _room(self, pk)
        data = valid(RoomIssueInput, request)
        issue = housekeeping.report(
            pk,
            description=data["description"],
            blocking=data["blocking"],
            may_block=self.rights.has("room.block", self.establishment_id),
        )
        return Response(IssueSerializer(issue).data, status=201)


@headers
class ResolveIssueView(PmsView):
    required = {"POST": "room_issue.resolve"}

    @extend_schema(request=ResolveInput, responses=IssueSerializer)
    def post(self, request, pk):
        RoomIssue.objects.get(pk=pk, room__establishment_id=self.establishment_id)
        issue = housekeeping.resolve(
            pk,
            resolution=valid(ResolveInput, request).get("resolution", ""),
            user_id=request.user.pk,
        )
        return Response(IssueSerializer(issue).data)
