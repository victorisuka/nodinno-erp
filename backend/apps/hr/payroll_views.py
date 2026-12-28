"""Période de paie, primes et retenues, codes et exports (section 7)."""

from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import serializers
from rest_framework.parsers import JSONParser, MultiPartParser
from rest_framework.response import Response

from apps.core.models import Establishment, LegalEntity
from apps.core.pagination import DefaultPagination
from apps.core.services import files, uploads
from apps.core.services.rights import EVERYWHERE
from apps.socle.models import Currency

from .contract_views import sent
from .models import (
    AbsenceType,
    ListStatus,
    PayrollEntry,
    PayrollExport,
    PayrollItem,
    PayrollPeriod,
    PayrollRubric,
)
from .services import common, payroll, payroll_entries, payroll_export, scope
from .views import SEE_BANK, HrView, asked, headers, named, valid

CLOSE, EXPORT = payroll.payroll_locks.CLOSE, "payroll_period.export"
SALARY, CONFIG = "employment_contract.view_salary", "hr_config.manage"
SEE, CREATE, APPROVE = payroll_entries.VIEW, payroll_entries.CREATE, payroll_entries.APPROVE


class PayrollView(HrView):
    """La société de l'établissement choisi. Le support n'y accède pas."""

    def entity(self, code) -> LegalEntity:
        self.no_support(code)
        return (
            Establishment.objects.select_related("legal_entity")
            .get(pk=self.establishment_id)
            .legal_entity
        )

    def whole(self, code) -> LegalEntity:
        """Une période porte sur toute la société : il faut ce droit dans chacun de ses lieux."""
        entity, places = self.entity(code), self.rights.scope(code)
        if places != EVERYWHERE:
            rows = Establishment.objects.filter(legal_entity=entity).exclude(
                status=Establishment.Status.CLOSED
            )
            if rows.exclude(pk__in=places).exists():
                self.deny(self.membership, code)
        return entity


# Périodes.


class PayrollPeriodSerializer(serializers.ModelSerializer):
    closed_by = serializers.SerializerMethodField()

    class Meta:
        model = PayrollPeriod
        fields = [
            "id",
            "number",
            "starts_on",
            "ends_on",
            "status",
            "version",
            "closed_by",
            "closed_at",
        ]

    def get_closed_by(self, row) -> str:
        return named(row.closed_by)


class PayrollPeriodListSerializer(serializers.Serializer):
    legal_entity = serializers.CharField()
    today = serializers.DateField()
    next_starts_on = serializers.DateField(
        allow_null=True, help_text="Vide : la première période, au jour choisi"
    )
    can_open = serializers.BooleanField(help_text="Aucune période n'est en cours")
    can_export = serializers.BooleanField()
    periods = PayrollPeriodSerializer(many=True)


class PayrollPeriodInput(serializers.Serializer):
    starts_on = serializers.DateField(required=False, allow_null=True)
    ends_on = serializers.DateField()


class PayrollVersionInput(serializers.Serializer):
    version = serializers.IntegerField()


class PayrollWaiverInput(serializers.Serializer):
    employee_id = serializers.UUIDField()
    reason = serializers.CharField(
        max_length=300, allow_blank=True, help_text="Vide : l'exception est retirée"
    )


class PayrollMissingSerializer(serializers.Serializer):
    employee_id = serializers.UUIDField(source="employee.pk")
    employee = serializers.CharField()
    code = serializers.ChoiceField(choices=payroll.MISSING)
    day = serializers.DateField()
    department = serializers.SerializerMethodField()

    def get_department(self, row) -> str:
        return row["department"].name if row["department"] else ""


class PayrollWaiverSerializer(serializers.Serializer):
    employee_id = serializers.UUIDField()
    employee = serializers.CharField()
    reason = serializers.CharField()
    author = serializers.SerializerMethodField()

    def get_author(self, row) -> str:
        return named(row.created_by)


class PayrollAlertSerializer(serializers.Serializer):
    code = serializers.ChoiceField(choices=payroll.ALERTS)
    employee = serializers.SerializerMethodField()
    detail = serializers.CharField()

    def get_employee(self, row) -> str:
        return str(row["employee"]) if row["employee"] else ""


