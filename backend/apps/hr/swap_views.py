"""Échanges de créneaux (E222) et besoins calculés (4.2)."""

from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.response import Response

from .models import NeedSource, ShiftSwap
from .own_views import OwnShiftSerializer, OwnView, own_headers, own_shift
from .planning_views import CLOCK, PLAN, PUBLISH, PlanningIssueSerializer
from .services import forecasts, planning, swaps
from .views import HrOptionSerializer, HrView, asked, headers, named, valid

TEAMS = [
    ("salle", "Salle"),
    ("cuisine", "Cuisine"),
    ("technique", "Technique"),
    ("hebergement", "Hébergement"),
]
CONFIG = "hr_config.manage"


# Échanges : formes.


class ShiftSwapSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    status = serializers.ChoiceField(choices=ShiftSwap.Status.choices)
    giver = serializers.CharField()
    taker = serializers.CharField(help_text="Vide : proposé à tout le service")
    shift = OwnShiftSerializer()
    return_shift = OwnShiftSerializer(allow_null=True, help_text="Demandé en échange")
    note = serializers.CharField()
    reason = serializers.CharField(help_text="Du refus, ou de l'alerte passée outre")
    decided_by = serializers.CharField()
    mine = serializers.BooleanField(help_text="La personne y participe")
    version = serializers.IntegerField()


class OwnSwapSerializer(ShiftSwapSerializer):
    side = serializers.ChoiceField(
        choices=[("donne", "Donne"), ("recoit", "Reçoit"), ("libre", "Libre")],
        help_text="« libre » : proposé au service, à prendre",
    )


class SwapColleagueSerializer(HrOptionSerializer):
    shifts = OwnShiftSerializer(many=True, help_text="Ses créneaux échangeables de la semaine")


class OwnSwapFilter(serializers.Serializer):
    shift = serializers.UUIDField(help_text="Créneau à proposer")


class OwnSwapInput(serializers.Serializer):
    shift_id = serializers.UUIDField()
    colleague_id = serializers.UUIDField(
        required=False, allow_null=True, help_text="Vide : tout le service"
    )
    return_shift_id = serializers.UUIDField(required=False, allow_null=True)
    note = serializers.CharField(max_length=300, required=False, allow_blank=True)


class SwapAnswerInput(serializers.Serializer):
    action = serializers.ChoiceField(
        choices=[("accepter", "Accepter"), ("refuser", "Refuser"), ("retirer", "Retirer")]
    )
    version = serializers.IntegerField()


class SwapListSerializer(serializers.Serializer):
    waiting = ShiftSwapSerializer(many=True)
    recent = ShiftSwapSerializer(many=True)


class SwapCheckSerializer(serializers.Serializer):
    issues = PlanningIssueSerializer(many=True)


class SwapApproveInput(serializers.Serializer):
    version = serializers.IntegerField()
    override_reason = serializers.CharField(max_length=300, required=False, allow_blank=True)


class SwapRefuseInput(serializers.Serializer):
    version = serializers.IntegerField()
    reason = serializers.CharField(max_length=300, allow_blank=True)


def swap_shown(row, mine) -> dict:
    return {
        "id": row.pk,
        "status": row.status,
        "giver": str(row.giver),
        "taker": str(row.taker or ""),
        "shift": own_shift(row.shift),
        "return_shift": row.return_shift and own_shift(row.return_shift),
        "note": row.note,
        "reason": row.reason,
        "decided_by": named(row.decided_by),
        "mine": mine,
        "version": row.version,
    }


# Côté salarié.


@own_headers
class OwnSwapListView(OwnView):
    required = {"GET": None, "POST": None}

    @extend_schema(responses=OwnSwapSerializer(many=True))
    def get(self, request):
        me = self.found()
        if me is None:
            return Response([])
        data = [{**swap_shown(row, False), "side": "libre"} for row in swaps.offered(me)]
        data += [
            {**swap_shown(row, True), "side": "donne" if row.giver_id == me.pk else "recoit"}
            for row in swaps.of_person(me)
        ]
        return Response(OwnSwapSerializer(data, many=True).data)

    @extend_schema(request=OwnSwapInput, responses={204: None})
    def post(self, request):
        swaps.propose(self.me(), **valid(OwnSwapInput, request))
        return Response(status=204)


