"""Parc de chambres : /api/v1/pms/… (spécifications du PMS, 14.1 ; lot P-L1)."""

from django.db.models import Count, Q
from drf_spectacular.utils import OpenApiParameter, extend_schema, extend_schema_field
from rest_framework import serializers
from rest_framework.response import Response

from apps.core.tenant import ESTABLISHMENT_HEADER, HEADER, TenantAPIView

from .models import Amenity, Room, RoomBlock, RoomType
from .services import rooms

headers = extend_schema(
    parameters=[
        OpenApiParameter(HEADER, str, OpenApiParameter.HEADER, required=True),
        OpenApiParameter(ESTABLISHMENT_HEADER, str, OpenApiParameter.HEADER, required=True),
    ]
)


def valid(serializer_class, request, **options):
    serializer = serializer_class(data=request.data, **options)
    serializer.is_valid(raise_exception=True)
    return dict(serializer.validated_data)


class PmsView(TenantAPIView):
    module = "pms"


class Bed(serializers.Serializer):
    count = serializers.IntegerField(min_value=1, max_value=10)
    size = serializers.CharField(max_length=30)


class AmenitySerializer(serializers.ModelSerializer):
    class Meta:
        model = Amenity
        fields = ["id", "code", "name"]


class AmenityInput(serializers.Serializer):
    code = serializers.RegexField(r"^[A-Za-z0-9_-]{1,30}$")
    name = serializers.CharField(max_length=100)


class RoomTypeSerializer(serializers.ModelSerializer):
    beds = Bed(many=True)
    amenities = serializers.ListField(child=serializers.CharField())
    translations = serializers.DictField(child=serializers.CharField())
    sellable = serializers.SerializerMethodField()

    class Meta:
        model = RoomType
        fields = [
            "id",
            "code",
            "name",
            "translations",
            "max_adults",
            "max_children",
            "max_occupancy",
            "beds",
            "amenities",
            "description",
            "display_order",
            "status",
            "sellable",
            "version",
        ]

    def get_sellable(self, room_type) -> int:
        count = getattr(room_type, "active_rooms", None)
        return rooms.sellable(room_type) if count is None else count


class RoomTypeInput(serializers.Serializer):
    code = serializers.RegexField(r"^[A-Za-z0-9_-]{1,20}$")
    name = serializers.CharField(max_length=100)
    translations = serializers.DictField(
        child=serializers.CharField(max_length=100), required=False
    )
    max_adults = serializers.IntegerField(min_value=1, max_value=20)
    max_children = serializers.IntegerField(min_value=0, max_value=20, required=False, default=0)
    max_occupancy = serializers.IntegerField(min_value=1, max_value=40, required=False)
    beds = Bed(many=True, required=False)
    amenities = serializers.ListField(child=serializers.CharField(max_length=30), required=False)
    description = serializers.CharField(required=False, allow_blank=True)
    display_order = serializers.IntegerField(min_value=0, required=False, default=0)


class RoomTypeEdit(serializers.Serializer):
    version = serializers.IntegerField()
    name = serializers.CharField(max_length=100, required=False)
    translations = serializers.DictField(
        child=serializers.CharField(max_length=100), required=False
    )
    max_adults = serializers.IntegerField(min_value=1, max_value=20, required=False)
    max_children = serializers.IntegerField(min_value=0, max_value=20, required=False)
    max_occupancy = serializers.IntegerField(min_value=1, max_value=40, required=False)
    beds = Bed(many=True, required=False)
    amenities = serializers.ListField(child=serializers.CharField(max_length=30), required=False)
    description = serializers.CharField(required=False, allow_blank=True)
    display_order = serializers.IntegerField(min_value=0, required=False)


class BlockSerializer(serializers.ModelSerializer):
    held_by = serializers.SerializerMethodField(help_text="Ordres de travail qui la retiennent")

    class Meta:
        model = RoomBlock
        fields = ["id", "reason", "start_date", "end_date", "released_at", "held_by"]

    @extend_schema_field(serializers.ListField(child=serializers.CharField()))
    def get_held_by(self, blocked) -> list[str]:
        return [hold.reason for hold in blocked.holds.all() if hold.module]


