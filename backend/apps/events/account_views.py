"""Confirmation, annulation, acomptes, compte et facture : /api/v1/events/… (9.3 à 10.6)."""

from drf_spectacular.utils import extend_schema, extend_schema_field
from rest_framework import serializers
from rest_framework.response import Response

from .models import Booking, Instalment, Supplement
from .quote_views import QuoteTaxSerializer, amount_field, price, quantity_field
from .services import account, bookings, deposits, outcome, quotes, tabs
from .views import (
    EDIT,
    VIEW,
    BookingBase,
    EventBookingRowSerializer,
    EventBookingSerializer,
    EventDepositSerializer,
    EventInstalmentSerializer,
    EventsView,
    EventVersionInput,
    headers,
    money_in,
    valid,
)

CONFIRM, CANCEL, BILL = "event.confirm", "event.cancel", "event.bill"
# Confirmer sans acompte, lever une pénalité.
OVERRIDE = "event.override"


class EventConfirmInput(EventVersionInput):
    reason = serializers.CharField(
        max_length=300,
        required=False,
        allow_blank=True,
        help_text="Pour confirmer sans l'acompte demandé",
    )


class EventCancelInput(EventVersionInput):
    reason = serializers.CharField(max_length=300)
    waive = serializers.BooleanField(required=False, default=False, help_text="Lever la pénalité")


class EventGuaranteeInput(EventVersionInput):
    guests = serializers.IntegerField(min_value=1, max_value=100_000)


class EventPresentInput(EventVersionInput):
    present = serializers.IntegerField(min_value=0, max_value=100_000)
    returned = serializers.BooleanField(
        required=False, allow_null=True, default=None, help_text="Matériel compté au retour"
    )
    return_note = serializers.CharField(max_length=500, required=False, allow_blank=True)


class DepositRemindInput(serializers.Serializer):
    email = serializers.EmailField(required=False, allow_blank=True)
    message = serializers.CharField(max_length=2000, required=False, allow_blank=True)


class EventChargeInput(serializers.Serializer):
    label = serializers.CharField(max_length=200)
    on_date = serializers.DateField(required=False, allow_null=True)
    quantity = quantity_field()
    unit_price = amount_field()
    sales_family = serializers.CharField(max_length=40)

    def validate_quantity(self, value):
        if value <= 0:
            raise serializers.ValidationError("Quantité positive attendue.")
        return value


class EventInvoiceInput(EventVersionInput):
    total = serializers.DecimalField(
        max_digits=18, decimal_places=4, help_text="Total relu sur le compte"
    )


class AccountLineSerializer(serializers.Serializer):
    supplement_id = serializers.UUIDField(source="supplement.pk", default=None, allow_null=True)
    consumed = serializers.SerializerMethodField(help_text="Venue d'une addition du restaurant")
    label = serializers.CharField()
    on_date = serializers.DateField(allow_null=True)
    per_person = serializers.BooleanField()
    unit_price = serializers.SerializerMethodField()
    discount_percent = serializers.SerializerMethodField()
    planned = serializers.SerializerMethodField(help_text="Quantité du devis")
    planned_ht = serializers.SerializerMethodField()
    count = serializers.SerializerMethodField(help_text="Quantité facturée")
    total_ht = serializers.SerializerMethodField()

    def get_consumed(self, row) -> bool:
        return row["group"] == "consommation"

    def get_unit_price(self, row) -> str:
        return price(row["unit_price"], self.context["currency"])

    def get_discount_percent(self, row) -> str:
        return f"{row['discount_percent'].normalize():f}"

    def get_planned(self, row) -> str:
        return f"{row['planned'].normalize():f}"

    def get_planned_ht(self, row) -> str:
        return money_in(row["planned_ht"], self.context["currency"])

    def get_count(self, row) -> str:
        return f"{row['count'].normalize():f}"

    def get_total_ht(self, row) -> str:
        return money_in(row["total_ht"], self.context["currency"])


class AccountLodgingSerializer(serializers.Serializer):
    label = serializers.CharField()
    on_date = serializers.DateField(allow_null=True)
    count = serializers.SerializerMethodField()

    get_count = AccountLineSerializer.get_count