@own_headers
class OwnSwapOptionsView(OwnView):
    """À qui proposer ce créneau."""

    required = {"GET": None}

    @extend_schema(parameters=[OwnSwapFilter], responses=SwapColleagueSerializer(many=True))
    def get(self, request):
        rows = swaps.colleagues(self.me(), asked(OwnSwapFilter, request)["shift"])
        data = [{**row, "shifts": [own_shift(s) for s in row["shifts"]]} for row in rows]
        return Response(SwapColleagueSerializer(data, many=True).data)


@own_headers
class OwnSwapAnswerView(OwnView):
    required = {"POST": None}

    @extend_schema(request=SwapAnswerInput, responses={204: None})
    def post(self, request, pk):
        values = valid(SwapAnswerInput, request)
        act = {"accepter": swaps.accept, "refuser": swaps.decline, "retirer": swaps.withdraw}
        act[values["action"]](self.me(), pk, expected_version=values["version"])
        return Response(status=204)


# Côté chef.


@headers
class SwapListView(HrView):
    required = {"GET": PUBLISH}

    @extend_schema(responses=SwapListSerializer)
    def get(self, request):
        def shown(rows):
            return [swap_shown(row, swaps.is_own(self.rights, row)) for row in rows]

        data = {
            "waiting": shown(swaps.waiting(self.rights)),
            "recent": shown(swaps.recent(self.rights)),
        }
        return Response(SwapListSerializer(data).data)


@headers
class SwapCheckView(HrView):
    """Les contrôles du planning, comme si l'échange était validé."""

    required = {"GET": PUBLISH}

    @extend_schema(responses=SwapCheckSerializer)
    def get(self, request, pk):
        return Response(SwapCheckSerializer({"issues": swaps.preview(self.rights, pk)}).data)


@headers
class SwapApproveView(HrView):
    required = {"POST": PUBLISH}

    @extend_schema(request=SwapApproveInput, responses={204: None})
    def post(self, request, pk):
        values = valid(SwapApproveInput, request)
        swaps.approve(self.rights, pk, expected_version=values.pop("version"), **values)
        return Response(status=204)


@headers
class SwapRefuseView(HrView):
    required = {"POST": PUBLISH}

    @extend_schema(request=SwapRefuseInput, responses={204: None})
    def post(self, request, pk):
        values = valid(SwapRefuseInput, request)
        swaps.refuse(self.rights, pk, expected_version=values.pop("version"), **values)
        return Response(status=204)


# Besoins calculés.


class NeedReasonSerializer(serializers.Serializer):
    """Ce qui explique un nombre ; chaque prévision remplit ce qui la concerne."""

    departures = serializers.IntegerField(allow_null=True, default=None)
    stayovers = serializers.IntegerField(allow_null=True, default=None)
    arrivals = serializers.IntegerField(allow_null=True, default=None)
    points = serializers.DecimalField(10, 2, allow_null=True, default=None)
    reserved = serializers.IntegerField(allow_null=True, default=None, help_text="Couverts")
    average = serializers.DecimalField(
        8, 1, allow_null=True, default=None, help_text="Quatre mêmes jours passés"
    )
    capacity = serializers.DecimalField(8, 2, allow_null=True, default=None)
    outlet = serializers.CharField(default="")
    event = serializers.CharField(default="")
    label = serializers.CharField(default="")
    people = serializers.IntegerField(allow_null=True, default=None)


class NeedProposalSerializer(serializers.Serializer):
    key = serializers.CharField()
    day = serializers.DateField()
    source = serializers.ChoiceField(choices=NeedSource.choices)
    starts = serializers.TimeField(**CLOCK)
    ends = serializers.TimeField(**CLOCK)
    position = serializers.CharField()
    count = serializers.IntegerField()
    current = serializers.IntegerField(allow_null=True, help_text="Besoin déjà enregistré")
    reasons = NeedReasonSerializer(many=True)


class NeedProposalFilter(serializers.Serializer):
    department = serializers.UUIDField()
    week = serializers.DateField(help_text="Le lundi")


class NeedAcceptInput(serializers.Serializer):
    department_id = serializers.UUIDField()
    week = serializers.DateField()
    keys = serializers.ListField(
        child=serializers.CharField(max_length=200), min_length=1, max_length=200
    )


