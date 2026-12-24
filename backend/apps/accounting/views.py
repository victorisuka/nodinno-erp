"""Comptabilité : /api/v1/accounting/… (spécifications, section 15.5).

L'établissement de l'en-tête désigne la société, donc le dossier : une adresse n'en porte pas
l'identifiant. Modifier le dossier exige le droit dans tous les établissements de la société.
"""

import datetime

from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import serializers
from rest_framework.parsers import MultiPartParser
from rest_framework.response import Response

from apps.core.errors import NotFound
from apps.core.errors_identity import MfaRequired, Refused
from apps.core.models import Establishment, User
from apps.core.services import mfa
from apps.core.tenant import ESTABLISHMENT_HEADER, HEADER, TenantAPIView

from .models import Account, Department, FiscalYear, Journal, Ledger, Period
from .services import accounts, chart_import, closing, departments, journals, ledgers, periods

headers = extend_schema(
    parameters=[
        OpenApiParameter(HEADER, str, OpenApiParameter.HEADER, required=True),
        OpenApiParameter(ESTABLISHMENT_HEADER, str, OpenApiParameter.HEADER, required=True),
    ]
)


def valid(serializer_class, request, **options):
    serializer = serializer_class(data=request.data, **options)
    serializer.is_valid(raise_exception=True)
    return dict(serializer.validated_data)


def names(user_ids) -> dict:
    return {
        user.pk: f"{user.first_name} {user.last_name}".strip()
        for user in User.objects.filter(pk__in=set(user_ids) - {None})
    }


class AccountingView(TenantAPIView):
    module = "accounting"
    # Valider, corriger ou fermer : double authentification obligatoire (18.4).
    strong = False

    def initial(self, request, *args, **kwargs):
        super().initial(request, *args, **kwargs)
        if self.strong and request.method != "GET" and not mfa.is_enabled(request.user):
            raise MfaRequired

    def sites(self, code, entity_id=None) -> set:
        """Établissements de la société où la personne détient ce droit."""
        if entity_id is None:
            entity_id = Establishment.objects.values_list("legal_entity_id", flat=True).get(
                pk=self.establishment_id
            )
        return {place.pk for place in ledgers.places(entity_id) if self.rights.has(code, place.pk)}

    def across(self, entity_id) -> None:
        """Le geste touche toute la société : il faut le droit dans chaque établissement (K9)."""
        code = self.required[self.request.method]
        missing = [
            place.name
            for place in ledgers.places(entity_id).order_by("name")
            if not self.rights.has(code, place.pk)
        ]
        if missing:
            raise Refused(
                f"Le dossier couvre aussi {', '.join(missing)}, où vous n'avez pas ce droit.",
                code="DROIT_INSUFFISANT",
            )

    def ledger(self) -> Ledger:
        """Le dossier de la société ; à écrire, seulement avec le droit partout."""
        found = ledgers.required(self.establishment_id)
        if self.request.method != "GET":
            self.across(found.legal_entity_id)
        return found

    def owned(self, model, pk, path="ledger") -> Ledger:
        """Le dossier d'un objet de l'adresse : celui d'une autre société est introuvable."""
        found = ledgers.of(self.establishment_id)
        if found is None or not model.objects.filter(pk=pk, **{path: found}).exists():
            raise NotFound
        if self.request.method != "GET":
            self.across(found.legal_entity_id)
        return found


class VersionInput(serializers.Serializer):
    version = serializers.IntegerField()


# Dossier.


class LedgerCheckSerializer(serializers.Serializer):
    code = serializers.CharField()
    blocking = serializers.BooleanField()
    detail = serializers.CharField(allow_blank=True)


class LedgerSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    framework = serializers.CharField()
    status = serializers.ChoiceField(choices=Ledger.Status.choices)
    activated_at = serializers.DateTimeField(allow_null=True)
    version = serializers.IntegerField()


class LedgerPlaceSerializer(serializers.Serializer):
    id = serializers.UUIDField(source="pk")
    name = serializers.CharField()


