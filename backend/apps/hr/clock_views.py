"""Pointage : tablette (E214), présences du jour (E223), feuilles de temps (E224) et appareils."""

import datetime
import hashlib
from contextlib import contextmanager

from django.utils import timezone
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import serializers
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle

from apps.core.auth_views import BaseAPIView
from apps.core.context import tenant_context

from .config_views import CONFIG
from .models import ClockTerminal, Department, TimeEntry, TimesheetDay
from .planning_views import CLOCK
from .services import attendance, clock, planning, scope, timesheets
from .views import EDIT, HrOptionSerializer, HrView, asked, headers, named, valid

KEY_HEADER = "X-Clock-Key"
CORRECT, VALIDATE = timesheets.CORRECT, timesheets.VALIDATE
Kind = TimeEntry.Kind
STATES = EXPECTED, LATE, HERE, PAUSED, GONE, MISSING, AWAY = [
    "attendu",
    "en_retard",
    "present",
    "en_pause",
    "parti",
    "non_venu",
    "absent",
]


# Tablette, sans session.


class ClockPairInput(serializers.Serializer):
    code = serializers.CharField(max_length=20)


class ClockPlaceSerializer(serializers.Serializer):
    name = serializers.CharField(help_text="Nom de la tablette")
    establishment = serializers.CharField()
    timezone = serializers.CharField()
    now = serializers.DateTimeField()
    public_key = serializers.CharField(help_text="Chiffre un pointage fait sans réseau")


class PairedSerializer(ClockPlaceSerializer):
    key = serializers.CharField(help_text="Clé de l'appareil, montrée une seule fois")


class ClockFilter(serializers.Serializer):
    pending = serializers.IntegerField(
        required=False, min_value=0, max_value=100_000, help_text="Pointages pas encore envoyés"
    )


class ClockPersonInput(serializers.Serializer):
    number = serializers.CharField(max_length=30, help_text="Matricule")
    code = serializers.CharField(max_length=8)


class ClockChooseInput(ClockPersonInput):
    new_code = serializers.CharField(max_length=8)


class ClockPersonSerializer(serializers.Serializer):
    must_choose = serializers.BooleanField(
        help_text="Code provisoire : la personne choisit le sien"
    )
    name = serializers.CharField()
    photo = serializers.CharField(help_text="Vide, ou image en data:")
    state = serializers.ChoiceField(choices=clock.STATES)
    since = serializers.DateTimeField(allow_null=True)
    options = serializers.ListField(
        child=serializers.ChoiceField(choices=Kind.choices), help_text="Le premier est attendu"
    )
    ticket = serializers.CharField()


class PunchInput(serializers.Serializer):
    ticket = serializers.CharField(max_length=500)
    kind = serializers.ChoiceField(choices=[k for k in Kind.values if k != Kind.CANCEL])
    id = serializers.UUIDField(help_text="Donné par l'appareil : un renvoi ne compte qu'une fois")


class PunchedSerializer(serializers.Serializer):
    name = serializers.CharField()
    kind = serializers.ChoiceField(choices=Kind.choices)
    at = serializers.DateTimeField()


class SealedEntryInput(serializers.Serializer):
    id = serializers.UUIDField()
    sealed = serializers.CharField(max_length=600)


class ClockSyncInput(serializers.Serializer):
    sent_at = serializers.DateTimeField(help_text="Heure de l'appareil à l'envoi")
    entries = SealedEntryInput(many=True, allow_empty=False, max_length=clock.BATCH)


class SyncedSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    status = serializers.ChoiceField(choices=clock.RESULTS)


device = extend_schema(
    parameters=[OpenApiParameter(KEY_HEADER, str, OpenApiParameter.HEADER, required=True)]
)


class ClockThrottle(ScopedRateThrottle):
    """Par tablette : celles d'un même hôtel partagent une adresse."""

    def get_ident(self, request):
        key = request.headers.get(KEY_HEADER)
        return hashlib.sha256(key.encode()).hexdigest() if key else super().get_ident(request)


class ClockView(BaseAPIView):
    """Ni session ni cookie : la clé de l'appareil suffit et n'ouvre que ces routes."""

    authentication_classes = []
    permission_classes = [AllowAny]
    throttle_classes = [ClockThrottle]
    throttle_scope = "clock"

    @contextmanager
    def terminal(self, pending=None):
        key = self.request.headers.get(KEY_HEADER, "")
        with tenant_context(organisation_id=clock.organisation_of(key)):
            yield clock.identify(key, pending)


