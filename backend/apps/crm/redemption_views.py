"""Utiliser ses points, leur valeur et les rapports : /api/v1/crm/… (8.4, 8.5, 14.4 ; CRM-L9)."""

from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.response import Response

from apps.pms.models import Reservation
from apps.pms.services import loyalty as hotel
from apps.pos.order_views import OrderAccess

from .models import Channel, Complaint, LoyaltyHold
from .services import liability, loyalty, redemption, reports, tastes
from .views import CrmView, asked, headers, valid

CONTEXTS = LoyaltyHold.Context.choices


def money_field(**more):
    return serializers.DecimalField(max_digits=20, decimal_places=2, **more)


def percent_field(**more):
    return serializers.DecimalField(max_digits=7, decimal_places=1, allow_null=True, **more)


# Utiliser ses points.


class LoyaltyHoldSerializer(serializers.ModelSerializer):
    amount = money_field()
    context = serializers.ChoiceField(choices=CONTEXTS)
    status = serializers.ChoiceField(choices=LoyaltyHold.Status.choices)
    member = serializers.SerializerMethodField()
    confirmed = serializers.SerializerMethodField()
    proof = serializers.ChoiceField(choices=LoyaltyHold.Proof.choices, allow_blank=True)
    sends_code = serializers.SerializerMethodField(help_text="Un code peut partir vers ce membre.")

    class Meta:
        model = LoyaltyHold
        fields = [
            "id",
            "context",
            "context_ref",
            "points",
            "amount",
            "currency",
            "status",
            "member",
            "confirmed",
            "proof",
            "sends_code",
            "expires_at",
        ]

    def get_member(self, row) -> str:
        """Un serveur voit le nom, rien d'autre (14.1)."""
        customer = loyalty.holder(row.account).customer
        return customer.display_name if customer else ""

    def get_sends_code(self, row) -> bool:
        account = loyalty.holder(row.account)
        return bool(account.customer_id and redemption._ways(account, row.establishment_id))

    def get_confirmed(self, row) -> bool:
        return row.confirmed_at is not None


class LoyaltyOfferMemberSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    number = serializers.CharField()
    customer = serializers.CharField()
    level = serializers.CharField()
    available = serializers.IntegerField()
    most = serializers.IntegerField(help_text="Le plus de points utilisables ici.")
    worth = money_field(help_text="La remise que ces points donnent.")
    point_value = serializers.DecimalField(
        max_digits=30, decimal_places=10, help_text="Dans la devise de l'addition."
    )
    mine = serializers.BooleanField()
    sends_code = serializers.BooleanField(help_text="Un code peut être envoyé à ce membre.")


class LoyaltyOfferSerializer(serializers.Serializer):
    currency = serializers.CharField()
    payable = money_field()
    fixed_customer = serializers.BooleanField(help_text="Le payeur est déjà connu.")
    hold = LoyaltyHoldSerializer(allow_null=True)
    members = LoyaltyOfferMemberSerializer(many=True)


class LoyaltyOfferFilter(serializers.Serializer):
    context = serializers.ChoiceField(choices=CONTEXTS)
    ref = serializers.UUIDField(help_text="La part à payer ou le folio.")
    search = serializers.CharField(max_length=100, required=False, allow_blank=True, default="")


class LoyaltyHoldInput(serializers.Serializer):
    account_id = serializers.UUIDField()
    context = serializers.ChoiceField(choices=CONTEXTS)
    ref = serializers.UUIDField()
    points = serializers.IntegerField(min_value=1, max_value=loyalty.MAX_POINTS)


class LoyaltyProofInput(serializers.Serializer):
    proof = serializers.ChoiceField(choices=LoyaltyHold.Proof.choices)
    code = serializers.CharField(max_length=10, required=False, allow_blank=True, default="")


class LoyaltyCodeSerializer(serializers.Serializer):
    way = serializers.ChoiceField(choices=[("sms", "sms"), ("email", "email")])


class RedeemView(OrderAccess):
    """Au restaurant, la personne peut s'être identifiée par son PIN sur un terminal (POS, 8.5)."""

    module = "crm"
    required = {"POST": redemption.REDEEM}

    def held(self, pk) -> LoyaltyHold:
        return LoyaltyHold.objects.get(pk=pk, establishment_id=self.establishment_id)


