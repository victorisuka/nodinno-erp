"""Folios et charges d'un séjour : /api/v1/pms/… (spécifications du PMS, section 8 ; P-L6)."""

from drf_spectacular.utils import extend_schema, extend_schema_field
from rest_framework import serializers
from rest_framework.response import Response

from apps.socle.services import money

from .models import Charge, Folio, Stay
from .reservation_views import scoped
from .services import dining, folios
from .views import PmsView, headers, valid


def text(value, code):
    return str(money.quantize(value, code))


class ChargeSerializer(serializers.ModelSerializer):
    total_ht = serializers.SerializerMethodField()
    total = serializers.SerializerMethodField()
    unit_price = serializers.SerializerMethodField()
    quantity = serializers.DecimalField(max_digits=18, decimal_places=2)
    cancelled = serializers.SerializerMethodField()

    class Meta:
        model = Charge
        fields = [
            "id",
            "operating_date",
            "kind",
            "origin",
            "label",
            "family",
            "quantity",
            "unit_price",
            "total_ht",
            "total",
            "night_date",
            "reverses_id",
            "reason",
            "cancelled",
        ]

    def get_total_ht(self, charge) -> str:
        return text(charge.total_ht, self.context["currency"])

    def get_total(self, charge) -> str:
        return text(charge.total, self.context["currency"])

    def get_unit_price(self, charge) -> str:
        return text(charge.unit_price, self.context["currency"])

    def get_cancelled(self, charge) -> bool:
        """Annulée ou transférée : elle et sa charge inverse s'effacent sur ce folio."""
        return charge.pk in self.context["cancelled"]


class FolioSerializer(serializers.Serializer):
    id = serializers.UUIDField(source="folio.id")
    sequence = serializers.IntegerField(source="folio.sequence")
    payer_id = serializers.UUIDField(source="folio.payer_id")
    payer_name = serializers.CharField(source="folio.payer.display_name")
    status = serializers.CharField(source="folio.status")
    routes = serializers.ListField(child=serializers.CharField(), source="folio.routes")
    invoice_id = serializers.UUIDField(source="folio.invoice_id", allow_null=True)
    invoice_number = serializers.CharField(source="folio.invoice.number", default=None)
    charged = serializers.SerializerMethodField()
    credit = serializers.SerializerMethodField()
    balance = serializers.SerializerMethodField()
    # Nuitées encore à poster (au départ) : à prévoir dans l'encaissement.
    pending_nights = serializers.SerializerMethodField()
    currency = serializers.SerializerMethodField()
    charges = serializers.SerializerMethodField()

    def get_currency(self, row) -> str:
        return self.context["currency"]

    def get_charged(self, row) -> str:
        return text(row["charged"], self.context["currency"])

    def get_credit(self, row) -> str:
        return text(row["credit"], self.context["currency"])

    def get_balance(self, row) -> str:
        return text(row["balance"], self.context["currency"])

    def get_pending_nights(self, row) -> str:
        return text(row["pending"], self.context["currency"])

    @extend_schema_field(ChargeSerializer(many=True))
    def get_charges(self, row):
        rows = row["charges"]
        cancelled = {c.reverses_id for c in rows if c.reverses_id} | {
            c.pk for c in rows if c.reverses_id
        }
        context = {**self.context, "cancelled": cancelled}
        return ChargeSerializer(rows, many=True, context=context).data


class OpenFolioInput(serializers.Serializer):
    payer_id = serializers.UUIDField()
    routes = serializers.ListField(
        child=serializers.ChoiceField(choices=Charge.Kind.choices), required=False
    )


class RoutesInput(serializers.Serializer):
    routes = serializers.ListField(child=serializers.ChoiceField(choices=Charge.Kind.choices))


class ServiceInput(serializers.Serializer):
    label = serializers.CharField(max_length=200)
    quantity = serializers.DecimalField(max_digits=12, decimal_places=4, min_value=0)
    unit_price = serializers.DecimalField(max_digits=18, decimal_places=4)
    family = serializers.CharField(max_length=40)
    folio_id = serializers.UUIDField(required=False, allow_null=True)
    reason = serializers.CharField(max_length=200, required=False, allow_blank=True)
    # Accord d'un responsable pour dépasser le plafond du payeur (RG-FOL-07).
    accept_over_limit = serializers.BooleanField(required=False, default=False)


class TimeSupplementInput(serializers.Serializer):
    which = serializers.ChoiceField(choices=list(folios.TIME_SUPPLEMENTS))
    folio_id = serializers.UUIDField(required=False, allow_null=True)


class ReasonInput(serializers.Serializer):
    reason = serializers.CharField(max_length=200, required=False, allow_blank=True)


class TransferInput(ReasonInput):
    folio_id = serializers.UUIDField()
    accept_over_limit = serializers.BooleanField(required=False, default=False)


class RoomChargesSerializer(serializers.ModelSerializer):
    mode = serializers.ChoiceField(source="room_charges", choices=Stay.RoomCharges.choices)
    reason = serializers.CharField(source="room_charges_reason")

    class Meta:
        model = Stay
        fields = ["mode", "reason"]