@headers
class NeedProposalView(HrView):
    """Propositions tirées des prévisions ; le chef les accepte ou non."""

    required = {"GET": PLAN, "POST": PLAN}

    @extend_schema(parameters=[NeedProposalFilter], responses=NeedProposalSerializer(many=True))
    def get(self, request):
        values = asked(NeedProposalFilter, request)
        rows = planning.departments(self.rights, PLAN).select_related("establishment")
        found = forecasts.shown(rows.get(pk=values["department"]), planning.monday(values["week"]))
        return Response(NeedProposalSerializer(found, many=True).data)

    @extend_schema(request=NeedAcceptInput, responses={204: None})
    def post(self, request):
        values = valid(NeedAcceptInput, request)
        week = planning.monday(values["week"])
        forecasts.accept(self.rights, values["department_id"], week, values["keys"])
        return Response(status=204)


class StaffingRuleSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    department_id = serializers.UUIDField()
    department = serializers.CharField(source="department.name")
    source = serializers.ChoiceField(choices=NeedSource.choices)
    outlet_id = serializers.UUIDField(source="outlet_ref", allow_null=True)
    outlet = serializers.CharField(source="outlet_name")
    team = serializers.ChoiceField(choices=TEAMS, allow_blank=True)
    position_id = serializers.UUIDField(allow_null=True)
    position = serializers.CharField(source="position.name", default="")
    capacity = serializers.DecimalField(8, 2, allow_null=True)
    departure_points = serializers.DecimalField(6, 2, allow_null=True)
    stayover_points = serializers.DecimalField(6, 2, allow_null=True)
    starts = serializers.TimeField(source="starts_at", allow_null=True, **CLOCK)
    ends = serializers.TimeField(source="ends_at", allow_null=True, **CLOCK)
    version = serializers.IntegerField()


class StaffingRulesSerializer(serializers.Serializer):
    rules = StaffingRuleSerializer(many=True)
    sources = serializers.ListField(
        child=serializers.ChoiceField(choices=NeedSource.choices),
        help_text="Prévisions disponibles : leur module est actif ici",
    )
    outlets = HrOptionSerializer(many=True)


class StaffingRuleInput(serializers.Serializer):
    department_id = serializers.UUIDField()
    source = serializers.ChoiceField(choices=NeedSource.choices)
    outlet_id = serializers.UUIDField(required=False, allow_null=True)
    team = serializers.ChoiceField(choices=TEAMS, required=False, allow_blank=True)
    position_id = serializers.UUIDField(required=False, allow_null=True)
    capacity = serializers.DecimalField(
        8, 2, min_value=0, required=False, allow_null=True, help_text="Par personne et par jour"
    )
    departure_points = serializers.DecimalField(6, 2, min_value=0, required=False, allow_null=True)
    stayover_points = serializers.DecimalField(6, 2, min_value=0, required=False, allow_null=True)
    starts = serializers.TimeField(required=False, allow_null=True, **CLOCK)
    ends = serializers.TimeField(required=False, allow_null=True, **CLOCK)


class StaffingRuleEditInput(StaffingRuleInput):
    version = serializers.IntegerField()


class HrRowVersionFilter(serializers.Serializer):
    version = serializers.IntegerField()


@headers
class StaffingRuleListView(HrView):
    required = {"GET": CONFIG, "POST": CONFIG}

    @extend_schema(responses=StaffingRulesSerializer)
    def get(self, request):
        place = self.establishment_id
        data = {
            "rules": forecasts.rules(place),
            "sources": forecasts.sources(place),
            "outlets": forecasts.outlets(place),
        }
        return Response(StaffingRulesSerializer(data).data)

    @extend_schema(request=StaffingRuleInput, responses={204: None})
    def post(self, request):
        forecasts.set_rule(self.establishment_id, **valid(StaffingRuleInput, request))
        return Response(status=204)


@headers
class StaffingRuleDetailView(HrView):
    required = {"PUT": CONFIG, "DELETE": CONFIG}

    @extend_schema(request=StaffingRuleEditInput, responses={204: None})
    def put(self, request, pk):
        values = valid(StaffingRuleEditInput, request)
        forecasts.set_rule(
            self.establishment_id, pk=pk, expected_version=values.pop("version"), **values
        )
        return Response(status=204)

    @extend_schema(parameters=[HrRowVersionFilter], responses={204: None})
    def delete(self, request, pk):
        forecasts.rules(self.establishment_id).get(pk=pk)
        version = asked(HrRowVersionFilter, request)["version"]
        forecasts.drop_rule(self.establishment_id, pk, expected_version=version)
        return Response(status=204)