class PayrollLineSerializer(serializers.Serializer):
    """Total d'un élément pour une personne, à côté de la période précédente."""

    element = serializers.CharField()
    label = serializers.CharField()
    unit = serializers.ChoiceField(choices=PayrollItem.Unit.choices)
    currency = serializers.CharField()
    total = serializers.DecimalField(max_digits=18, decimal_places=2)
    previous = serializers.DecimalField(max_digits=18, decimal_places=2)
    late = serializers.BooleanField(help_text="Une partie régularise une période clôturée")


class PayrollPersonSerializer(serializers.Serializer):
    employee_id = serializers.UUIDField()
    employee = serializers.CharField()
    number = serializers.CharField()
    lines = PayrollLineSerializer(many=True)


class PayrollExportSerializer(serializers.ModelSerializer):
    author = serializers.SerializerMethodField()
    expires_on = serializers.SerializerMethodField()
    available = serializers.SerializerMethodField(help_text="Faux : le fichier a expiré")
    file_format = serializers.ChoiceField(source="format", choices=payroll_export.FORMATS)
    file_layout = serializers.ChoiceField(source="layout", choices=PayrollExport.Layout.choices)

    class Meta:
        model = PayrollExport
        fields = [
            "id",
            "number",
            "name",
            "file_format",
            "file_layout",
            "reason",
            "with_salary",
            "with_bank",
            "sha256",
            "author",
            "created_at",
            "expires_on",
            "available",
        ]

    def get_author(self, row) -> str:
        return named(row.created_by)

    def get_expires_on(self, row) -> serializers.DateField:
        return payroll_export.expires_on(row).isoformat()

    def get_available(self, row) -> bool:
        return row.file_id is not None


class PayrollPeriodDetailSerializer(serializers.Serializer):
    period = PayrollPeriodSerializer()
    today = serializers.DateField()
    missing_items = PayrollMissingSerializer(many=True)
    waivers = PayrollWaiverSerializer(many=True)
    alerts = PayrollAlertSerializer(many=True)
    rules_needed = serializers.BooleanField(help_text="Des heures attendent une règle sociale")
    people = PayrollPersonSerializer(many=True)
    exports = PayrollExportSerializer(many=True)
    can_export = serializers.BooleanField()
    can_salary = serializers.BooleanField()
    can_bank = serializers.BooleanField()


class PayrollItemFilter(serializers.Serializer):
    employee = serializers.UUIDField(required=False)


class PayrollItemSerializer(serializers.Serializer):
    """Une ligne et son origine (RG-EVP-02)."""

    element = serializers.CharField()
    label = serializers.CharField()
    unit = serializers.ChoiceField(choices=PayrollItem.Unit.choices)
    value = serializers.DecimalField(max_digits=18, decimal_places=2)
    currency = serializers.CharField()
    pay = serializers.ChoiceField(choices=AbsenceType.Pay.choices, allow_blank=True)
    source = serializers.ChoiceField(choices=PayrollItem.Source.choices)
    day = serializers.DateField()
    fact_starts_on = serializers.SerializerMethodField(
        help_text="Premier jour de la période régularisée ; vide : la période elle-même"
    )

    def get_fact_starts_on(self, row) -> serializers.DateField(allow_null=True):
        late = row.fact_period.pk != self.context["period"].pk
        return row.fact_period.starts_on.isoformat() if late else None


@headers
class PayrollPeriodListView(PayrollView):
    required = {"GET": CLOSE, "POST": CLOSE}

    @extend_schema(
        operation_id="hr_payroll_periods_overview", responses=PayrollPeriodListSerializer
    )
    def get(self, request):
        entity = self.whole(CLOSE)
        rows = list(payroll.periods(entity.pk).select_related("closed_by"))
        last = rows[0] if rows else None
        body = {
            "legal_entity": entity.legal_name,
            "today": common.today(),
            "next_starts_on": last and last.ends_on + payroll.DAY,
            "can_open": last is None or last.status not in payroll.LIVE,
            "can_export": self.rights.has(EXPORT, self.establishment_id),
            "periods": rows,
        }
        return Response(PayrollPeriodListSerializer(body).data)

    @extend_schema(request=PayrollPeriodInput, responses={201: PayrollPeriodSerializer})
    def post(self, request):
        row = payroll.start(self.whole(CLOSE).pk, **valid(PayrollPeriodInput, request))
        return Response(PayrollPeriodSerializer(row).data, status=201)


