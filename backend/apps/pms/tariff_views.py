"""Tarifs et calcul du prix : /api/v1/pms/… (spécifications du PMS, 14.1 ; lot P-L2)."""

from drf_spectacular.utils import OpenApiParameter, extend_schema, extend_schema_field
from rest_framework import serializers
from rest_framework.response import Response

from apps.socle.services import money

from .models import BookingSource, Rate, RatePlan, Season, StayRestriction, Supplement
from .services import pricing, tariffs
from .views import PmsView, headers, valid


def text(value, currency) -> str:
    return str(money.quantize(value, currency))


class SourceSerializer(serializers.ModelSerializer):
    class Meta:
        model = BookingSource
        fields = ["id", "code", "name", "category", "active"]


class SourceInput(serializers.Serializer):
    code = serializers.RegexField(r"^[A-Za-z0-9_-]{1,30}$")
    name = serializers.CharField(max_length=100)
    category = serializers.ChoiceField(choices=BookingSource.Category.choices)


class SourceEdit(serializers.Serializer):
    name = serializers.CharField(max_length=100, required=False)
    active = serializers.BooleanField(required=False)


class RatePlanSerializer(serializers.ModelSerializer):
    inclusions = serializers.ListField(child=serializers.CharField())
    # Repas servis au restaurant sans rien payer.
    meals = serializers.ListField(child=serializers.ChoiceField(choices=RatePlan.Meal.choices))
    translations = serializers.DictField(child=serializers.CharField())
    company_name = serializers.SerializerMethodField()

    class Meta:
        model = RatePlan
        fields = [
            "id",
            "code",
            "name",
            "inclusions",
            "meals",
            "translations",
            "audience",
            "customer_category",
            "company_id",
            "company_name",
            "discount_percent",
            "cancellation_hours",
            "penalty_kind",
            "penalty_value",
            "deposit_kind",
            "deposit_value",
            "deposit_due_days",
            "status",
            "version",
        ]

    def get_company_name(self, plan) -> str:
        return plan.company.display_name if plan.company_id else ""


class RatePlanInput(serializers.Serializer):
    code = serializers.RegexField(r"^[A-Za-z0-9_-]{1,20}$", required=False)
    name = serializers.CharField(max_length=100, required=False)
    inclusions = serializers.ListField(child=serializers.CharField(max_length=60), required=False)
    meals = serializers.ListField(
        child=serializers.ChoiceField(choices=RatePlan.Meal.choices), required=False
    )
    translations = serializers.DictField(
        child=serializers.CharField(max_length=200), required=False
    )
    audience = serializers.ChoiceField(choices=RatePlan.Audience.choices, required=False)
    customer_category = serializers.CharField(max_length=20, required=False, allow_blank=True)
    company_id = serializers.UUIDField(required=False, allow_null=True)
    discount_percent = serializers.DecimalField(max_digits=7, decimal_places=4, required=False)
    cancellation_hours = serializers.IntegerField(min_value=0, max_value=8760, required=False)
    penalty_kind = serializers.ChoiceField(choices=RatePlan.Penalty.choices, required=False)
    penalty_value = serializers.DecimalField(
        max_digits=9, decimal_places=4, min_value=0, required=False
    )
    deposit_kind = serializers.ChoiceField(choices=RatePlan.Deposit.choices, required=False)
    deposit_value = serializers.DecimalField(
        max_digits=18, decimal_places=4, min_value=0, required=False
    )
    deposit_due_days = serializers.IntegerField(min_value=0, max_value=365, required=False)
    version = serializers.IntegerField(required=False)


class PeriodSerializer(serializers.Serializer):
    start_date = serializers.DateField()
    end_date = serializers.DateField()


class SeasonSerializer(serializers.ModelSerializer):
    periods = serializers.SerializerMethodField()

    class Meta:
        model = Season
        fields = ["id", "name", "periods"]

    @extend_schema_field(PeriodSerializer(many=True))
    def get_periods(self, season):
        rows = season.periods.order_by("start_date")
        return PeriodSerializer(rows, many=True).data


class SeasonInput(serializers.Serializer):
    name = serializers.CharField(max_length=100)
    periods = PeriodSerializer(many=True)


