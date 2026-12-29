"""Profil et historique du client : /api/v1/crm/profiles… (spécifications du CRM, 13.2)."""

from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.response import Response

from apps.core.services import audit
from apps.socle.models import Customer
from apps.socle.services import customers as customer_files

from .models import Complaint, CustomerFact, CustomerPreference
from .services import contacts, history, measures, profiles, segments, tastes
from .views import CONFIG, CrmView, asked, headers


class ProfileMeasuresSerializer(serializers.Serializer):
    stays = serializers.IntegerField()
    nights = serializers.IntegerField()
    visits = serializers.IntegerField()
    events = serializers.IntegerField()
    stays_year = serializers.IntegerField()
    no_shows = serializers.IntegerField()
    due = serializers.IntegerField(help_text="Réservations arrivées à échéance.")
    last_visit_on = serializers.DateField(allow_null=True)
    returning = serializers.BooleanField()


class ProfileRowSerializer(serializers.Serializer):
    customer_id = serializers.UUIDField()
    number = serializers.CharField(source="customer.number")
    name = serializers.CharField(source="customer.display_name")
    kind = serializers.ChoiceField(source="customer.kind", choices=Customer.Kind.choices)
    company = serializers.SerializerMethodField()
    stays = serializers.IntegerField()
    nights = serializers.IntegerField()
    visits = serializers.IntegerField()
    events = serializers.IntegerField()
    last_visit_on = serializers.DateField(source="last", allow_null=True)
    returning = serializers.SerializerMethodField()

    def get_company(self, row) -> str:
        return row.customer.company.display_name if row.customer.company_id else ""

    def get_returning(self, row) -> bool:
        return row.recent >= measures.RETURNING


class ProfileFilter(serializers.Serializer):
    search = serializers.CharField(required=False, default="", allow_blank=True, max_length=100)
    kind = serializers.ChoiceField(choices=Customer.Kind.choices, required=False, default="")
    returning = serializers.BooleanField(required=False, default=False)
    absent_since = serializers.DateField(
        required=False, default=None, help_text="Dernier passage avant ce jour."
    )
    order = serializers.ChoiceField(choices=list(profiles.ORDERS), required=False, default="recent")
    segment = serializers.UUIDField(required=False, default=None)


@headers
class ProfileListView(CrmView):
    required = {"GET": profiles.VIEW}

    @extend_schema(parameters=[ProfileFilter], responses=ProfileRowSerializer(many=True))
    def get(self, request):
        wanted = asked(ProfileFilter, request)
        inside = wanted.pop("segment")
        rows = profiles.listing(profiles.places(self.rights, profiles.VIEW), **wanted)
        if inside:
            chosen = segments.readable(self.rights, profiles.VIEW).get(pk=inside)
            rows = rows.filter(customer__in=segments.members(chosen).values("customer"))
        return self.paged(request, rows, lambda page: ProfileRowSerializer(page, many=True).data)


class ProfileContactSerializer(serializers.Serializer):
    channel = serializers.CharField()
    value = serializers.CharField()


class NextReservationSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    number = serializers.CharField()
    establishment_id = serializers.UUIDField()
    establishment = serializers.CharField()
    arrival = serializers.DateField()
    departure = serializers.DateField()


class ProfilePlaceSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    name = serializers.CharField()


class TravellerSerializer(serializers.Serializer):
    customer_id = serializers.UUIDField()
    name = serializers.CharField()
    stays = serializers.IntegerField()
    nights = serializers.IntegerField()
    last_visit_on = serializers.DateField(allow_null=True)


class CustomerProfileSerializer(serializers.Serializer):
    customer_id = serializers.UUIDField(source="customer.pk")
    number = serializers.CharField(source="customer.number")
    name = serializers.CharField(source="customer.display_name")
    kind = serializers.ChoiceField(source="customer.kind", choices=Customer.Kind.choices)
    status = serializers.CharField(source="customer.status")
    language = serializers.CharField(source="customer.language")
    company_id = serializers.UUIDField(source="customer.company_id", allow_null=True)
    company = serializers.SerializerMethodField()
    contacts = ProfileContactSerializer(many=True)
    measures = ProfileMeasuresSerializer()
    elsewhere = serializers.BooleanField(help_text="Connu d'un établissement non visible.")
    next_reservation = NextReservationSerializer(allow_null=True)
    establishments = ProfilePlaceSerializer(many=True)
    travellers = TravellerSerializer(many=True)

    def get_company(self, row) -> str:
        customer = row["customer"]
        return customer.company.display_name if customer.company_id else ""


@headers
class ProfileView(CrmView):
    required = {"GET": profiles.VIEW}

    @extend_schema(responses=CustomerProfileSerializer)
    def get(self, request, pk):
        seen = profiles.places(self.rights, profiles.VIEW)
        found = profiles.detail(customer_files.resolve(pk), seen)
        if self.support is not None:  # Le support ne lit pas les contacts (15.3).
            found["contacts"] = [
                {"channel": row.channel, "value": contacts.masked(row.value)}
                for row in found["contacts"]
            ]
        return Response(CustomerProfileSerializer(found).data)


class SummaryPreferenceSerializer(serializers.Serializer):
    label = serializers.CharField(source="taste.label")
    source = serializers.ChoiceField(source="row.source", choices=CustomerPreference.Source.choices)
    state = serializers.ChoiceField(choices=tastes.STATES)