@headers
class LoyaltyHoldListView(RedeemView):
    required = {"GET": redemption.REDEEM, "POST": redemption.REDEEM}

    @extend_schema(parameters=[LoyaltyOfferFilter], responses=LoyaltyOfferSerializer)
    def get(self, request):
        """Ce que cette addition ou ce folio permet, et la remise déjà inscrite."""
        found = redemption.offer(self.establishment_id, **asked(LoyaltyOfferFilter, request))
        return Response(LoyaltyOfferSerializer(found).data)

    @extend_schema(request=LoyaltyHoldInput, responses={201: LoyaltyHoldSerializer})
    def post(self, request):
        row = redemption.hold(
            establishment_id=self.establishment_id, **valid(LoyaltyHoldInput, request)
        )
        return Response(LoyaltyHoldSerializer(row).data, 201)


@headers
class LoyaltyHoldCodeView(RedeemView):
    @extend_schema(request=None, responses=LoyaltyCodeSerializer)
    def post(self, request, pk):
        return Response({"way": redemption.send_code(self.held(pk).pk)})


@headers
class LoyaltyHoldConfirmView(RedeemView):
    @extend_schema(request=LoyaltyProofInput, responses=LoyaltyHoldSerializer)
    def post(self, request, pk):
        self.held(pk)
        data = valid(LoyaltyProofInput, request)
        self.counted(lambda: redemption.verify(pk, **data))
        row = redemption.confirm(pk, proof=data["proof"], actor=self.actor(request))
        return Response(LoyaltyHoldSerializer(row).data)


@headers
class LoyaltyHoldReleaseView(RedeemView):
    @extend_schema(request=None, responses=LoyaltyHoldSerializer)
    def post(self, request, pk):
        return Response(LoyaltyHoldSerializer(redemption.release(self.held(pk).pk)).data)


# Surclassement (RG-FID-10).


class LoyaltyRoomSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    name = serializers.CharField()
    free = serializers.IntegerField()


class LoyaltyUpgradeSerializer(serializers.Serializer):
    level = serializers.CharField(help_text="Vide : ce client n'a pas cet avantage.")
    rooms = LoyaltyRoomSerializer(many=True)


@headers
class LoyaltyUpgradeView(CrmView):
    required = {"GET": loyalty.VIEW}

    @extend_schema(responses=LoyaltyUpgradeSerializer)
    def get(self, request, pk):
        row = Reservation.objects.get(pk=pk, establishment_id=self.establishment_id)
        level = redemption.upgrades_with(row.customer, self.establishment_id)
        found = {"level": level, "rooms": hotel.upgrades(row) if level else []}
        return Response(LoyaltyUpgradeSerializer(found).data)


# Valeur restante.


class LoyaltyValueSerializer(serializers.Serializer):
    points = serializers.IntegerField()
    accounts = serializers.IntegerField()
    point_value = serializers.DecimalField(max_digits=10, decimal_places=4)
    currency = serializers.CharField()
    value = money_field()


class LoyaltyMonthSerializer(LoyaltyValueSerializer):
    month = serializers.DateField()


class LoyaltyValuesSerializer(serializers.Serializer):
    now = LoyaltyValueSerializer(allow_null=True)
    months = LoyaltyMonthSerializer(many=True)


@headers
class LoyaltyValueView(CrmView):
    required = {"GET": liability.VIEW}

    @extend_schema(responses=LoyaltyValuesSerializer)
    def get(self, request):
        """Points promis aux membres du groupe : chaque mois fini, et aujourd'hui."""
        found = liability.shown(tastes.today(self.establishment_id))
        return Response(LoyaltyValuesSerializer(found).data)


# Rapports.


class CrmReportFilter(serializers.Serializer):
    first = serializers.DateField()
    last = serializers.DateField()


class CrmReturningSerializer(serializers.Serializer):
    guests = serializers.IntegerField()
    returning = serializers.IntegerField()
    percent = percent_field()


class CrmArrivalSerializer(serializers.Serializer):
    month = serializers.DateField()
    source = serializers.CharField()
    first = serializers.IntegerField()
    again = serializers.IntegerField()


