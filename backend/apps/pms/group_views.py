"""Groupes et liste d'attente : /api/v1/pms/… (sections 6.8 et 6.9 ; lot P-L9)."""

from drf_spectacular.utils import OpenApiParameter, extend_schema, extend_schema_field
from rest_framework import serializers
from rest_framework.exceptions import PermissionDenied
from rest_framework.response import Response

from .models import ReservationGroup, WaitlistEntry
from .reservation_views import (
    KEY_HEADER,
    ReservationRowSerializer,
    ReservationSerializer,
    scoped,
    text,
)
from .services import groups, waitlist
from .views import PmsView, headers, valid


class ReservationGroupRowSerializer(serializers.ModelSerializer):
    leader_id = serializers.UUIDField()
    leader_name = serializers.CharField(source="leader.display_name")
    rooms = serializers.SerializerMethodField()
    arrival = serializers.SerializerMethodField()
    departure = serializers.SerializerMethodField()

    class Meta:
        model = ReservationGroup
        fields = [
            "id",
            "number",
            "name",
            "leader_id",
            "leader_name",
            "billing",
            "rooms",
            "arrival",
            "departure",
        ]

    def _active(self, group):
        return [r for r in group.reservations.all() if r.status not in ("annulee", "non_presentee")]

    def get_rooms(self, group) -> int:
        return len(self._active(group))

    @extend_schema_field(serializers.DateField(allow_null=True))
    def get_arrival(self, group):
        return min((r.arrival for r in group.reservations.all()), default=None)

    @extend_schema_field(serializers.DateField(allow_null=True))
    def get_departure(self, group):
        return max((r.departure for r in group.reservations.all()), default=None)


class ReservationGroupSerializer(ReservationGroupRowSerializer):
    total = serializers.SerializerMethodField()
    currency = serializers.SerializerMethodField()
    reservations = serializers.SerializerMethodField()

    class Meta(ReservationGroupRowSerializer.Meta):
        fields = [
            *ReservationGroupRowSerializer.Meta.fields,
            "notes",
            "release_on",
            "total",
            "currency",
            "reservations",
        ]

    def get_currency(self, group) -> str:
        first = group.reservations.first()
        return first.currency if first else ""

    def get_total(self, group) -> str:
        rows = self._active(group)
        return text(sum(r.total for r in rows), rows[0].currency) if rows else "0.00"

    @extend_schema_field(ReservationRowSerializer(many=True))
    def get_reservations(self, group):
        rows = group.reservations.select_related(
            "customer", "room_type", "room", "plan", "source"
        ).order_by("number")
        return ReservationRowSerializer(rows, many=True).data


class GroupLineInput(serializers.Serializer):
    room_type_id = serializers.UUIDField()
    plan_id = serializers.UUIDField()
    rooms = serializers.IntegerField(min_value=1, max_value=groups.MAX_ROOMS)
    adults = serializers.IntegerField(min_value=1, max_value=20)
    children_ages = serializers.ListField(
        child=serializers.IntegerField(min_value=0, max_value=17), required=False
    )


class GroupInput(serializers.Serializer):
    name = serializers.CharField(max_length=150)
    leader_id = serializers.UUIDField()
    billing = serializers.ChoiceField(choices=ReservationGroup.Billing.choices)
    source_id = serializers.UUIDField()
    agent_id = serializers.UUIDField(required=False, allow_null=True)
    external_reference = serializers.CharField(max_length=100, required=False, allow_blank=True)
    arrival = serializers.DateField()
    departure = serializers.DateField()
    lines = GroupLineInput(many=True, allow_empty=False)
    option_expires_at = serializers.DateTimeField(required=False, allow_null=True)
    notes = serializers.CharField(required=False, allow_blank=True)
    override_reason = serializers.CharField(max_length=200, required=False, allow_blank=True)
    accept_over_limit = serializers.BooleanField(required=False, default=False)


class AddRoomsInput(serializers.Serializer):
    arrival = serializers.DateField()
    departure = serializers.DateField()
    lines = GroupLineInput(many=True, allow_empty=False)
    override_reason = serializers.CharField(max_length=200, required=False, allow_blank=True)
    accept_over_limit = serializers.BooleanField(required=False, default=False)


class AcceptOverLimitInput(serializers.Serializer):
    override_reason = serializers.CharField(max_length=200, required=False, allow_blank=True)
    accept_over_limit = serializers.BooleanField(required=False, default=False)


class AttachInput(AcceptOverLimitInput):
    reservation_id = serializers.UUIDField()


class DetachInput(AcceptOverLimitInput):
    reservation_ids = serializers.ListField(child=serializers.UUIDField(), allow_empty=False)


class RoomingEntryInput(serializers.Serializer):
    reservation_id = serializers.UUIDField()
    customer_id = serializers.UUIDField(required=False, allow_null=True)
    first_name = serializers.CharField(max_length=150, required=False, allow_blank=True)
    last_name = serializers.CharField(max_length=150, required=False, allow_blank=True)


