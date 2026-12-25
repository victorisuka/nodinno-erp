"""Demandes, ordres de travail, planning et tableau technique : /api/v1/maintenance/…"""

import datetime

from django.db.models import Count, Prefetch, Q
from django.utils import timezone
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema, extend_schema_field
from rest_framework import serializers
from rest_framework.parsers import MultiPartParser
from rest_framework.response import Response

from apps.core.errors import NotFound

from .models import (
    DeadlineWarning,
    Equipment,
    Gesture,
    OrderPart,
    OrderPurchase,
    Photo,
    Priority,
    Request,
    RoomBlock,
    Team,
    WorkOrder,
    WorkOrderTask,
    WorkTime,
)
from .services import common, deadlines, equipment, gestures, orders, parts, requests, room_blocks
from .views import (
    MaintenanceFileInput,
    MaintenancePersonSerializer,
    MaintenanceTeamSerializer,
    MaintenanceVersionInput,
    MaintenanceView,
    asked,
    headers,
    names,
    sent,
    team_rows,
    technicians,
    valid,
)

REPORT, FOLLOW = "maintenance_request.create", "maintenance_request.view"
VIEW, CREATE, PLAN = "work_order.view", "work_order.create", "work_order.plan"
EXECUTE, CHECK, CLOSE = "work_order.execute", "work_order.check", "work_order.close"
BLOCK_ROOM = "work_order.block_room"


class LinkedOrderSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    number = serializers.CharField()
    status = serializers.ChoiceField(choices=WorkOrder.Status.choices)


class LinkedEquipmentSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    code = serializers.CharField()
    name = serializers.CharField()


# Demandes.


class MaintenanceRequestRowSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    number = serializers.CharField()
    location_id = serializers.UUIDField()
    location = serializers.SerializerMethodField()
    equipment = LinkedEquipmentSerializer(allow_null=True)
    family = serializers.CharField(source="family.name")
    description = serializers.CharField()
    priority = serializers.ChoiceField(choices=Priority.choices)
    is_blocking = serializers.BooleanField()
    status = serializers.ChoiceField(choices=Request.Status.choices)
    due_at = serializers.DateTimeField(allow_null=True)
    late = serializers.SerializerMethodField(help_text="Délai de prise en charge dépassé")
    created_at = serializers.DateTimeField()
    requested_by = serializers.SerializerMethodField()
    followers = serializers.IntegerField(source="follower_count")
    order = LinkedOrderSerializer(source="work_order", allow_null=True)
    version = serializers.IntegerField()

    def get_location(self, row) -> str:
        return self.context["paths"].get(row.location_id, "")

    def get_late(self, row) -> bool:
        return bool(row.status == Request.Status.NEW and row.due_at and row.due_at < timezone.now())

    def get_requested_by(self, row) -> str:
        return self.context["names"].get(row.requested_by_id, "")


class MaintenanceRequestSerializer(MaintenanceRequestRowSerializer):
    mine = serializers.SerializerMethodField(help_text="Signalée par la personne, ou rejointe")
    can_reopen = serializers.SerializerMethodField()
    photos = serializers.SerializerMethodField(help_text="Identifiants des photos")
    rejection_reason = serializers.CharField()
    reopen_reason = serializers.CharField()
    solved_at = serializers.DateTimeField(allow_null=True)
    solution = serializers.CharField(source="work_order.solution", default="")
    previous_order = LinkedOrderSerializer(allow_null=True)

    def get_mine(self, row) -> bool:
        return self.context["user_id"] in requests.concerned(row)

    def get_can_reopen(self, row) -> bool:
        allowed = self.get_mine(row) or self.context["manager"]
        return allowed and requests.may_reopen(row)

    def get_photos(self, row) -> list[str]:
        return [str(pk) for pk in row.photos.order_by("created_at").values_list("pk", flat=True)]


class MaintenanceRequestPage(serializers.Serializer):
    count = serializers.IntegerField()
    next = serializers.CharField(allow_null=True)
    previous = serializers.CharField(allow_null=True)
    results = MaintenanceRequestRowSerializer(many=True)


class RequestFilters(serializers.Serializer):
    status = serializers.ChoiceField(
        choices=[*Request.Status.choices, ("ouvertes", "Nouvelles et prises en charge")],
        required=False,
    )
    mine = serializers.BooleanField(required=False, default=False)
    search = serializers.CharField(required=False, allow_blank=True)


class RequestInput(serializers.Serializer):
    location_id = serializers.UUIDField(
        required=False, allow_null=True, help_text="Vide : là où est l'équipement"
    )
    equipment_id = serializers.UUIDField(required=False, allow_null=True)
    family_id = serializers.UUIDField()
    description = serializers.CharField(max_length=500)
    is_blocking = serializers.BooleanField(required=False, default=False)
    danger = serializers.BooleanField(
        required=False, default=False, help_text="Danger, fuite, client sans eau ou sans courant"
    )


class SimilarFilters(serializers.Serializer):
    location = serializers.UUIDField()
    family = serializers.UUIDField()


class JoinInput(serializers.Serializer):
    note = serializers.CharField(max_length=300, required=False, allow_blank=True)


class RequestAssignInput(MaintenanceVersionInput):
    work_order_id = serializers.UUIDField(
        required=False, allow_null=True, help_text="Vide : un nouvel ordre est créé"
    )
    title = serializers.CharField(max_length=150, required=False, allow_blank=True)
    priority = serializers.ChoiceField(choices=Priority.choices, required=False)
    safety = serializers.CharField(required=False, allow_blank=True, max_length=2000)


