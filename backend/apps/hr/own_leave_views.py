"""« Mon espace », congés : écran E225. La personne lit et demande pour elle seule."""

from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.response import Response

from apps.core.services import approvals

from .leave_views import (
    AbsenceTypeOptionSerializer,
    LeaveBalanceSerializer,
    LeaveDatesInput,
    LeaveVersionInput,
    balances_shown,
)
from .models import AbsenceType, LeaveRequest
from .own_views import OwnView, own_headers
from .services import common, leaves
from .services import leave_counters as counters
from .views import valid


class OwnLeaveRowSerializer(serializers.ModelSerializer):
    type = serializers.CharField(source="type.name")
    proof = serializers.ChoiceField(source="type.proof", choices=AbsenceType.Proof.choices)

    class Meta:
        model = LeaveRequest
        fields = [
            "id",
            "type",
            "starts_on",
            "ends_on",
            "days",
            "status",
            "answer",
            "offered_starts_on",
            "offered_ends_on",
            "proof",
            "proof_on",
            "cancel_asked",
            "version",
        ]


class OwnLeaveSerializer(serializers.Serializer):
    linked = serializers.BooleanField(help_text="Compte lié à un dossier")
    today = serializers.DateField()
    balances = LeaveBalanceSerializer(many=True)
    types = AbsenceTypeOptionSerializer(many=True)
    requests = OwnLeaveRowSerializer(many=True)
    can_delegate = serializers.BooleanField(
        help_text="Approuve des demandes : peut prêter ce pouvoir pendant son absence"
    )


class LeavePreviewSerializer(serializers.Serializer):
    days = serializers.DecimalField(max_digits=5, decimal_places=1, allow_null=True)
    available = serializers.DecimalField(max_digits=7, decimal_places=2, allow_null=True)
    left = serializers.DecimalField(max_digits=7, decimal_places=2, allow_null=True)
    code = serializers.CharField(help_text="Vide : la demande peut partir")
    message = serializers.CharField()


@own_headers
class OwnLeaveView(OwnView):
    required = {"GET": None, "POST": None}

    @extend_schema(responses=OwnLeaveSerializer)
    def get(self, request):
        me = self.found()
        body = {
            "linked": me is not None,
            "today": common.today(),
            "balances": [],
            "types": [],
            "requests": [],
            "can_delegate": False,
        }
        if me:
            body |= {
                "balances": balances_shown(counters.balances([me.pk])[me.pk]),
                "types": leaves.askable(),
                "requests": me.leaves.select_related("type").order_by("-starts_on")[:50],
                "can_delegate": bool(approvals.delegates(self.membership.pk)),
            }
        return Response(OwnLeaveSerializer(body).data)

    @extend_schema(request=LeaveDatesInput, responses={201: OwnLeaveRowSerializer})
    def post(self, request):
        row = leaves.ask(self.me(), **valid(LeaveDatesInput, request))
        return Response(OwnLeaveRowSerializer(row).data, status=201)


@own_headers
class OwnLeavePreviewView(OwnView):
    """Jours décomptés et solde restant, avant d'envoyer. N'enregistre rien."""

    required = {"POST": None}

    @extend_schema(request=LeaveDatesInput, responses=LeavePreviewSerializer)
    def post(self, request):
        body = leaves.preview(self.me(), **valid(LeaveDatesInput, request))
        return Response(LeavePreviewSerializer(body).data)


@own_headers
class OwnLeaveWithdrawView(OwnView):
    required = {"POST": None}

    @extend_schema(request=LeaveVersionInput, responses=OwnLeaveRowSerializer)
    def post(self, request, pk):
        me = self.me()
        me.leaves.get(pk=pk)
        version = valid(LeaveVersionInput, request)["version"]
        row = leaves.withdraw(me, pk, expected_version=version)
        return Response(OwnLeaveRowSerializer(row).data)


@own_headers
class OwnLeaveAcceptView(OwnView):
    """« Ces dates me conviennent. »"""

    required = {"POST": None}

    @extend_schema(request=LeaveVersionInput, responses=OwnLeaveRowSerializer)
    def post(self, request, pk):
        me = self.me()
        me.leaves.get(pk=pk)
        version = valid(LeaveVersionInput, request)["version"]
        row = leaves.accept(me, pk, expected_version=version)
        return Response(OwnLeaveRowSerializer(row).data)
