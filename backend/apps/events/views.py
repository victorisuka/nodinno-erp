"""Espaces, matériel, calendrier et dossiers : /api/v1/events/… (spécifications phase 6, 14.1).

Les heures s'échangent à l'horloge de l'établissement, sans fuseau : l'appareil d'un commercial
en déplacement ne décale pas une réception.
"""

import datetime

from django.db.models import Prefetch
from django.http import HttpResponse
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema, extend_schema_field
from rest_framework import serializers
from rest_framework.parsers import MultiPartParser
from rest_framework.response import Response

from apps.core.models import Establishment, User
from apps.core.pagination import DefaultPagination
from apps.core.services import approvals, files, parameters, sequences, uploads
from apps.core.tenant import ESTABLISHMENT_HEADER, HEADER, TenantAPIView
from apps.socle.models import Invoice
from apps.socle.services import money, payments

from .models import (
    Booking,
    DepositReminder,
    Instalment,
    Layout,
    ListStatus,
    Quote,
    Resource,
    Slot,
    Space,
    SpacePhoto,
    SpaceRate,
)
from .services import bookings, common, deposits, options, outcome, quotes, slots, spaces

headers = extend_schema(
    parameters=[
        OpenApiParameter(HEADER, str, OpenApiParameter.HEADER, required=True),
        OpenApiParameter(ESTABLISHMENT_HEADER, str, OpenApiParameter.HEADER, required=True),
    ]
)
VIEW, CREATE, EDIT, SPACES = "event.view", "event.create", "event.edit", "event_space.manage"
LOCAL = "%Y-%m-%dT%H:%M"
LONGEST_VIEW = 62


def valid(serializer_class, request) -> dict:
    serializer = serializer_class(data=request.data)
    serializer.is_valid(raise_exception=True)
    return dict(serializer.validated_data)


def asked(serializer_class, request) -> dict:
    serializer = serializer_class(data=request.query_params)
    serializer.is_valid(raise_exception=True)
    return dict(serializer.validated_data)


@extend_schema_field({"type": "string", "example": "2027-03-10T18:00"})
class LocalMoment(serializers.Field):
    """Date et heure du lieu ; `context["zone"]` les y ramène à la lecture."""

    default_error_messages = {"invalid": "Date et heure attendues, comme 2027-03-10T18:00."}

    def to_internal_value(self, data):
        try:
            return datetime.datetime.strptime(str(data), LOCAL)
        except ValueError:
            self.fail("invalid")

    def to_representation(self, value):
        return value.astimezone(self.context["zone"]).strftime(LOCAL)


class EventVersionInput(serializers.Serializer):
    version = serializers.IntegerField()


class EventFileInput(serializers.Serializer):
    file = serializers.FileField()


class EventsView(TenantAPIView):
    module = "events"

    def here(self, model, pk):
        """Objet de cet établissement ; ailleurs, 404."""
        return model.objects.get(pk=pk, establishment_id=self.establishment_id)

    def zone(self):
        return common.zone(self.establishment_id)

    @staticmethod
    def content(request) -> bytes:
        return valid(EventFileInput, request)["file"].read(uploads.MAX_BYTES + 1)


def sent(stored):
    if stored is None:
        return Response(status=204)
    response = HttpResponse(files.read(stored), content_type=stored.content_type)
    response["X-Content-Type-Options"] = "nosniff"
    response["Content-Disposition"] = f'inline; filename="{stored.pk}"'
    return response


# Espaces.


class SpaceLayoutSerializer(serializers.Serializer):
    layout = serializers.ChoiceField(choices=Layout.choices)
    capacity = serializers.IntegerField(min_value=1, max_value=100_000)
    setup_minutes = serializers.IntegerField(min_value=0, max_value=10_080, default=0)
    teardown_minutes = serializers.IntegerField(min_value=0, max_value=10_080, default=0)


class SpaceRateInput(serializers.Serializer):
    unit = serializers.ChoiceField(choices=SpaceRate.Unit.choices)
    season = serializers.CharField(max_length=60, required=False, allow_blank=True)
    starts_on = serializers.DateField(required=False, allow_null=True)
    ends_on = serializers.DateField(required=False, allow_null=True)
    weekdays = serializers.ListField(
        child=serializers.IntegerField(min_value=1, max_value=7),
        required=False,
        help_text="1 : lundi … 7 : dimanche. Vide : tous les jours",
    )
    price = serializers.DecimalField(max_digits=18, decimal_places=4, min_value=0)


class SpaceRateSerializer(serializers.Serializer):
    unit = serializers.ChoiceField(choices=SpaceRate.Unit.choices)
    season = serializers.CharField(allow_blank=True)
    starts_on = serializers.DateField(allow_null=True)
    ends_on = serializers.DateField(allow_null=True)
    weekdays = serializers.ListField(child=serializers.IntegerField())
    price = serializers.SerializerMethodField()
    currency = serializers.CharField()

    def get_price(self, row) -> str:
        return str(money.quantize(row.price, row.currency))


class EventSpaceSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    code = serializers.CharField()
    name = serializers.CharField()
    is_composite = serializers.BooleanField()
    part_ids = serializers.SerializerMethodField()
    area = serializers.DecimalField(max_digits=8, decimal_places=2, allow_null=True)
    features = serializers.CharField(allow_blank=True)
    opens_at = serializers.TimeField(format="%H:%M", allow_null=True)
    closes_at = serializers.TimeField(format="%H:%M", allow_null=True)
    quiet_from = serializers.TimeField(format="%H:%M", allow_null=True)
    layouts = SpaceLayoutSerializer(many=True)
    rates = SpaceRateSerializer(many=True)
    photos = serializers.SerializerMethodField()
    has_plan = serializers.SerializerMethodField()
    status = serializers.ChoiceField(choices=Space.Status.choices)
    sellable = serializers.SerializerMethodField(help_text="Actif, et chacune de ses parties aussi")
    version = serializers.IntegerField()

    @extend_schema_field(serializers.ListField(child=serializers.UUIDField()))
    def get_part_ids(self, row):
        return [str(part.simple_id) for part in row.parts.all()]

    @extend_schema_field(serializers.ListField(child=serializers.UUIDField()))
    def get_photos(self, row):
        return [str(photo.pk) for photo in row.photos.all()]

    def get_has_plan(self, row) -> bool:
        return row.plan_id is not None

    def get_sellable(self, row) -> bool:
        return spaces.usable(row)


class EventSpaceEdit(EventVersionInput):
    code = serializers.CharField(max_length=20)
    name = serializers.CharField(max_length=80)
    part_ids = serializers.ListField(
        child=serializers.UUIDField(), required=False, help_text="Espaces simples d'une réunion"
    )
    area = serializers.DecimalField(
        max_digits=8, decimal_places=2, min_value=0, required=False, allow_null=True
    )
    features = serializers.CharField(max_length=500, required=False, allow_blank=True)
    opens_at = serializers.TimeField(required=False, allow_null=True)
    closes_at = serializers.TimeField(required=False, allow_null=True)
    quiet_from = serializers.TimeField(required=False, allow_null=True)
    layouts = SpaceLayoutSerializer(many=True, required=False)
    rates = SpaceRateInput(many=True, required=False)


class EventSpaceInput(EventSpaceEdit):
    version = None
    is_composite = serializers.BooleanField(required=False, default=False)


class EventSpaceStatusInput(EventVersionInput):
    status = serializers.ChoiceField(choices=Space.Status.choices)


class EventArchivedFilter(serializers.Serializer):
    archived = serializers.BooleanField(required=False, default=False)


class SpaceBase(EventsView):
    def rows(self):
        return spaces.of_place(self.establishment_id).prefetch_related(
            "layouts", "rates", "photos", "parts__simple"
        )

    def shown(self, pk, status=200):
        return Response(EventSpaceSerializer(self.rows().get(pk=pk)).data, status=status)


@headers
class SpaceListView(SpaceBase):
    required = {"GET": VIEW, "POST": SPACES}

    @extend_schema(
        operation_id="event_spaces_list",
        parameters=[EventArchivedFilter],
        responses=EventSpaceSerializer(many=True),
    )
    def get(self, request):
        rows = self.rows().order_by("code")
        if not asked(EventArchivedFilter, request)["archived"]:
            rows = rows.exclude(status=Space.Status.ARCHIVED)
        return Response(EventSpaceSerializer(rows, many=True).data)

    @extend_schema(request=EventSpaceInput, responses={201: EventSpaceSerializer})
    def post(self, request):
        return self.shown(
            spaces.create(self.establishment_id, **valid(EventSpaceInput, request)).pk, 201
        )


@headers
class SpaceView(SpaceBase):
    required = {"GET": VIEW, "PUT": SPACES}

    @extend_schema(responses=EventSpaceSerializer)
    def get(self, request, pk):
        return self.shown(self.here(Space, pk).pk)

    @extend_schema(request=EventSpaceEdit, responses=EventSpaceSerializer)
    def put(self, request, pk):
        self.here(Space, pk)
        values = valid(EventSpaceEdit, request)
        spaces.update(pk, expected_version=values.pop("version"), **values)
        return self.shown(pk)


@headers
class SpaceStatusView(SpaceBase):
    required = {"POST": SPACES}

    @extend_schema(request=EventSpaceStatusInput, responses=EventSpaceSerializer)
    def post(self, request, pk):
        self.here(Space, pk)
        values = valid(EventSpaceStatusInput, request)
        spaces.set_status(pk, expected_version=values["version"], status=values["status"])
        return self.shown(pk)


@headers
class SpacePlanView(SpaceBase):
    required = {"GET": VIEW, "POST": SPACES}
    parser_classes = [MultiPartParser]

    @extend_schema(
        responses={(200, "application/pdf"): OpenApiTypes.BINARY, 204: None},
    )
    def get(self, request, pk):
        return sent(self.here(Space, pk).plan)

    @extend_schema(
        request={"multipart/form-data": EventFileInput}, responses={201: EventSpaceSerializer}
    )
    def post(self, request, pk):
        self.here(Space, pk)
        spaces.attach_plan(pk, self.content(request))
        return self.shown(pk, 201)