class PriorityInput(MaintenanceVersionInput):
    priority = serializers.ChoiceField(choices=Priority.choices)


class RequestReasonInput(MaintenanceVersionInput):
    reason = serializers.CharField(max_length=300)


class ReopenInput(serializers.Serializer):
    reason = serializers.CharField(max_length=300)


class RequestBase(MaintenanceView):
    def manager(self) -> bool:
        return self.rights.has(VIEW, self.establishment_id)

    def rows(self):
        """Sans le droit de voir les ordres, seulement ce que l'on a signalé ou rejoint."""
        rows = requests.of_place(self.establishment_id)
        return rows if self.manager() else requests.mine(rows, self.request.user.pk)

    def loaded(self, rows):
        return rows.select_related("equipment", "family", "work_order", "previous_order").annotate(
            follower_count=Count("followers", distinct=True)
        )

    def context(self, rows) -> dict:
        return {
            "paths": self.paths(),
            "names": names(row.requested_by_id for row in rows),
            "user_id": self.request.user.pk,
            "manager": self.manager(),
        }

    def shown(self, pk, status=200):
        row = self.loaded(requests.of_place(self.establishment_id)).get(pk=pk)
        data = MaintenanceRequestSerializer(row, context=self.context([row])).data
        return Response(data, status=status)

    def lines(self, rows):
        rows = list(rows)
        return MaintenanceRequestRowSerializer(rows, many=True, context=self.context(rows)).data


@headers
class RequestListView(RequestBase):
    required = {"GET": FOLLOW, "POST": REPORT}

    @extend_schema(
        operation_id="maintenance_requests_list",
        parameters=[RequestFilters, OpenApiParameter("page", int)],
        responses=MaintenanceRequestPage,
    )
    def get(self, request):
        data, rows = asked(RequestFilters, request), self.rows()
        if data["mine"]:
            rows = requests.mine(rows, request.user.pk)
        if data.get("status") == "ouvertes":
            rows = rows.filter(status__in=Request.OPEN)
        elif data.get("status"):
            rows = rows.filter(status=data["status"])
        if query := common.text(data.get("search")):
            rows = rows.filter(
                Q(number__icontains=query)
                | Q(description__icontains=query)
                | Q(location__name__icontains=query)
            )
        rows = self.loaded(rows).order_by("-created_at", "pk")
        return self.paged(request, rows, self.lines)

    @extend_schema(request=RequestInput, responses={201: MaintenanceRequestSerializer})
    def post(self, request):
        row = requests.create(self.establishment_id, **valid(RequestInput, request))
        return self.shown(row.pk, 201)


@headers
class RequestSimilarView(RequestBase):
    """Demandes ouvertes au même endroit pour le même problème, quel qu'en soit l'auteur."""

    required = {"GET": REPORT}

    @extend_schema(
        parameters=[SimilarFilters], responses=MaintenanceRequestRowSerializer(many=True)
    )
    def get(self, request):
        data = asked(SimilarFilters, request)
        rows = requests.similar(
            self.establishment_id, location_id=data["location"], family_id=data["family"]
        )
        return Response(self.lines(self.loaded(rows)[:10]))


@headers
class RequestView(RequestBase):
    required = {"GET": FOLLOW}

    @extend_schema(responses=MaintenanceRequestSerializer)
    def get(self, request, pk):
        self.rows().get(pk=pk)
        return self.shown(pk)


class RequestAction(RequestBase):
    """Geste sur une demande : elle est de cet établissement, sinon 404."""

    def done(self, pk, act, serializer_class):
        self.here(Request, pk)
        data = valid(serializer_class, self.request)
        if "version" in data:
            data["expected_version"] = data.pop("version")
        act(pk, **data)
        return self.shown(pk)


@headers
class RequestJoinView(RequestAction):
    required = {"POST": REPORT}

    @extend_schema(request=JoinInput, responses=MaintenanceRequestSerializer)
    def post(self, request, pk):
        return self.done(pk, requests.join, JoinInput)


@headers
class RequestAssignView(RequestAction):
    required = {"POST": CREATE}

    @extend_schema(request=RequestAssignInput, responses=MaintenanceRequestSerializer)
    def post(self, request, pk):
        return self.done(pk, requests.assign, RequestAssignInput)


@headers
class RequestPriorityView(RequestAction):
    required = {"POST": PLAN}

    @extend_schema(request=PriorityInput, responses=MaintenanceRequestSerializer)
    def post(self, request, pk):
        return self.done(pk, requests.set_priority, PriorityInput)


@headers
class RequestRejectView(RequestAction):
    required = {"POST": PLAN}

    @extend_schema(request=RequestReasonInput, responses=MaintenanceRequestSerializer)
    def post(self, request, pk):
        return self.done(pk, requests.reject, RequestReasonInput)


@headers
class RequestReopenView(RequestAction):
    required = {"POST": REPORT}

    @extend_schema(request=ReopenInput, responses=MaintenanceRequestSerializer)
    def post(self, request, pk):
        self.rows().get(pk=pk)
        requests.reopen(pk, manager=self.manager(), **valid(ReopenInput, request))
        return self.shown(pk)