class LedgerSituationSerializer(serializers.Serializer):
    """Où en est la société : sans dossier, `ledger` est vide."""

    legal_entity = serializers.CharField()
    currency = serializers.CharField()
    establishments = serializers.ListField(child=serializers.CharField())
    places = LedgerPlaceSerializer(many=True)
    today = serializers.DateField()
    ledger = LedgerSerializer(allow_null=True)
    accounts = serializers.IntegerField()
    journals = serializers.IntegerField()
    checks = LedgerCheckSerializer(many=True)


def situation(establishment_id) -> dict:
    entity = Establishment.objects.select_related("legal_entity").get(pk=establishment_id)
    entity = entity.legal_entity
    ledger = ledgers.of(establishment_id)
    places = list(ledgers.places(entity.pk).order_by("name"))
    return {
        "legal_entity": entity.legal_name,
        "currency": ledgers.currency(ledger) if ledger else entity.accounting_currency,
        "establishments": [place.name for place in places],
        "places": places,
        "today": periods.today(),
        "ledger": ledger,
        "accounts": Account.objects.filter(ledger=ledger).count() if ledger else 0,
        "journals": Journal.objects.filter(ledger=ledger, status="actif").count() if ledger else 0,
        "checks": ledgers.checks(ledger) if ledger else [],
    }


@headers
class LedgerView(AccountingView):
    required = {"GET": "account.view", "POST": "ledger.manage"}

    @extend_schema(responses=LedgerSituationSerializer)
    def get(self, request):
        return Response(LedgerSituationSerializer(situation(self.establishment_id)).data)

    @extend_schema(request=None, responses={201: LedgerSituationSerializer})
    def post(self, request):
        place = Establishment.objects.get(pk=self.establishment_id)
        self.across(place.legal_entity_id)
        ledgers.open_ledger(self.establishment_id)
        return Response(
            LedgerSituationSerializer(situation(self.establishment_id)).data, status=201
        )


@headers
class LedgerActivateView(AccountingView):
    required = {"POST": "ledger.manage"}

    @extend_schema(request=VersionInput, responses=LedgerSituationSerializer)
    def post(self, request):
        data = valid(VersionInput, request)
        ledgers.activate(self.ledger().pk, expected_version=data["version"])
        return Response(LedgerSituationSerializer(situation(self.establishment_id)).data)


# Plan de comptes.


class LedgerAccountSerializer(serializers.ModelSerializer):
    subdivided = serializers.BooleanField(help_text="Ne reçoit plus d'écriture (RG-PLC-03)")
    required_axes = serializers.ListField(child=serializers.ChoiceField(Account.Axis.choices))

    class Meta:
        model = Account
        fields = [
            "id",
            "number",
            "label",
            "is_standard",
            "nature",
            "is_control",
            "is_matchable",
            "is_reconcilable",
            "is_reserved",
            "currency",
            "required_axes",
            "status",
            "subdivided",
            "version",
        ]


class AccountOptions(serializers.Serializer):
    is_control = serializers.BooleanField(required=False)
    is_matchable = serializers.BooleanField(required=False)
    is_reconcilable = serializers.BooleanField(required=False)
    is_reserved = serializers.BooleanField(required=False)
    currency = serializers.CharField(max_length=3, required=False, allow_blank=True)
    required_axes = serializers.ListField(
        child=serializers.ChoiceField(Account.Axis.choices), required=False
    )


class AccountInput(AccountOptions):
    number = serializers.CharField(max_length=12)
    label = serializers.CharField(max_length=200)


class AccountEdit(AccountOptions):
    version = serializers.IntegerField()
    label = serializers.CharField(max_length=200, required=False)


class AccountStatusInput(VersionInput):
    status = serializers.ChoiceField(choices=Account.Status.choices)


def shown_account(pk) -> dict:
    return LedgerAccountSerializer(accounts.with_children(Account.objects.all()).get(pk=pk)).data