@headers
class SpacePhotosView(SpaceBase):
    required = {"POST": SPACES}
    parser_classes = [MultiPartParser]

    @extend_schema(
        request={"multipart/form-data": EventFileInput}, responses={201: EventSpaceSerializer}
    )
    def post(self, request, pk):
        self.here(Space, pk)
        spaces.add_photo(pk, self.content(request))
        return self.shown(pk, 201)


@headers
class SpacePhotoView(EventsView):
    required = {"GET": VIEW, "DELETE": SPACES}

    def photo(self, pk):
        return SpacePhoto.objects.select_related("file").get(
            pk=pk, space__establishment_id=self.establishment_id
        )

    @extend_schema(responses={(200, "image/jpeg"): OpenApiTypes.BINARY})
    def get(self, request, pk):
        return sent(self.photo(pk).file)

    @extend_schema(responses={204: None})
    def delete(self, request, pk):
        spaces.remove_photo(self.photo(pk).pk)
        return Response(status=204)


# Matériel.


class EventResourceSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    name = serializers.CharField()
    quantity = serializers.IntegerField()
    status = serializers.ChoiceField(choices=ListStatus.choices)
    version = serializers.IntegerField()


class EventResourceInput(serializers.Serializer):
    name = serializers.CharField(max_length=80)
    quantity = serializers.IntegerField(min_value=0, max_value=1_000_000)


class EventResourceEdit(EventResourceInput, EventVersionInput):
    archived = serializers.BooleanField(required=False, default=False)


@headers
class ResourceListView(EventsView):
    required = {"GET": VIEW, "POST": SPACES}

    @extend_schema(
        operation_id="event_resources_list",
        parameters=[EventArchivedFilter],
        responses=EventResourceSerializer(many=True),
    )
    def get(self, request):
        rows = Resource.objects.filter(establishment_id=self.establishment_id).order_by("name")
        if not asked(EventArchivedFilter, request)["archived"]:
            rows = rows.filter(status=ListStatus.ACTIVE)
        return Response(EventResourceSerializer(rows, many=True).data)

    @extend_schema(request=EventResourceInput, responses={201: EventResourceSerializer})
    def post(self, request):
        row = spaces.save_resource(self.establishment_id, **valid(EventResourceInput, request))
        return Response(EventResourceSerializer(row).data, status=201)


@headers
class ResourceView(EventsView):
    required = {"PUT": SPACES}

    @extend_schema(request=EventResourceEdit, responses=EventResourceSerializer)
    def put(self, request, pk):
        self.here(Resource, pk)
        values = valid(EventResourceEdit, request)
        row = spaces.save_resource(
            self.establishment_id, resource_id=pk, expected_version=values.pop("version"), **values
        )
        return Response(EventResourceSerializer(row).data)


# Calendrier et disponibilité.


class CalendarSpaceSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    code = serializers.CharField()
    name = serializers.CharField()
    is_composite = serializers.BooleanField()
    part_ids = serializers.SerializerMethodField()
    status = serializers.ChoiceField(choices=Space.Status.choices)
    sellable = serializers.SerializerMethodField()

    get_part_ids = EventSpaceSerializer.get_part_ids
    get_sellable = EventSpaceSerializer.get_sellable


# Ce que vaut un créneau, dossier et occupation réunis.
STATES = [
    ("demande", "Demande"),
    ("option", "Option"),
    ("second_rang", "Option de second rang"),
    ("confirme", "Confirmé"),
    ("en_cours", "En cours"),
    ("termine", "Terminé"),
    ("clos", "Clos"),
    ("interne", "Usage interne"),
    ("travaux", "Travaux"),
]


AVAILABILITY = [
    ("libre", "Libre"),
    ("occupe", "Occupé"),
    ("trop_petit", "Capacité dépassée"),
    ("sans_disposition", "Disposition non prévue"),
    ("indisponible", "Indisponible"),
]


def state_of(slot) -> str:
    if slot.kind != Slot.Kind.EVENT:
        return slot.kind
    status = Booking.Status
    if slot.booking.status == status.OPTION and not slot.is_blocking:
        return "second_rang"
    if slot.booking.status in (status.LOST, status.CANCELLED):
        return "demande"
    return slot.booking.status


class CalendarSlotSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    booking_id = serializers.UUIDField(allow_null=True)
    number = serializers.CharField(source="booking.number", default="")
    title = serializers.SerializerMethodField()
    customer = serializers.CharField(source="booking.customer.display_name", default="")
    state = serializers.SerializerMethodField()
    space_id = serializers.UUIDField()
    space_ids = serializers.SerializerMethodField(help_text="Espaces simples occupés")
    starts_at = LocalMoment()
    ends_at = LocalMoment()
    held_from = serializers.SerializerMethodField(help_text="Début du montage")
    held_to = serializers.SerializerMethodField(help_text="Fin du démontage")
    guests = serializers.IntegerField()
    option_until = LocalMoment(source="booking.option_until", default=None, allow_null=True)
    version = serializers.IntegerField()

    def get_title(self, row) -> str:
        return row.booking.title if row.booking_id else row.label

    @extend_schema_field(serializers.ChoiceField(choices=STATES))
    def get_state(self, row):
        return state_of(row)

    @extend_schema_field(serializers.ListField(child=serializers.UUIDField()))
    def get_space_ids(self, row):
        return [str(o.space_id) for o in row.occupations.all()]

    def _edge(self, row, field):
        found = [getattr(o, field) for o in row.occupations.all()]
        return found[0].astimezone(self.context["zone"]).strftime(LOCAL)

    def get_held_from(self, row) -> str:
        return self._edge(row, "starts_at")

    def get_held_to(self, row) -> str:
        return self._edge(row, "ends_at")


class EventCalendarSerializer(serializers.Serializer):
    now = LocalMoment()
    spaces = CalendarSpaceSerializer(many=True)
    slots = CalendarSlotSerializer(many=True)


class CalendarFilter(serializers.Serializer):
    start = serializers.DateField()
    end = serializers.DateField(help_text="Dernier jour montré")

    def validate(self, values):
        if not 0 <= (values["end"] - values["start"]).days < LONGEST_VIEW:
            raise serializers.ValidationError("Demandez de 1 à 62 jours.")
        return values


@headers
class CalendarView(EventsView):
    required = {"GET": VIEW}

    @extend_schema(parameters=[CalendarFilter], responses=EventCalendarSerializer)
    def get(self, request):
        values, zone = asked(CalendarFilter, request), self.zone()
        midnight = datetime.time(tzinfo=zone)
        start = datetime.datetime.combine(values["start"], midnight)
        end = datetime.datetime.combine(values["end"] + datetime.timedelta(days=1), midnight)
        rows = slots.between(self.establishment_id, start, end)
        shown = spaces.of_place(self.establishment_id).exclude(status=Space.Status.ARCHIVED)
        data = {
            "now": datetime.datetime.now(datetime.UTC),
            "spaces": shown.prefetch_related("parts__simple").order_by("is_composite", "code"),
            "slots": rows.select_related("booking__customer").prefetch_related("occupations"),
        }
        return Response(EventCalendarSerializer(data, context={"zone": zone}).data)


class AvailabilityFilter(serializers.Serializer):
    starts_at = LocalMoment()
    ends_at = LocalMoment()
    layout = serializers.ChoiceField(choices=Layout.choices, required=False, allow_blank=True)
    guests = serializers.IntegerField(required=False, min_value=0, default=0)
    setup_minutes = serializers.IntegerField(required=False, min_value=0, max_value=10_080)
    teardown_minutes = serializers.IntegerField(required=False, min_value=0, max_value=10_080)
    slot_id = serializers.UUIDField(required=False, help_text="Créneau que l'on modifie")


class AvailabilityConflictSerializer(serializers.Serializer):
    label = serializers.CharField()
    kind = serializers.ChoiceField(choices=Slot.Kind.choices)
    starts_at = LocalMoment()
    ends_at = LocalMoment()


class FreePeriodSerializer(serializers.Serializer):
    starts_at = LocalMoment()
    ends_at = LocalMoment()


class SpaceAvailabilitySerializer(serializers.Serializer):
    space_id = serializers.UUIDField(source="space.pk")
    name = serializers.CharField(source="space.name")
    state = serializers.ChoiceField(choices=AVAILABILITY)
    capacity = serializers.IntegerField(allow_null=True)
    setup_minutes = serializers.IntegerField()
    teardown_minutes = serializers.IntegerField()
    conflicts = AvailabilityConflictSerializer(many=True)
    nearest = FreePeriodSerializer(many=True)
    warnings = serializers.ListField(
        child=serializers.ChoiceField(
            choices=[("hors_horaires", "Hors horaires"), ("bruit", "Heure limite de bruit")]
        )
    )


class ResourceLeftSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    name = serializers.CharField()
    quantity = serializers.IntegerField()
    left = serializers.IntegerField(help_text="Encore libres pendant tout le créneau")


class EventAvailabilitySerializer(serializers.Serializer):
    spaces = SpaceAvailabilitySerializer(many=True)
    resources = ResourceLeftSerializer(many=True)


@headers
class AvailabilityView(EventsView):
    required = {"GET": VIEW}

    @extend_schema(parameters=[AvailabilityFilter], responses=EventAvailabilitySerializer)
    def get(self, request):
        found = slots.availability(self.establishment_id, **asked(AvailabilityFilter, request))
        return Response(EventAvailabilitySerializer(found, context={"zone": self.zone()}).data)


# Dossiers.


class SlotResourceSerializer(serializers.Serializer):
    resource_id = serializers.UUIDField()
    quantity = serializers.IntegerField(min_value=1, max_value=1_000_000)


class SlotResourceRow(SlotResourceSerializer):
    name = serializers.CharField(source="resource.name")


class EventSlotSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    space_id = serializers.UUIDField()
    space = serializers.CharField(source="space.name")
    layout = serializers.ChoiceField(choices=Layout.choices)
    guests = serializers.IntegerField()
    starts_at = LocalMoment()
    ends_at = LocalMoment()
    setup_minutes = serializers.IntegerField()
    teardown_minutes = serializers.IntegerField()
    business_date = serializers.DateField()
    state = serializers.SerializerMethodField()
    resources = SlotResourceRow(many=True)
    warnings = serializers.SerializerMethodField()
    version = serializers.IntegerField()

    @extend_schema_field(serializers.ChoiceField(choices=STATES))
    def get_state(self, row):
        return state_of(row)

    @extend_schema_field(SpaceAvailabilitySerializer().fields["warnings"])
    def get_warnings(self, row):
        return slots.warnings(row.space, row.starts_at, row.ends_at)


class EventSlotInput(serializers.Serializer):
    space_id = serializers.UUIDField()
    layout = serializers.ChoiceField(choices=Layout.choices)
    guests = serializers.IntegerField(min_value=1, max_value=100_000)
    starts_at = LocalMoment()
    ends_at = LocalMoment()
    setup_minutes = serializers.IntegerField(
        required=False,
        allow_null=True,
        min_value=0,
        max_value=10_080,
        help_text="Vide : la durée réglée pour la disposition",
    )
    teardown_minutes = serializers.IntegerField(
        required=False, allow_null=True, min_value=0, max_value=10_080
    )
    resources = SlotResourceSerializer(many=True, required=False)
    second_rank = serializers.BooleanField(
        required=False, default=False, help_text="Se mettre derrière si l'espace est pris"
    )


class EventSlotEdit(EventSlotInput, EventVersionInput):
    pass


class EventBookingRowSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    number = serializers.CharField()
    title = serializers.CharField()
    type = serializers.ChoiceField(choices=Booking.Type.choices)
    customer = serializers.CharField(source="customer.display_name")
    starts_on = serializers.DateField()
    ends_on = serializers.DateField()
    expected = serializers.IntegerField()
    owner = serializers.SerializerMethodField()
    spaces = serializers.SerializerMethodField()
    status = serializers.ChoiceField(choices=Booking.Status.choices)
    option_until = LocalMoment(allow_null=True)
    second_rank = serializers.SerializerMethodField(help_text="Au moins un créneau attend")

    def get_owner(self, row) -> str:
        return self.context["names"].get(row.owner_id, "")

    @extend_schema_field(serializers.ListField(child=serializers.CharField()))
    def get_spaces(self, row):
        return list(dict.fromkeys(slot.space.name for slot in row.slots.all()))

    def get_second_rank(self, row) -> bool:
        waiting = any(not slot.is_blocking for slot in row.slots.all())
        return row.status == Booking.Status.OPTION and waiting


class EventQuoteRowSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    number = serializers.IntegerField()
    status = serializers.ChoiceField(choices=Quote.Status.choices)
    currency = serializers.CharField()
    total = serializers.SerializerMethodField()
    valid_until = serializers.DateField(allow_null=True)
    sent_at = LocalMoment(allow_null=True)
    accepted_at = LocalMoment(allow_null=True)

    def get_total(self, row) -> str:
        return str(money.quantize(row.total, row.currency))


def money_in(value, currency) -> str:
    return str(money.quantize(value, currency))


class EventInvoiceSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    number = serializers.CharField()
    status = serializers.ChoiceField(choices=Invoice.Status.choices)
    currency = serializers.CharField()
    total = serializers.SerializerMethodField()
    left = serializers.SerializerMethodField(help_text="Reste à payer")

    def get_total(self, row) -> str:
        return money_in(row.total, row.currency)

    def get_left(self, row) -> str:
        return money_in(payments.balance_due(row), row.currency)


class EventDepositSerializer(serializers.Serializer):
    """Encaissement du Socle rattaché au dossier."""

    id = serializers.UUIDField()
    number = serializers.CharField()
    method = serializers.CharField(source="method.name")
    received_at = LocalMoment()
    currency = serializers.CharField()
    amount = serializers.SerializerMethodField()
    value = serializers.SerializerMethodField(help_text="Reçu, dans la devise du contrat")
    available = serializers.SerializerMethodField(help_text="Ni affecté, ni rendu")
    awaits_validation = serializers.SerializerMethodField(help_text="Chèque ou virement à vérifier")

    def get_amount(self, row) -> str:
        return money_in(row.amount, row.currency)

    def get_value(self, row) -> str:
        currency = self.context["currency"]
        return money_in(deposits.value(row, currency), currency)

    def get_available(self, row) -> str:
        return money_in(payments.available(row), row.currency)

    def get_awaits_validation(self, row) -> bool:
        return row.status == row.Status.RECORDED


INSTALMENTS = [
    ("recue", "Reçue"),
    ("partielle", "Reçue en partie"),
    ("a_venir", "À venir"),
    ("depassee", "Dépassée"),
    ("solde", "Solde, sur la facture"),
]