@headers
class RequestPhotoView(RequestBase):
    required = {"POST": REPORT}
    parser_classes = [MultiPartParser]

    @extend_schema(
        request={"multipart/form-data": MaintenanceFileInput},
        responses=MaintenanceRequestSerializer,
    )
    def post(self, request, pk):
        self.rows().get(pk=pk)
        requests.add_photo(pk, MaintenanceFileInput.content(request))
        return self.shown(pk)


@headers
class PhotoView(RequestBase):
    """L'accès suit l'objet : ses propres demandes, ou tous les ordres avec leur droit (16.5)."""

    required = {"GET": FOLLOW}

    @extend_schema(responses={(200, "image/jpeg"): OpenApiTypes.BINARY})
    def get(self, request, pk):
        photo = equipment.photo_of(self.establishment_id, pk)
        if not self.manager() and (
            photo.request_id is None or not self.rows().filter(pk=photo.request_id).exists()
        ):
            raise NotFound
        return sent(photo.file)


# Ordres.


class RoomSituationSerializer(serializers.Serializer):
    """Ce qu'il faut savoir avant d'entrer : jamais qui occupe la chambre (RG-ODT-08)."""

    number = serializers.CharField()
    today = serializers.DateField(help_text="Journée en cours dans l'hébergement")
    occupied = serializers.BooleanField()
    do_not_disturb = serializers.BooleanField()
    out_of_service = serializers.BooleanField()
    back_on = serializers.DateField(allow_null=True, help_text="Retour prévu à la vente")


class OrderRoomBlockSerializer(serializers.Serializer):
    status = serializers.ChoiceField(choices=RoomBlock.Status.choices)
    start_date = serializers.DateField()
    end_date = serializers.DateField(allow_null=True, help_text="Exclue ; vide : fin inconnue")
    answer = serializers.SerializerMethodField(help_text="Ce que la réception doit régler avant")
    asked_at = serializers.DateTimeField()

    def get_answer(self, row) -> str:
        return row.answer if self.context["planner"] else ""


class WorkOrderRowSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    number = serializers.CharField()
    kind = serializers.ChoiceField(choices=WorkOrder.Kind.choices)
    priority = serializers.ChoiceField(choices=Priority.choices)
    title = serializers.CharField()
    location_id = serializers.UUIDField()
    location = serializers.SerializerMethodField()
    equipment = LinkedEquipmentSerializer(allow_null=True)
    is_blocking = serializers.BooleanField()
    assignee_kind = serializers.ChoiceField(choices=WorkOrder.Assignee.choices, allow_blank=True)
    assignee_id = serializers.UUIDField(allow_null=True)
    team_id = serializers.UUIDField(allow_null=True)
    provider_id = serializers.UUIDField(source="provider_ref", allow_null=True)
    assignee = serializers.SerializerMethodField(help_text="Technicien, équipe ou prestataire")
    planned_on = serializers.DateField(allow_null=True)
    resume_on = serializers.DateField(allow_null=True)
    status = serializers.ChoiceField(choices=WorkOrder.Status.choices)
    late = serializers.SerializerMethodField()
    missed = serializers.IntegerField(help_text="Passages du plan arrivés pendant qu'il est ouvert")
    expected_minutes = serializers.IntegerField(allow_null=True)
    room = serializers.SerializerMethodField(help_text="Vide : pas une chambre de l'hébergement")
    room_block = serializers.SerializerMethodField(help_text="Blocage demandé par cet ordre")
    version = serializers.IntegerField()

    @extend_schema_field(RoomSituationSerializer(allow_null=True))
    def get_room(self, row):
        found = self.context["rooms"].get(row.location_id)
        return RoomSituationSerializer(found).data if found else None

    @extend_schema_field(OrderRoomBlockSerializer(allow_null=True))
    def get_room_block(self, row):
        found = getattr(row, "room_block", None)
        return OrderRoomBlockSerializer(found, context=self.context).data if found else None

    def get_location(self, row) -> str:
        return self.context["paths"].get(row.location_id, "")

    def get_assignee(self, row) -> str:
        if row.team_id:
            return row.team.name
        return row.provider_name or self.context["names"].get(row.assignee_id, "")

    def get_late(self, row) -> bool:
        today = self.context["today"]
        if row.missed and row.status in WorkOrder.LIVE:
            return True
        if row.status == WorkOrder.Status.WAITING:
            return bool(row.resume_on and row.resume_on < today)
        waiting = row.status in (WorkOrder.Status.TO_PLAN, WorkOrder.Status.PLANNED)
        return bool(waiting and row.planned_on and row.planned_on < today)


class OrderTaskSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    label = serializers.CharField()
    state = serializers.ChoiceField(choices=WorkOrderTask.State.choices)
    needs_photo = serializers.BooleanField()


class OrderTimeSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    user_id = serializers.UUIDField()
    name = serializers.SerializerMethodField()
    started_at = serializers.DateTimeField()
    ended_at = serializers.DateTimeField(allow_null=True)
    entered_later = serializers.BooleanField()
    offline = serializers.BooleanField(help_text="Heure de l'appareil, sans réseau")
    note = serializers.CharField()

    def get_name(self, row) -> str:
        return self.context["names"].get(row.user_id, "")


class OrderPhotoSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    moment = serializers.ChoiceField(choices=Photo.Moment.choices)


class OrderRequestSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    number = serializers.CharField()
    description = serializers.CharField()
    status = serializers.ChoiceField(choices=Request.Status.choices)
    photos = serializers.SerializerMethodField()

    def get_photos(self, row) -> list[str]:
        return [str(photo.pk) for photo in row.photos.all()]


class WorkOrderOriginSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    name = serializers.CharField()


class OrderPartSerializer(serializers.Serializer):
    """Sans coût : un technicien ne le voit pas."""

    id = serializers.UUIDField()
    label = serializers.CharField()
    unit = serializers.CharField()
    quantity = serializers.DecimalField(max_digits=18, decimal_places=6)
    used = serializers.DecimalField(max_digits=18, decimal_places=6)
    in_stock = serializers.SerializerMethodField(help_text="Sortie d'un dépôt")
    warehouse = serializers.CharField(source="warehouse_name")

    def get_in_stock(self, row) -> bool:
        return row.item_ref is not None


class OrderPurchaseSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    request_id = serializers.UUIDField(source="request_ref")
    number = serializers.CharField()
    label = serializers.CharField()
    status = serializers.SerializerMethodField(help_text="Dans les Achats ; vide : module arrêté")
    arrived_at = serializers.DateTimeField(allow_null=True)

    def get_status(self, row) -> str:
        return self.context["purchases"].get(row.request_ref, "")


class WorkOrderSerializer(WorkOrderRowSerializer):
    plan = WorkOrderOriginSerializer(allow_null=True)
    inspection = WorkOrderOriginSerializer(allow_null=True)
    due_on = serializers.DateField(allow_null=True)
    needs_report = serializers.SerializerMethodField(
        help_text="Contrôle obligatoire : pas de clôture sans son rapport"
    )
    description = serializers.CharField()
    safety = serializers.CharField()
    warranty_until = serializers.SerializerMethodField(
        help_text="Équipement encore sous garantie : avertir avant toute dépense"
    )
    warranty_contact = serializers.CharField(source="equipment.warranty_contact", default="")
    warranty_reason = serializers.CharField()
    created_at = serializers.DateTimeField()
    started_at = serializers.DateTimeField(allow_null=True)
    finished_at = serializers.DateTimeField(allow_null=True)
    finished_by = serializers.SerializerMethodField()
    wait_reason = serializers.ChoiceField(choices=WorkOrder.Wait.choices, allow_blank=True)
    wait_note = serializers.CharField()
    cause = serializers.CharField()
    solution = serializers.CharField()
    return_reason = serializers.CharField()
    must_check = serializers.SerializerMethodField(help_text="Contrôle exigé avant la clôture")
    checked_at = serializers.DateTimeField(allow_null=True)
    checked_by = serializers.SerializerMethodField()
    closed_at = serializers.DateTimeField(allow_null=True)
    closed_by = serializers.SerializerMethodField()
    cancel_reason = serializers.CharField()
    mine = serializers.SerializerMethodField(help_text="Confié à la personne ou à son équipe")
    working = serializers.SerializerMethodField(help_text="Son temps court en ce moment")
    minutes = serializers.SerializerMethodField(help_text="Temps passé, hors temps en cours")
    tasks = OrderTaskSerializer(many=True)
    times = OrderTimeSerializer(many=True)
    photos = OrderPhotoSerializer(many=True)
    parts = OrderPartSerializer(many=True)
    purchases = OrderPurchaseSerializer(many=True)
    to_capitalise = serializers.BooleanField(help_text="À étudier comme immobilisation")
    requests = OrderRequestSerializer(many=True)
    previous = LinkedOrderSerializer(allow_null=True)
    following = LinkedOrderSerializer(many=True)

    def _name(self, user_id) -> str:
        return self.context["names"].get(user_id, "")

    def get_needs_report(self, row) -> bool:
        return row.inspection_id is not None and not row.reports.all()

    def get_warranty_until(self, row) -> str | None:
        item = row.equipment
        if item is None or not equipment.under_warranty(item, self.context["today"]):
            return None
        return item.warranty_until.isoformat()

    def get_finished_by(self, row) -> str:
        return self._name(row.finished_by_id)

    def get_checked_by(self, row) -> str:
        return self._name(row.checked_by_id)

    def get_closed_by(self, row) -> str:
        return self._name(row.closed_by_id)

    def get_must_check(self, row) -> bool:
        return orders.must_be_checked(row, self.context["always_checked"])

    def get_mine(self, row) -> bool:
        return self.context["user_id"] in orders.workers(row)

    def get_working(self, row) -> bool:
        user_id = self.context["user_id"]
        return any(t.user_id == user_id and t.ended_at is None for t in row.times.all())

    def get_minutes(self, row) -> int:
        spent = sum(
            (t.ended_at - t.started_at).total_seconds() for t in row.times.all() if t.ended_at
        )
        return round(spent / 60)


class WorkOrderPage(serializers.Serializer):
    count = serializers.IntegerField()
    next = serializers.CharField(allow_null=True)
    previous = serializers.CharField(allow_null=True)
    results = WorkOrderRowSerializer(many=True)


class WorkOrderFilters(serializers.Serializer):
    status = serializers.ChoiceField(
        choices=[*WorkOrder.Status.choices, ("ouverts", "Ni clôturés ni annulés")], required=False
    )
    mine = serializers.BooleanField(required=False, default=False)
    equipment = serializers.UUIDField(required=False)
    search = serializers.CharField(required=False, allow_blank=True)


