"""« Mon espace » : ses heures, ses contestations et son code de pointage. Aucune permission."""

from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.response import Response

from .clock_views import TimesheetSerializer, sheet_shown
from .hours_views import PersonHoursSerializer, RatesSerializer
from .own_views import OwnView, own_headers
from .services import attendance, clock, common, hours, planning, timesheets
from .views import asked, valid


class OwnTimeFilter(serializers.Serializer):
    week = serializers.DateField(required=False, help_text="Cette semaine par défaut")


class OwnTimeSerializer(serializers.Serializer):
    week = serializers.DateField()
    code = serializers.ChoiceField(choices=clock.CODE_STATES, help_text="Code de pointage")
    rows = TimesheetSerializer(many=True)
    hours = PersonHoursSerializer(allow_null=True, help_text="Heures validées, classées")
    rates = RatesSerializer()


class OwnDisputeInput(serializers.Serializer):
    department_id = serializers.UUIDField()
    day = serializers.DateField()
    note = serializers.CharField(max_length=300)


class OwnClockCodeInput(serializers.Serializer):
    password = serializers.CharField(max_length=200)
    code = serializers.CharField(max_length=8)


@own_headers
class OwnTimeView(OwnView):
    required = {"GET": None}

    @extend_schema(parameters=[OwnTimeFilter], responses=OwnTimeSerializer)
    def get(self, request):
        me, today = self.found(), common.today()
        week = planning.monday(asked(OwnTimeFilter, request).get("week") or today)
        body = {"week": week, "code": "aucun", "rows": [], "hours": None, "rates": hours.NO_RATES}
        if me:
            rows = attendance.read([me.pk], week, week + 6 * attendance.DAY)
            shown = sorted((s for s in rows if s.day <= today), key=lambda s: s.day)
            body["rows"] = [sheet_shown(s) for s in shown]
            body["hours"] = next(iter(hours.of_week([me.pk], week)), None)
            body["rates"] = hours.rates_of(body["hours"])
            body["code"] = clock.situation(me)
        return Response(OwnTimeSerializer(body).data)


@own_headers
class OwnDisputeView(OwnView):
    required = {"POST": None}

    @extend_schema(request=OwnDisputeInput, responses={204: None})
    def post(self, request):
        me = self.me()
        timesheets.dispute(me, **valid(OwnDisputeInput, request))
        return Response(status=204)


@own_headers
class OwnClockCodeView(OwnView):
    """Le mot de passe est redemandé : un écran laissé ouvert ne change pas un code."""

    required = {"POST": None}

    @extend_schema(request=OwnClockCodeInput, responses={204: None})
    def post(self, request):
        me, data = self.me(), valid(OwnClockCodeInput, request)
        self.counted(lambda: clock.define(me, user=request.user, **data))
        return Response(status=204)
