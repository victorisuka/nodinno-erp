"""Disponibilité et réservations : /api/v1/pms/… (spécifications du PMS, 14.1 ; lot P-L3)."""

from django.db.models import Q
from drf_spectacular.utils import OpenApiParameter, OpenApiTypes, extend_schema, extend_schema_field
from rest_framework import serializers
from rest_framework.response import Response

from apps.core.pagination import DefaultPagination
from apps.socle.services import money

from .models import Reservation, RoomType, Stay
from .services import availability, folios, health, planning, reservations, rooms, stays, vigilance
from .views import PmsView, headers, valid

KEY_HEADER = OpenApiParameter("Idempotency-Key", str, OpenApiParameter.HEADER, required=True)


def text(value, currency) -> str:
    return str(money.quantize(value, currency))


class ReservationNightSerializer(serializers.Serializer):
    date = serializers.DateField()
    base = serializers.CharField()
    supplements = serializers.CharField()
    discount = serializers.CharField()
    total_ht = serializers.CharField()
    total = serializers.CharField()


class DepositSerializer(serializers.Serializer):
    payment_id = serializers.UUIDField()
    number = serializers.CharField()
    amount = serializers.CharField()
    status = serializers.CharField()


class StayRoomSerializer(serializers.Serializer):
    room_id = serializers.UUIDField()
    room_number = serializers.CharField(source="room.number")
    start = serializers.DateField()
    end = serializers.DateField()
    reason = serializers.CharField()


class OccupantSerializer(serializers.Serializer):
    customer_id = serializers.UUIDField()
    name = serializers.CharField(source="customer.display_name")
    primary = serializers.BooleanField()


class StaySerializer(serializers.Serializer):
    checked_in_at = serializers.DateTimeField()
    checked_out_at = serializers.DateTimeField(allow_null=True)
    rooms = serializers.SerializerMethodField()
    occupants = serializers.SerializerMethodField()

    @extend_schema_field(StayRoomSerializer(many=True))
    def get_rooms(self, stay):
        return StayRoomSerializer(
            stay.rooms.select_related("room").order_by("start"), many=True
        ).data

    @extend_schema_field(OccupantSerializer(many=True))
    def get_occupants(self, stay):
        rows = stay.occupants.select_related("customer").order_by("-primary", "created_at")
        return OccupantSerializer(rows, many=True).data


class PreRegistrationSerializer(serializers.Serializer):
    """Suivi du lien, sans la saisie du client."""

    id = serializers.UUIDField()
    status = serializers.CharField()
    email = serializers.CharField()
    automatic = serializers.BooleanField()
    attempts = serializers.IntegerField()
    sent_at = serializers.DateTimeField(allow_null=True)
    expires_at = serializers.DateTimeField()
    submitted_at = serializers.DateTimeField(allow_null=True)


class ReservationRowSerializer(serializers.ModelSerializer):
    customer_name = serializers.CharField(source="customer.display_name")
    room_type_code = serializers.CharField(source="room_type.code")
    room_number = serializers.CharField(source="room.number", default=None)
    plan_code = serializers.CharField(source="plan.code")
    group_id = serializers.UUIDField(allow_null=True)
    children_ages = serializers.ListField(child=serializers.IntegerField())
    source_code = serializers.CharField(source="source.code")
    total = serializers.SerializerMethodField()
    nights_count = serializers.SerializerMethodField()

    class Meta:
        model = Reservation
        fields = [
            "id",
            "number",
            "status",
            "customer_id",
            "customer_name",
            "room_type_id",
            "room_type_code",
            "room_id",
            "room_number",
            "plan_code",
            "source_code",
            "arrival",
            "departure",
            "nights_count",
            "adults",
            "children_ages",
            "total",
            "currency",
            "option_expires_at",
            "overbooked",
            "group_id",
            "awaiting_name",
        ]

    def get_total(self, reservation) -> str:
        return text(reservation.total, reservation.currency)

    def get_nights_count(self, reservation) -> int:
        return (reservation.departure - reservation.arrival).days


