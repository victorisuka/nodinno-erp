"""Devis, prestations, forfaits et conditions : /api/v1/events/… (spécifications phase 6, 9 et 14).

Le coût et la marge ne sortent qu'avec `event_quote.view_margin`. Exception : le coût d'un
prestataire externe, que le commercial négocie et saisit lui-même.
"""

from django.http import HttpResponse
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema, extend_schema_field
from rest_framework import serializers
from rest_framework.parsers import MultiPartParser
from rest_framework.response import Response

from apps.core.models import User
from apps.core.services import approvals, parameters, uploads
from apps.socle.models import SalesFamily
from apps.socle.services import customers, money

from .models import (
    Booking,
    LineFamily,
    ListStatus,
    Package,
    Quote,
    QuoteSending,
    Service,
    SpaceRate,
    Terms,
)
from .services import offers, quote_documents, quotes
from .views import (
    VIEW,
    EventArchivedFilter,
    EventQuoteRowSerializer,
    EventsView,
    EventVersionInput,
    LocalMoment,
    asked,
    headers,
    sent,
    valid,
)

CREATE, SEND, CONFIG = "event_quote.create", "event_quote.send", "event_config.manage"
PDF = {(200, "application/pdf"): OpenApiTypes.BINARY}


def amount_field(**options):
    return serializers.DecimalField(max_digits=18, decimal_places=4, min_value=0, **options)


def quantity_field(**options):
    return serializers.DecimalField(max_digits=12, decimal_places=3, **options)


# Prestations, forfaits, conditions.


class EventServiceSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    family = serializers.ChoiceField(choices=LineFamily.choices)
    label = serializers.CharField()
    per_person = serializers.BooleanField()
    unit_price = serializers.SerializerMethodField()
    sales_family = serializers.CharField()
    cost = serializers.SerializerMethodField(help_text="Vide sans le droit de voir la marge")
    status = serializers.ChoiceField(choices=ListStatus.choices)
    version = serializers.IntegerField()

    def get_unit_price(self, row) -> str:
        return price(row.unit_price, self.context["currency"])

    def get_cost(self, row) -> str | None:
        if row.cost is None or not self.context["costs"]:
            return None
        return price(row.cost, self.context["currency"])


def price(value, currency) -> str:
    """À la précision de la devise ; un prix plus fin garde ses décimales."""
    rounded = money.quantize(value, currency)
    return str(rounded if rounded == value else value.normalize())


class EventServiceInput(serializers.Serializer):
    family = serializers.ChoiceField(choices=LineFamily.choices)
    label = serializers.CharField(max_length=200)
    per_person = serializers.BooleanField(default=False)
    unit_price = amount_field()
    sales_family = serializers.CharField(max_length=40)
    cost = amount_field(required=False, allow_null=True)


class EventServiceEdit(EventServiceInput, EventVersionInput):
    pass


class PackageLineInput(serializers.Serializer):
    service_id = serializers.UUIDField()
    quantity = quantity_field(min_value=0)
    unit_price = amount_field(required=False, allow_null=True, help_text="Vide : le prix habituel")

    def validate_quantity(self, value):
        if value <= 0:
            raise serializers.ValidationError("Quantité positive attendue.")
        return value


class PackageLineSerializer(serializers.Serializer):
    service_id = serializers.UUIDField()
    label = serializers.CharField(source="service.label")
    quantity = serializers.SerializerMethodField()
    unit_price = serializers.SerializerMethodField()

    def get_quantity(self, row) -> str:
        return f"{row.quantity.normalize():f}"

    def get_unit_price(self, row) -> str | None:
        return None if row.unit_price is None else price(row.unit_price, self.context["currency"])


class EventPackageSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    name = serializers.CharField()
    lines = serializers.SerializerMethodField()
    status = serializers.ChoiceField(choices=ListStatus.choices)
    version = serializers.IntegerField()

    @extend_schema_field(PackageLineSerializer(many=True))
    def get_lines(self, row):
        lines = row.lines.select_related("service").order_by("position")
        return PackageLineSerializer(lines, many=True, context=self.context).data