class RoomRowSerializer(serializers.ModelSerializer):
    room_type_code = serializers.CharField(source="room_type.code")
    room_type_name = serializers.CharField(source="room_type.name")
    out_of_service = serializers.SerializerMethodField()

    class Meta:
        model = Room
        fields = [
            "id",
            "number",
            "room_type_id",
            "room_type_code",
            "room_type_name",
            "floor",
            "building",
            "status",
            "cleanliness",
            "out_of_service",
        ]

    def get_out_of_service(self, room) -> bool:
        day = self.context.get("today")
        return day is not None and rooms.blocked_on(room, day) is not None


class ConnectedSerializer(serializers.ModelSerializer):
    class Meta:
        model = Room
        fields = ["id", "number"]


class TypePeriodSerializer(serializers.Serializer):
    room_type_code = serializers.CharField()
    valid_from = serializers.DateField()
    valid_to = serializers.DateField(allow_null=True)
    reason = serializers.CharField()


class RoomSerializer(RoomRowSerializer):
    amenities_added = serializers.ListField(child=serializers.CharField())
    amenities_removed = serializers.ListField(child=serializers.CharField())
    connected = serializers.SerializerMethodField()
    blocks = serializers.SerializerMethodField()
    type_history = serializers.SerializerMethodField()

    class Meta(RoomRowSerializer.Meta):
        fields = [
            *RoomRowSerializer.Meta.fields,
            "amenities_added",
            "amenities_removed",
            "notes",
            "version",
            "connected",
            "blocks",
            "type_history",
        ]

    @extend_schema_field(ConnectedSerializer(many=True))
    def get_connected(self, room):
        return ConnectedSerializer(rooms.connected(room), many=True).data

    @extend_schema_field(BlockSerializer(many=True))
    def get_blocks(self, room):
        return BlockSerializer(
            room.blocks.prefetch_related("holds").order_by("-start_date")[:20], many=True
        ).data

    @extend_schema_field(TypePeriodSerializer(many=True))
    def get_type_history(self, room):
        return [
            {
                "room_type_code": period.room_type.code,
                "valid_from": period.valid_from,
                "valid_to": period.valid_to,
                "reason": period.reason,
            }
            for period in room.type_periods.select_related("room_type").order_by("valid_from")
        ]


class RoomInput(serializers.Serializer):
    number = serializers.CharField(max_length=20)
    room_type_id = serializers.UUIDField()
    floor = serializers.CharField(max_length=20, required=False, allow_blank=True)
    building = serializers.CharField(max_length=50, required=False, allow_blank=True)
    amenities_added = serializers.ListField(
        child=serializers.CharField(max_length=30), required=False
    )
    amenities_removed = serializers.ListField(
        child=serializers.CharField(max_length=30), required=False
    )
    notes = serializers.CharField(required=False, allow_blank=True)


class RoomEdit(serializers.Serializer):
    version = serializers.IntegerField()
    number = serializers.CharField(max_length=20, required=False)
    floor = serializers.CharField(max_length=20, required=False, allow_blank=True)
    building = serializers.CharField(max_length=50, required=False, allow_blank=True)
    amenities_added = serializers.ListField(
        child=serializers.CharField(max_length=30), required=False
    )
    amenities_removed = serializers.ListField(
        child=serializers.CharField(max_length=30), required=False
    )
    notes = serializers.CharField(required=False, allow_blank=True)


class ChangeTypeInput(serializers.Serializer):
    room_type_id = serializers.UUIDField()
    effective_from = serializers.DateField()
    reason = serializers.CharField(max_length=200, required=False, allow_blank=True)


class ConnectInput(serializers.Serializer):
    other_id = serializers.UUIDField()


class BlockInput(serializers.Serializer):
    reason = serializers.CharField(max_length=200)
    start_date = serializers.DateField()
    end_date = serializers.DateField(required=False, allow_null=True)


class BlockPeriodInput(serializers.Serializer):
    end_date = serializers.DateField(allow_null=True, help_text="Exclue ; vide : fin inconnue")


def room_types(view):
    return RoomType.objects.filter(establishment_id=view.establishment_id)


