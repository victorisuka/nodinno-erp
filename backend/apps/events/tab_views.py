"""Consommations au point de vente, bilan et rapports : /api/v1/events/… (10.4, 10.6 et E211).

La marge ne sort qu'avec `event_quote.view_margin`.
"""

from drf_spectacular.utils import extend_schema, extend_schema_field
from rest_framework import serializers
from rest_framework.response import Response

from apps.core import downloads

from .models import Booking
from .quote_views import QuoteMarginSerializer, amount_field
from .services import quotes, reports, review, tabs
from .views import EDIT, VIEW, EventsView, asked, headers, money_in, valid

BILL, REPORT = "event.bill", "event_report.view"


class Priced(serializers.Serializer):
    """Montants à la précision de la devise du contexte ; `context["costs"]` ouvre la marge."""

    def _money(self, value) -> str | None:
        return None if value is None else money_in(value, self.context["currency"])


class Amount(serializers.CharField):
    """Montant de la ligne, dans la devise du contexte."""

    def to_representation(self, value):
        return money_in(value, self.context["currency"])


# Consommations d'un dossier.


class TabItemSerializer(serializers.Serializer):
    item_id = serializers.UUIDField(source="item.item_ref")
    name = serializers.CharField(source="item.item_name")
    quantity = serializers.IntegerField(source="item.quantity")
    per_person = serializers.BooleanField(source="item.per_person")
    planned = serializers.IntegerField()
    used = serializers.IntegerField(source="item.used")
    left = serializers.IntegerField()


class TabChargeSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    order_number = serializers.IntegerField()
    outlet = serializers.CharField()
    on_date = serializers.DateField()
    total = Amount()
    over = Amount(help_text="Part acceptée au-delà de la limite")
    agreed_name = serializers.CharField(help_text="Organisateur qui l'a acceptée")
    cancelled = serializers.SerializerMethodField()
    cancel_reason = serializers.CharField()

    def get_cancelled(self, row) -> bool:
        return row.cancelled_at is not None


class TabOpenOrderSerializer(serializers.Serializer):
    number = serializers.IntegerField()
    outlet = serializers.CharField()


class EventTabSerializer(Priced):
    active = serializers.BooleanField(help_text="Un point de vente sert cet établissement")
    editable = serializers.BooleanField()
    version = serializers.IntegerField(
        source="plan.version", default=None, allow_null=True, help_text="Vide : rien n'est réglé"
    )
    currency = serializers.CharField()
    people = serializers.IntegerField(help_text="Personnes des articles « par personne »")
    limit = serializers.SerializerMethodField(help_text="Taxes comprises ; vide : pas de compte")
    used = serializers.SerializerMethodField()
    left = serializers.SerializerMethodField()
    level = serializers.ChoiceField(choices=tabs.LEVELS)
    items = TabItemSerializer(many=True)
    charges = TabChargeSerializer(many=True)
    open_orders = TabOpenOrderSerializer(many=True)

    def get_limit(self, data) -> str | None:
        return self._money(data["limit"])

    def get_used(self, data) -> str:
        return self._money(data["used"]) if data["currency"] else "0"

    def get_left(self, data) -> str | None:
        return self._money(data["left"])


class TabItemInput(serializers.Serializer):
    item_id = serializers.UUIDField()
    quantity = serializers.IntegerField(min_value=1, max_value=100_000)
    per_person = serializers.BooleanField(required=False, default=False)


class EventTabInput(serializers.Serializer):
    version = serializers.IntegerField(allow_null=True, help_text="Vide : premier réglage")
    limit = amount_field(allow_null=True)
    items = TabItemInput(many=True, max_length=100)

    def validate_limit(self, value):
        if value is not None and value <= 0:
            raise serializers.ValidationError("Limite positive attendue.")
        return value


class TabMenuItemSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    name = serializers.CharField()
    category = serializers.CharField()
    place = serializers.CharField()


