"""Contingent de chambres d'un dossier : /api/v1/events/bookings/…/lodging (10.3, E206)."""

from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.response import Response

from .models import Booking, Lodging
from .quote_views import amount_field, price
from .services import lodging
from .views import EDIT, VIEW, EventsView, EventVersionInput, headers, valid

MOST_ROOMS = 100


class LodgingLineSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    room_type_id = serializers.UUIDField(source="room_type_ref")
    room_type = serializers.CharField(source="room_type_name")
    plan_id = serializers.UUIDField(source="plan_ref")
    plan = serializers.CharField(source="plan_name")
    arrival = serializers.DateField()
    departure = serializers.DateField()
    rooms = serializers.IntegerField()
    adults = serializers.IntegerField()
    price = serializers.SerializerMethodField(help_text="Prix négocié d'une nuit")
    currency = serializers.CharField()
    granted = serializers.IntegerField()
    released = serializers.IntegerField()
    reason = serializers.CharField(help_text="Pourquoi il en manque")

    def get_price(self, row) -> str:
        return price(row.price, row.currency)


class LodgingRequestSerializer(serializers.Serializer):
    version = serializers.IntegerField()
    status = serializers.ChoiceField(choices=Lodging.Status.choices)
    billing = serializers.ChoiceField(choices=Lodging.Billing.choices)
    release_on = serializers.DateField()
    answer = serializers.CharField(help_text="Refus de toute la demande")
    asked_at = serializers.DateTimeField(allow_null=True)


class LodgingTypeSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    name = serializers.CharField()
    max_adults = serializers.IntegerField()


class LodgingPlanSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    name = serializers.CharField()


class LodgingGroupSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    number = serializers.CharField()
    release_on = serializers.DateField(allow_null=True)


class LodgingSituationSerializer(serializers.Serializer):
    room_type = serializers.CharField()
    arrival = serializers.DateField()
    departure = serializers.DateField()
    held = serializers.IntegerField(help_text="Chambres retenues par l'hôtel")
    named = serializers.IntegerField(help_text="Prises : l'occupant est connu")
    arrived = serializers.IntegerField()
    unnamed = serializers.IntegerField(help_text="Restantes : sans nom")
    freed = serializers.IntegerField(help_text="Annulées ou rendues à la vente")


class LodgingQuotedSerializer(serializers.Serializer):
    label = serializers.CharField()
    quantity = serializers.SerializerMethodField()

    def get_quantity(self, row) -> str:
        return f"{row.quantity.normalize():f}"


class LodgingSerializer(serializers.Serializer):
    available = serializers.BooleanField(help_text="L'hébergement est actif ici")
    currency = serializers.CharField()
    lodging = LodgingRequestSerializer(allow_null=True)
    lines = LodgingLineSerializer(many=True)
    quoted = LodgingQuotedSerializer(many=True, help_text="Hébergement au devis")
    types = LodgingTypeSerializer(many=True)
    plans = LodgingPlanSerializer(many=True)
    groups = LodgingGroupSerializer(many=True)
    situation = LodgingSituationSerializer(many=True)
    unnamed = serializers.IntegerField()


class LodgingLineInput(serializers.Serializer):
    room_type_id = serializers.UUIDField()
    plan_id = serializers.UUIDField()
    arrival = serializers.DateField()
    departure = serializers.DateField()
    rooms = serializers.IntegerField(min_value=1, max_value=MOST_ROOMS)
    adults = serializers.IntegerField(min_value=1, max_value=20)
    price = amount_field()


class LodgingInput(serializers.Serializer):
    version = serializers.IntegerField(allow_null=True, help_text="Vide pour une première demande")
    billing = serializers.ChoiceField(choices=Lodging.Billing.choices)
    release_on = serializers.DateField()
    lines = LodgingLineInput(many=True, allow_empty=False, max_length=20)


class LodgingBase(EventsView):
    def shown(self, pk):
        return Response(LodgingSerializer(lodging.view(Booking.objects.get(pk=pk))).data)


@headers
class LodgingView(LodgingBase):
    required = {"GET": VIEW, "PUT": EDIT}

    @extend_schema(responses=LodgingSerializer)
    def get(self, request, pk):
        self.here(Booking, pk)
        return self.shown(pk)

    @extend_schema(request=LodgingInput, responses=LodgingSerializer)
    def put(self, request, pk):
        self.here(Booking, pk)
        values = valid(LodgingInput, request)
        lodging.save(pk, expected_version=values.pop("version"), **values)
        return self.shown(pk)


@headers
class LodgingAskView(LodgingBase):
    required = {"POST": EDIT}

    @extend_schema(request=EventVersionInput, responses=LodgingSerializer)
    def post(self, request, pk):
        self.here(Booking, pk)
        lodging.ask(pk, expected_version=valid(EventVersionInput, request)["version"])
        return self.shown(pk)


@headers
class LodgingReleaseView(LodgingBase):
    """Rendre à l'hôtel les chambres sans nom, avant la date."""

    required = {"POST": EDIT}

    @extend_schema(request=EventVersionInput, responses=LodgingSerializer)
    def post(self, request, pk):
        self.here(Booking, pk)
        lodging.release(pk, expected_version=valid(EventVersionInput, request)["version"])
        return self.shown(pk)