class ReservationSerializer(ReservationRowSerializer):
    nights = serializers.SerializerMethodField()
    deposits = serializers.SerializerMethodField()
    deposit_paid = serializers.SerializerMethodField()
    penalty_now = serializers.SerializerMethodField()
    free_cancellation_until = serializers.SerializerMethodField()
    agent_name = serializers.CharField(source="agent.display_name", default="")
    plan_id = serializers.UUIDField()
    source_id = serializers.UUIDField()
    total_ht = serializers.SerializerMethodField()

    class Meta(ReservationRowSerializer.Meta):
        fields = [
            *ReservationRowSerializer.Meta.fields,
            "plan_id",
            "source_id",
            "agent_id",
            "agent_name",
            "external_reference",
            "campaign_code",
            "extra_beds",
            "total_ht",
            "policy",
            "deposit_due",
            "deposit_due_date",
            "deposit_paid",
            "deposits",
            "penalty_now",
            "free_cancellation_until",
            "penalty",
            "penalty_invoice_id",
            "override_reason",
            "expected_arrival_time",
            "notes",
            "guest_requests",
            "care_instructions",
            "cancel_reason",
            "version",
            "nights",
            "stay",
            "watchlist",
            "pre_registration",
        ]

    stay = serializers.SerializerMethodField()
    watchlist = serializers.SerializerMethodField()
    care_instructions = serializers.SerializerMethodField()
    pre_registration = serializers.SerializerMethodField()

    def get_care_instructions(self, reservation) -> list[str]:
        """Consignes pratiques liées à la santé, sans la raison (7.7)."""
        return health.instructions([reservation])[reservation.pk]

    def get_watchlist(self, reservation) -> str:
        """Une décision est attendue ou prise ; jamais le motif (6.9)."""
        return vigilance.state(reservation)

    @extend_schema_field(PreRegistrationSerializer(allow_null=True))
    def get_pre_registration(self, reservation):
        row = reservation.pre_registrations.order_by("-created_at").first()
        return PreRegistrationSerializer(row).data if row else None

    @extend_schema_field(StaySerializer(allow_null=True))
    def get_stay(self, reservation):
        stay = Stay.objects.filter(reservation=reservation).first()
        return StaySerializer(stay).data if stay else None

    def get_total_ht(self, reservation) -> str:
        return text(reservation.total_ht, reservation.currency)

    @extend_schema_field(ReservationNightSerializer(many=True))
    def get_nights(self, reservation):
        code = reservation.currency
        return [
            {
                "date": n.date,
                **{
                    k: text(getattr(n, k), code)
                    for k in ("base", "supplements", "discount", "total_ht", "total")
                },
            }
            for n in reservation.nights.order_by("date")
        ]

    @extend_schema_field(DepositSerializer(many=True))
    def get_deposits(self, reservation):
        return [
            {
                "payment_id": p.pk,
                "number": p.number,
                "amount": text(p.amount, p.currency),
                "status": p.status,
            }
            for p in reservations.deposits(reservation)
        ]

    def get_deposit_paid(self, reservation) -> str:
        return text(reservations.deposit_paid(reservation), reservation.currency)

    def get_penalty_now(self, reservation) -> str:
        return text(reservations.penalty(reservation), reservation.currency)

    @extend_schema_field(OpenApiTypes.DATETIME)
    def get_free_cancellation_until(self, reservation):
        if not reservation.policy:
            return None
        return reservations.deadline(reservation)


class ReservationInput(serializers.Serializer):
    customer_id = serializers.UUIDField()
    room_type_id = serializers.UUIDField()
    plan_id = serializers.UUIDField()
    source_id = serializers.UUIDField()
    arrival = serializers.DateField()
    departure = serializers.DateField()
    adults = serializers.IntegerField(min_value=1, max_value=20)
    children_ages = serializers.ListField(
        child=serializers.IntegerField(min_value=0, max_value=17), required=False
    )
    extra_beds = serializers.IntegerField(min_value=0, max_value=5, required=False)
    room_id = serializers.UUIDField(required=False, allow_null=True)
    option_expires_at = serializers.DateTimeField(required=False, allow_null=True)
    agent_id = serializers.UUIDField(required=False, allow_null=True)
    external_reference = serializers.CharField(max_length=100, required=False, allow_blank=True)
    campaign_code = serializers.CharField(max_length=20, required=False, allow_blank=True)
    notes = serializers.CharField(required=False, allow_blank=True)
    guest_requests = serializers.CharField(required=False, allow_blank=True)
    expected_arrival_time = serializers.TimeField(required=False, allow_null=True)
    override_reason = serializers.CharField(max_length=200, required=False, allow_blank=True)
    # Accord d'un responsable pour dépasser le plafond d'une société (RG-AGE-05).
    accept_over_limit = serializers.BooleanField(required=False, default=False)