class WorkOrderText(serializers.Serializer):
    title = serializers.CharField(max_length=150)
    kind = serializers.ChoiceField(choices=WorkOrder.Kind.choices)
    priority = serializers.ChoiceField(choices=Priority.choices)
    description = serializers.CharField(max_length=2000, required=False, allow_blank=True)
    safety = serializers.CharField(max_length=2000, required=False, allow_blank=True)
    is_blocking = serializers.BooleanField(required=False, default=False)
    tasks = serializers.ListField(
        child=serializers.CharField(max_length=200), required=False, max_length=orders.MAX_TASKS
    )


class WorkOrderCreate(WorkOrderText):
    location_id = serializers.UUIDField(
        required=False, allow_null=True, help_text="Vide : là où est l'équipement"
    )
    equipment_id = serializers.UUIDField(required=False, allow_null=True)
    previous_id = serializers.UUIDField(
        required=False, allow_null=True, help_text="Ordre clos que celui-ci reprend"
    )


class WorkOrderEdit(WorkOrderText, MaintenanceVersionInput):
    pass


class WorkOrderPlanInput(MaintenanceVersionInput):
    assignee_kind = serializers.ChoiceField(
        choices=WorkOrder.Assignee.choices, required=False, allow_blank=True
    )
    user_id = serializers.UUIDField(required=False, allow_null=True)
    team_id = serializers.UUIDField(required=False, allow_null=True)
    provider_id = serializers.UUIDField(
        required=False, allow_null=True, help_text="Fournisseur des Achats ; sinon un nom"
    )
    provider_name = serializers.CharField(max_length=150, required=False, allow_blank=True)
    planned_on = serializers.DateField(required=False, allow_null=True)
    warranty_reason = serializers.CharField(max_length=300, required=False, allow_blank=True)


class WorkOrderPauseInput(serializers.Serializer):
    reason = serializers.ChoiceField(choices=WorkOrder.Wait.choices)
    note = serializers.CharField(max_length=300, required=False, allow_blank=True)
    resume_on = serializers.DateField(required=False, allow_null=True)


class WorkOrderFinishInput(serializers.Serializer):
    cause = serializers.CharField(max_length=2000, required=False, allow_blank=True)
    solution = serializers.CharField(max_length=2000, required=False, allow_blank=True)


class WorkOrderCheckInput(MaintenanceVersionInput):
    accepted = serializers.BooleanField()
    reason = serializers.CharField(max_length=300, required=False, allow_blank=True)


class WorkOrderCloseInput(MaintenanceVersionInput):
    to_capitalise = serializers.BooleanField(
        required=False, default=False, help_text="Grosse réparation à montrer au comptable"
    )


class WorkOrderTaskInput(serializers.Serializer):
    state = serializers.ChoiceField(choices=WorkOrderTask.State.choices)


class WorkTimeInput(serializers.Serializer):
    started_at = serializers.DateTimeField()
    ended_at = serializers.DateTimeField()
    user_id = serializers.UUIDField(
        required=False, allow_null=True, help_text="Vide : la personne elle-même"
    )
    note = serializers.CharField(max_length=200, required=False, allow_blank=True)


class WorkPhotoInput(MaintenanceFileInput):
    moment = serializers.ChoiceField(choices=["avant", "apres"])
    gesture_id = serializers.UUIDField(
        required=False, help_text="Donné par l'appareil : renvoyée, la photo ne compte qu'une fois"
    )
    at = serializers.DateTimeField(required=False)
    sent_at = serializers.DateTimeField(required=False)

    def validate(self, data):
        if len({name in data for name in ("gesture_id", "at", "sent_at")}) > 1:
            raise serializers.ValidationError("Le geste est incomplet.")
        return data


class WorkGestureInput(serializers.Serializer):
    gesture_id = serializers.UUIDField(help_text="Donné par l'appareil, le même à chaque envoi")
    kind = serializers.ChoiceField(choices=[k for k in Gesture.Kind.choices if k[0] != "photo"])
    at = serializers.DateTimeField(help_text="Heure du geste sur l'appareil")
    sent_at = serializers.DateTimeField(help_text="Heure de cet envoi sur l'appareil")
    pause = WorkOrderPauseInput(required=False)
    finish = WorkOrderFinishInput(required=False)
    task_id = serializers.UUIDField(required=False)
    state = serializers.ChoiceField(choices=WorkOrderTask.State.choices, required=False)

    def validate(self, data):
        kind = data["kind"]
        needed = {
            Gesture.Kind.PAUSE: ["pause"],
            Gesture.Kind.FINISH: ["finish"],
            Gesture.Kind.TASK: ["task_id", "state"],
        }.get(kind, [])
        missing = {name: ["Ce champ est obligatoire."] for name in needed if name not in data}
        if missing:
            raise serializers.ValidationError(missing)
        kept = {name: data[name] for name in ("gesture_id", "kind", "at", "sent_at")}
        if kind == Gesture.Kind.TASK:
            return {**kept, "task_id": data["task_id"], "state": data["state"]}
        return {**kept, **(data[needed[0]] if needed else {})}


class MyWorkSerializer(serializers.Serializer):
    today = serializers.DateField()
    orders = WorkOrderSerializer(many=True)