@headers
class TabView(EventsView):
    """Ce que le point de vente peut servir pour l'événement, et ce qui l'est déjà."""

    required = {"GET": VIEW, "PUT": EDIT}

    def shown(self, booking):
        data = tabs.view(booking)
        context = {"currency": data["currency"]}
        return Response(EventTabSerializer(data, context=context).data)

    @extend_schema(responses=EventTabSerializer)
    def get(self, request, pk):
        return self.shown(self.here(Booking, pk))

    @extend_schema(request=EventTabInput, responses=EventTabSerializer)
    def put(self, request, pk):
        booking = self.here(Booking, pk)
        data = valid(EventTabInput, request)
        tabs.save(pk, expected_version=data["version"], limit=data["limit"], items=data["items"])
        return self.shown(booking)


@headers
class TabMenuView(EventsView):
    """Articles de la carte à mettre dans un forfait."""

    required = {"GET": EDIT}

    @extend_schema(responses=TabMenuItemSerializer(many=True))
    def get(self, request):
        from apps.pos.services import banquets

        rows = banquets.menu(self.establishment_id)
        return Response(TabMenuItemSerializer(rows, many=True).data)


# Bilan.


class MarginBase(Priced):
    def _margin(self, value):
        """Vide sans le droit de voir la marge."""
        if not self.context["costs"]:
            return None
        return QuoteMarginSerializer(
            {
                **value,
                "cost": self._money(value["cost"]),
                "margin": self._money(value["margin"]),
            }
        ).data


class ReviewGroupSerializer(serializers.Serializer):
    group = serializers.ChoiceField(choices=list(review.GROUPS))
    planned = Amount()
    real = Amount()


class ReviewIncludedSerializer(serializers.Serializer):
    name = serializers.CharField()
    planned = serializers.IntegerField()
    used = serializers.IntegerField()


class EventReviewSerializer(MarginBase):
    """Prévu, réel et marge, hors taxe (10.6)."""

    number = serializers.CharField(source="booking.number")
    title = serializers.CharField(source="booking.title")
    status = serializers.ChoiceField(choices=Booking.Status.choices, source="booking.status")
    currency = serializers.CharField()
    guests_planned = serializers.IntegerField(help_text="Personnes du devis")
    guaranteed = serializers.IntegerField(source="booking.guaranteed", allow_null=True)
    present = serializers.IntegerField(source="booking.present", allow_null=True)
    groups = ReviewGroupSerializer(many=True)
    planned = Amount()
    real = Amount()
    planned_margin = serializers.SerializerMethodField()
    real_margin = serializers.SerializerMethodField()
    included = ReviewIncludedSerializer(many=True)

    @extend_schema_field(QuoteMarginSerializer(allow_null=True))
    def get_planned_margin(self, data):
        return self._margin(data["planned_margin"])

    @extend_schema_field(QuoteMarginSerializer(allow_null=True))
    def get_real_margin(self, data):
        return self._margin(data["real_margin"])


@headers
class ReviewView(EventsView):
    """Bilan ; vide tant qu'aucun devis n'est accepté."""

    required = {"GET": BILL}

    @extend_schema(responses={200: EventReviewSerializer, 204: None})
    def get(self, request, pk):
        found = review.complete(self.here(Booking, pk))
        if found is None:
            return Response(status=204)
        context = {
            "currency": found["currency"],
            "costs": self.rights.has(quotes.MARGIN, self.establishment_id),
        }
        return Response(EventReviewSerializer(found, context=context).data)


# Rapports.


class EventReportFilters(serializers.Serializer):
    start = serializers.DateField(required=False, help_text="Vide : 90 jours jusqu'à la fin")
    end = serializers.DateField(required=False, help_text="Vide : aujourd'hui")


class SpaceUseSerializer(serializers.Serializer):
    name = serializers.CharField()
    events = serializers.IntegerField()
    days = serializers.IntegerField(help_text="Jours occupés")
    hours = serializers.IntegerField()
    percent = serializers.IntegerField(help_text="Jours occupés sur les jours de la période")


class RequestConversionSerializer(serializers.Serializer):
    asked = serializers.IntegerField()
    sold = serializers.IntegerField()
    lost = serializers.IntegerField()
    cancelled = serializers.IntegerField()
    open = serializers.IntegerField()
    percent = serializers.IntegerField(
        allow_null=True, help_text="Vendus parmi les dossiers décidés ; vide : aucun"
    )