class EventPackageInput(serializers.Serializer):
    name = serializers.CharField(max_length=120)
    lines = PackageLineInput(many=True)


class EventPackageEdit(EventPackageInput, EventVersionInput):
    pass


MOMENTS = [(offers.SIGNATURE, "À la signature"), (offers.BEFORE, "Avant l'événement")]
PENALTIES = [(offers.DEPOSIT, "Le premier acompte"), (offers.PERCENT, "Un pourcentage du devis")]


class DepositStepSerializer(serializers.Serializer):
    percent = serializers.DecimalField(max_digits=5, decimal_places=2)
    moment = serializers.ChoiceField(choices=MOMENTS)
    days = serializers.IntegerField(
        min_value=0, max_value=offers.FURTHEST, required=False, allow_null=True
    )


class CancellationStepSerializer(serializers.Serializer):
    from_days = serializers.IntegerField(min_value=0, max_value=offers.FURTHEST)
    kind = serializers.ChoiceField(choices=PENALTIES)
    percent = serializers.DecimalField(
        max_digits=5, decimal_places=2, required=False, allow_null=True
    )


class EventTermsInput(serializers.Serializer):
    name = serializers.CharField(max_length=120)
    is_default = serializers.BooleanField(default=False)
    schedule = DepositStepSerializer(many=True)
    cancellation = CancellationStepSerializer(many=True)
    rules = serializers.CharField(max_length=10_000, required=False, allow_blank=True)
    conditions = serializers.CharField(max_length=10_000, required=False, allow_blank=True)


class EventTermsEdit(EventTermsInput, EventVersionInput):
    pass


class EventTermsSerializer(EventTermsInput):
    id = serializers.UUIDField()
    status = serializers.ChoiceField(choices=ListStatus.choices)
    version = serializers.IntegerField()


class EventArchiveInput(EventVersionInput):
    archived = serializers.BooleanField()


class SalesFamilySerializer(serializers.Serializer):
    code = serializers.CharField()
    name = serializers.CharField()


class EventOffersSerializer(serializers.Serializer):
    currency = serializers.CharField()
    quote_days = serializers.IntegerField()
    today = serializers.DateField()
    sales_families = SalesFamilySerializer(many=True)
    services = EventServiceSerializer(many=True)
    packages = EventPackageSerializer(many=True)
    terms = EventTermsSerializer(many=True)


class OffersBase(EventsView):
    def offers(self, *, archived=False, status=200):
        place = self.establishment_id
        rows = {
            name: offers.of_place(model, place, archived=archived).order_by(order)
            for name, model, order in (
                ("services", Service, "label"),
                ("packages", Package, "name"),
                ("terms", Terms, "name"),
            )
        }
        data = {
            "currency": approvals.currency_of(place),
            "quote_days": parameters.get(quotes.DAYS, place),
            "today": quotes.today(place),
            "sales_families": SalesFamily.objects.order_by("name"),
            **rows,
        }
        # Qui règle les prestations saisit leur coût : il le relit donc aussi.
        may = self.rights.has(quotes.MARGIN, place) or self.rights.has(CONFIG, place)
        context = {"currency": data["currency"], "costs": may}
        return Response(EventOffersSerializer(data, context=context).data, status=status)


@headers
class OffersView(OffersBase):
    """Tout ce qui sert à préparer un devis, en une lecture."""

    required = {"GET": VIEW}

    @extend_schema(parameters=[EventArchivedFilter], responses=EventOffersSerializer)
    def get(self, request):
        return self.offers(archived=asked(EventArchivedFilter, request)["archived"])


@headers
class ServiceListView(OffersBase):
    required = {"POST": CONFIG}

    @extend_schema(request=EventServiceInput, responses={201: EventOffersSerializer})
    def post(self, request):
        offers.save_service(self.establishment_id, **valid(EventServiceInput, request))
        return self.offers(status=201)