class RoomRateSerializer(serializers.ModelSerializer):
    plan_code = serializers.CharField(source="plan.code")
    room_type_code = serializers.CharField(source="room_type.code")
    season_name = serializers.CharField(source="season.name", default="")

    class Meta:
        model = Rate
        fields = [
            "id",
            "plan_id",
            "plan_code",
            "room_type_id",
            "room_type_code",
            "season_id",
            "season_name",
            "weekday",
            "price",
            "valid_from",
            "valid_to",
        ]


class RoomRateInput(serializers.Serializer):
    plan_id = serializers.UUIDField()
    room_type_id = serializers.UUIDField()
    season_id = serializers.UUIDField(required=False, allow_null=True)
    weekday = serializers.IntegerField(min_value=0, max_value=6, required=False, allow_null=True)
    price = serializers.DecimalField(max_digits=18, decimal_places=4, min_value=0)
    valid_from = serializers.DateField()


class RoomCloseRateInput(serializers.Serializer):
    valid_to = serializers.DateField()


class AgeBand(serializers.Serializer):
    up_to_age = serializers.IntegerField(min_value=0, max_value=17)
    percent = serializers.DecimalField(max_digits=7, decimal_places=4, min_value=0, max_value=100)


class SupplementSerializer(serializers.ModelSerializer):
    age_bands = AgeBand(many=True)
    room_type_code = serializers.CharField(source="room_type.code", default="")

    class Meta:
        model = Supplement
        fields = ["id", "kind", "room_type_id", "room_type_code", "price", "age_bands"]


class SupplementInput(serializers.Serializer):
    kind = serializers.ChoiceField(choices=Supplement.Kind.choices)
    room_type_id = serializers.UUIDField(required=False, allow_null=True)
    price = serializers.DecimalField(max_digits=18, decimal_places=4, min_value=0)
    age_bands = AgeBand(many=True, required=False)


class RestrictionSerializer(serializers.ModelSerializer):
    plan_code = serializers.CharField(source="plan.code", default="")
    room_type_code = serializers.CharField(source="room_type.code", default="")

    class Meta:
        model = StayRestriction
        fields = [
            "id",
            "plan_id",
            "plan_code",
            "room_type_id",
            "room_type_code",
            "start_date",
            "end_date",
            "min_stay",
            "closed_to_arrival",
            "closed_to_departure",
            "note",
        ]


class RestrictionInput(serializers.Serializer):
    plan_id = serializers.UUIDField(required=False, allow_null=True)
    room_type_id = serializers.UUIDField(required=False, allow_null=True)
    start_date = serializers.DateField()
    end_date = serializers.DateField()
    min_stay = serializers.IntegerField(min_value=1, max_value=60, required=False, allow_null=True)
    closed_to_arrival = serializers.BooleanField(required=False)
    closed_to_departure = serializers.BooleanField(required=False)
    note = serializers.CharField(max_length=200, required=False, allow_blank=True)


class QuoteInput(serializers.Serializer):
    room_type_id = serializers.UUIDField()
    plan_id = serializers.UUIDField()
    arrival = serializers.DateField()
    departure = serializers.DateField()
    adults = serializers.IntegerField(min_value=1, max_value=20)
    children_ages = serializers.ListField(
        child=serializers.IntegerField(min_value=0, max_value=17), required=False
    )
    extra_beds = serializers.IntegerField(min_value=0, max_value=5, required=False)
    customer_id = serializers.UUIDField(required=False, allow_null=True)


class NightTaxSerializer(serializers.Serializer):
    code = serializers.CharField()
    name = serializers.CharField()
    amount = serializers.CharField()


class NightSerializer(serializers.Serializer):
    date = serializers.DateField()
    season = serializers.CharField()
    base = serializers.CharField()
    supplements = serializers.CharField()
    discount = serializers.CharField()
    price = serializers.CharField()
    total_ht = serializers.CharField()
    total_tax = serializers.CharField()
    total = serializers.CharField()
    taxes = NightTaxSerializer(many=True)


class QuoteSerializer(serializers.Serializer):
    currency = serializers.CharField()
    nights = NightSerializer(many=True)
    total_ht = serializers.CharField()
    total_tax = serializers.CharField()
    total = serializers.CharField()
    violations = serializers.ListField(child=serializers.CharField())


@headers
class SourceListView(PmsView):
    required = {"GET": "reservation.view", "POST": "rate.manage"}

    @extend_schema(responses=SourceSerializer(many=True))
    def get(self, request):
        return Response(SourceSerializer(BookingSource.objects.order_by("code"), many=True).data)

    @extend_schema(request=SourceInput, responses={201: SourceSerializer})
    def post(self, request):
        return Response(
            SourceSerializer(tariffs.add_source(**valid(SourceInput, request))).data, status=201
        )