class TypeConversionSerializer(RequestConversionSerializer):
    type = serializers.ChoiceField(choices=Booking.Type.choices)


class SourceConversionSerializer(RequestConversionSerializer):
    source = serializers.CharField(help_text="Vide : non renseignée")


class LostReasonSerializer(serializers.Serializer):
    reason = serializers.CharField()
    count = serializers.IntegerField()


class EventConversionSerializer(serializers.Serializer):
    total = RequestConversionSerializer()
    types = TypeConversionSerializer(many=True)
    sources = SourceConversionSerializer(many=True)
    reasons = LostReasonSerializer(many=True)


class RevenueSerializer(serializers.Serializer):
    events = serializers.IntegerField()
    billed = serializers.IntegerField()
    planned = serializers.CharField(help_text="Contrats, hors taxe")
    invoiced = serializers.CharField(help_text="Factures finales, hors taxe")
    coming = serializers.CharField(help_text="Vendu, pas encore facturé, hors taxe")
    margin = serializers.CharField(
        allow_null=True, help_text="Vide : aucun coût connu, ou pas le droit de la voir"
    )
    unknown = serializers.IntegerField(help_text="Lignes sans coût connu, hors marge")


class TypeRevenueSerializer(RevenueSerializer):
    type = serializers.ChoiceField(choices=Booking.Type.choices)


class CurrencyRevenueSerializer(RevenueSerializer):
    currency = serializers.CharField()
    penalties = serializers.CharField(help_text="Pénalités d'annulation, taxes comprises")
    types = TypeRevenueSerializer(many=True)


class ReportEventSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    number = serializers.CharField()
    title = serializers.CharField()
    type = serializers.ChoiceField(choices=Booking.Type.choices)
    status = serializers.ChoiceField(choices=Booking.Status.choices)
    starts_on = serializers.DateField()
    guests = serializers.IntegerField()
    currency = serializers.CharField()
    planned = serializers.CharField()
    real = serializers.CharField(allow_null=True, help_text="Vide : pas encore facturé")
    margin = serializers.CharField(allow_null=True)
    percent = serializers.CharField(allow_null=True)
    unknown = serializers.IntegerField()


class EventReportSerializer(serializers.Serializer):
    start = serializers.DateField()
    end = serializers.DateField()
    days = serializers.IntegerField()
    margins = serializers.BooleanField(help_text="La marge est montrée")
    spaces = SpaceUseSerializer(many=True)
    conversion = EventConversionSerializer()
    revenue = CurrencyRevenueSerializer(many=True)
    events = ReportEventSerializer(many=True)


@headers
class EventReportView(EventsView):
    """Occupation, conversion, chiffre d'affaires et marge d'une période."""

    required = {"GET": REPORT}

    def found(self, request) -> tuple[bool, dict]:
        costs = self.rights.has(quotes.MARGIN, self.establishment_id)
        dates = asked(EventReportFilters, request)
        return costs, reports.of_period(self.establishment_id, with_margin=costs, **dates)

    @extend_schema(parameters=[EventReportFilters], responses=EventReportSerializer)
    def get(self, request):
        costs, found = self.found(request)

        def shown(row, code, names):
            texts = {n: None if row[n] is None else money_in(row[n], code) for n in names}
            if not costs:
                texts |= {"margin": None}
            return {**row, **texts}

        totals = ("planned", "invoiced", "coming", "margin")
        found["revenue"] = [
            {
                **shown(row, row["currency"], (*totals, "penalties")),
                "types": [shown(kind, row["currency"], totals) for kind in row["types"]],
            }
            for row in found["revenue"]
        ]
        found["events"] = [
            shown(row, row["currency"], ("planned", "real", "margin")) for row in found["events"]
        ]
        return Response(EventReportSerializer({**found, "margins": costs}).data)


@headers
class EventReportExportView(EventReportView):
    @extend_schema(parameters=[EventReportFilters], responses=downloads.RESPONSES)
    def get(self, request):
        costs, found = self.found(request)
        made = reports.workbook(self.establishment_id, found, with_margin=costs)
        return downloads.workbook(made["name"], made["content"])