@headers
class ServiceView(OffersBase):
    required = {"PUT": CONFIG}

    @extend_schema(request=EventServiceEdit, responses=EventOffersSerializer)
    def put(self, request, pk):
        self.here(Service, pk)
        values = valid(EventServiceEdit, request)
        version = values.pop("version")
        offers.save_service(self.establishment_id, pk, expected_version=version, **values)
        return self.offers()


@headers
class PackageListView(OffersBase):
    required = {"POST": CONFIG}

    @extend_schema(request=EventPackageInput, responses={201: EventOffersSerializer})
    def post(self, request):
        offers.save_package(self.establishment_id, **valid(EventPackageInput, request))
        return self.offers(status=201)


@headers
class PackageView(OffersBase):
    required = {"PUT": CONFIG}

    @extend_schema(request=EventPackageEdit, responses=EventOffersSerializer)
    def put(self, request, pk):
        self.here(Package, pk)
        values = valid(EventPackageEdit, request)
        version = values.pop("version")
        offers.save_package(self.establishment_id, pk, expected_version=version, **values)
        return self.offers()


@headers
class TermsListView(OffersBase):
    required = {"POST": CONFIG}

    @extend_schema(request=EventTermsInput, responses={201: EventOffersSerializer})
    def post(self, request):
        offers.save_terms(self.establishment_id, **valid(EventTermsInput, request))
        return self.offers(status=201)


@headers
class TermsView(OffersBase):
    required = {"PUT": CONFIG}

    @extend_schema(request=EventTermsEdit, responses=EventOffersSerializer)
    def put(self, request, pk):
        self.here(Terms, pk)
        values = valid(EventTermsEdit, request)
        version = values.pop("version")
        offers.save_terms(self.establishment_id, pk, expected_version=version, **values)
        return self.offers()


class _ArchiveView(OffersBase):
    required = {"POST": CONFIG}
    model = None

    @extend_schema(request=EventArchiveInput, responses=EventOffersSerializer)
    def post(self, request, pk):
        self.here(self.model, pk)
        values = valid(EventArchiveInput, request)
        offers.archive(
            self.model, pk, expected_version=values["version"], archived=values["archived"]
        )
        return self.offers()


@headers
class ServiceArchiveView(_ArchiveView):
    model = Service


@headers
class PackageArchiveView(_ArchiveView):
    model = Package


@headers
class TermsArchiveView(_ArchiveView):
    model = Terms


# Devis.


class QuoteLineSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    service_id = serializers.UUIDField(allow_null=True)
    package = serializers.CharField(allow_blank=True)
    family = serializers.ChoiceField(choices=LineFamily.choices)
    label = serializers.CharField()
    on_date = serializers.DateField(allow_null=True)
    per_person = serializers.BooleanField()
    quantity = serializers.SerializerMethodField()
    count = serializers.SerializerMethodField(help_text="Quantité × personnes, s'il y a lieu")
    unit_price = serializers.SerializerMethodField()
    discount_percent = serializers.SerializerMethodField()
    sales_family = serializers.CharField()
    cost = serializers.SerializerMethodField(
        help_text="Prestataires, ou avec le droit de voir la marge"
    )
    total_ht = serializers.SerializerMethodField()
    total = serializers.SerializerMethodField()

    def get_quantity(self, row) -> str:
        return f"{row.quantity.normalize():f}"

    def get_count(self, row) -> str:
        return f"{row.count.normalize():f}"

    def get_unit_price(self, row) -> str:
        return price(row.unit_price, row.quote.currency)

    def get_discount_percent(self, row) -> str:
        return f"{row.discount_percent.normalize():f}"

    def get_cost(self, row) -> str | None:
        shown = self.context["costs"] or row.family == LineFamily.PROVIDER
        return price(row.cost, row.quote.currency) if shown and row.cost is not None else None

    def get_total_ht(self, row) -> str:
        return str(money.quantize(row.total_ht, row.quote.currency))

    def get_total(self, row) -> str:
        return str(money.quantize(row.total, row.quote.currency))