@headers
class SourceDetailView(PmsView):
    required = {"PATCH": "rate.manage"}

    @extend_schema(request=SourceEdit, responses=SourceSerializer)
    def patch(self, request, pk):
        BookingSource.objects.get(pk=pk)
        source = tariffs.update_source(pk, **valid(SourceEdit, request, partial=True))
        return Response(SourceSerializer(source).data)


def plans(view):
    return RatePlan.objects.filter(establishment_id=view.establishment_id).select_related("company")


@headers
class RatePlanListView(PmsView):
    required = {"GET": "reservation.view", "POST": "rate.manage"}

    @extend_schema(
        parameters=[OpenApiParameter("archived", bool)], responses=RatePlanSerializer(many=True)
    )
    def get(self, request):
        rows = plans(self)
        if request.query_params.get("archived") not in ("1", "true"):
            rows = rows.filter(status=RatePlan.Status.ACTIVE)
        return Response(RatePlanSerializer(rows.order_by("code"), many=True).data)

    @extend_schema(request=RatePlanInput, responses={201: RatePlanSerializer})
    def post(self, request):
        data = valid(RatePlanInput, request)
        data.pop("version", None)
        if not data.get("code") or not data.get("name"):
            raise serializers.ValidationError({"code": ["Code et nom obligatoires."]})
        plan = tariffs.create_plan(establishment_id=self.establishment_id, **data)
        return Response(RatePlanSerializer(plan).data, status=201)


@headers
class RatePlanDetailView(PmsView):
    required = {"PATCH": "rate.manage"}

    @extend_schema(request=RatePlanInput, responses=RatePlanSerializer)
    def patch(self, request, pk):
        plans(self).get(pk=pk)
        data = valid(RatePlanInput, request, partial=True)
        data.pop("code", None)
        plan = tariffs.update_plan(pk, expected_version=data.pop("version", -1), **data)
        return Response(RatePlanSerializer(plan).data)


class _PlanStatus(PmsView):
    required = {"POST": "rate.manage"}
    archived: bool

    @extend_schema(request=None, responses=RatePlanSerializer)
    def post(self, request, pk):
        plans(self).get(pk=pk)
        return Response(RatePlanSerializer(tariffs.set_plan_archived(pk, self.archived)).data)


@headers
class ArchivePlanView(_PlanStatus):
    archived = True


@headers
class ReactivatePlanView(_PlanStatus):
    archived = False


@headers
class SeasonListView(PmsView):
    required = {"GET": "reservation.view", "POST": "rate.manage"}

    @extend_schema(responses=SeasonSerializer(many=True))
    def get(self, request):
        rows = Season.objects.filter(establishment_id=self.establishment_id).order_by("name")
        return Response(SeasonSerializer(rows, many=True).data)

    @extend_schema(request=SeasonInput, responses={201: SeasonSerializer})
    def post(self, request):
        data = valid(SeasonInput, request)
        season = tariffs.save_season(
            establishment_id=self.establishment_id,
            name=data["name"],
            periods=[(p["start_date"], p["end_date"]) for p in data["periods"]],
        )
        return Response(SeasonSerializer(season).data, status=201)


@headers
class SeasonDetailView(PmsView):
    required = {"PUT": "rate.manage"}

    @extend_schema(request=SeasonInput, responses=SeasonSerializer)
    def put(self, request, pk):
        Season.objects.get(pk=pk, establishment_id=self.establishment_id)
        data = valid(SeasonInput, request)
        season = tariffs.save_season(
            establishment_id=self.establishment_id,
            season_id=pk,
            name=data["name"],
            periods=[(p["start_date"], p["end_date"]) for p in data["periods"]],
        )
        return Response(SeasonSerializer(season).data)


def rates(view):
    return Rate.objects.filter(establishment_id=view.establishment_id).select_related(
        "plan", "room_type", "season"
    )