@headers
class AccountListView(AccountingView):
    required = {"GET": "account.view", "POST": "account.create"}

    @extend_schema(responses=LedgerAccountSerializer(many=True))
    def get(self, request):
        """Tout le plan, dans l'ordre des numéros : l'écran cherche et replie lui-même."""
        ledger = ledgers.of(self.establishment_id)
        rows = Account.objects.filter(ledger=ledger) if ledger else Account.objects.none()
        rows = accounts.with_children(rows).order_by("number")
        return Response(LedgerAccountSerializer(rows, many=True).data)

    @extend_schema(request=AccountInput, responses={201: LedgerAccountSerializer})
    def post(self, request):
        data = valid(AccountInput, request)
        row = accounts.create(self.ledger().pk, **data)
        return Response(shown_account(row.pk), status=201)


@headers
class AccountView(AccountingView):
    required = {"PATCH": "account.edit"}

    @extend_schema(request=AccountEdit, responses=LedgerAccountSerializer)
    def patch(self, request, pk):
        ledger = self.owned(Account, pk)
        data = valid(AccountEdit, request)
        accounts.update(ledger.pk, pk, expected_version=data.pop("version"), **data)
        return Response(shown_account(pk))


@headers
class AccountStatusView(AccountingView):
    required = {"POST": "account.archive"}

    @extend_schema(request=AccountStatusInput, responses=LedgerAccountSerializer)
    def post(self, request, pk):
        ledger = self.owned(Account, pk)
        data = valid(AccountStatusInput, request)
        accounts.set_status(ledger.pk, pk, expected_version=data["version"], status=data["status"])
        return Response(shown_account(pk))


class AccountImportInput(serializers.Serializer):
    file = serializers.FileField()
    confirm = serializers.BooleanField(default=False, help_text="Faux : simuler sans rien garder")


class AccountImportRow(serializers.Serializer):
    line = serializers.IntegerField()
    number = serializers.CharField(allow_blank=True)
    label = serializers.CharField(allow_blank=True)
    status = serializers.ChoiceField(
        choices=["a_creer", "inchange", "a_modifier", "different", "ignore", "erreur"]
    )
    message = serializers.CharField(allow_blank=True)


@headers
class AccountImportView(AccountingView):
    required = {"POST": "ledger.manage"}
    parser_classes = [MultiPartParser]

    @extend_schema(
        request={"multipart/form-data": AccountImportInput},
        responses=AccountImportRow(many=True),
    )
    def post(self, request):
        ledger = self.ledger()
        data = valid(AccountImportInput, request)
        content = data["file"].read(chart_import.MAX_BYTES + 1)
        report = chart_import.run(ledger.pk, content, confirm=data["confirm"])
        return Response(AccountImportRow(report, many=True).data)


# Journaux.


class JournalSerializer(serializers.ModelSerializer):
    account_number = serializers.CharField(source="account.number", default=None, allow_null=True)
    account_label = serializers.CharField(source="account.label", default=None, allow_null=True)

    class Meta:
        model = Journal
        fields = [
            "id",
            "code",
            "label",
            "type",
            "account_id",
            "account_number",
            "account_label",
            "auto_validate",
            "status",
            "version",
        ]


class JournalInput(serializers.Serializer):
    code = serializers.RegexField(r"^[A-Za-z0-9]{1,6}$")
    label = serializers.CharField(max_length=100)
    type = serializers.ChoiceField(choices=Journal.Type.choices)
    account_id = serializers.UUIDField(required=False, allow_null=True)
    auto_validate = serializers.BooleanField(default=False)


class JournalEdit(VersionInput):
    label = serializers.CharField(max_length=100, required=False)
    auto_validate = serializers.BooleanField(required=False)
    status = serializers.ChoiceField(choices=Journal.Status.choices, required=False)


@headers
class JournalListView(AccountingView):
    required = {"GET": "account.view", "POST": "journal.manage"}

    @extend_schema(responses=JournalSerializer(many=True))
    def get(self, request):
        ledger = ledgers.of(self.establishment_id)
        rows = Journal.objects.filter(ledger=ledger) if ledger else Journal.objects.none()
        rows = rows.select_related("account").order_by("status", "code")
        return Response(JournalSerializer(rows, many=True).data)

    @extend_schema(request=JournalInput, responses={201: JournalSerializer})
    def post(self, request):
        data = valid(JournalInput, request)
        row = journals.create(self.ledger().pk, **data)
        return Response(JournalSerializer(row).data, status=201)