class QuoteSideSerializer(serializers.Serializer):
    label = serializers.CharField()
    on_date = serializers.DateField(allow_null=True)
    count = serializers.CharField()
    unit_price = serializers.CharField()
    discount_percent = serializers.CharField()
    total_ht = serializers.CharField()


CHANGES = [("ajoutee", "Ajoutée"), ("retiree", "Retirée"), ("changee", "Changée")]


class QuoteChangeSerializer(serializers.Serializer):
    change = serializers.ChoiceField(choices=CHANGES)
    before = QuoteSideSerializer(allow_null=True)
    after = QuoteSideSerializer(allow_null=True)


class QuoteTaxSerializer(serializers.Serializer):
    name = serializers.CharField()
    amount = serializers.CharField()


class QuoteMarginSerializer(serializers.Serializer):
    cost = serializers.CharField()
    margin = serializers.CharField()
    percent = serializers.CharField(allow_null=True)
    unknown = serializers.IntegerField(help_text="Lignes sans coût connu, hors calcul")


class QuoteSendingSerializer(serializers.ModelSerializer):
    created_at = LocalMoment()
    sent_at = LocalMoment(allow_null=True)
    sent_by = serializers.SerializerMethodField()

    class Meta:
        model = QuoteSending
        fields = [
            "id",
            "channel",
            "email",
            "status",
            "attempts",
            "created_at",
            "sent_at",
            "sent_by",
        ]

    def get_sent_by(self, row) -> str:
        return self.context["names"].get(row.sent_by_id, "")