class ReservationEdit(serializers.Serializer):
    version = serializers.IntegerField()
    arrival = serializers.DateField(required=False)
    departure = serializers.DateField(required=False)
    adults = serializers.IntegerField(min_value=1, max_value=20, required=False)
    children_ages = serializers.ListField(
        child=serializers.IntegerField(min_value=0, max_value=17), required=False
    )
    extra_beds = serializers.IntegerField(min_value=0, max_value=5, required=False)
    room_type_id = serializers.UUIDField(required=False)
    plan_id = serializers.UUIDField(required=False)
    room_id = serializers.UUIDField(required=False, allow_null=True)
    notes = serializers.CharField(required=False, allow_blank=True)
    guest_requests = serializers.CharField(required=False, allow_blank=True)
    expected_arrival_time = serializers.TimeField(required=False, allow_null=True)
    campaign_code = serializers.CharField(max_length=20, required=False, allow_blank=True)
    override_reason = serializers.CharField(max_length=200, required=False, allow_blank=True)


class ReservationPreviewSerializer(serializers.Serializer):
    old_total = serializers.CharField()
    new_total = serializers.CharField()
    difference = serializers.CharField()
    currency = serializers.CharField()


class ReservationCloseInput(serializers.Serializer):
    reason = serializers.CharField(max_length=200, required=False, allow_blank=True)
    waive = serializers.BooleanField(required=False, default=False)


class AssignInput(serializers.Serializer):
    room_id = serializers.UUIDField(allow_null=True)


class OfferSerializer(serializers.Serializer):
    plan_id = serializers.UUIDField()
    plan_code = serializers.CharField()
    plan_name = serializers.CharField()
    total = serializers.CharField(allow_null=True)
    violations = serializers.ListField(child=serializers.CharField())
    error = serializers.CharField()


class AvailabilitySerializer(serializers.Serializer):
    room_type_id = serializers.UUIDField()
    room_type_code = serializers.CharField()
    room_type_name = serializers.CharField()
    free = serializers.IntegerField()
    blocking_night = serializers.DateField(allow_null=True)
    offers = OfferSerializer(many=True)


class FreeRoomSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    number = serializers.CharField()
    floor = serializers.CharField()
    cleanliness = serializers.CharField()
    # Un client encore installé (départ du jour non enregistré) : pas d'arrivée dedans.
    occupied = serializers.BooleanField()


def _dates(params, *names):
    field = serializers.DateField()
    try:
        return [field.to_internal_value(params[name]) for name in names]
    except (KeyError, serializers.ValidationError) as error:
        raise serializers.ValidationError({"arrival": ["Dates attendues (AAAA-MM-JJ)."]}) from error


@headers
class AvailabilityView(PmsView):
    """E66 Recherche : chambres libres sur toute la période et prix par plan (5.2)."""

    required = {"GET": "reservation.view"}

    @extend_schema(
        parameters=[
            OpenApiParameter("arrival", OpenApiTypes.DATE),
            OpenApiParameter("departure", OpenApiTypes.DATE),
            OpenApiParameter("adults", int),
            OpenApiParameter("children", str),
            OpenApiParameter("customer", str),
        ],
        responses=AvailabilitySerializer(many=True),
    )
    def get(self, request):
        params = request.query_params
        if not params.get("arrival"):
            return Response([])
        arrival, departure = _dates(params, "arrival", "departure")
        ages = [int(a) for a in (params.get("children") or "").split(",") if a.strip()]
        rows = availability.search(
            establishment_id=self.establishment_id,
            arrival=arrival,
            departure=departure,
            adults=int(params.get("adults") or 1),
            children_ages=ages,
            customer_id=params.get("customer") or None,
        )
        return Response(
            [
                {
                    "room_type_id": row["room_type"].pk,
                    "room_type_code": row["room_type"].code,
                    "room_type_name": row["room_type"].name,
                    "free": row["free"],
                    "blocking_night": row["blocking_night"],
                    "offers": [
                        {
                            "plan_id": o["plan"].pk,
                            "plan_code": o["plan"].code,
                            "plan_name": o["plan"].name,
                            "total": text(o["quote"].total, o["quote"].currency)
                            if o["quote"]
                            else None,
                            "violations": o["quote"].violations if o["quote"] else [],
                            "error": o["error"],
                        }
                        for o in row["offers"]
                    ],
                }
                for row in rows
            ]
        )