@headers
class JournalView(AccountingView):
    required = {"PATCH": "journal.manage"}

    @extend_schema(request=JournalEdit, responses=JournalSerializer)
    def patch(self, request, pk):
        ledger = self.owned(Journal, pk)
        data = valid(JournalEdit, request)
        row = journals.update(ledger.pk, pk, expected_version=data.pop("version"), **data)
        return Response(JournalSerializer(row).data)


# Services : l'axe des charges et des produits.


class AccountingDepartmentSerializer(serializers.ModelSerializer):
    class Meta:
        model = Department
        fields = ["id", "code", "label", "section", "status", "version"]


class AccountingDepartmentInput(serializers.Serializer):
    code = serializers.RegexField(r"^[A-Za-z0-9]{1,10}$")
    label = serializers.CharField(max_length=100)
    section = serializers.ChoiceField(choices=Department.Section.choices)


class AccountingDepartmentEdit(VersionInput):
    label = serializers.CharField(max_length=100, required=False)
    section = serializers.ChoiceField(choices=Department.Section.choices, required=False)
    status = serializers.ChoiceField(choices=Department.Status.choices, required=False)


class DepartmentsView(AccountingView):
    def shown(self, status=200):
        rows = Department.objects.filter(ledger=ledgers.of(self.establishment_id))
        rows = rows.order_by("status", "label")
        return Response(AccountingDepartmentSerializer(rows, many=True).data, status=status)


@headers
class DepartmentListView(DepartmentsView):
    required = {"GET": "account.view", "POST": "journal.manage"}

    @extend_schema(responses=AccountingDepartmentSerializer(many=True))
    def get(self, request):
        return self.shown()

    @extend_schema(
        request=AccountingDepartmentInput,
        responses={201: AccountingDepartmentSerializer(many=True)},
    )
    def post(self, request):
        departments.create(self.ledger().pk, **valid(AccountingDepartmentInput, request))
        return self.shown(201)


@headers
class DepartmentDefaultsView(DepartmentsView):
    """Ajoute les services habituels d'un hôtel qui manquent encore."""

    required = {"POST": "journal.manage"}

    @extend_schema(request=None, responses=AccountingDepartmentSerializer(many=True))
    def post(self, request):
        departments.propose(self.ledger().pk)
        return self.shown()


@headers
class DepartmentView(DepartmentsView):
    required = {"PATCH": "journal.manage"}

    @extend_schema(
        request=AccountingDepartmentEdit, responses=AccountingDepartmentSerializer(many=True)
    )
    def patch(self, request, pk):
        ledger = self.owned(Department, pk)
        data = valid(AccountingDepartmentEdit, request)
        departments.update(ledger.pk, pk, expected_version=data.pop("version"), **data)
        return self.shown()


# Exercices et périodes.


class AccountingPeriodSerializer(serializers.ModelSerializer):
    closed_by = serializers.SerializerMethodField()
    reopen_requested_by = serializers.SerializerMethodField()
    # La personne connectée a demandé la réouverture : un autre doit l'accorder.
    requested_by_me = serializers.SerializerMethodField()

    class Meta:
        model = Period
        fields = [
            "id",
            "number",
            "kind",
            "starts_on",
            "ends_on",
            "status",
            "closed_at",
            "closed_by",
            "justifications",
            "needs_review",
            "reopen_reason",
            "reopen_requested_at",
            "reopen_requested_by",
            "requested_by_me",
            "version",
        ]

    def get_closed_by(self, row) -> str:
        return self.context["names"].get(row.closed_by_id, "")

    def get_reopen_requested_by(self, row) -> str:
        return self.context["names"].get(row.reopen_requested_by_id, "")

    def get_requested_by_me(self, row) -> bool:
        return row.reopen_requested_by_id == self.context["user_id"]


class FiscalYearSerializer(serializers.ModelSerializer):
    periods = AccountingPeriodSerializer(many=True)
    closing_due = serializers.SerializerMethodField(help_text="Dernier jour pour le clôturer")

    class Meta:
        model = FiscalYear
        fields = ["id", "starts_on", "ends_on", "kept_from", "status", "closing_due", "periods"]

    def get_closing_due(self, row) -> datetime.date:
        return closing.deadline(row)