def room_rows(view):
    return Room.objects.filter(establishment_id=view.establishment_id).select_related("room_type")


@headers
class AmenityListView(PmsView):
    required = {"GET": "room.view", "POST": "room.edit"}

    @extend_schema(responses=AmenitySerializer(many=True))
    def get(self, request):
        return Response(AmenitySerializer(Amenity.objects.order_by("name"), many=True).data)

    @extend_schema(request=AmenityInput, responses={201: AmenitySerializer})
    def post(self, request):
        amenity = rooms.add_amenity(**valid(AmenityInput, request))
        return Response(AmenitySerializer(amenity).data, status=201)


@headers
class RoomTypeListView(PmsView):
    required = {"GET": "room.view", "POST": "room.create"}

    @extend_schema(
        parameters=[OpenApiParameter("archived", bool)], responses=RoomTypeSerializer(many=True)
    )
    def get(self, request):
        rows = room_types(self).annotate(
            active_rooms=Count("rooms", filter=Q(rooms__status=Room.Status.ACTIVE))
        )
        if request.query_params.get("archived") not in ("1", "true"):
            rows = rows.filter(status=RoomType.Status.ACTIVE)
        return Response(RoomTypeSerializer(rows.order_by("display_order", "code"), many=True).data)

    @extend_schema(request=RoomTypeInput, responses={201: RoomTypeSerializer})
    def post(self, request):
        data = valid(RoomTypeInput, request)
        data["beds"] = [dict(b) for b in data.get("beds", [])]
        room_type = rooms.create_type(establishment_id=self.establishment_id, **data)
        return Response(RoomTypeSerializer(room_type).data, status=201)


@headers
class RoomTypeDetailView(PmsView):
    required = {"GET": "room.view", "PATCH": "room.edit"}

    @extend_schema(responses=RoomTypeSerializer)
    def get(self, request, pk):
        return Response(RoomTypeSerializer(room_types(self).get(pk=pk)).data)

    @extend_schema(request=RoomTypeEdit, responses=RoomTypeSerializer)
    def patch(self, request, pk):
        room_types(self).get(pk=pk)
        data = valid(RoomTypeEdit, request, partial=True)
        version = data.pop("version", -1)
        if "beds" in data:
            data["beds"] = [dict(b) for b in data["beds"]]
        room_type = rooms.update_type(pk, expected_version=version, **data)
        return Response(RoomTypeSerializer(room_type).data)


class _TypeStatusView(PmsView):
    required = {"POST": "room.edit"}
    archived: bool

    @extend_schema(request=None, responses=RoomTypeSerializer)
    def post(self, request, pk):
        room_types(self).get(pk=pk)
        return Response(RoomTypeSerializer(rooms.set_type_archived(pk, self.archived)).data)


@headers
class ArchiveRoomTypeView(_TypeStatusView):
    archived = True


@headers
class ReactivateRoomTypeView(_TypeStatusView):
    archived = False


@headers
class RoomListView(PmsView):
    """Chambres regroupées par bâtiment puis étage (section 3.4)."""

    required = {"GET": "room.view", "POST": "room.create"}

    @extend_schema(
        parameters=[
            OpenApiParameter("type", str),
            OpenApiParameter("building", str),
            OpenApiParameter("floor", str),
            OpenApiParameter("archived", bool),
        ],
        responses=RoomRowSerializer(many=True),
    )
    def get(self, request):
        rooms.sync_current_types(self.establishment_id)
        params = request.query_params
        rows = room_rows(self)
        if params.get("archived") not in ("1", "true"):
            rows = rows.filter(status=Room.Status.ACTIVE)
        for name, lookup in (
            ("type", "room_type_id"),
            ("building", "building"),
            ("floor", "floor"),
        ):
            if params.get(name):
                rows = rows.filter(**{lookup: params[name]})
        context = {"today": rooms.today(self.establishment_id)}
        rows = rows.prefetch_related("blocks").order_by("building", "floor", "number")
        return Response(RoomRowSerializer(rows, many=True, context=context).data)

    @extend_schema(request=RoomInput, responses={201: RoomSerializer})
    def post(self, request):
        room = rooms.create_room(
            establishment_id=self.establishment_id, **valid(RoomInput, request)
        )
        return Response(self.detail(room.pk), status=201)

    def detail(self, pk):
        context = {"today": rooms.today(self.establishment_id)}
        return RoomSerializer(room_rows(self).get(pk=pk), context=context).data