@headers
class FreeRoomsView(PmsView):
    """Chambres attribuables : inspectées, puis propres, puis sales (7.1)."""

    required = {"GET": "reservation.view"}

    @extend_schema(
        parameters=[
            OpenApiParameter("type", str),
            OpenApiParameter("arrival", OpenApiTypes.DATE),
            OpenApiParameter("departure", OpenApiTypes.DATE),
            OpenApiParameter("exclude", str),
        ],
        responses=FreeRoomSerializer(many=True),
    )
    def get(self, request):
        params = request.query_params
        if not params.get("type") or not params.get("arrival"):
            return Response([])
        room_type = RoomType.objects.get(pk=params["type"], establishment_id=self.establishment_id)
        arrival, departure = _dates(params, "arrival", "departure")
        rows = availability.free_rooms(
            room_type, arrival, departure, exclude=params.get("exclude") or None
        )
        busy = set(
            Reservation.objects.filter(status=Reservation.Status.CHECKED_IN).values_list(
                "room_id", flat=True
            )
        )
        for room in rows:
            room.occupied = room.pk in busy
        return Response(FreeRoomSerializer(rows, many=True).data)


def scoped(view):
    return Reservation.objects.filter(establishment_id=view.establishment_id).select_related(
        "customer", "room_type", "room", "plan", "source", "agent"
    )


@headers
class ReservationListView(PmsView):
    required = {"GET": "reservation.view", "POST": "reservation.create"}

    @extend_schema(
        parameters=[
            OpenApiParameter("status", str),
            OpenApiParameter("q", str),
            OpenApiParameter("arrival_from", OpenApiTypes.DATE),
            OpenApiParameter("arrival_to", OpenApiTypes.DATE),
            OpenApiParameter("ungrouped", bool),
            OpenApiParameter("page", int),
        ],
        responses=ReservationRowSerializer(many=True),
    )
    def get(self, request):
        params = request.query_params
        rows = scoped(self)
        if params.get("status"):
            rows = rows.filter(status__in=params["status"].split(","))
        if params.get("q"):
            q = params["q"].strip()
            rows = rows.filter(
                Q(number__icontains=q)
                | Q(customer__search_text__icontains=q.lower())
                | Q(external_reference__icontains=q)
            )
        if params.get("arrival_from"):
            rows = rows.filter(arrival__gte=params["arrival_from"])
        if params.get("arrival_to"):
            rows = rows.filter(arrival__lte=params["arrival_to"])
        if params.get("ungrouped") == "true":
            rows = rows.filter(group=None)
        paginator = DefaultPagination()
        page = paginator.paginate_queryset(rows.order_by("arrival", "number"), request, view=self)
        return paginator.get_paginated_response(ReservationRowSerializer(page, many=True).data)

    @extend_schema(
        request=ReservationInput,
        parameters=[KEY_HEADER],
        responses={201: ReservationSerializer, 200: ReservationSerializer},
    )
    def post(self, request):
        data = valid(ReservationInput, request)
        reservation, created = reservations.create(
            establishment_id=self.establishment_id,
            idempotency_key=request.headers.get("Idempotency-Key", ""),
            may_override=self.rights.has("reservation.override", self.establishment_id),
            may_overbook=self.rights.has("reservation.overbook", self.establishment_id),
            may_exceed=self.rights.has("credit.override", self.establishment_id),
            **data,
        )
        body = ReservationSerializer(scoped(self).get(pk=reservation.pk)).data
        return Response(body, status=201 if created else 200)