class RoomChargesInput(serializers.Serializer):
    mode = serializers.ChoiceField(choices=Stay.RoomCharges.choices)
    reason = serializers.CharField(max_length=200, required=False, allow_blank=True, default="")


def _folios(view, pk):
    reservation = scoped(view).get(pk=pk)
    stay = Stay.objects.filter(reservation=reservation).first()
    rows = folios.summary(stay) if stay else []
    return Response(
        FolioSerializer(rows, many=True, context={"currency": reservation.currency}).data
    )


def _folio(view, pk) -> Folio:
    return Folio.objects.get(pk=pk, stay__establishment_id=view.establishment_id)


def _charge(view, pk) -> Charge:
    return Charge.objects.get(pk=pk, stay__establishment_id=view.establishment_id)


@headers
class FolioListView(PmsView):
    """Folios du séjour, charges et soldes ; ouverture d'un folio pour un autre payeur."""

    required = {"GET": "folio.view", "POST": "folio.post"}

    @extend_schema(responses=FolioSerializer(many=True))
    def get(self, request, pk):
        return _folios(self, pk)

    @extend_schema(request=OpenFolioInput, responses=FolioSerializer(many=True))
    def post(self, request, pk):
        reservation = scoped(self).get(pk=pk)
        data = valid(OpenFolioInput, request)
        stay = folios._stay(reservation.pk)
        folios.open_folio(stay, payer_id=data["payer_id"], routes=data.get("routes", []))
        return _folios(self, pk)


@headers
class RoomChargesView(PmsView):
    """Le client peut-il mettre ses additions sur la chambre ? (POS, 7.2)"""

    required = {"GET": "folio.view", "PUT": "folio.post"}

    @extend_schema(responses=RoomChargesSerializer)
    def get(self, request, pk):
        stay = folios._stay(scoped(self).get(pk=pk).pk, open_only=False)
        return Response(RoomChargesSerializer(stay).data)

    @extend_schema(request=RoomChargesInput, responses=RoomChargesSerializer)
    def put(self, request, pk):
        scoped(self).get(pk=pk)
        stay = dining.set_charging(
            pk,
            may_exceed=self.rights.has("credit.override", self.establishment_id),
            **valid(RoomChargesInput, request),
        )
        return Response(RoomChargesSerializer(stay).data)


@headers
class FolioRoutesView(PmsView):
    required = {"POST": "folio.post"}

    @extend_schema(request=RoutesInput, responses={204: None})
    def post(self, request, pk):
        _folio(self, pk)
        folios.set_routes(pk, valid(RoutesInput, request)["routes"])
        return Response(status=204)


@headers
class PostServiceView(PmsView):
    """Service ou ajustement saisi (8.3) ; négatif, il exige un motif."""

    required = {"POST": "folio.post"}

    @extend_schema(request=ServiceInput, responses=FolioSerializer(many=True))
    def post(self, request, pk):
        scoped(self).get(pk=pk)
        data = valid(ServiceInput, request)
        folios.post_service(
            pk, may_exceed=self.rights.has("credit.override", self.establishment_id), **data
        )
        return _folios(self, pk)


@headers
class PostSupplementView(PmsView):
    required = {"POST": "folio.post"}

    @extend_schema(request=TimeSupplementInput, responses=FolioSerializer(many=True))
    def post(self, request, pk):
        scoped(self).get(pk=pk)
        data = valid(TimeSupplementInput, request)
        folios.post_time_supplement(pk, data["which"], folio_id=data.get("folio_id"))
        return _folios(self, pk)


@headers
class PostNightsView(PmsView):
    """Nuitées des nuits déjà passées, au prix copié ; une seule fois par nuit."""

    required = {"POST": "folio.post"}

    @extend_schema(request=None, responses=FolioSerializer(many=True))
    def post(self, request, pk):
        scoped(self).get(pk=pk)
        folios.post_due_nights(pk)
        return _folios(self, pk)


@headers
class CorrectChargeView(PmsView):
    required = {"POST": "folio.post"}

    @extend_schema(request=ReasonInput, responses={204: None})
    def post(self, request, pk):
        _charge(self, pk)
        folios.correct(pk, reason=valid(ReasonInput, request).get("reason", ""))
        return Response(status=204)


@headers
class TransferChargeView(PmsView):
    required = {"POST": "folio.transfer"}

    @extend_schema(request=TransferInput, responses={204: None})
    def post(self, request, pk):
        _charge(self, pk)
        data = valid(TransferInput, request)
        _folio(self, data["folio_id"])
        folios.transfer(
            pk,
            folio_id=data["folio_id"],
            reason=data.get("reason", ""),
            accept_over_limit=data["accept_over_limit"],
            may_exceed=self.rights.has("credit.override", self.establishment_id),
        )
        return Response(status=204)


@headers
class InvoiceFolioView(PmsView):
    """Facture le folio maintenant (8.2) ; les charges suivantes iront sur un autre folio."""

    required = {"POST": "folio.post"}

    @extend_schema(request=None, responses={204: None})
    def post(self, request, pk):
        _folio(self, pk)
        folios.invoice(pk, held=self.rights)
        return Response(status=204)