class SummaryFilter(serializers.Serializer):
    use = serializers.ChoiceField(
        choices=list(profiles.USES),
        required=False,
        default="",
        help_text="Où l'on accueille : choisit les préférences utiles.",
    )
    start = serializers.DateField(required=False, default=None)
    end = serializers.DateField(required=False, default=None)


class SummaryComplaintSerializer(serializers.Serializer):
    """Une réclamation encore ouverte : la réception le sait, sans en lire le texte."""

    number = serializers.CharField()
    status = serializers.ChoiceField(choices=Complaint.Status.choices)
    opened_at = serializers.DateTimeField(source="created_at")


class SummaryLoyaltySerializer(serializers.Serializer):
    id = serializers.UUIDField()
    number = serializers.CharField()
    level = serializers.CharField()


class ProfileSummarySerializer(serializers.Serializer):
    stays = serializers.IntegerField()
    visits = serializers.IntegerField()
    events = serializers.IntegerField()
    last_visit_on = serializers.DateField(allow_null=True)
    returning = serializers.BooleanField()
    elsewhere = serializers.BooleanField()
    preferences = SummaryPreferenceSerializer(many=True)
    birthday = serializers.DateField(
        allow_null=True, help_text="Anniversaire pendant ces dates, ou aujourd'hui."
    )
    complaint = SummaryComplaintSerializer(allow_null=True)
    loyalty = SummaryLoyaltySerializer(allow_null=True)


@headers
class ProfileSummaryView(CrmView):
    """Résumé à l'accueil (E236) : l'établissement où l'on travaille, et rien d'autre."""

    required = {"GET": profiles.SUMMARY}

    @extend_schema(parameters=[SummaryFilter], responses=ProfileSummarySerializer)
    def get(self, request, pk):
        found = profiles.summary(
            customer_files.resolve(pk), self.establishment_id, **asked(SummaryFilter, request)
        )
        return Response(ProfileSummarySerializer(found).data)


class FactSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    kind = serializers.ChoiceField(choices=CustomerFact.Kind.choices)
    occurred_on = serializers.DateField()
    starts_on = serializers.DateField(allow_null=True)
    ends_on = serializers.DateField(allow_null=True)
    reference = serializers.CharField()
    detail = serializers.CharField()
    done = serializers.BooleanField()
    main = serializers.BooleanField()
    nights = serializers.IntegerField()
    covers = serializers.IntegerField()
    establishment = serializers.CharField(source="establishment.name")


class TimelineFilter(serializers.Serializer):
    kind = serializers.MultipleChoiceField(
        choices=CustomerFact.Kind.choices, required=False, default=()
    )
    establishment = serializers.UUIDField(required=False, default=None)


@headers
class ProfileTimelineView(CrmView):
    required = {"GET": profiles.VIEW}

    @extend_schema(parameters=[TimelineFilter], responses=FactSerializer(many=True))
    def get(self, request, pk):
        wanted = asked(TimelineFilter, request)
        rows = profiles.timeline(
            customer_files.resolve(pk),
            profiles.places(self.rights, profiles.VIEW),
            kinds=wanted["kind"],
            establishment_id=wanted["establishment"],
        )
        return self.paged(request, rows, lambda page: FactSerializer(page, many=True).data)


class AmountTotalSerializer(serializers.Serializer):
    currency = serializers.CharField()
    paid = serializers.CharField(help_text="Factures hors taxe, avoirs déduits.")
    year = serializers.CharField(help_text="Douze derniers mois.")
    invoices = serializers.IntegerField()
    average = serializers.CharField(allow_null=True)


class CoveredAmountSerializer(serializers.Serializer):
    own_company = serializers.BooleanField()
    currency = serializers.CharField()
    amount = serializers.CharField()


class AmountPieceSerializer(serializers.Serializer):
    kind = serializers.ChoiceField(choices=CustomerFact.Kind.choices)
    occurred_on = serializers.DateField()
    reference = serializers.CharField()
    establishment = serializers.CharField()
    amount = serializers.CharField()
    currency = serializers.CharField()
    payer = serializers.CharField(help_text="Qui a payé, quand ce n'est pas le client.")


class ProfileAmountsSerializer(serializers.Serializer):
    totals = AmountTotalSerializer(many=True)
    covered = CoveredAmountSerializer(many=True)
    pieces = AmountPieceSerializer(many=True)
    pieces_total = serializers.IntegerField()


@headers
class ProfileAmountsView(CrmView):
    required = {"GET": profiles.AMOUNTS}

    @extend_schema(responses=ProfileAmountsSerializer)
    def get(self, request, pk):
        found = profiles.amounts(
            customer_files.resolve(pk), profiles.places(self.rights, profiles.AMOUNTS)
        )
        return Response(ProfileAmountsSerializer(found).data)


@headers
class HistoryRebuildView(CrmView):
    """Refait l'historique de l'établissement ; accords, points et réclamations n'y sont pas."""

    required = {"POST": CONFIG}

    @extend_schema(request=None, responses={202: None})
    def post(self, request):
        audit.record("customer_history.rebuild", self.place)
        history.start_rebuild(self.establishment_id)
        return Response(status=202)