def place_of(terminal) -> dict:
    place = terminal.establishment
    return {
        "name": terminal.name,
        "establishment": place.name,
        "timezone": str(planning.zone(place)),
        "now": timezone.now(),
        "public_key": clock.public_key(terminal),
    }


class ClockPairView(ClockView):
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "auth"

    @extend_schema(request=ClockPairInput, responses=PairedSerializer)
    def post(self, request):
        code = valid(ClockPairInput, request)["code"]
        with tenant_context(organisation_id=clock.organisation_of_code(code)):
            row, key = clock.pair(code)
            return Response(PairedSerializer({**place_of(row), "key": key}).data)


@device
class ClockStateView(ClockView):
    """Appelée à l'ouverture puis chaque minute : la tablette sait si elle est encore déclarée."""

    @extend_schema(parameters=[ClockFilter], responses=ClockPlaceSerializer)
    def get(self, request):
        with self.terminal(asked(ClockFilter, request).get("pending")) as row:
            return Response(ClockPlaceSerializer(place_of(row)).data)


@device
class ClockPersonView(ClockView):
    @extend_schema(request=ClockPersonInput, responses=ClockPersonSerializer)
    def post(self, request):
        data, body = valid(ClockPersonInput, request), None
        with self.terminal() as row:
            employee, held, refusal = clock.verify(row, data["number"], data["code"])
            if refusal is None:
                body = {
                    **clock.shown(row, employee),
                    "must_choose": held.provisional_until is not None,
                }
        # Hors du contexte : l'échec compté est déjà gardé.
        if refusal is not None:
            raise refusal
        return Response(ClockPersonSerializer(body).data)


@device
class ClockChooseView(ClockView):
    @extend_schema(request=ClockChooseInput, responses={204: None})
    def post(self, request):
        data = valid(ClockChooseInput, request)
        with self.terminal() as row:
            employee, held, refusal = clock.verify(row, data["number"], data["code"])
            if refusal is None:
                clock.choose(employee, held, data["new_code"])
        if refusal is not None:
            raise refusal
        return Response(status=204)


@device
class ClockPunchView(ClockView):
    @extend_schema(request=PunchInput, responses=PunchedSerializer)
    def post(self, request):
        data = valid(PunchInput, request)
        with self.terminal() as row:
            employee = clock.holder(row, data["ticket"])
            entry = clock.punch(row, employee, kind=data["kind"], key=data["id"])
            body = {"name": str(employee), "kind": entry.kind, "at": entry.at}
            return Response(PunchedSerializer(body).data)


@device
class ClockSyncView(ClockView):
    @extend_schema(request=ClockSyncInput, responses=SyncedSerializer(many=True))
    def post(self, request):
        data = valid(ClockSyncInput, request)
        with self.terminal() as row:
            done = clock.receive(row, **data)
            return Response(SyncedSerializer(done, many=True).data)


# Appareils et codes, pour les responsables.


class ClockTerminalSerializer(serializers.ModelSerializer):
    class Meta:
        model = ClockTerminal
        fields = ["id", "name", "status", "last_seen_at", "pending_entries"]


class ClockTerminalInput(serializers.Serializer):
    name = serializers.CharField(max_length=60)


class PairingCodeSerializer(serializers.Serializer):
    code = serializers.CharField(help_text="Montré une seule fois")
    expires_at = serializers.DateTimeField()


class ClockRevokeInput(serializers.Serializer):
    reason = serializers.CharField(max_length=300, required=False, allow_blank=True)


class _TerminalView(HrView):
    def rows(self):
        return ClockTerminal.objects.filter(establishment=self.establishment_id)


@headers
class ClockTerminalListView(_TerminalView):
    required = {"GET": CONFIG, "POST": CONFIG}

    @extend_schema(responses=ClockTerminalSerializer(many=True))
    def get(self, request):
        rows = self.rows().exclude(status=ClockTerminal.Status.REVOKED).order_by("name")
        return Response(ClockTerminalSerializer(rows, many=True).data)

    @extend_schema(request=ClockTerminalInput, responses={201: PairingCodeSerializer})
    def post(self, request):
        data = valid(ClockTerminalInput, request)
        row, code = clock.create_terminal(self.establishment_id, **data)
        body = {"code": code, "expires_at": row.pairing_expires_at}
        return Response(PairingCodeSerializer(body).data, status=201)