@headers
class RoomDetailView(PmsView):
    required = {"GET": "room.view", "PATCH": "room.edit"}

    def detail(self, pk):
        context = {"today": rooms.today(self.establishment_id)}
        return RoomSerializer(room_rows(self).get(pk=pk), context=context).data

    @extend_schema(responses=RoomSerializer)
    def get(self, request, pk):
        return Response(self.detail(pk))

    @extend_schema(request=RoomEdit, responses=RoomSerializer)
    def patch(self, request, pk):
        room_rows(self).get(pk=pk)
        data = valid(RoomEdit, request, partial=True)
        rooms.update_room(pk, expected_version=data.pop("version", -1), **data)
        return Response(self.detail(pk))


class _RoomAction(PmsView):
    def detail(self, pk):
        context = {"today": rooms.today(self.establishment_id)}
        return RoomSerializer(room_rows(self).get(pk=pk), context=context).data


class _RoomStatusView(_RoomAction):
    required = {"POST": "room.edit"}
    archived: bool

    @extend_schema(request=None, responses=RoomSerializer)
    def post(self, request, pk):
        room_rows(self).get(pk=pk)
        rooms.set_room_archived(pk, self.archived)
        return Response(self.detail(pk))


@headers
class ArchiveRoomView(_RoomStatusView):
    archived = True


@headers
class ReactivateRoomView(_RoomStatusView):
    archived = False


@headers
class ChangeRoomTypeView(_RoomAction):
    required = {"POST": "room.edit"}

    @extend_schema(request=ChangeTypeInput, responses=RoomSerializer)
    def post(self, request, pk):
        room_rows(self).get(pk=pk)
        rooms.change_type(pk, **valid(ChangeTypeInput, request))
        return Response(self.detail(pk))


@headers
class ConnectRoomView(_RoomAction):
    required = {"POST": "room.edit"}

    @extend_schema(request=ConnectInput, responses=RoomSerializer)
    def post(self, request, pk):
        room_rows(self).get(pk=pk)
        other = valid(ConnectInput, request)["other_id"]
        room_rows(self).get(pk=other)
        rooms.connect(pk, other)
        return Response(self.detail(pk))


@headers
class DisconnectRoomView(_RoomAction):
    required = {"POST": "room.edit"}

    @extend_schema(request=ConnectInput, responses=RoomSerializer)
    def post(self, request, pk):
        room_rows(self).get(pk=pk)
        other = valid(ConnectInput, request)["other_id"]
        room_rows(self).get(pk=other)
        rooms.disconnect(pk, other)
        return Response(self.detail(pk))


@headers
class BlockRoomView(_RoomAction):
    """E63 Mise hors service (pms.chambre.bloquer)."""

    required = {"POST": "room.block"}

    @extend_schema(request=BlockInput, responses={201: RoomSerializer})
    def post(self, request, pk):
        room_rows(self).get(pk=pk)
        rooms.block(pk, **valid(BlockInput, request))
        return Response(self.detail(pk), status=201)


@headers
class BlockPeriodView(_RoomAction):
    """Prolonge ou raccourcit une mise hors service ; les réservations sont contrôlées."""

    required = {"PUT": "room.block"}

    @extend_schema(request=BlockPeriodInput, responses=RoomSerializer)
    def put(self, request, pk):
        RoomBlock.objects.get(pk=pk, room__establishment_id=self.establishment_id)
        room = rooms.extend(pk, **valid(BlockPeriodInput, request))
        return Response(self.detail(room.pk))


@headers
class ReleaseBlockView(_RoomAction):
    required = {"POST": "room.block"}

    @extend_schema(request=None, responses=RoomSerializer)
    def post(self, request, pk):
        blocked = RoomBlock.objects.get(pk=pk, room__establishment_id=self.establishment_id)
        room = rooms.release(blocked.pk, user_id=request.user.pk)
        return Response(self.detail(room.pk))