def _people(period, content) -> list[dict]:
    """Totaux par personne et par élément ; ce qui a disparu depuis la période précédente aussi."""
    before = payroll.sums(payroll.previous(period))
    lines = {}
    for item in content.items:
        key = item.employee_id, item.element, item.currency
        line = lines.setdefault(
            key,
            {
                "element": item.element,
                "label": payroll.EVENTS.get(item.element, item.label),
                "unit": item.unit,
                "currency": item.currency,
                "total": payroll.ZERO,
                "previous": before.get(key, payroll.ZERO),
                "late": False,
            },
        )
        line["total"] += item.value
        line["late"] |= item.fact_period.pk != period.pk
    found = {}
    for (pk, _, _), line in lines.items():
        found.setdefault(pk, []).append(line)
    return [
        {
            "employee_id": e.pk,
            "employee": str(e),
            "number": e.number,
            "lines": sorted(found[e.pk], key=lambda x: (x["unit"], x["element"])),
        }
        for e in payroll.Employee.objects.filter(pk__in=found).order_by(
            "last_name", "first_name", "number"
        )
    ]


@headers
class PayrollPeriodDetailView(PayrollView):
    required = {"GET": CLOSE}

    @extend_schema(responses=PayrollPeriodDetailSerializer)
    def get(self, request, pk):
        period = payroll.periods(self.whole(CLOSE).pk).select_related("closed_by").get(pk=pk)
        content = payroll.content(period)
        has = self.rights.has
        body = {
            "period": period,
            "today": common.today(),
            "missing_items": content.missing,
            "waivers": period.waivers.select_related("employee", "created_by"),
            "alerts": content.alerts,
            "rules_needed": bool(content.rules),
            "people": _people(period, content),
            "exports": period.exports.select_related("created_by").order_by("-number"),
            "can_export": has(EXPORT, self.establishment_id),
            "can_salary": has(SALARY, self.establishment_id),
            "can_bank": has(SEE_BANK, self.establishment_id),
        }
        return Response(PayrollPeriodDetailSerializer(body).data)


@headers
class PayrollPeriodItemView(PayrollView):
    required = {"GET": CLOSE}

    @extend_schema(
        operation_id="hr_payroll_period_items",
        parameters=[PayrollItemFilter],
        responses=PayrollItemSerializer(many=True),
    )
    def get(self, request, pk):
        period = payroll.periods(self.whole(CLOSE).pk).get(pk=pk)
        employee, rows = asked(PayrollItemFilter, request).get("employee"), []
        for item in payroll.content(period).items:
            if employee in (None, item.employee_id):
                rows.append(item)
        rows.sort(key=lambda i: (i.day, i.element))
        shown = PayrollItemSerializer(rows, many=True, context={"period": period})
        return Response(shown.data)


class _PayrollMoveView(PayrollView):
    required = {"POST": CLOSE}
    act = None

    def post(self, request, pk):
        version = valid(PayrollVersionInput, request)["version"]
        row = type(self).act(self.whole(CLOSE).pk, pk, expected_version=version)
        return Response(PayrollPeriodSerializer(row).data)


moves = extend_schema(request=PayrollVersionInput, responses=PayrollPeriodSerializer)


@headers
class PayrollReviewView(_PayrollMoveView):
    act = staticmethod(payroll.review)
    post = moves(_PayrollMoveView.post)


@headers
class PayrollReopenView(_PayrollMoveView):
    act = staticmethod(payroll.reopen)
    post = moves(_PayrollMoveView.post)


@headers
class PayrollCloseView(_PayrollMoveView):
    act = staticmethod(payroll.close)
    post = moves(_PayrollMoveView.post)