@headers
class ClockTerminalCodeView(_TerminalView):
    required = {"POST": CONFIG}

    @extend_schema(request=None, responses=PairingCodeSerializer)
    def post(self, request, pk):
        row, code = clock.renew(self.rows().get(pk=pk).pk)
        body = {"code": code, "expires_at": row.pairing_expires_at}
        return Response(PairingCodeSerializer(body).data)


@headers
class ClockTerminalRevokeView(_TerminalView):
    required = {"POST": CONFIG}

    @extend_schema(request=ClockRevokeInput, responses={204: None})
    def post(self, request, pk):
        found = self.rows().get(pk=pk).pk
        clock.revoke(found, **valid(ClockRevokeInput, request))
        return Response(status=204)


class ClockCodeStateSerializer(serializers.Serializer):
    state = serializers.ChoiceField(choices=clock.CODE_STATES)


@headers
class EmployeeClockCodeView(HrView):
    """Code provisoire remis à la personne ; le code qu'elle choisit ensuite n'est connu que
    d'elle."""

    required = {"GET": EDIT, "POST": EDIT, "DELETE": EDIT}

    @extend_schema(responses=ClockCodeStateSerializer)
    def get(self, request, pk):
        body = {"state": clock.situation(self.employee(pk, EDIT))}
        return Response(ClockCodeStateSerializer(body).data)

    @extend_schema(request=None, responses={201: PairingCodeSerializer})
    def post(self, request, pk):
        self.no_support(EDIT)
        row, code = clock.give(self.employee(pk, EDIT).pk)
        body = {"code": code, "expires_at": row.provisional_until}
        return Response(PairingCodeSerializer(body).data, status=201)

    @extend_schema(responses={204: None})
    def delete(self, request, pk):
        clock.remove(self.employee(pk, EDIT).pk)
        return Response(status=204)


# Feuilles de temps.


class TimeEntryShownSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    kind = serializers.ChoiceField(choices=Kind.choices)
    at = serializers.DateTimeField()
    time = serializers.TimeField(**CLOCK, help_text="À l'heure de l'établissement")
    next_day = serializers.BooleanField(help_text="Le lendemain du jour de travail")
    method = serializers.ChoiceField(choices=TimeEntry.Method.choices)
    offline = serializers.BooleanField()
    drift_minutes = serializers.IntegerField(help_text="Écart d'horloge à vérifier, sinon 0")
    establishment = serializers.CharField(help_text="Vide : l'établissement du service")
    reason = serializers.CharField()
    author = serializers.CharField(help_text="Vide : la personne elle-même")
    replaced = serializers.BooleanField(help_text="Ne compte plus, reste affiché")


class PlannedSerializer(serializers.Serializer):
    starts = serializers.TimeField(**CLOCK)
    ends = serializers.TimeField(**CLOCK)
    break_minutes = serializers.IntegerField()


class TimesheetSerializer(serializers.Serializer):
    employee_id = serializers.UUIDField()
    employee = serializers.CharField()
    number = serializers.CharField()
    department_id = serializers.UUIDField()
    department = serializers.CharField()
    day = serializers.DateField()
    status = serializers.ChoiceField(choices=TimesheetDay.Status.choices)
    over = serializers.BooleanField(help_text="La journée est terminée")
    away = serializers.BooleanField(help_text="Absence accordée")
    shifts = PlannedSerializer(many=True)
    entries = TimeEntryShownSerializer(many=True)
    planned = serializers.IntegerField(help_text="Minutes prévues, pause déduite")
    worked = serializers.IntegerField(help_text="Minutes retenues")
    rest = serializers.IntegerField(help_text="Minutes de pause déduites")
    late = serializers.IntegerField()
    left = serializers.IntegerField(help_text="Départ anticipé, en minutes")
    early = serializers.IntegerField(help_text="Avant le créneau, en minutes")
    extra = serializers.IntegerField(help_text="Hors du créneau, en minutes")
    early_ok = serializers.BooleanField(allow_null=True)
    extra_ok = serializers.BooleanField(allow_null=True)
    break_minutes = serializers.IntegerField(allow_null=True, help_text="Pause décidée")
    note = serializers.CharField()
    codes = serializers.ListField(child=serializers.ChoiceField(choices=attendance.CODES))
    undecided = serializers.BooleanField(help_text="Une réponse est attendue avant de valider")
    validated_by = serializers.CharField()
    dispute_round = serializers.IntegerField()
    dispute_note = serializers.CharField()
    answer = serializers.CharField()
    answered_by = serializers.CharField()
    own = serializers.BooleanField(help_text="Ses propres heures : personne ne se valide")