@headers
class ReservationDetailView(PmsView):
    required = {
        "GET": "reservation.view",
        "PATCH": "reservation.edit",
        "DELETE": "reservation.delete",
    }

    @extend_schema(responses=ReservationSerializer)
    def get(self, request, pk):
        return Response(ReservationSerializer(scoped(self).get(pk=pk)).data)

    @extend_schema(request=ReservationEdit, responses=ReservationSerializer)
    def patch(self, request, pk):
        scoped(self).get(pk=pk)
        data = valid(ReservationEdit, request, partial=True)
        reservations.modify(
            pk,
            expected_version=data.pop("version", -1),
            override_reason=data.pop("override_reason", ""),
            may_override=self.rights.has("reservation.override", self.establishment_id),
            may_overbook=self.rights.has("reservation.overbook", self.establishment_id),
            **data,
        )
        return Response(ReservationSerializer(scoped(self).get(pk=pk)).data)

    @extend_schema(responses={204: None})
    def delete(self, request, pk):
        scoped(self).get(pk=pk)
        reservations.delete_option(pk)
        return Response(status=204)


@headers
class ReservationPreviewView(PmsView):
    """Ancien total, nouveau total et différence, avant d'appliquer (6.3)."""

    required = {"POST": "reservation.edit"}

    @extend_schema(request=ReservationEdit, responses=ReservationPreviewSerializer)
    def post(self, request, pk):
        scoped(self).get(pk=pk)
        data = valid(ReservationEdit, request, partial=True)
        result = reservations.modify(
            pk,
            expected_version=data.pop("version", -1),
            override_reason=data.pop("override_reason", ""),
            may_override=True,
            preview=True,
            **data,
        )
        code = result["currency"]
        return Response(
            {
                "old_total": text(result["old_total"], code),
                "new_total": text(result["new_total"], code),
                "difference": text(result["new_total"] - result["old_total"], code),
                "currency": code,
            }
        )


@headers
class ConfirmView(PmsView):
    required = {"POST": "reservation.edit"}

    @extend_schema(request=None, responses=ReservationSerializer)
    def post(self, request, pk):
        scoped(self).get(pk=pk)
        reservations.confirm(pk)
        return Response(ReservationSerializer(scoped(self).get(pk=pk)).data)


@headers
class AssignRoomView(PmsView):
    required = {"POST": "reservation.edit"}

    @extend_schema(request=AssignInput, responses=ReservationSerializer)
    def post(self, request, pk):
        scoped(self).get(pk=pk)
        reservations.assign_room(pk, valid(AssignInput, request)["room_id"])
        return Response(ReservationSerializer(scoped(self).get(pk=pk)).data)


class _CloseView(PmsView):
    required = {"POST": "reservation.cancel"}
    action: str

    @extend_schema(request=ReservationCloseInput, responses=ReservationSerializer)
    def post(self, request, pk):
        scoped(self).get(pk=pk)
        data = valid(ReservationCloseInput, request)
        options = {
            "held": self.rights,
            "waive": data["waive"],
            "may_waive": self.rights.has("reservation.override", self.establishment_id),
        }
        if self.action == "cancel":
            reservations.cancel(pk, reason=data.get("reason", ""), **options)
        else:
            reservations.no_show(pk, reason=data.get("reason") or "Client non présenté", **options)
        return Response(ReservationSerializer(scoped(self).get(pk=pk)).data)


@headers
class CancelView(_CloseView):
    action = "cancel"


@headers
class NoShowView(_CloseView):
    action = "no_show"


class PlanningTypeSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    code = serializers.CharField()
    name = serializers.CharField()
    free = serializers.ListField(child=serializers.IntegerField())


class PlanningRoomSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    number = serializers.CharField()
    floor = serializers.CharField()
    room_type_id = serializers.UUIDField(allow_null=True)
    cleanliness = serializers.CharField()


class PlanningBlockSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    room_id = serializers.UUIDField()
    start = serializers.DateField()
    end = serializers.DateField(allow_null=True)
    reason = serializers.CharField()


class PlanningReservationSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    number = serializers.CharField()
    room_id = serializers.UUIDField(allow_null=True)
    room_type_id = serializers.UUIDField()
    arrival = serializers.DateField()
    departure = serializers.DateField()
    status = serializers.CharField()
    customer_name = serializers.CharField()
    persons = serializers.IntegerField()
    overbooked = serializers.BooleanField()
    version = serializers.IntegerField()