class FirstYearInput(serializers.Serializer):
    starts_on = serializers.DateField(required=False)
    extended = serializers.BooleanField(
        default=False, help_text="Société créée au second semestre : jusqu'au 31 décembre suivant"
    )
    kept_from = serializers.DateField(required=False, allow_null=True)


class PeriodCloseInput(VersionInput):
    justifications = serializers.DictField(
        child=serializers.CharField(max_length=300, allow_blank=True), required=False
    )


class PeriodReopenInput(VersionInput):
    reason = serializers.CharField(max_length=300)


class YearsView(AccountingView):
    """Un geste sur une période en touche d'autres : la réponse porte tous les exercices."""

    def shown(self, status=200):
        ledger = ledgers.of(self.establishment_id)
        rows = FiscalYear.objects.filter(ledger=ledger) if ledger else FiscalYear.objects.none()
        rows = list(rows.prefetch_related("periods").order_by("-starts_on"))
        people = {
            pk
            for year in rows
            for period in year.periods.all()
            for pk in (period.closed_by_id, period.reopen_requested_by_id)
        }
        context = {"names": names(people), "user_id": self.request.user.pk}
        return Response(FiscalYearSerializer(rows, many=True, context=context).data, status=status)


@headers
class FiscalYearListView(YearsView):
    required = {"GET": "period.view", "POST": "ledger.manage"}

    @extend_schema(responses=FiscalYearSerializer(many=True))
    def get(self, request):
        return self.shown()

    @extend_schema(request=FirstYearInput, responses={201: FiscalYearSerializer(many=True)})
    def post(self, request):
        """Avec une date de début : le premier exercice. Sans : l'exercice suivant."""
        ledger = self.ledger()
        data = valid(FirstYearInput, request)
        if data.get("starts_on"):
            periods.set_first_year(ledger.pk, **data)
        else:
            periods.add_next_year(ledger.pk)
        return self.shown(201)


@headers
class PeriodChecksView(AccountingView):
    required = {"GET": "period.view"}

    @extend_schema(responses=LedgerCheckSerializer(many=True))
    def get(self, request, pk):
        ledger = self.owned(Period, pk, "year__ledger")
        found = periods.checks(ledger, Period.objects.get(pk=pk))
        return Response(LedgerCheckSerializer(found, many=True).data)


class PeriodActionView(YearsView):
    strong = True

    def act(self, call, pk, input_class=VersionInput):
        ledger = self.owned(Period, pk, "year__ledger")
        data = valid(input_class, self.request)
        call(ledger.pk, pk, expected_version=data.pop("version"), **data)
        return self.shown()


@headers
class PeriodOpenView(PeriodActionView):
    required = {"POST": "period.close"}

    @extend_schema(request=VersionInput, responses=FiscalYearSerializer(many=True))
    def post(self, request, pk):
        return self.act(periods.open_period, pk)


@headers
class PeriodCloseView(PeriodActionView):
    required = {"POST": "period.close"}

    @extend_schema(request=PeriodCloseInput, responses=FiscalYearSerializer(many=True))
    def post(self, request, pk):
        return self.act(periods.close, pk, PeriodCloseInput)


@headers
class PeriodReopenView(PeriodActionView):
    """Demande : une autre personne l'accorde ensuite."""

    required = {"POST": "period.reopen"}

    @extend_schema(request=PeriodReopenInput, responses=FiscalYearSerializer(many=True))
    def post(self, request, pk):
        return self.act(periods.request_reopening, pk, PeriodReopenInput)


@headers
class PeriodReopenConfirmView(PeriodActionView):
    required = {"POST": "period.reopen"}

    @extend_schema(request=VersionInput, responses=FiscalYearSerializer(many=True))
    def post(self, request, pk):
        return self.act(periods.confirm_reopening, pk)


@headers
class PeriodReopenCancelView(PeriodActionView):
    required = {"POST": "period.reopen"}

    @extend_schema(request=VersionInput, responses=FiscalYearSerializer(many=True))
    def post(self, request, pk):
        return self.act(periods.cancel_reopening, pk)