class WeekSheetsSerializer(serializers.Serializer):
    week = serializers.DateField()
    today = serializers.DateField()
    department_id = serializers.UUIDField(allow_null=True)
    departments = HrOptionSerializer(many=True)
    can_correct = serializers.BooleanField()
    tolerance = serializers.IntegerField()
    rows = TimesheetSerializer(many=True)


class WeekSheetsFilter(serializers.Serializer):
    week = serializers.DateField(required=False, help_text="Cette semaine par défaut")
    department = serializers.UUIDField(required=False)


class DayKeyInput(serializers.Serializer):
    employee_id = serializers.UUIDField()
    department_id = serializers.UUIDField()
    day = serializers.DateField()


class CorrectionInput(DayKeyInput):
    kind = serializers.ChoiceField(choices=Kind.choices)
    time = serializers.TimeField(required=False, allow_null=True)
    next_day = serializers.BooleanField(required=False, default=False)
    replaces_id = serializers.UUIDField(required=False, allow_null=True)
    reason = serializers.CharField(max_length=300)


class AsPlannedInput(DayKeyInput):
    reason = serializers.CharField(max_length=300)


class SheetDecisionInput(DayKeyInput):
    early_ok = serializers.BooleanField(required=False, allow_null=True, default=None)
    extra_ok = serializers.BooleanField(required=False, allow_null=True, default=None)
    break_minutes = serializers.IntegerField(
        required=False, allow_null=True, default=None, min_value=0, max_value=720
    )
    note = serializers.CharField(max_length=300, required=False, allow_blank=True, default="")


class ValidateDayInput(DayKeyInput):
    worked = serializers.IntegerField(help_text="Minutes montrées à l'écran")


class ValidateInput(serializers.Serializer):
    rows = ValidateDayInput(many=True, allow_empty=False, max_length=500)


class MaintainInput(DayKeyInput):
    answer = serializers.CharField(max_length=300)


def _entry(row, day, place, tz, replaced) -> dict:
    local = row.at.astimezone(tz)
    drift = abs(row.drift_seconds) > attendance.MAX_DRIFT
    return {
        "id": row.pk,
        "kind": row.kind,
        "at": row.at,
        "time": local.time(),
        "next_day": local.date() > day,
        "method": row.method,
        "offline": row.offline,
        "drift_minutes": round(row.drift_seconds / 60) if drift else 0,
        "establishment": "" if row.establishment_id == place.pk else row.establishment.name,
        "reason": row.reason,
        "author": named(row.created_by) if row.method == TimeEntry.Method.MANUAL else "",
        "replaced": replaced,
    }


def _history(sheet) -> list[TimeEntry]:
    """Pointages remplacés par ceux de la journée, ou écartés d'elle : ils restent à côté."""
    found, frontier = [], [e.replaces_id for e in sheet.entries if e.replaces_id]
    while frontier:
        rows = list(
            TimeEntry.objects.filter(pk__in=frontier).select_related("establishment", "created_by")
        )
        found += rows
        frontier = [r.replaces_id for r in rows if r.replaces_id]
    return found