class EventInstalmentSerializer(serializers.Serializer):
    id = serializers.UUIDField(source="row.pk")
    kind = serializers.ChoiceField(choices=Instalment.Kind.choices, source="row.kind")
    percent = serializers.SerializerMethodField()
    due_on = serializers.DateField(source="row.due_on", allow_null=True)
    currency = serializers.CharField(source="row.currency")
    amount = serializers.SerializerMethodField()
    left = serializers.SerializerMethodField()
    state = serializers.ChoiceField(choices=INSTALMENTS)

    @extend_schema_field(serializers.CharField(allow_null=True))
    def get_percent(self, state):
        percent = state["row"].percent
        return None if percent is None else f"{percent.normalize():f}"

    def get_amount(self, state) -> str:
        return money_in(state["row"].amount, state["row"].currency)

    def get_left(self, state) -> str:
        return money_in(state["left"], state["row"].currency)


class EventPenaltySerializer(serializers.Serializer):
    """Ce que coûterait une annulation aujourd'hui, selon le contrat signé."""

    days = serializers.IntegerField(help_text="Jours avant l'événement")
    kind = serializers.CharField(allow_blank=True)
    percent = serializers.SerializerMethodField()
    amount = serializers.SerializerMethodField()

    @extend_schema_field(serializers.CharField(allow_null=True))
    def get_percent(self, found):
        percent = found["percent"]
        return None if percent is None else f"{percent.normalize():f}"

    def get_amount(self, found) -> str:
        return money_in(found["amount"], found["currency"])


class EventReminderSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    due_on = serializers.DateField()
    amount = serializers.SerializerMethodField()
    currency = serializers.CharField()
    email = serializers.CharField(allow_blank=True)
    status = serializers.ChoiceField(choices=DepositReminder.Status.choices)
    created_at = LocalMoment()

    def get_amount(self, row) -> str:
        return money_in(row.amount, row.currency)


class EventContractSerializer(serializers.Serializer):
    quote_id = serializers.UUIDField(source="quote.pk")
    number = serializers.IntegerField(source="quote.number")
    currency = serializers.CharField(source="quote.currency")
    total = serializers.SerializerMethodField()
    received = serializers.SerializerMethodField()
    missing = serializers.SerializerMethodField(help_text="Demandé à ce jour et pas encore reçu")
    instalments = EventInstalmentSerializer(many=True)
    deposits = EventDepositSerializer(many=True)
    reminders = EventReminderSerializer(many=True)
    penalty = EventPenaltySerializer(allow_null=True)

    def get_total(self, data) -> str:
        return money_in(data["quote"].total, self.context["currency"])

    def get_received(self, data) -> str:
        return money_in(data["received"], self.context["currency"])

    def get_missing(self, data) -> str:
        return money_in(data["missing"], self.context["currency"])


class EventBookingSerializer(EventBookingRowSerializer):
    customer_id = serializers.UUIDField()
    contact_name = serializers.CharField(allow_blank=True)
    contact_phone = serializers.CharField(allow_blank=True)
    owner_id = serializers.UUIDField(allow_null=True)
    source = serializers.CharField(allow_blank=True)
    notes = serializers.CharField(allow_blank=True)
    lost_reason = serializers.CharField(allow_blank=True)
    contract = serializers.SerializerMethodField(help_text="Vide sans devis accepté")
    confirmed_at = LocalMoment(allow_null=True)
    confirmed_by = serializers.SerializerMethodField()
    unpaid_reason = serializers.CharField(allow_blank=True)
    guaranteed = serializers.IntegerField(allow_null=True)
    guaranteed_until = serializers.SerializerMethodField(
        help_text="Après cette date, le nombre garanti ne baisse plus"
    )
    started_at = LocalMoment(allow_null=True)
    present = serializers.IntegerField(allow_null=True)
    cancelled_at = LocalMoment(allow_null=True)
    cancel_reason = serializers.CharField(allow_blank=True)
    penalty_invoice = EventInvoiceSerializer(allow_null=True)
    invoice = EventInvoiceSerializer(allow_null=True)
    created_at = LocalMoment()
    created_by = serializers.SerializerMethodField()
    slots = EventSlotSerializer(many=True)
    quotes = serializers.SerializerMethodField(help_text="La version la plus récente d'abord")
    default_until = serializers.SerializerMethodField(
        help_text="Échéance proposée pour une nouvelle option"
    )
    version = serializers.IntegerField()

    def get_created_by(self, row) -> str:
        return self.context["names"].get(row.created_by_id, "")

    def get_confirmed_by(self, row) -> str:
        return self.context["names"].get(row.confirmed_by_id, "")

    @extend_schema_field(serializers.DateField())
    def get_guaranteed_until(self, row):
        return outcome.guaranteed_until(row).isoformat()

    @extend_schema_field(EventContractSerializer(allow_null=True))
    def get_contract(self, row):
        quote = deposits.contract(row)
        if quote is None:
            return None
        day = quotes.today(row.establishment_id)
        received = deposits.total(row, quote.currency)
        instalments = deposits.states(row, day, received)
        data = {
            "quote": quote,
            "received": received,
            "missing": deposits.missing(row, day),
            "instalments": instalments,
            "deposits": deposits.of(row),
            "reminders": row.reminders.order_by("-created_at"),
            "penalty": outcome.penalty(row, quote, day) if row.status in outcome.SIGNED else None,
        }
        context = {**self.context, "currency": quote.currency}
        return EventContractSerializer(data, context=context).data

    @extend_schema_field(EventQuoteRowSerializer(many=True))
    def get_quotes(self, row):
        rows = row.quotes.order_by("-number")
        return EventQuoteRowSerializer(rows, many=True, context=self.context).data

    def get_default_until(self, row) -> str:
        return options.default_until(row).astimezone(self.context["zone"]).strftime(LOCAL)