class RoomingInput(serializers.Serializer):
    entries = RoomingEntryInput(many=True, allow_empty=False)


class CancelRoomsInput(serializers.Serializer):
    reservation_ids = serializers.ListField(child=serializers.UUIDField(), allow_empty=False)
    reason = serializers.CharField(max_length=200, required=False, allow_blank=True)
    waive = serializers.BooleanField(required=False, default=False)


class BatchItemInput(serializers.Serializer):
    reservation_id = serializers.UUIDField()
    room_id = serializers.UUIDField(required=False, allow_null=True)


class BatchCheckInInput(serializers.Serializer):
    items = BatchItemInput(many=True, allow_empty=False)
    accept_over_limit = serializers.BooleanField(required=False, default=False)
    credit_reason = serializers.CharField(max_length=200, required=False, allow_blank=True)


class BatchResultSerializer(serializers.Serializer):
    reservation_id = serializers.UUIDField()
    number = serializers.CharField()
    done = serializers.BooleanField()
    room = serializers.CharField()
    code = serializers.CharField()
    message = serializers.CharField()


class WaitlistSerializer(serializers.ModelSerializer):
    customer_id = serializers.UUIDField()
    customer_name = serializers.CharField(source="customer.display_name")
    room_type_id = serializers.UUIDField()
    room_type_code = serializers.CharField(source="room_type.code")
    reservation_id = serializers.UUIDField(allow_null=True)
    children_ages = serializers.ListField(child=serializers.IntegerField())
    free = serializers.SerializerMethodField()

    class Meta:
        model = WaitlistEntry
        fields = [
            "id",
            "customer_id",
            "customer_name",
            "room_type_id",
            "room_type_code",
            "arrival",
            "departure",
            "adults",
            "children_ages",
            "notes",
            "status",
            "reservation_id",
            "created_at",
            "free",
        ]

    def get_free(self, entry) -> int:
        return waitlist.free(entry) if entry.status == WaitlistEntry.Status.WAITING else 0


class WaitlistInput(serializers.Serializer):
    customer_id = serializers.UUIDField()
    room_type_id = serializers.UUIDField()
    arrival = serializers.DateField()
    departure = serializers.DateField()
    adults = serializers.IntegerField(min_value=1, max_value=20)
    children_ages = serializers.ListField(
        child=serializers.IntegerField(min_value=0, max_value=17), required=False
    )
    notes = serializers.CharField(max_length=300, required=False, allow_blank=True)


class ConvertInput(serializers.Serializer):
    plan_id = serializers.UUIDField()
    source_id = serializers.UUIDField()
    agent_id = serializers.UUIDField(required=False, allow_null=True)
    external_reference = serializers.CharField(max_length=100, required=False, allow_blank=True)
    override_reason = serializers.CharField(max_length=200, required=False, allow_blank=True)
    accept_over_limit = serializers.BooleanField(required=False, default=False)


def _groups(view):
    return (
        ReservationGroup.objects.filter(establishment_id=view.establishment_id)
        .select_related("leader")
        .prefetch_related("reservations")
    )


def _body(view, pk):
    return Response(ReservationGroupSerializer(_groups(view).get(pk=pk)).data)


def _overrides(view) -> dict:
    return {
        "may_override": view.rights.has("reservation.override", view.establishment_id),
        "may_overbook": view.rights.has("reservation.overbook", view.establishment_id),
        "may_exceed": view.rights.has("credit.override", view.establishment_id),
    }


@headers
class GroupListView(PmsView):
    """E69 : groupes ; la création réserve toutes les chambres, ou aucune."""

    required = {"GET": "reservation.view", "POST": "reservation.create"}

    @extend_schema(
        parameters=[OpenApiParameter("q", str)], responses=ReservationGroupRowSerializer(many=True)
    )
    def get(self, request):
        rows = _groups(self)
        if request.query_params.get("q"):
            rows = rows.filter(name__icontains=request.query_params["q"].strip())
        return Response(
            ReservationGroupRowSerializer(rows.order_by("-created_at")[:200], many=True).data
        )

    @extend_schema(
        request=GroupInput,
        parameters=[KEY_HEADER],
        responses={201: ReservationGroupSerializer, 200: ReservationGroupSerializer},
    )
    def post(self, request):
        group, created = groups.create(
            establishment_id=self.establishment_id,
            idempotency_key=request.headers.get("Idempotency-Key", ""),
            **_overrides(self),
            **valid(GroupInput, request),
        )
        response = _body(self, group.pk)
        response.status_code = 201 if created else 200
        return response


@headers
class GroupDetailView(PmsView):
    required = {"GET": "reservation.view"}

    @extend_schema(responses=ReservationGroupSerializer)
    def get(self, request, pk):
        return _body(self, pk)