@headers
class PayrollWaiverView(PayrollView):
    required = {"POST": CLOSE}

    @extend_schema(request=PayrollWaiverInput, responses={204: None})
    def post(self, request, pk):
        payroll.waive(self.rights, self.whole(CLOSE).pk, pk, **valid(PayrollWaiverInput, request))
        return Response(status=204)


# Export.


class PayrollExportInput(serializers.Serializer):
    reason = serializers.CharField(max_length=300)
    file_format = serializers.ChoiceField(source="format", choices=payroll_export.FORMATS)
    file_layout = serializers.ChoiceField(source="layout", choices=PayrollExport.Layout.choices)
    with_salary = serializers.BooleanField(required=False, default=False)
    with_bank = serializers.BooleanField(required=False, default=False)


class _ExportView(PayrollView):
    def exporter(self, options) -> LegalEntity:
        """Salaires et comptes demandent chacun leur droit, en plus de l'export (7.3)."""
        entity = self.whole(EXPORT)
        if options["with_salary"]:
            self.whole(SALARY)
        if options["with_bank"]:
            self.whole(SEE_BANK)
        return entity


@headers
class PayrollExportView(_ExportView):
    required = {"POST": EXPORT}

    @extend_schema(request=PayrollExportInput, responses={201: PayrollExportSerializer})
    def post(self, request, pk):
        data = valid(PayrollExportInput, request)
        row = payroll_export.export(self.exporter(data).pk, pk, **data)
        return Response(PayrollExportSerializer(row).data, status=201)


@headers
class PayrollExportFileView(_ExportView):
    required = {"GET": EXPORT}

    @extend_schema(responses={(200, "application/octet-stream"): OpenApiTypes.BINARY})
    def get(self, request, pk):
        entity = self.whole(EXPORT)
        row = PayrollExport.objects.select_related("file").get(
            pk=pk, period__legal_entity=entity.pk
        )
        self.exporter({"with_salary": row.with_salary, "with_bank": row.with_bank})
        return sent(row.file, payroll_export.opened(row), row.name)


# Codes et rubriques (E232).


class PayrollCodeSerializer(serializers.Serializer):
    family = serializers.ChoiceField(source="group", choices=payroll_export.GROUPS, read_only=True)
    element = serializers.CharField(max_length=60)
    label = serializers.CharField(read_only=True)
    code = serializers.CharField(max_length=40, allow_blank=True)


class PayrollCodeListSerializer(serializers.Serializer):
    legal_entity = serializers.CharField(read_only=True)
    codes = PayrollCodeSerializer(many=True)


@headers
class PayrollCodeView(PayrollView):
    required = {"GET": CONFIG, "PUT": CONFIG}

    def shown(self, entity):
        body = {"legal_entity": entity.legal_name, "codes": payroll_export.elements(entity.pk)}
        return Response(PayrollCodeListSerializer(body).data)

    @extend_schema(responses=PayrollCodeListSerializer)
    def get(self, request):
        return self.shown(self.whole(CONFIG))

    @extend_schema(request=PayrollCodeListSerializer, responses=PayrollCodeListSerializer)
    def put(self, request):
        entity = self.whole(CONFIG)
        payroll_export.set_codes(entity.pk, valid(PayrollCodeListSerializer, request)["codes"])
        return self.shown(entity)


class PayrollRubricSerializer(serializers.ModelSerializer):
    class Meta:
        model = PayrollRubric
        fields = ["id", "name", "kind", "status", "version"]


class PayrollRubricInput(serializers.Serializer):
    name = serializers.CharField(max_length=80)
    kind = serializers.ChoiceField(choices=PayrollRubric.Kind.choices)


class PayrollRubricEditInput(serializers.Serializer):
    version = serializers.IntegerField()
    name = serializers.CharField(max_length=80)
    archived = serializers.BooleanField(required=False, default=False)


@headers
class PayrollRubricListView(HrView):
    required = {"GET": CONFIG, "POST": CONFIG}

    @extend_schema(responses=PayrollRubricSerializer(many=True))
    def get(self, request):
        rows = PayrollRubric.objects.order_by("status", "name")
        return Response(PayrollRubricSerializer(rows, many=True).data)

    @extend_schema(request=PayrollRubricInput, responses={201: PayrollRubricSerializer})
    def post(self, request):
        row = payroll_entries.add_rubric(**valid(PayrollRubricInput, request))
        return Response(PayrollRubricSerializer(row).data, status=201)