class EventBookingBase(serializers.Serializer):
    title = serializers.CharField(max_length=150)
    type = serializers.ChoiceField(choices=Booking.Type.choices)
    customer_id = serializers.UUIDField()
    contact_name = serializers.CharField(max_length=150, required=False, allow_blank=True)
    contact_phone = serializers.CharField(max_length=30, required=False, allow_blank=True)
    starts_on = serializers.DateField()
    ends_on = serializers.DateField()
    expected = serializers.IntegerField(min_value=1, max_value=100_000)
    owner_id = serializers.UUIDField(required=False, allow_null=True)
    source = serializers.CharField(max_length=80, required=False, allow_blank=True)
    notes = serializers.CharField(max_length=4000, required=False, allow_blank=True)


class EventBookingInput(EventBookingBase):
    slot = EventSlotInput(required=False, allow_null=True)


class EventBookingEdit(EventBookingBase, EventVersionInput):
    pass


class EventOptionInput(EventVersionInput):
    until = LocalMoment(required=False, allow_null=True)
    second_rank = serializers.BooleanField(required=False, default=False)


class EventOptionExtendInput(EventVersionInput):
    until = LocalMoment()


class EventLoseInput(EventVersionInput):
    reason = serializers.CharField(max_length=300)


class EventBookingFilter(serializers.Serializer):
    status = serializers.ChoiceField(
        choices=Booking.Status.choices, required=False, allow_blank=True
    )
    search = serializers.CharField(required=False, allow_blank=True, max_length=100)
    owner = serializers.UUIDField(required=False)
    start = serializers.DateField(required=False)
    end = serializers.DateField(required=False)


class EventPersonSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    name = serializers.CharField()


class EventOptionsSerializer(serializers.Serializer):
    today = serializers.DateField(help_text="Date d'exploitation")
    currency = serializers.CharField()
    option_days = serializers.IntegerField()
    owners = EventPersonSerializer(many=True)


class EventBookingPageSerializer(serializers.Serializer):
    count = serializers.IntegerField()
    next = serializers.CharField(allow_null=True)
    previous = serializers.CharField(allow_null=True)
    results = EventBookingRowSerializer(many=True)


class BookingBase(EventsView):
    def context(self, rows) -> dict:
        ids = {
            person
            for row in rows
            for person in (row.owner_id, row.created_by_id, row.confirmed_by_id)
        }
        people = User.objects.filter(pk__in=ids - {None})
        return {
            "zone": self.zone(),
            "names": {u.pk: f"{u.first_name} {u.last_name}".strip() for u in people},
        }

    def shown(self, pk, status=200):
        lines = Slot.objects.select_related("space", "booking").order_by("starts_at", "pk")
        row = (
            Booking.objects.select_related("customer", "invoice", "penalty_invoice")
            .prefetch_related(Prefetch("slots", lines.prefetch_related("resources__resource")))
            .get(pk=pk, establishment_id=self.establishment_id)
        )
        data = EventBookingSerializer(row, context=self.context([row])).data
        return Response(data, status=status)


@headers
class OptionsView(EventsView):
    required = {"GET": VIEW}

    @extend_schema(responses=EventOptionsSerializer)
    def get(self, request):
        place = self.establishment_id
        data = {
            "today": sequences.operating_date(Establishment.objects.get(pk=place)),
            "currency": approvals.currency_of(place),
            "option_days": parameters.get(options.DAYS, place),
            "owners": [
                {"id": m.user_id, "name": f"{m.user.first_name} {m.user.last_name}".strip()}
                for m in bookings.owners(place)
            ],
        }
        return Response(EventOptionsSerializer(data).data)


@headers
class BookingListView(BookingBase):
    required = {"GET": VIEW, "POST": CREATE}

    @extend_schema(
        operation_id="event_bookings_list",
        parameters=[EventBookingFilter, OpenApiParameter("page", int)],
        responses=EventBookingPageSerializer,
    )
    def get(self, request):
        rows = bookings.listing(self.establishment_id, **asked(EventBookingFilter, request))
        paginator = DefaultPagination()
        page = paginator.paginate_queryset(
            rows.prefetch_related("slots__space"), request, view=self
        )
        data = EventBookingRowSerializer(page, many=True, context=self.context(page)).data
        return paginator.get_paginated_response(data)

    @extend_schema(request=EventBookingInput, responses={201: EventBookingSerializer})
    def post(self, request):
        row = bookings.create(
            self.establishment_id,
            created_by=request.user.pk,
            **valid(EventBookingInput, request),
        )
        return self.shown(row.pk, 201)