@headers
class GroupAddRoomsView(PmsView):
    """Chambres ajoutées à un groupe existant : toutes réservées, ou aucune."""

    required = {"POST": "reservation.create"}

    @extend_schema(
        request=AddRoomsInput,
        parameters=[KEY_HEADER],
        responses={201: ReservationGroupSerializer, 200: ReservationGroupSerializer},
    )
    def post(self, request, pk):
        _groups(self).get(pk=pk)
        _group, created = groups.add_rooms(
            pk,
            idempotency_key=request.headers.get("Idempotency-Key", ""),
            **_overrides(self),
            **valid(AddRoomsInput, request),
        )
        response = _body(self, pk)
        response.status_code = 201 if created else 200
        return response


@headers
class GroupAttachView(PmsView):
    """Réservation déjà faite, rattachée au groupe ; sa facturation devient celle du groupe."""

    required = {"POST": "reservation.edit"}

    @extend_schema(request=AttachInput, responses=ReservationGroupSerializer)
    def post(self, request, pk):
        _groups(self).get(pk=pk)
        data = valid(AttachInput, request)
        may_exceed = _overrides(self)["may_exceed"]
        groups.attach(pk, data.pop("reservation_id"), may_exceed=may_exceed, **data)
        return _body(self, pk)


@headers
class GroupDetachView(PmsView):
    """Chambres retirées du groupe sans être annulées."""

    required = {"POST": "reservation.edit"}

    @extend_schema(request=DetachInput, responses=ReservationGroupSerializer)
    def post(self, request, pk):
        _groups(self).get(pk=pk)
        data = valid(DetachInput, request)
        may_exceed = _overrides(self)["may_exceed"]
        groups.detach(pk, data.pop("reservation_ids"), may_exceed=may_exceed, **data)
        return _body(self, pk)


@headers
class GroupRoomingView(PmsView):
    """Liste des occupants, complétée jusqu'à l'arrivée ; un nouveau nom crée une fiche."""

    required = {"POST": "reservation.edit"}

    @extend_schema(request=RoomingInput, responses=ReservationGroupSerializer)
    def post(self, request, pk):
        _groups(self).get(pk=pk)
        entries = valid(RoomingInput, request)["entries"]
        creates = any(not entry.get("customer_id") for entry in entries)
        if creates and not self.rights.has("customer.create", self.establishment_id):
            raise PermissionDenied
        groups.set_rooming(pk, entries)
        return _body(self, pk)


@headers
class GroupCancelRoomsView(PmsView):
    """Annulation partielle : la pénalité ne porte que sur les chambres retirées."""

    required = {"POST": "reservation.cancel"}

    @extend_schema(request=CancelRoomsInput, responses=ReservationGroupSerializer)
    def post(self, request, pk):
        _groups(self).get(pk=pk)
        data = valid(CancelRoomsInput, request)
        groups.cancel_rooms(
            pk,
            data["reservation_ids"],
            reason=data.get("reason", ""),
            held=self.rights,
            waive=data["waive"],
            may_waive=self.rights.has("reservation.override", self.establishment_id),
        )
        return _body(self, pk)


@headers
class GroupCheckInView(PmsView):
    """Arrivée par lot : une chambre refusée n'empêche pas les autres."""

    required = {"POST": "stay.check_in"}

    @extend_schema(request=BatchCheckInInput, responses=BatchResultSerializer(many=True))
    def post(self, request, pk):
        _groups(self).get(pk=pk)
        data = valid(BatchCheckInInput, request)
        results = groups.check_in_batch(
            pk,
            data["items"],
            user_id=request.user.pk,
            accept_over_limit=data["accept_over_limit"],
            credit_reason=data.get("credit_reason", ""),
            may_exceed=self.rights.has("credit.override", self.establishment_id),
        )
        return Response(BatchResultSerializer(results, many=True).data)


@headers
class WaitlistView(PmsView):
    required = {"GET": "reservation.view", "POST": "reservation.create"}

    @extend_schema(responses=WaitlistSerializer(many=True))
    def get(self, request):
        return Response(WaitlistSerializer(waitlist.waiting(self.establishment_id), many=True).data)

    @extend_schema(request=WaitlistInput, responses={201: WaitlistSerializer})
    def post(self, request):
        entry = waitlist.add(
            establishment_id=self.establishment_id, **valid(WaitlistInput, request)
        )
        return Response(WaitlistSerializer(entry).data, status=201)


def _entry(view, pk):
    return WaitlistEntry.objects.get(pk=pk, establishment_id=view.establishment_id)


@headers
class WaitlistConvertView(PmsView):
    required = {"POST": "reservation.create"}

    @extend_schema(request=ConvertInput, parameters=[KEY_HEADER], responses=ReservationSerializer)
    def post(self, request, pk):
        _entry(self, pk)
        reservation = waitlist.convert(
            pk,
            idempotency_key=request.headers.get("Idempotency-Key", ""),
            **_overrides(self),
            **valid(ConvertInput, request),
        )
        return Response(ReservationSerializer(scoped(self).get(pk=reservation.pk)).data)


@headers
class WaitlistWithdrawView(PmsView):
    required = {"POST": "reservation.edit"}

    @extend_schema(request=None, responses={204: None})
    def post(self, request, pk):
        _entry(self, pk)
        waitlist.withdraw(pk)
        return Response(status=204)