@headers
class PayrollRubricView(HrView):
    required = {"PATCH": CONFIG}

    @extend_schema(request=PayrollRubricEditInput, responses=PayrollRubricSerializer)
    def patch(self, request, pk):
        data = valid(PayrollRubricEditInput, request)
        row = payroll_entries.update_rubric(pk, expected_version=data.pop("version"), **data)
        return Response(PayrollRubricSerializer(row).data)


# Primes et retenues (E229).


class PayrollEntrySerializer(serializers.ModelSerializer):
    employee = serializers.CharField()
    number = serializers.CharField(source="employee.number")
    rubric = serializers.CharField()
    kind = serializers.ChoiceField(source="rubric.kind", choices=PayrollRubric.Kind.choices)
    author = serializers.SerializerMethodField()
    decider = serializers.SerializerMethodField()
    has_file = serializers.SerializerMethodField()
    can_decide = serializers.SerializerMethodField()
    can_change = serializers.SerializerMethodField(help_text="L'arrêter ou l'annuler")

    class Meta:
        model = PayrollEntry
        fields = [
            "id",
            "employee_id",
            "employee",
            "number",
            "rubric",
            "kind",
            "amount",
            "currency",
            "starts_on",
            "repeats",
            "ends_on",
            "note",
            "status",
            "answer",
            "author",
            "decider",
            "has_file",
            "can_decide",
            "can_change",
            "version",
        ]

    def get_author(self, row) -> str:
        return named(row.created_by)

    def get_decider(self, row) -> str:
        return named(row.decided_by)

    def get_has_file(self, row) -> bool:
        return row.file_id is not None

    def _may(self, row, code) -> bool:
        view = self.context["view"]
        own = payroll_entries.is_own(view.rights, row.employee)
        return not own and view.rights.has(code, view.establishment_id)

    def get_can_decide(self, row) -> bool:
        return (
            row.status == PayrollEntry.Status.PROPOSED
            and row.created_by_id != self.context["view"].membership.user_id
            and self._may(row, APPROVE)
        )

    def get_can_change(self, row) -> bool:
        live = (PayrollEntry.Status.PROPOSED, PayrollEntry.Status.APPROVED)
        return row.status in live and self._may(row, CREATE)


class PayrollEntryFilter(serializers.Serializer):
    status = serializers.ChoiceField(choices=PayrollEntry.Status.choices, required=False)
    employee = serializers.UUIDField(required=False)


class PayrollEntryInput(serializers.Serializer):
    employee_id = serializers.UUIDField()
    rubric_id = serializers.UUIDField()
    amount = serializers.DecimalField(max_digits=16, decimal_places=2)
    currency = serializers.RegexField(r"^[A-Za-z]{3}$")
    starts_on = serializers.DateField()
    repeats = serializers.BooleanField(required=False, default=False)
    ends_on = serializers.DateField(required=False, allow_null=True)
    note = serializers.CharField(max_length=300)
    file = serializers.FileField(required=False, help_text="Obligatoire pour une retenue")


class PayrollDecisionInput(PayrollVersionInput):
    accepted = serializers.BooleanField()
    answer = serializers.CharField(max_length=300, required=False, allow_blank=True, default="")


class PayrollStopInput(PayrollVersionInput):
    ends_on = serializers.DateField()


class PayrollCancelInput(PayrollVersionInput):
    reason = serializers.CharField(max_length=300)


class PayrollPersonOptionSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    number = serializers.CharField()
    name = serializers.CharField(source="__str__")


class PayrollEntryOptionsSerializer(serializers.Serializer):
    legal_entity = serializers.CharField()
    currency = serializers.CharField(help_text="Celle de la société")
    currencies = serializers.ListField(child=serializers.CharField())
    rubrics = PayrollRubricSerializer(many=True)
    employees = PayrollPersonOptionSerializer(many=True)