class PlanningSerializer(serializers.Serializer):
    start = serializers.DateField()
    days = serializers.IntegerField()
    types = PlanningTypeSerializer(many=True)
    rooms = PlanningRoomSerializer(many=True)
    blocks = PlanningBlockSerializer(many=True)
    reservations = PlanningReservationSerializer(many=True)


class MoveInput(serializers.Serializer):
    version = serializers.IntegerField()
    room_id = serializers.UUIDField(allow_null=True)
    arrival = serializers.DateField()
    preview = serializers.BooleanField(required=False, default=False)
    override_reason = serializers.CharField(max_length=200, required=False, allow_blank=True)


@headers
class PlanningView(PmsView):
    """E67 Planning : chambres en lignes, nuits en colonnes (5.3)."""

    required = {"GET": "reservation.view"}

    @extend_schema(
        parameters=[OpenApiParameter("start", OpenApiTypes.DATE), OpenApiParameter("days", int)],
        responses=PlanningSerializer,
    )
    def get(self, request):
        params = request.query_params
        start = (
            _dates(params, "start")[0]
            if params.get("start")
            else rooms.today(self.establishment_id)
        )
        try:
            days = int(params.get("days") or 14)
        except ValueError as error:
            raise serializers.ValidationError({"days": ["Nombre de nuits attendu."]}) from error
        return Response(PlanningSerializer(planning.board(self.establishment_id, start, days)).data)


@headers
class MoveView(PmsView):
    """Glisser-déposer : mêmes contrôles qu'une modification ; refusé, rien ne bouge."""

    required = {"POST": "reservation.edit"}

    @extend_schema(request=MoveInput, responses=ReservationPreviewSerializer)
    def post(self, request, pk):
        scoped(self).get(pk=pk)
        data = valid(MoveInput, request)
        result = reservations.move(
            pk,
            expected_version=data["version"],
            room_id=data["room_id"],
            arrival=data["arrival"],
            preview=data["preview"],
            override_reason=data.get("override_reason", ""),
            may_override=self.rights.has("reservation.override", self.establishment_id),
            may_overbook=self.rights.has("reservation.overbook", self.establishment_id),
        )
        code = result["currency"]
        return Response(
            {
                "old_total": text(result["old_total"], code),
                "new_total": text(result["new_total"], code),
                "difference": text(result["new_total"] - result["old_total"], code),
                "currency": code,
            }
        )


class TodayRowSerializer(ReservationRowSerializer):
    room_cleanliness = serializers.CharField(source="room.cleanliness", default=None)
    expected_arrival_time = serializers.TimeField(allow_null=True)
    guest_requests = serializers.CharField()
    balance = serializers.SerializerMethodField()
    watchlist = serializers.SerializerMethodField()
    care_instructions = serializers.SerializerMethodField()
    pre_registered = serializers.SerializerMethodField()

    class Meta(ReservationRowSerializer.Meta):
        fields = [
            *ReservationRowSerializer.Meta.fields,
            "room_cleanliness",
            "expected_arrival_time",
            "guest_requests",
            "care_instructions",
            "balance",
            "watchlist",
            "pre_registered",
        ]

    def get_care_instructions(self, reservation) -> list[str]:
        """Consignes pratiques liées à la santé, sans la raison (7.7)."""
        return health.instructions([reservation])[reservation.pk]

    def get_watchlist(self, reservation) -> str:
        return vigilance.state(reservation)

    def get_pre_registered(self, reservation) -> bool:
        """Une saisie du client attend d'être vérifiée."""
        return reservation.pre_registrations.filter(status="recu").exists()

    def get_balance(self, reservation) -> str | None:
        """Solde des folios d'un client installé (liste des départs, 7.6)."""
        stay = Stay.objects.filter(reservation=reservation).first()
        if stay is None or reservation.status != Reservation.Status.CHECKED_IN:
            return None
        return text(folios.stay_balance(stay), reservation.currency)


class DayListsSerializer(serializers.Serializer):
    date = serializers.DateField()
    arrivals = TodayRowSerializer(many=True)
    departures = TodayRowSerializer(many=True)
    in_house = TodayRowSerializer(many=True)
    no_shows = TodayRowSerializer(many=True)