class OrderBase(MaintenanceView):
    def manager(self) -> bool:
        """Un responsable agit aussi pour un prestataire, qui n'a pas de compte."""
        return self.rights.has(PLAN, self.establishment_id)

    def context(self, rows, *more) -> dict:
        return {
            "paths": self.paths(),
            "names": names({row.assignee_id for row in rows} | set(more)),
            "today": common.today(self.establishment_id),
            "user_id": self.request.user.pk,
            "planner": self.manager(),
            "rooms": room_blocks.situation(
                self.establishment_id, {row.location for row in rows if row.location_id}
            ),
        }

    def lines(self, rows):
        rows = list(rows)
        return WorkOrderRowSerializer(rows, many=True, context=self.context(rows)).data

    def loaded(self, rows):
        return rows.select_related("equipment", "team", "location", "room_block")

    def sheets(self, rows) -> list:
        """Fiches complètes, avec leurs points, temps, photos et demandes."""
        rows = list(
            self.loaded(rows)
            .select_related("previous", "plan", "inspection")
            .prefetch_related(
                "reports",
                "requests__photos",
                "following",
                "team__members",
                Prefetch("times", WorkTime.objects.order_by("started_at")),
                Prefetch("tasks", WorkOrderTask.objects.order_by("position")),
                Prefetch("photos", Photo.objects.order_by("created_at")),
                Prefetch("parts", OrderPart.objects.order_by("created_at")),
                Prefetch("purchases", OrderPurchase.objects.order_by("created_at")),
            )
        )
        people = {
            person
            for row in rows
            for person in (
                row.finished_by_id,
                row.checked_by_id,
                row.closed_by_id,
                *(time.user_id for time in row.times.all()),
            )
        }
        context = self.context(rows, *people)
        context["always_checked"] = orders.always_checked(self.establishment_id)
        asked_for = [row for order in rows for row in order.purchases.all()]
        context["purchases"] = parts.statuses(self.establishment_id, asked_for)
        return WorkOrderSerializer(rows, many=True, context=context).data

    def shown(self, pk, status=200):
        found = self.sheets(orders.of_place(self.establishment_id).filter(pk=pk))
        if not found:
            raise NotFound
        return Response(found[0], status=status)


@headers
class WorkOrderListView(OrderBase):
    required = {"GET": VIEW, "POST": CREATE}

    @extend_schema(
        operation_id="maintenance_work_orders_list",
        parameters=[WorkOrderFilters, OpenApiParameter("page", int)],
        responses=WorkOrderPage,
    )
    def get(self, request):
        data = asked(WorkOrderFilters, request)
        rows = orders.of_place(self.establishment_id)
        if data["mine"]:
            rows = orders.mine(rows, request.user.pk)
        if data.get("status") == "ouverts":
            rows = rows.exclude(status__in=WorkOrder.ENDED)
        elif data.get("status"):
            rows = rows.filter(status=data["status"])
        if data.get("equipment"):
            rows = rows.filter(equipment_id=data["equipment"])
        if query := common.text(data.get("search")):
            rows = rows.filter(
                Q(number__icontains=query)
                | Q(title__icontains=query)
                | Q(location__name__icontains=query)
                | Q(equipment__name__icontains=query)
            )
        return self.paged(request, orders.ordered(self.loaded(rows)), self.lines)

    @extend_schema(request=WorkOrderCreate, responses={201: WorkOrderSerializer})
    def post(self, request):
        order = orders.create(self.establishment_id, **valid(WorkOrderCreate, request))
        return self.shown(order.pk, 201)


@headers
class WorkOrderView(OrderBase):
    required = {"GET": VIEW, "PUT": CREATE}

    @extend_schema(responses=WorkOrderSerializer)
    def get(self, request, pk):
        return self.shown(pk)

    @extend_schema(request=WorkOrderEdit, responses=WorkOrderSerializer)
    def put(self, request, pk):
        self.here(WorkOrder, pk)
        data = valid(WorkOrderEdit, request)
        orders.update(pk, expected_version=data.pop("version"), **data)
        return self.shown(pk)


class OrderAction(OrderBase):
    """Geste sur un ordre de cet établissement ; `worked` : un geste de l'exécutant."""

    def done(self, pk, act, serializer_class=None, *, worked=False, status=200):
        self.here(WorkOrder, pk)
        data = valid(serializer_class, self.request) if serializer_class else {}
        if "version" in data:
            data["expected_version"] = data.pop("version")
        if worked:
            data["manager"] = self.manager()
        act(pk, **data)
        return self.shown(pk, status)


@headers
class WorkOrderPlanView(OrderAction):
    required = {"POST": PLAN}

    @extend_schema(request=WorkOrderPlanInput, responses=WorkOrderSerializer)
    def post(self, request, pk):
        return self.done(pk, orders.plan, WorkOrderPlanInput)


@headers
class WorkOrderStartView(OrderAction):
    required = {"POST": EXECUTE}

    @extend_schema(request=None, responses=WorkOrderSerializer)
    def post(self, request, pk):
        return self.done(pk, orders.start, worked=True)


@headers
class WorkOrderPauseView(OrderAction):
    required = {"POST": EXECUTE}

    @extend_schema(request=WorkOrderPauseInput, responses=WorkOrderSerializer)
    def post(self, request, pk):
        return self.done(pk, orders.pause, WorkOrderPauseInput, worked=True)