class EventAccountSerializer(serializers.Serializer):
    """Prévu, réel, acomptes et reste (E207)."""

    status = serializers.ChoiceField(choices=Booking.Status.choices, source="booking.status")
    version = serializers.IntegerField(source="booking.version")
    title = serializers.CharField(source="booking.title")
    number = serializers.CharField(source="booking.number")
    starts_on = serializers.DateField(source="booking.starts_on")
    can_finish = serializers.BooleanField(help_text="L'événement a commencé")
    guaranteed = serializers.IntegerField(source="booking.guaranteed", allow_null=True)
    present = serializers.IntegerField(source="booking.present", allow_null=True)
    guests = serializers.IntegerField(help_text="Nombre facturé")
    needs_return = serializers.BooleanField(help_text="Matériel sorti, pas encore noté rendu")
    returned = serializers.SerializerMethodField()
    return_note = serializers.CharField(source="booking.return_note", allow_blank=True)
    currency = serializers.CharField(source="quote.currency")
    quote_total = serializers.SerializerMethodField()
    lines = AccountLineSerializer(many=True)
    lodging = AccountLodgingSerializer(many=True, help_text="Facturé par l'hôtel")
    taxes = serializers.SerializerMethodField()
    total_ht = serializers.SerializerMethodField()
    total = serializers.SerializerMethodField()
    deposits = EventDepositSerializer(many=True)
    paid = serializers.SerializerMethodField()
    left = serializers.SerializerMethodField(help_text="Négatif : à rendre au client")
    open_orders = serializers.IntegerField(
        help_text="Additions encore ouvertes au point de vente : elles retiennent la facture"
    )

    def _money(self, value) -> str:
        return money_in(value, self.context["currency"])

    def get_returned(self, data) -> bool:
        return data["booking"].returned_at is not None

    def get_quote_total(self, data) -> str:
        return self._money(data["quote"].total)

    @extend_schema_field(QuoteTaxSerializer(many=True))
    def get_taxes(self, data):
        return [{"name": t["name"], "amount": self._money(t["amount"])} for t in data["taxes"]]

    def get_total_ht(self, data) -> str:
        return self._money(data["total_ht"])

    def get_total(self, data) -> str:
        return self._money(data["total"])

    def get_paid(self, data) -> str:
        return self._money(data["paid"])

    def get_left(self, data) -> str:
        return self._money(data["left"])


class DueInstalmentSerializer(EventInstalmentSerializer):
    booking_id = serializers.UUIDField(source="booking.pk")
    number = serializers.CharField(source="booking.number")
    title = serializers.CharField(source="booking.title")
    customer = serializers.CharField(source="booking.customer.display_name")


class EventDueSerializer(serializers.Serializer):
    """Options et acomptes, à venir ou dépassés (E208)."""

    options = EventBookingRowSerializer(many=True)
    instalments = DueInstalmentSerializer(many=True)


@headers
class BookingConfirmView(BookingBase):
    required = {"POST": CONFIRM}

    @extend_schema(request=EventConfirmInput, responses=EventBookingSerializer)
    def post(self, request, pk):
        self.here(Booking, pk)
        values = valid(EventConfirmInput, request)
        outcome.confirm(
            pk,
            expected_version=values["version"],
            reason=values.get("reason", ""),
            may_override=self.rights.has(OVERRIDE, self.establishment_id),
            user_id=request.user.pk,
        )
        return self.shown(pk)


@headers
class BookingCancelView(BookingBase):
    required = {"POST": CANCEL}

    @extend_schema(request=EventCancelInput, responses=EventBookingSerializer)
    def post(self, request, pk):
        self.here(Booking, pk)
        values = valid(EventCancelInput, request)
        outcome.cancel(
            pk,
            expected_version=values["version"],
            reason=values["reason"],
            waive=values["waive"],
            may_override=self.rights.has(OVERRIDE, self.establishment_id),
        )
        return self.shown(pk)