def sheet_shown(sheet, rights=None) -> dict:
    place, row, values = sheet.department.establishment, sheet.row, sheet.figures
    tz = planning.zone(place)
    entries = [(e, False) for e in sheet.entries] + [(e, True) for e in _history(sheet)]
    entries += [(e, True) for e in attendance.discarded(sheet, tz)]
    return {
        "employee_id": sheet.employee.pk,
        "employee": str(sheet.employee),
        "number": sheet.employee.number,
        "department_id": sheet.department.pk,
        "department": sheet.department.name,
        "day": sheet.day,
        "status": sheet.status,
        "over": sheet.over,
        "away": sheet.away,
        "shifts": [
            {
                "starts": s.starts_at.astimezone(tz).time(),
                "ends": s.ends_at.astimezone(tz).time(),
                "break_minutes": s.break_minutes,
            }
            for s in sheet.shifts
        ],
        "entries": [
            _entry(e, sheet.day, place, tz, gone)
            for e, gone in sorted(entries, key=lambda pair: (pair[0].at, pair[0].received_at))
        ],
        **{k: values[k] for k in ("planned", "worked", "late", "left", "early", "extra", "codes")},
        "rest": values["break"],
        "early_ok": row and row.early_ok,
        "extra_ok": row and row.extra_ok,
        "break_minutes": row.break_minutes if row else None,
        "note": row.note if row else "",
        "undecided": sheet.status == TimesheetDay.Status.OPEN and sheet.undecided,
        "validated_by": named(row.validated_by) if row else "",
        "dispute_round": row.dispute_round if row else 0,
        "dispute_note": row.dispute_note if row else "",
        "answer": row.answer if row else "",
        "answered_by": named(row.answered_by) if row else "",
        "own": rights is not None and timesheets.is_own(rights, sheet.employee),
    }


class _SheetView(HrView):
    def places(self):
        return (
            timesheets.departments(self.rights)
            .filter(establishment=self.establishment_id)
            .select_related("establishment")
            .order_by("name")
        )

    def chosen(self, pk):
        rows = self.places()
        return rows.get(pk=pk) if pk else rows.first()

    def shown(self, data):
        """La journée telle qu'elle est maintenant."""
        sheet = attendance.find(data["employee_id"], data["department_id"], data["day"])
        return Response(TimesheetSerializer(sheet_shown(sheet, self.rights)).data)


@headers
class TimesheetView(_SheetView):
    required = {"GET": VALIDATE}

    @extend_schema(parameters=[WeekSheetsFilter], responses=WeekSheetsSerializer)
    def get(self, request):
        data = asked(WeekSheetsFilter, request)
        department = self.chosen(data.get("department"))
        today = _today(self.establishment_id)
        week = planning.monday(data.get("week") or today)
        rows = []
        if department:
            rows = attendance.of_department(department, week, week + 6 * attendance.DAY)
        body = {
            "week": week,
            "today": today,
            "department_id": department and department.pk,
            "departments": self.places(),
            "can_correct": self.rights.has(CORRECT, self.establishment_id),
            "tolerance": attendance.tolerance(self.establishment_id),
            "rows": [
                sheet_shown(s, self.rights)
                for s in sorted(rows, key=lambda s: (str(s.employee), s.day))
                if s.day <= today
            ],
        }
        return Response(WeekSheetsSerializer(body).data)


def _today(establishment_id) -> datetime.date:
    place = planning.Establishment.objects.get(pk=establishment_id)
    return timezone.now().astimezone(planning.zone(place)).date()


@headers
class TimeCorrectionView(_SheetView):
    required = {"POST": CORRECT}

    @extend_schema(request=CorrectionInput, responses=TimesheetSerializer)
    def post(self, request):
        data = valid(CorrectionInput, request)
        moment, later = data.pop("time", None), data.pop("next_day")
        at = None
        if moment is not None:
            department = scope.departments(self.rights, CORRECT).filter(pk=data["department_id"])
            place = department.select_related("establishment").first()
            if place is None:
                raise Department.DoesNotExist
            day = data["day"] + (attendance.DAY if later else datetime.timedelta(0))
            tz = planning.zone(place.establishment)
            at = datetime.datetime.combine(day, moment, tz)
        timesheets.correct(self.rights, at=at, **data)
        return self.shown(data)


@headers
class AsPlannedView(_SheetView):
    required = {"POST": CORRECT}

    @extend_schema(request=AsPlannedInput, responses=TimesheetSerializer)
    def post(self, request):
        data = valid(AsPlannedInput, request)
        timesheets.as_planned(self.rights, **data)
        return self.shown(data)


@headers
class TimesheetDecisionView(_SheetView):
    required = {"POST": VALIDATE}

    @extend_schema(request=SheetDecisionInput, responses=TimesheetSerializer)
    def post(self, request):
        data = valid(SheetDecisionInput, request)
        timesheets.decide(self.rights, **data)
        return self.shown(data)