@headers
class WorkOrderFinishView(OrderAction):
    required = {"POST": EXECUTE}

    @extend_schema(request=WorkOrderFinishInput, responses=WorkOrderSerializer)
    def post(self, request, pk):
        return self.done(pk, orders.finish, WorkOrderFinishInput, worked=True)


@headers
class WorkOrderCheckView(OrderAction):
    required = {"POST": CHECK}

    @extend_schema(request=WorkOrderCheckInput, responses=WorkOrderSerializer)
    def post(self, request, pk):
        return self.done(pk, orders.check, WorkOrderCheckInput)


@headers
class WorkOrderCloseView(OrderAction):
    required = {"POST": CLOSE}

    @extend_schema(request=WorkOrderCloseInput, responses=WorkOrderSerializer)
    def post(self, request, pk):
        return self.done(pk, orders.close, WorkOrderCloseInput)


@headers
class WorkOrderCancelView(OrderAction):
    required = {"POST": PLAN}

    @extend_schema(request=RequestReasonInput, responses=WorkOrderSerializer)
    def post(self, request, pk):
        return self.done(pk, orders.cancel, RequestReasonInput)


class OrderRoomBlockInput(serializers.Serializer):
    start_date = serializers.DateField(
        required=False, allow_null=True, help_text="Vide : aujourd'hui"
    )
    end_date = serializers.DateField(
        required=False, allow_null=True, help_text="Retour à la vente ; vide : fin inconnue"
    )


@headers
class WorkOrderBlockRoomView(OrderAction):
    """Demande à l'hébergement de retirer la chambre de la vente, ou change les dates (4.6)."""

    required = {"POST": BLOCK_ROOM, "DELETE": BLOCK_ROOM}

    @extend_schema(request=OrderRoomBlockInput, responses=WorkOrderSerializer)
    def post(self, request, pk):
        return self.done(pk, room_blocks.ask, OrderRoomBlockInput)

    @extend_schema(responses=WorkOrderSerializer)
    def delete(self, request, pk):
        return self.done(pk, room_blocks.withdraw)


@headers
class WorkOrderTaskView(OrderBase):
    required = {"PUT": EXECUTE}

    @extend_schema(request=WorkOrderTaskInput, responses=WorkOrderSerializer)
    def put(self, request, pk, task_id):
        self.here(WorkOrder, pk)
        state = valid(WorkOrderTaskInput, request)["state"]
        orders.set_task(pk, task_id, state, manager=self.manager())
        return self.shown(pk)


@headers
class WorkOrderTimeListView(OrderAction):
    required = {"POST": EXECUTE}

    @extend_schema(request=WorkTimeInput, responses={201: WorkOrderSerializer})
    def post(self, request, pk):
        return self.done(pk, orders.add_time, WorkTimeInput, worked=True, status=201)


@headers
class WorkOrderTimeView(OrderBase):
    required = {"DELETE": EXECUTE}

    @extend_schema(responses=WorkOrderSerializer)
    def delete(self, request, pk, time_id):
        self.here(WorkOrder, pk)
        orders.remove_time(pk, time_id, manager=self.manager())
        return self.shown(pk)


@headers
class WorkOrderPhotoView(OrderBase):
    required = {"POST": EXECUTE}
    parser_classes = [MultiPartParser]

    @extend_schema(
        request={"multipart/form-data": WorkPhotoInput}, responses={201: WorkOrderSerializer}
    )
    def post(self, request, pk):
        self.here(WorkOrder, pk)
        data = valid(WorkPhotoInput, request)
        del data["file"]
        data |= {"content": MaintenanceFileInput.content(request), "manager": self.manager()}
        if "gesture_id" in data:
            gestures.receive(pk, kind=Gesture.Kind.PHOTO, **data)
        else:
            orders.add_photo(pk, **data)
        return self.shown(pk, 201)


# Téléphone du technicien.


@headers
class WorkOrderGestureView(OrderAction):
    """Un geste, avec l'heure de l'appareil ; renvoyé, il ne compte qu'une fois."""

    required = {"POST": EXECUTE}

    @extend_schema(request=WorkGestureInput, responses=WorkOrderSerializer)
    def post(self, request, pk):
        return self.done(pk, gestures.receive, WorkGestureInput, worked=True)


@headers
class MyWorkView(OrderBase):
    """E182 : tout ce qu'il faut pour travailler sans réseau, en une lecture."""

    required = {"GET": EXECUTE}

    @extend_schema(responses=MyWorkSerializer)
    def get(self, request):
        place = self.establishment_id
        rows = orders.of_place(place)
        live = Q(pk__in=orders.mine(rows, request.user.pk).filter(status__in=WorkOrder.LIVE))
        recent = Q(
            finished_by=request.user.pk,
            finished_at__gte=timezone.now() - datetime.timedelta(hours=12),
        )
        found = orders.ordered(rows.filter(live | recent))
        return Response({"today": common.today(place), "orders": self.sheets(found)})


# Planning et tableau technique.


class PlanningFilters(serializers.Serializer):
    start = serializers.DateField()
    end = serializers.DateField()

    def validate(self, data):
        if not 0 <= (data["end"] - data["start"]).days <= 31:
            raise serializers.ValidationError("Le planning couvre 31 jours au plus.")
        return data