class EventQuoteSerializer(EventQuoteRowSerializer):
    booking_id = serializers.UUIDField()
    booking_number = serializers.CharField(source="booking.number")
    booking_title = serializers.CharField(source="booking.title")
    booking_status = serializers.ChoiceField(
        source="booking.status", choices=Booking.Status.choices
    )
    customer = serializers.CharField(source="booking.customer.display_name")
    customer_email = serializers.SerializerMethodField()
    guests = serializers.IntegerField()
    note = serializers.CharField(allow_blank=True)
    terms_id = serializers.UUIDField(allow_null=True)
    terms_name = serializers.SerializerMethodField()
    lines = serializers.SerializerMethodField()
    total_ht = serializers.SerializerMethodField()
    total_discount = serializers.SerializerMethodField()
    total_lodging = serializers.SerializerMethodField()
    taxes = serializers.SerializerMethodField()
    margin = serializers.SerializerMethodField(help_text="Vide sans le droit de la voir")
    changes = serializers.SerializerMethodField(help_text="Depuis la version précédente")
    needs_approval = serializers.SerializerMethodField(
        help_text="La remise dépasse le plafond de la personne connectée"
    )
    decrease = serializers.SerializerMethodField(
        help_text="Baisse d'un événement confirmé, au-delà du seuil réglé"
    )
    discount_approved = serializers.SerializerMethodField()
    approval_note = serializers.SerializerMethodField(help_text="Réponse à la dernière demande")
    outdated = serializers.SerializerMethodField(
        help_text="Les créneaux du dossier ont changé depuis l'envoi"
    )
    has_open_version = serializers.SerializerMethodField()
    has_document = serializers.SerializerMethodField()
    has_contract = serializers.SerializerMethodField()
    has_agreement = serializers.SerializerMethodField()
    closed_reason = serializers.CharField(allow_blank=True)
    accepted_name = serializers.CharField(allow_blank=True)
    agreement_kind = serializers.ChoiceField(choices=Quote.Agreement.choices, allow_blank=True)
    document_sha256 = serializers.CharField(allow_blank=True)
    sendings = serializers.SerializerMethodField()
    version = serializers.IntegerField()

    def _amount(self, row, value) -> str:
        return str(money.quantize(value, row.currency))

    def get_customer_email(self, row) -> str:
        return customers.email_of(row.booking.customer)

    def get_terms_name(self, row) -> str:
        return row.terms_copy.get("name") or (row.terms.name if row.terms else "")

    @extend_schema_field(QuoteLineSerializer(many=True))
    def get_lines(self, row):
        return QuoteLineSerializer(self.context["lines"], many=True, context=self.context).data

    def get_total_ht(self, row) -> str:
        return self._amount(row, row.total_ht)

    def get_total_discount(self, row) -> str:
        return self._amount(row, row.total_discount)

    def get_total_lodging(self, row) -> str:
        return self._amount(row, row.total_lodging)

    @extend_schema_field(QuoteTaxSerializer(many=True))
    def get_taxes(self, row):
        return row.taxes

    @extend_schema_field(QuoteMarginSerializer(allow_null=True))
    def get_margin(self, row):
        if not self.context["costs"]:
            return None
        found = quotes.margin(row, self.context["lines"])
        return {
            "cost": str(found["cost"]),
            "margin": str(found["margin"]),
            "percent": None if found["percent"] is None else str(found["percent"]),
            "unknown": found["unknown"],
        }

    @extend_schema_field(QuoteChangeSerializer(many=True))
    def get_changes(self, row):
        def side(line):
            if line is None:
                return None
            return {
                "label": line.label,
                "on_date": line.on_date,
                "count": f"{line.count.normalize():f}",
                "unit_price": price(line.unit_price, row.currency),
                "discount_percent": f"{line.discount_percent.normalize():f}",
                "total_ht": self._amount(row, line.total_ht),
            }

        found = [
            {"change": c["change"], "before": side(c["before"]), "after": side(c["after"])}
            for c in quotes.differences(row)
        ]
        return QuoteChangeSerializer(found, many=True).data

    def get_needs_approval(self, row) -> bool:
        return row.status in quotes.OPEN and quotes.needs_approval(
            row, row.booking, self.context["held"]
        )

    @extend_schema_field(serializers.CharField(allow_null=True))
    def get_decrease(self, row):
        if row.status not in quotes.OPEN:
            return None
        lost = quotes.decrease(row, row.booking)
        return self._amount(row, lost) if lost else None

    def get_discount_approved(self, row) -> bool:
        return row.discount_approved is not None

    def get_approval_note(self, row) -> str:
        last = approvals.for_object(quotes.KIND, row.pk).first()
        if last is None or row.status != Quote.Status.DRAFT:
            return ""
        return next((d.comment for d in reversed(last.decisions.all())), "")

    def get_outdated(self, row) -> bool:
        return row.status in (Quote.Status.SENT, Quote.Status.ACCEPTED) and quotes.outdated(row)

    def get_has_open_version(self, row) -> bool:
        return Quote.objects.filter(booking_id=row.booking_id, status__in=quotes.OPEN).exists()

    def get_has_document(self, row) -> bool:
        return row.document_id is not None

    def get_has_contract(self, row) -> bool:
        return row.contract_id is not None

    def get_has_agreement(self, row) -> bool:
        return row.agreement_id is not None

    @extend_schema_field(QuoteSendingSerializer(many=True))
    def get_sendings(self, row):
        rows = list(row.sendings.order_by("-created_at"))
        people = User.objects.filter(pk__in={r.sent_by_id for r in rows} - {None})
        names = {u.pk: f"{u.first_name} {u.last_name}".strip() for u in people}
        context = {**self.context, "names": names}
        return QuoteSendingSerializer(rows, many=True, context=context).data


class QuoteLineInput(serializers.Serializer):
    id = serializers.UUIDField(required=False, allow_null=True, help_text="Ligne déjà enregistrée")
    service_id = serializers.UUIDField(required=False, allow_null=True)
    package = serializers.CharField(max_length=120, required=False, allow_blank=True)
    family = serializers.ChoiceField(choices=LineFamily.choices)
    label = serializers.CharField(max_length=200)
    on_date = serializers.DateField(required=False, allow_null=True)
    per_person = serializers.BooleanField(default=False)
    quantity = quantity_field()
    unit_price = amount_field()
    discount_percent = serializers.DecimalField(
        max_digits=7, decimal_places=4, min_value=0, max_value=100, required=False
    )
    sales_family = serializers.CharField(max_length=40)
    cost = amount_field(required=False, allow_null=True, help_text="Ignoré sans le droit requis")

    def validate_quantity(self, value):
        if value <= 0:
            raise serializers.ValidationError("Quantité positive attendue.")
        return value