@headers
class PayrollEntryListView(PayrollView):
    required = {"GET": SEE, "POST": CREATE}
    parser_classes = [JSONParser, MultiPartParser]

    @extend_schema(
        parameters=[PayrollEntryFilter, OpenApiParameter("page", int)],
        responses=PayrollEntrySerializer(many=True),
    )
    def get(self, request):
        data = asked(PayrollEntryFilter, request)
        rows = payroll_entries.visible(self.rights, self.entity(SEE).pk)
        rows = rows.filter(**data).order_by("-starts_on", "-created_at", "pk")
        paginator = DefaultPagination()
        page = paginator.paginate_queryset(rows, request, view=self)
        shown = PayrollEntrySerializer(page, many=True, context={"view": self})
        return paginator.get_paginated_response(shown.data)

    @extend_schema(
        request={"multipart/form-data": PayrollEntryInput},
        responses={201: PayrollEntrySerializer},
    )
    def post(self, request):
        entity, data = self.entity(CREATE), valid(PayrollEntryInput, request)
        file = data.pop("file", None)
        content = file.read(uploads.MAX_BYTES + 1) if file else None
        row = payroll_entries.propose(
            self.rights, entity.pk, self.establishment_id, content=content, **data
        )
        return Response(PayrollEntrySerializer(row, context={"view": self}).data, status=201)


@headers
class PayrollEntryOptionsView(PayrollView):
    required = {"GET": CREATE}

    @extend_schema(responses=PayrollEntryOptionsSerializer)
    def get(self, request):
        entity = self.entity(CREATE)
        places = Establishment.objects.filter(legal_entity=entity.pk).values("pk")
        people = scope.employees(self.rights, CREATE).filter(status=ListStatus.ACTIVE)
        body = {
            "legal_entity": entity.legal_name,
            "currency": entity.accounting_currency,
            "currencies": Currency.objects.order_by("code").values_list("code", flat=True),
            "rubrics": PayrollRubric.objects.filter(status=ListStatus.ACTIVE).order_by("name"),
            "employees": [
                e
                for e in people.filter(assignments__establishment__in=places)
                .distinct()
                .order_by("last_name", "first_name")
                if not payroll_entries.is_own(self.rights, e)
            ],
        }
        return Response(PayrollEntryOptionsSerializer(body).data)


class _EntryMoveView(PayrollView):
    def shown(self, row):
        return Response(PayrollEntrySerializer(row, context={"view": self}).data)


@headers
class PayrollEntryDecideView(_EntryMoveView):
    required = {"POST": APPROVE}

    @extend_schema(request=PayrollDecisionInput, responses=PayrollEntrySerializer)
    def post(self, request, pk):
        entity, data = self.entity(APPROVE), valid(PayrollDecisionInput, request)
        version = data.pop("version")
        return self.shown(
            payroll_entries.decide(self.rights, entity.pk, pk, expected_version=version, **data)
        )


@headers
class PayrollEntryStopView(_EntryMoveView):
    required = {"POST": CREATE}

    @extend_schema(request=PayrollStopInput, responses=PayrollEntrySerializer)
    def post(self, request, pk):
        entity, data = self.entity(CREATE), valid(PayrollStopInput, request)
        version = data.pop("version")
        return self.shown(
            payroll_entries.stop(self.rights, entity.pk, pk, expected_version=version, **data)
        )


@headers
class PayrollEntryCancelView(_EntryMoveView):
    required = {"POST": CREATE}

    @extend_schema(request=PayrollCancelInput, responses=PayrollEntrySerializer)
    def post(self, request, pk):
        entity, data = self.entity(CREATE), valid(PayrollCancelInput, request)
        version = data.pop("version")
        return self.shown(
            payroll_entries.cancel(self.rights, entity.pk, pk, expected_version=version, **data)
        )


@headers
class PayrollEntryFileView(PayrollView):
    required = {"GET": SEE}

    @extend_schema(responses={(200, "application/pdf"): OpenApiTypes.BINARY, 204: None})
    def get(self, request, pk):
        entity = self.entity(SEE)
        rows = payroll_entries.visible(self.rights, entity.pk).select_related("file")
        row = rows.get(pk=pk)
        if row.file is None:
            return Response(status=204)
        return sent(row.file, files.read(row.file), row.file.name)