class ValidatedSerializer(serializers.Serializer):
    count = serializers.IntegerField()


@headers
class TimesheetValidateView(_SheetView):
    required = {"POST": VALIDATE}

    @extend_schema(request=ValidateInput, responses=ValidatedSerializer)
    def post(self, request):
        rows = valid(ValidateInput, request)["rows"]
        count = timesheets.validate(self.rights, [dict(row) for row in rows])
        return Response(ValidatedSerializer({"count": count}).data)


@headers
class TimesheetMaintainView(_SheetView):
    required = {"POST": VALIDATE}

    @extend_schema(request=MaintainInput, responses=TimesheetSerializer)
    def post(self, request):
        data = valid(MaintainInput, request)
        timesheets.maintain(self.rights, **data)
        return self.shown(data)


# Présences du jour.


class PresentSerializer(serializers.Serializer):
    employee_id = serializers.UUIDField()
    employee = serializers.CharField()
    phone = serializers.CharField()
    state = serializers.ChoiceField(choices=STATES)
    shifts = PlannedSerializer(many=True)
    arrived = serializers.TimeField(**CLOCK, allow_null=True)
    left = serializers.TimeField(**CLOCK, allow_null=True)
    late = serializers.IntegerField(help_text="Minutes")


class PresentTeamSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    name = serializers.CharField()
    people = PresentSerializer(many=True)


class AttendanceSerializer(serializers.Serializer):
    day = serializers.DateField()
    now = serializers.TimeField(**CLOCK)
    clocking = serializers.BooleanField(help_text="Une tablette est en service ici")
    departments = PresentTeamSerializer(many=True)


def presence_state(sheet, now, tolerance) -> str:
    last = next(reversed(sheet.presences), None)
    if last and last.start and last.running(now):
        return PAUSED if last.on_break else HERE
    if last:
        return GONE
    if sheet.away:
        return AWAY
    limit = attendance.MINUTE * tolerance
    if any(s.starts_at + limit < now < s.ends_at for s in sheet.shifts):
        return LATE
    return EXPECTED if any(s.ends_at > now for s in sheet.shifts) else MISSING


@headers
class AttendanceView(_SheetView):
    required = {"GET": VALIDATE}

    @extend_schema(responses=AttendanceSerializer)
    def get(self, request):
        now, today = timezone.now(), _today(self.establishment_id)
        tolerance = attendance.tolerance(self.establishment_id)
        place = planning.Establishment.objects.get(pk=self.establishment_id)
        tz, teams = planning.zone(place), []
        for department in self.places():
            sheets = attendance.of_department(department, today - attendance.DAY, today, now)
            # La nuit commencée hier est encore au travail ce matin.
            rows = [s for s in sheets if s.day == today or not s.over]
            people = [self.person(s, now, tolerance, tz) for s in rows]
            people.sort(key=lambda p: (STATES.index(p["state"]) != 1, p["employee"]))
            teams.append({"id": department.pk, "name": department.name, "people": people})
        active = ClockTerminal.objects.filter(
            establishment=self.establishment_id, status=ClockTerminal.Status.ACTIVE
        )
        body = {
            "day": today,
            "now": now.astimezone(tz).time(),
            "clocking": active.exists(),
            "departments": teams,
        }
        return Response(AttendanceSerializer(body).data)

    def person(self, sheet, now, tolerance, tz) -> dict:
        starts = [p.start for p in sheet.presences if p.start]
        state = presence_state(sheet, now, tolerance)
        ends = [p.end for p in sheet.presences if p.end]
        waiting = [s.starts_at for s in sheet.shifts if s.starts_at < now]
        late = sheet.figures["late"]
        if state == LATE and waiting:
            late = int((now - min(waiting)) // attendance.MINUTE)
        return {
            "employee_id": sheet.employee.pk,
            "employee": str(sheet.employee),
            "phone": sheet.employee.phone,
            "state": state,
            "shifts": [
                {
                    "starts": s.starts_at.astimezone(tz).time(),
                    "ends": s.ends_at.astimezone(tz).time(),
                    "break_minutes": s.break_minutes,
                }
                for s in sheet.shifts
            ],
            "arrived": min(starts).astimezone(tz).time() if starts else None,
            "left": max(ends).astimezone(tz).time() if state == GONE and ends else None,
            "late": late,
        }