@headers
class BookingView(BookingBase):
    required = {"GET": VIEW, "PUT": EDIT}

    @extend_schema(responses=EventBookingSerializer)
    def get(self, request, pk):
        return self.shown(pk)

    @extend_schema(request=EventBookingEdit, responses=EventBookingSerializer)
    def put(self, request, pk):
        self.here(Booking, pk)
        values = valid(EventBookingEdit, request)
        bookings.update(pk, expected_version=values.pop("version"), **values)
        return self.shown(pk)


@headers
class BookingOptionView(BookingBase):
    required = {"POST": EDIT, "PUT": EDIT, "DELETE": EDIT}

    @extend_schema(request=EventOptionInput, responses=EventBookingSerializer)
    def post(self, request, pk):
        self.here(Booking, pk)
        values = valid(EventOptionInput, request)
        options.take(pk, expected_version=values.pop("version"), **values)
        return self.shown(pk)

    @extend_schema(request=EventOptionExtendInput, responses=EventBookingSerializer)
    def put(self, request, pk):
        self.here(Booking, pk)
        values = valid(EventOptionExtendInput, request)
        options.extend(pk, expected_version=values["version"], until=values["until"])
        return self.shown(pk)

    @extend_schema(parameters=[EventVersionInput], responses=EventBookingSerializer)
    def delete(self, request, pk):
        self.here(Booking, pk)
        options.release(pk, expected_version=asked(EventVersionInput, request)["version"])
        return self.shown(pk)


@headers
class BookingLoseView(BookingBase):
    required = {"POST": EDIT}

    @extend_schema(request=EventLoseInput, responses=EventBookingSerializer)
    def post(self, request, pk):
        self.here(Booking, pk)
        values = valid(EventLoseInput, request)
        bookings.lose(pk, expected_version=values["version"], reason=values["reason"])
        return self.shown(pk)


@headers
class BookingReopenView(BookingBase):
    required = {"POST": EDIT}

    @extend_schema(request=EventVersionInput, responses=EventBookingSerializer)
    def post(self, request, pk):
        self.here(Booking, pk)
        bookings.reopen(pk, expected_version=valid(EventVersionInput, request)["version"])
        return self.shown(pk)


@headers
class BookingSlotsView(BookingBase):
    required = {"POST": EDIT}

    @extend_schema(request=EventSlotInput, responses={201: EventBookingSerializer})
    def post(self, request, pk):
        self.here(Booking, pk)
        slots.add(pk, created_by=request.user.pk, **valid(EventSlotInput, request))
        return self.shown(pk, 201)


@headers
class BookingSlotView(BookingBase):
    required = {"PUT": EDIT, "DELETE": EDIT}

    def slot(self, pk, slot_id):
        return Slot.objects.get(pk=slot_id, booking_id=pk, establishment_id=self.establishment_id)

    @extend_schema(request=EventSlotEdit, responses=EventBookingSerializer)
    def put(self, request, pk, slot_id):
        self.slot(pk, slot_id)
        values = valid(EventSlotEdit, request)
        slots.update(slot_id, expected_version=values.pop("version"), **values)
        return self.shown(pk)

    @extend_schema(parameters=[EventVersionInput], responses=EventBookingSerializer)
    def delete(self, request, pk, slot_id):
        self.slot(pk, slot_id)
        slots.remove(slot_id, expected_version=asked(EventVersionInput, request)["version"])
        return self.shown(pk)


# Usage interne et travaux.


class SpaceBlockInput(serializers.Serializer):
    space_id = serializers.UUIDField()
    kind = serializers.ChoiceField(
        choices=[(Slot.Kind.INTERNAL, "Usage interne"), (Slot.Kind.WORKS, "Travaux")]
    )
    label = serializers.CharField(max_length=150)
    starts_at = LocalMoment()
    ends_at = LocalMoment()


@headers
class BlockListView(EventsView):
    required = {"POST": EDIT}

    @extend_schema(request=SpaceBlockInput, responses={201: CalendarSlotSerializer})
    def post(self, request):
        row = slots.block(
            self.establishment_id, created_by=request.user.pk, **valid(SpaceBlockInput, request)
        )
        data = CalendarSlotSerializer(row, context={"zone": self.zone()}).data
        return Response(data, status=201)


@headers
class BlockView(EventsView):
    required = {"DELETE": EDIT}

    @extend_schema(parameters=[EventVersionInput], responses={204: None})
    def delete(self, request, pk):
        self.here(Slot, pk)
        slots.unblock(pk, expected_version=asked(EventVersionInput, request)["version"])
        return Response(status=204)