class CheckInInput(serializers.Serializer):
    room_id = serializers.UUIDField(required=False, allow_null=True)
    accept_dirty = serializers.BooleanField(required=False, default=False)
    occupant_ids = serializers.ListField(child=serializers.UUIDField(), required=False)
    accept_over_limit = serializers.BooleanField(required=False, default=False)
    credit_reason = serializers.CharField(max_length=200, required=False, allow_blank=True)


class ChangeRoomInput(serializers.Serializer):
    room_id = serializers.UUIDField()
    reason = serializers.CharField(max_length=200, required=False, allow_blank=True)
    charge_difference = serializers.BooleanField(required=False, default=False)
    preview = serializers.BooleanField(required=False, default=False)


class CheckOutInput(serializers.Serializer):
    allow_unpaid = serializers.BooleanField(required=False, default=False)
    reason = serializers.CharField(max_length=200, required=False, allow_blank=True)


class ChangeDepartureInput(serializers.Serializer):
    departure = serializers.DateField()
    preview = serializers.BooleanField(required=False, default=False)


def totals(result):
    code = result["currency"]
    return Response(
        {
            "old_total": text(result["old_total"], code),
            "new_total": text(result["new_total"], code),
            "difference": text(result["new_total"] - result["old_total"], code),
            "currency": code,
        }
    )


@headers
class DayListsView(PmsView):
    """Listes du jour (7.6) : arrivées, départs, clients présents, non présentés."""

    required = {"GET": "reservation.view"}

    @extend_schema(responses=DayListsSerializer)
    def get(self, request):
        return Response(DayListsSerializer(stays.day_lists(self.establishment_id)).data)


@headers
class CheckInView(PmsView):
    required = {"POST": "stay.check_in"}

    @extend_schema(request=CheckInInput, responses=ReservationSerializer)
    def post(self, request, pk):
        scoped(self).get(pk=pk)
        data = valid(CheckInInput, request)
        stays.check_in(
            pk,
            room_id=data.get("room_id"),
            accept_dirty=data["accept_dirty"],
            occupant_ids=data.get("occupant_ids", []),
            user_id=request.user.pk,
            accept_over_limit=data["accept_over_limit"],
            credit_reason=data.get("credit_reason", ""),
            may_exceed=self.rights.has("credit.override", self.establishment_id),
        )
        return Response(ReservationSerializer(scoped(self).get(pk=pk)).data)


@headers
class ChangeRoomView(PmsView):
    required = {"POST": "stay.check_in"}

    @extend_schema(request=ChangeRoomInput, responses=ReservationPreviewSerializer)
    def post(self, request, pk):
        scoped(self).get(pk=pk)
        data = valid(ChangeRoomInput, request)
        return totals(
            stays.change_room(
                pk,
                room_id=data["room_id"],
                reason=data.get("reason", ""),
                charge_difference=data["charge_difference"],
                preview=data["preview"],
                may_overbook=self.rights.has("reservation.overbook", self.establishment_id),
            )
        )


@headers
class ChangeDepartureView(PmsView):
    """Prolongation ou départ anticipé d'un client installé (7.4)."""

    required = {"POST": "reservation.edit"}

    @extend_schema(request=ChangeDepartureInput, responses=ReservationPreviewSerializer)
    def post(self, request, pk):
        scoped(self).get(pk=pk)
        data = valid(ChangeDepartureInput, request)
        return totals(
            stays.change_departure(
                pk,
                departure=data["departure"],
                preview=data["preview"],
                may_overbook=self.rights.has("reservation.overbook", self.establishment_id),
            )
        )


@headers
class CheckOutView(PmsView):
    """Départ : solde nul ou départ non soldé autorisé par un responsable avec motif."""

    required = {"POST": "stay.check_out"}

    @extend_schema(request=CheckOutInput, responses=ReservationSerializer)
    def post(self, request, pk):
        scoped(self).get(pk=pk)
        data = valid(CheckOutInput, request)
        stays.check_out(
            pk,
            held=self.rights,
            user_id=request.user.pk,
            allow_unpaid=data["allow_unpaid"],
            may_allow=self.rights.has("stay.unpaid_departure", self.establishment_id),
            reason=data.get("reason", ""),
        )
        return Response(ReservationSerializer(scoped(self).get(pk=pk)).data)