class CrmRegainedSerializer(serializers.Serializer):
    guests = serializers.IntegerField()
    regained = serializers.IntegerField()
    percent = percent_field()


class CrmChannelShareSerializer(serializers.Serializer):
    channel = serializers.ChoiceField(choices=Channel.choices)
    count = serializers.IntegerField()
    percent = percent_field()


class CrmTeamShareSerializer(serializers.Serializer):
    team = serializers.CharField(help_text="Un rôle, jamais une personne.")
    asked = serializers.IntegerField()
    agreed = serializers.IntegerField()
    percent = percent_field()


class CrmAgreementsSerializer(serializers.Serializer):
    guests = serializers.IntegerField()
    channels = CrmChannelShareSerializer(many=True)
    teams = CrmTeamShareSerializer(many=True)


class CrmCampaignCostSerializer(serializers.Serializer):
    parts = serializers.IntegerField()
    cost = serializers.CharField(allow_null=True)
    currency = serializers.CharField()


class CrmCampaignLineSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    name = serializers.CharField()
    channel = serializers.ChoiceField(choices=Channel.choices)
    delivered = serializers.IntegerField()
    clicks = serializers.IntegerField()
    withdrawals = serializers.IntegerField()
    bookings = serializers.IntegerField()
    sms = CrmCampaignCostSerializer(allow_null=True)


class CrmLoyaltyFiguresSerializer(serializers.Serializer):
    members = serializers.IntegerField(help_text="Comptes actifs du groupe.")
    joined = serializers.IntegerField(help_text="Adhésions ici, pendant la période.")
    earned = serializers.IntegerField(help_text="Ici, reprises déduites.")
    used = serializers.IntegerField(help_text="Ici, points rendus déduits.")
    expired = serializers.IntegerField(help_text="Dans tout le groupe.")
    left = LoyaltyValueSerializer(allow_null=True)


class CrmCategoryCountSerializer(serializers.Serializer):
    category = serializers.ChoiceField(choices=Complaint.Category.choices, allow_blank=True)
    count = serializers.IntegerField()


class CrmComplaintFiguresSerializer(serializers.Serializer):
    count = serializers.IntegerField()
    stays = serializers.IntegerField()
    per_100_stays = percent_field()
    judged = serializers.IntegerField()
    in_time = serializers.IntegerField()
    percent_in_time = percent_field()
    categories = CrmCategoryCountSerializer(many=True)


class CrmGestureFiguresSerializer(CrmCategoryCountSerializer):
    currency = serializers.CharField()
    amount = money_field()


class CrmThemeFiguresSerializer(serializers.Serializer):
    label = serializers.CharField()
    average = serializers.DecimalField(max_digits=4, decimal_places=1)
    count = serializers.IntegerField()


class CrmScoreMonthSerializer(serializers.Serializer):
    month = serializers.DateField()
    count = serializers.IntegerField()
    score = serializers.IntegerField(allow_null=True)


class CrmSatisfactionSerializer(serializers.Serializer):
    count = serializers.IntegerField()
    weak = serializers.BooleanField(help_text="Trop peu de réponses pour conclure.")
    score = serializers.IntegerField(allow_null=True)
    themes = CrmThemeFiguresSerializer(many=True)
    months = CrmScoreMonthSerializer(many=True)


class CrmReportSerializer(serializers.Serializer):
    first = serializers.DateField()
    last = serializers.DateField()
    returning = CrmReturningSerializer(help_text="Sur les douze mois qui finissent ce jour-là.")
    arrivals = CrmArrivalSerializer(many=True)
    regained = CrmRegainedSerializer()
    agreements = CrmAgreementsSerializer()
    campaigns = CrmCampaignLineSerializer(many=True)
    loyalty = CrmLoyaltyFiguresSerializer(allow_null=True)
    complaints = CrmComplaintFiguresSerializer()
    gestures = CrmGestureFiguresSerializer(many=True)
    satisfaction = CrmSatisfactionSerializer()


@headers
class CrmReportView(CrmView):
    required = {"GET": reports.VIEW}

    @extend_schema(parameters=[CrmReportFilter], responses=CrmReportSerializer)
    def get(self, request):
        found = reports.build(self.establishment_id, **asked(CrmReportFilter, request))
        return Response(CrmReportSerializer(found).data)
