"""Heures validées d'une semaine, classées selon le profil social (5.3)."""

from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.response import Response

from .clock_views import VALIDATE, DayKeyInput, WeekSheetsFilter, _SheetView, _today
from .services import attendance, hours, planning, social, timesheets
from .views import HrOptionSerializer, asked, headers, valid


class ClassedSerializer(serializers.Serializer):
    """Minutes ; la nuit s'ajoute aux autres catégories sans les remplacer."""

    normal = serializers.IntegerField()
    first = serializers.IntegerField(help_text="Supplémentaires, première tranche")
    second = serializers.IntegerField(help_text="Supplémentaires, tranche suivante")
    rest = serializers.IntegerField(help_text="Jour de repos")
    holiday = serializers.IntegerField(help_text="Jour férié")
    unsorted = serializers.IntegerField(help_text="Une règle manque")
    night = serializers.IntegerField()


class RatesSerializer(serializers.Serializer):
    """Majorations validées, en pour cent ; vide : aucune."""

    first = serializers.IntegerField(allow_null=True)
    second = serializers.IntegerField(allow_null=True)
    rest = serializers.IntegerField(allow_null=True)
    holiday = serializers.IntegerField(allow_null=True)
    night = serializers.IntegerField(allow_null=True)


class DayHoursSerializer(serializers.Serializer):
    department_id = serializers.UUIDField(source="row.department_id")
    department = serializers.CharField(source="row.department.name")
    day = serializers.DateField(source="row.work_date")
    minutes = ClassedSerializer()
    rest_day = serializers.BooleanField(source="rest")
    rest_said = serializers.BooleanField(
        source="row.rest_day", allow_null=True, help_text="Réponse d'un responsable"
    )
    rest_note = serializers.CharField(source="row.rest_note")
    holiday = serializers.CharField(help_text="Nom du jour férié")
    refused = serializers.IntegerField(help_text="Faites, non accordées")
    note = serializers.CharField(source="row.note")


class PersonHoursSerializer(serializers.Serializer):
    employee_id = serializers.UUIDField(source="employee.pk")
    employee = serializers.CharField()
    number = serializers.CharField(source="employee.number")
    totals = ClassedSerializer()
    days = DayHoursSerializer(many=True, source="lines")
    refused = serializers.IntegerField(help_text="Minutes faites, non accordées")
    waiting = serializers.IntegerField(help_text="Journées pas encore validées")
    outdated = serializers.IntegerField(help_text="Journées à valider de nouveau")
    rules_needed = serializers.ListField(
        child=serializers.ChoiceField(choices=social.CODES), source="missing"
    )
    over_week = serializers.BooleanField(help_text="Plafond de la semaine atteint")
    over_year = serializers.BooleanField(help_text="Plafond de l'année atteint")
    own = serializers.SerializerMethodField()

    def get_own(self, row) -> bool:
        rights = self.context.get("rights")
        return rights is not None and timesheets.is_own(rights, row["employee"])


class WeekHoursSerializer(serializers.Serializer):
    week = serializers.DateField()
    today = serializers.DateField()
    department_id = serializers.UUIDField(allow_null=True)
    departments = HrOptionSerializer(many=True)
    rates = RatesSerializer()
    people = PersonHoursSerializer(many=True)


class RestDayInput(DayKeyInput):
    value = serializers.BooleanField(
        allow_null=True, help_text="Vide : l'ERP le déduit de la semaine"
    )
    note = serializers.CharField(max_length=300, required=False, allow_blank=True, default="")


@headers
class WeekHoursView(_SheetView):
    required = {"GET": VALIDATE}

    @extend_schema(parameters=[WeekSheetsFilter], responses=WeekHoursSerializer)
    def get(self, request):
        data = asked(WeekSheetsFilter, request)
        department = self.chosen(data.get("department"))
        today = _today(self.establishment_id)
        week = planning.monday(data.get("week") or today)
        last, people, rates = week + hours.WEEK, [], hours.NO_RATES
        if department:
            staff = attendance.staff_of([department], week, last)
            people = hours.of_week(staff, week, [department])
            rates = hours.rates(department.establishment.legal_entity_id, last)
        body = {
            "week": week,
            "today": today,
            "department_id": department and department.pk,
            "departments": self.places(),
            "rates": rates,
            "people": people,
        }
        return Response(WeekHoursSerializer(body, context={"rights": self.rights}).data)


@headers
class RestDayView(_SheetView):
    required = {"POST": VALIDATE}

    @extend_schema(request=RestDayInput, responses={204: None})
    def post(self, request):
        timesheets.mark_rest(self.rights, **valid(RestDayInput, request))
        return Response(status=204)