class EventQuoteEdit(EventVersionInput):
    guests = serializers.IntegerField(min_value=1, max_value=1_000_000)
    valid_until = serializers.DateField(required=False, allow_null=True)
    note = serializers.CharField(max_length=2000, required=False, allow_blank=True)
    terms_id = serializers.UUIDField(required=False, allow_null=True)
    lines = QuoteLineInput(many=True)


class QuoteSendInput(EventVersionInput):
    channel = serializers.ChoiceField(choices=QuoteSending.Channel.choices)
    email = serializers.EmailField(required=False, allow_blank=True)
    message = serializers.CharField(max_length=2000, required=False, allow_blank=True)


class QuoteAcceptInput(EventVersionInput):
    kind = serializers.ChoiceField(choices=Quote.Agreement.choices)
    name = serializers.CharField(max_length=150)
    file = serializers.FileField(help_text="Signature, ou accord du client en PDF ou en photo")


class QuoteRefuseInput(EventVersionInput):
    reason = serializers.CharField(max_length=300)


class RoomPriceSerializer(serializers.Serializer):
    slot_id = serializers.UUIDField()
    space = serializers.CharField()
    on_date = serializers.DateField()
    starts_at = LocalMoment()
    ends_at = LocalMoment()
    unit = serializers.ChoiceField(choices=SpaceRate.Unit.choices)
    season = serializers.CharField(allow_blank=True)
    quantity = serializers.SerializerMethodField()
    unit_price = serializers.SerializerMethodField()

    def get_quantity(self, row) -> str:
        return f"{row['quantity'].normalize():f}"

    def get_unit_price(self, row) -> str:
        return price(row["unit_price"], self.context["currency"])


class QuoteBase(EventsView):
    def quote(self, pk) -> Quote:
        """Devis d'un dossier de cet établissement ; ailleurs, 404."""
        return Quote.objects.select_related(
            "booking__customer", "booking__establishment", "terms"
        ).get(pk=pk, booking__establishment_id=self.establishment_id)

    def shown(self, pk, status=200):
        row = self.quote(pk)
        lines = list(row.lines.order_by("position"))
        for line in lines:
            line.quote = row
        context = {
            "zone": self.zone(),
            "lines": lines,
            "held": self.rights,
            "costs": self.rights.has(quotes.MARGIN, self.establishment_id),
        }
        return Response(EventQuoteSerializer(row, context=context).data, status=status)


@headers
class BookingQuotesView(QuoteBase):
    """Première version du devis d'un dossier."""

    required = {"POST": CREATE}

    @extend_schema(request=None, responses={201: EventQuoteSerializer})
    def post(self, request, pk):
        self.here(Booking, pk)
        return self.shown(quotes.create(pk, user_id=request.user.pk).pk, 201)


@headers
class RoomPricesView(EventsView):
    """Prix des salles du dossier, à reprendre dans le devis."""

    required = {"GET": VIEW}

    @extend_schema(responses=RoomPriceSerializer(many=True))
    def get(self, request, pk):
        rows = quotes.room_prices(self.here(Booking, pk))
        context = {
            "zone": self.zone(),
            "currency": approvals.currency_of(self.establishment_id),
        }
        return Response(RoomPriceSerializer(rows, many=True, context=context).data)


@headers
class QuoteView(QuoteBase):
    required = {"GET": VIEW, "PATCH": CREATE, "DELETE": CREATE}

    @extend_schema(responses=EventQuoteSerializer)
    def get(self, request, pk):
        return self.shown(pk)

    @extend_schema(request=EventQuoteEdit, responses=EventQuoteSerializer)
    def patch(self, request, pk):
        self.quote(pk)
        values = valid(EventQuoteEdit, request)
        quotes.save(
            pk,
            expected_version=values.pop("version"),
            held=self.rights,
            user_id=request.user.pk,
            **values,
        )
        return self.shown(pk)

    @extend_schema(parameters=[EventVersionInput], responses={204: None})
    def delete(self, request, pk):
        self.quote(pk)
        quotes.delete(pk, expected_version=asked(EventVersionInput, request)["version"])
        return Response(status=204)