@headers
class RateListView(PmsView):
    """Grille : prix par plan, type, saison et jour, avec leur validité (E65)."""

    required = {"GET": "reservation.view", "POST": "rate.manage"}

    @extend_schema(
        parameters=[
            OpenApiParameter("plan", str),
            OpenApiParameter("type", str),
            OpenApiParameter("current", bool),
        ],
        responses=RoomRateSerializer(many=True),
    )
    def get(self, request):
        params = request.query_params
        rows = rates(self)
        if params.get("plan"):
            rows = rows.filter(plan_id=params["plan"])
        if params.get("type"):
            rows = rows.filter(room_type_id=params["type"])
        if params.get("current") in ("1", "true"):
            from django.db.models import Q

            from .services.rooms import today

            day = today(self.establishment_id)
            rows = rows.filter(Q(valid_to__isnull=True) | Q(valid_to__gt=day))
        rows = rows.order_by(
            "plan__code", "room_type__code", "season__name", "weekday", "valid_from"
        )
        return Response(RoomRateSerializer(rows, many=True).data)

    @extend_schema(request=RoomRateInput, responses={201: RoomRateSerializer})
    def post(self, request):
        rate = tariffs.set_rate(
            establishment_id=self.establishment_id, **valid(RoomRateInput, request)
        )
        return Response(RoomRateSerializer(rates(self).get(pk=rate.pk)).data, status=201)


@headers
class CloseRateView(PmsView):
    required = {"POST": "rate.manage"}

    @extend_schema(request=RoomCloseRateInput, responses=RoomRateSerializer)
    def post(self, request, pk):
        rates(self).get(pk=pk)
        tariffs.close_rate(pk, **valid(RoomCloseRateInput, request))
        return Response(RoomRateSerializer(rates(self).get(pk=pk)).data)


@headers
class SupplementListView(PmsView):
    required = {"GET": "reservation.view", "POST": "rate.manage"}

    @extend_schema(responses=SupplementSerializer(many=True))
    def get(self, request):
        rows = Supplement.objects.filter(establishment_id=self.establishment_id).select_related(
            "room_type"
        )
        return Response(SupplementSerializer(rows.order_by("kind"), many=True).data)

    @extend_schema(request=SupplementInput, responses={201: SupplementSerializer})
    def post(self, request):
        data = valid(SupplementInput, request)
        data["age_bands"] = [dict(b) for b in data.get("age_bands", [])]
        supplement = tariffs.set_supplement(establishment_id=self.establishment_id, **data)
        return Response(SupplementSerializer(supplement).data, status=201)


@headers
class RestrictionListView(PmsView):
    required = {"GET": "reservation.view", "POST": "rate.manage"}

    @extend_schema(responses=RestrictionSerializer(many=True))
    def get(self, request):
        rows = StayRestriction.objects.filter(establishment_id=self.establishment_id)
        rows = rows.select_related("plan", "room_type").order_by("start_date")
        return Response(RestrictionSerializer(rows, many=True).data)

    @extend_schema(request=RestrictionInput, responses={201: RestrictionSerializer})
    def post(self, request):
        rule = tariffs.add_restriction(
            establishment_id=self.establishment_id, **valid(RestrictionInput, request)
        )
        return Response(RestrictionSerializer(rule).data, status=201)


@headers
class RestrictionDetailView(PmsView):
    required = {"DELETE": "rate.manage"}

    @extend_schema(responses={204: None})
    def delete(self, request, pk):
        StayRestriction.objects.get(pk=pk, establishment_id=self.establishment_id)
        tariffs.remove_restriction(pk)
        return Response(status=204)


@headers
class QuoteView(PmsView):
    """Prix d'un séjour, nuit par nuit, par le service unique (4.5, RG-TAR-07)."""

    required = {"POST": "reservation.view"}

    @extend_schema(request=QuoteInput, responses=QuoteSerializer)
    def post(self, request):
        data = valid(QuoteInput, request)
        result = pricing.quote(establishment_id=self.establishment_id, **data)
        code = result.currency
        return Response(
            {
                "currency": code,
                "nights": [
                    {
                        "date": n.date,
                        "season": n.season,
                        **{
                            k: text(getattr(n, k), code)
                            for k in (
                                "base",
                                "supplements",
                                "discount",
                                "price",
                                "total_ht",
                                "total_tax",
                                "total",
                            )
                        },
                        "taxes": [
                            {
                                "code": t["code"],
                                "name": t["name"],
                                "amount": text(t["amount"], code),
                            }
                            for t in n.taxes
                        ],
                    }
                    for n in result.nights
                ],
                "total_ht": text(result.total_ht, code),
                "total_tax": text(result.total_tax, code),
                "total": text(result.total, code),
                "violations": result.violations,
            }
        )