@headers
class BookingGuaranteeView(BookingBase):
    required = {"POST": EDIT}

    @extend_schema(request=EventGuaranteeInput, responses=EventBookingSerializer)
    def post(self, request, pk):
        self.here(Booking, pk)
        values = valid(EventGuaranteeInput, request)
        outcome.guarantee(pk, expected_version=values["version"], guests=values["guests"])
        return self.shown(pk)


@headers
class DepositRemindView(EventsView):
    """Relance du client par e-mail sur une échéance."""

    required = {"POST": EDIT}

    @extend_schema(request=DepositRemindInput, responses={204: None})
    def post(self, request, pk):
        Instalment.objects.get(pk=pk, booking__establishment_id=self.establishment_id)
        deposits.remind(pk, user_id=request.user.pk, **valid(DepositRemindInput, request))
        return Response(status=204)


@headers
class DueView(BookingBase):
    required = {"GET": VIEW}

    @extend_schema(responses=EventDueSerializer)
    def get(self, request):
        place = self.establishment_id
        held = list(
            bookings.listing(place, status=Booking.Status.OPTION).prefetch_related("slots__space")
        )
        data = {
            "options": held,
            "instalments": deposits.upcoming(place, quotes.today(place)),
        }
        return Response(EventDueSerializer(data, context=self.context(held)).data)


class AccountBase(EventsView):
    def shown(self, pk, status=200):
        booking = Booking.objects.select_related("invoice", "customer").get(
            pk=pk, establishment_id=self.establishment_id
        )
        found = account.view(booking)
        if found is None:
            return Response(status=204)
        began = quotes.today(self.establishment_id) >= booking.starts_on
        data = {
            **found,
            "booking": booking,
            "can_finish": began,
            "needs_return": account.needs_return(booking),
            "open_orders": len(tabs.open_orders(booking)),
        }
        context = {"zone": self.zone(), "currency": found["quote"].currency}
        return Response(EventAccountSerializer(data, context=context).data, status=status)


@headers
class BookingAccountView(AccountBase):
    """Compte de l'événement ; vide tant qu'aucun devis n'est accepté."""

    required = {"GET": BILL}

    @extend_schema(responses={200: EventAccountSerializer, 204: None})
    def get(self, request, pk):
        return self.shown(pk)


def end_of(booking, values) -> None:
    """Fin de l'événement ; rappelée avant la facture, elle corrige ce qui a été compté."""
    done = booking.status == Booking.Status.FINISHED
    act = account.correct if done else outcome.finish
    act(
        booking.pk,
        expected_version=values["version"],
        present=values["present"],
        returned=values["returned"],
        return_note=values.get("return_note", ""),
    )


@headers
class BookingFinishView(AccountBase):
    """L'événement est terminé : personnes venues. Rappelée, elle les corrige."""

    required = {"POST": BILL}

    @extend_schema(request=EventPresentInput, responses=EventAccountSerializer)
    def post(self, request, pk):
        end_of(self.here(Booking, pk), valid(EventPresentInput, request))
        return self.shown(pk)


@headers
class BookingChargesView(AccountBase):
    """Suppléments du compte."""

    required = {"POST": BILL}

    @extend_schema(request=EventChargeInput, responses={201: EventAccountSerializer})
    def post(self, request, pk):
        self.here(Booking, pk)
        account.add_supplement(pk, user_id=request.user.pk, **valid(EventChargeInput, request))
        return self.shown(pk, 201)


@headers
class BookingChargeView(AccountBase):
    required = {"DELETE": BILL}

    @extend_schema(responses=EventAccountSerializer)
    def delete(self, request, pk, supplement_id):
        Supplement.objects.get(
            pk=supplement_id, booking_id=pk, booking__establishment_id=self.establishment_id
        )
        account.remove_supplement(supplement_id)
        return self.shown(pk)


@headers
class BookingInvoiceView(AccountBase):
    """Facture finale : acomptes affectés, dossier clos."""

    required = {"POST": BILL}

    @extend_schema(request=EventInvoiceInput, responses={201: EventAccountSerializer})
    def post(self, request, pk):
        self.here(Booking, pk)
        values = valid(EventInvoiceInput, request)
        account.invoice(pk, expected_version=values["version"], expected_total=values["total"])
        return self.shown(pk, 201)