class TechnicalPlanningSerializer(serializers.Serializer):
    technicians = MaintenancePersonSerializer(many=True)
    teams = MaintenanceTeamSerializer(many=True)
    suppliers = MaintenancePersonSerializer(many=True)
    planned = WorkOrderRowSerializer(many=True, help_text="Ordres de la période")
    waiting = WorkOrderRowSerializer(
        many=True, help_text="Ordres ouverts sans date ou sans exécutant"
    )


@headers
class PlanningView(OrderBase):
    required = {"GET": PLAN}

    @extend_schema(parameters=[PlanningFilters], responses=TechnicalPlanningSerializer)
    def get(self, request):
        data = asked(PlanningFilters, request)
        rows = self.loaded(orders.of_place(self.establishment_id))
        live = rows.filter(status__in=WorkOrder.LIVE)
        teams = Team.objects.filter(establishment_id=self.establishment_id, status="actif")
        body = {
            "technicians": technicians(self.establishment_id),
            "teams": team_rows(teams),
            "suppliers": equipment.suppliers(self.establishment_id),
        }
        planned = rows.exclude(status=WorkOrder.Status.CANCELLED).filter(
            planned_on__range=(data["start"], data["end"])
        )
        shown = TechnicalPlanningSerializer({**body, "planned": [], "waiting": []}).data
        shown["planned"] = self.lines(orders.ordered(planned.exclude(assignee_kind="")))
        left = live.filter(Q(planned_on=None) | Q(assignee_kind=""))
        shown["waiting"] = self.lines(orders.ordered(left)[:200])
        return Response(shown)


class DeadlineSerializer(serializers.Serializer):
    kind = serializers.ChoiceField(choices=DeadlineWarning.Kind.choices)
    id = serializers.UUIDField()
    name = serializers.CharField()
    due_on = serializers.DateField()
    days = serializers.IntegerField(help_text="Négatif : la date est passée")


class TechnicalBoardSerializer(serializers.Serializer):
    overdue_inspections = DeadlineSerializer(
        many=True, help_text="Contrôles obligatoires dépassés, jusqu'au dépôt de leur rapport"
    )
    deadlines = DeadlineSerializer(
        many=True, help_text="Contrats, contrôles et garanties ; vide sans le droit de les voir"
    )
    new_requests = serializers.IntegerField()
    late_requests = serializers.IntegerField()
    late_orders = serializers.IntegerField()
    blocked_places = serializers.IntegerField()
    to_check = serializers.IntegerField()
    broken_equipment = serializers.IntegerField()
    requests = MaintenanceRequestRowSerializer(
        many=True, help_text="À prendre en charge, urgentes d'abord"
    )
    orders = WorkOrderRowSerializer(many=True, help_text="En retard, bloquants ou urgents")
    checks = WorkOrderRowSerializer(many=True, help_text="Terminés, à contrôler ou à clôturer")
    rooms = WorkOrderRowSerializer(many=True, help_text="Chambres bloquées ou à bloquer")
    working = serializers.ListField(
        child=serializers.CharField(), help_text="Personnes au travail en ce moment"
    )


@headers
class BoardView(OrderBase):
    required = {"GET": VIEW}
    LIMIT = 10

    @extend_schema(responses=TechnicalBoardSerializer)
    def get(self, request):
        place = self.establishment_id
        today = common.today(place)
        fresh = requests.of_place(place).filter(status=Request.Status.NEW)
        rows = self.loaded(orders.of_place(place))
        live = rows.filter(status__in=WorkOrder.LIVE)
        late = orders.late(live, today)
        done = rows.filter(status=WorkOrder.Status.DONE)
        # Le lieu reste indisponible jusqu'à la clôture, travail terminé compris.
        blocking = rows.filter(
            status__in=(*WorkOrder.LIVE, WorkOrder.Status.DONE), is_blocking=True
        )
        pressing = live.filter(
            Q(pk__in=late.values("pk")) | Q(is_blocking=True) | Q(priority=Priority.URGENT)
        )
        busy = WorkTime.objects.filter(order__establishment_id=place, ended_at=None)
        listed = RequestBase()
        listed.request, listed.rights = request, self.rights
        listed.establishment_id = place
        broken = equipment.of_place(place).filter(status=Equipment.Status.BROKEN)
        due = deadlines.upcoming(place, today)
        overdue = [d for d in due if d["kind"] == DeadlineWarning.Kind.INSPECTION and d["days"] < 0]
        coming = [d for d in due if d not in overdue]
        allowed = self.rights.has(deadlines.READS, place)
        return Response(
            {
                "overdue_inspections": DeadlineSerializer(overdue, many=True).data,
                "deadlines": DeadlineSerializer(coming if allowed else [], many=True).data,
                "new_requests": fresh.count(),
                "late_requests": requests.late(fresh).count(),
                "late_orders": late.count(),
                "blocked_places": blocking.values("location").distinct().count(),
                "to_check": done.count(),
                "broken_equipment": broken.count(),
                "requests": listed.lines(
                    orders.ordered(listed.loaded(fresh), date="due_at")[: self.LIMIT]
                ),
                "orders": self.lines(orders.ordered(pressing)[: self.LIMIT]),
                "checks": self.lines(orders.ordered(done)[: self.LIMIT]),
                "rooms": self.lines(
                    rows.filter(
                        room_block__status__in=(*RoomBlock.WAITING, RoomBlock.Status.BLOCKED)
                    ).order_by("room_block__asked_at")[: self.LIMIT]
                ),
                "working": sorted(names(busy.values_list("user_id", flat=True)).values()),
            }
        )