@headers
class QuoteReviseView(QuoteBase):
    required = {"POST": CREATE}

    @extend_schema(request=None, responses={201: EventQuoteSerializer})
    def post(self, request, pk):
        self.quote(pk)
        return self.shown(quotes.revise(pk, user_id=request.user.pk).pk, 201)


@headers
class QuoteApprovalView(QuoteBase):
    """Demande d'accord sur la remise, ou son retrait."""

    required = {"POST": CREATE, "DELETE": CREATE}

    @extend_schema(request=EventVersionInput, responses=EventQuoteSerializer)
    def post(self, request, pk):
        self.quote(pk)
        version = valid(EventVersionInput, request)["version"]
        quotes.ask_approval(pk, expected_version=version, held=self.rights)
        return self.shown(pk)

    @extend_schema(parameters=[EventVersionInput], responses=EventQuoteSerializer)
    def delete(self, request, pk):
        self.quote(pk)
        version = asked(EventVersionInput, request)["version"]
        quotes.withdraw_approval(pk, expected_version=version)
        return self.shown(pk)


@headers
class QuoteSendView(QuoteBase):
    required = {"POST": SEND}

    @extend_schema(request=QuoteSendInput, responses=EventQuoteSerializer)
    def post(self, request, pk):
        self.quote(pk)
        values = valid(QuoteSendInput, request)
        quotes.send(
            pk,
            expected_version=values.pop("version"),
            held=self.rights,
            user_id=request.user.pk,
            **values,
        )
        return self.shown(pk)


@headers
class QuoteAcceptView(QuoteBase):
    required = {"POST": SEND}
    parser_classes = [MultiPartParser]

    @extend_schema(
        request={"multipart/form-data": QuoteAcceptInput}, responses=EventQuoteSerializer
    )
    def post(self, request, pk):
        self.quote(pk)
        values = valid(QuoteAcceptInput, request)
        quotes.accept(
            pk,
            expected_version=values["version"],
            kind=values["kind"],
            name=values["name"],
            content=values["file"].read(uploads.MAX_BYTES + 1),
            device=request.META.get("HTTP_USER_AGENT", ""),
            user_id=request.user.pk,
        )
        return self.shown(pk)


@headers
class QuoteRefuseView(QuoteBase):
    required = {"POST": SEND}

    @extend_schema(request=QuoteRefuseInput, responses=EventQuoteSerializer)
    def post(self, request, pk):
        self.quote(pk)
        values = valid(QuoteRefuseInput, request)
        quotes.refuse(pk, expected_version=values["version"], reason=values["reason"])
        return self.shown(pk)


@headers
class QuoteDocumentView(QuoteBase):
    """Le PDF remis au client, ou un projet tant que le devis n'est pas envoyé."""

    required = {"GET": VIEW}

    @extend_schema(responses=PDF)
    def get(self, request, pk):
        quote = self.quote(pk)
        response = HttpResponse(quote_documents.document(quote), content_type="application/pdf")
        response["Content-Disposition"] = f'inline; filename="{quote_documents.name(quote)}"'
        return response


@headers
class QuoteContractView(QuoteBase):
    required = {"GET": VIEW}

    @extend_schema(responses={**PDF, 204: None})
    def get(self, request, pk):
        return sent(self.quote(pk).contract)


@headers
class QuoteAgreementView(QuoteBase):
    """Signature ou accord joint : identité du client, réservée à qui suit les devis."""

    required = {"GET": SEND}

    @extend_schema(responses={**PDF, (200, "image/jpeg"): OpenApiTypes.BINARY, 204: None})
    def get(self, request, pk):
        return sent(self.quote(pk).agreement)
