"""Clôture annuelle : travaux d'inventaire, contrôles, accord à deux, à-nouveaux, affectation, flux
et notes annexes (sections 12 et 13.1)."""

from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import serializers
from rest_framework.response import Response

from .entry_views import LegalAmount, unit
from .models import Entry, FiscalYear, InventoryWork, SealedBook
from .report_views import EXPORT, VIEW
from .services import (
    cash_flows,
    closing,
    editions,
    exports,
    inventory,
    openings,
    periods,
    year_notes,
)
from .statement_views import StatementProblem, pdf_response
from .views import AccountingView, VersionInput, headers, names, valid

CREATE, CLOSE = "journal_entry.create", "fiscal_year.close"
FORMS = (inventory.FREE, inventory.SHARE, inventory.SPREAD, inventory.COMPUTED)


class ChosenAccount(serializers.Serializer):
    id = serializers.UUIDField()
    number = serializers.CharField()
    label = serializers.CharField()


class ClosingStep(serializers.Serializer):
    code = serializers.ChoiceField(closing.STEPS)
    done = serializers.BooleanField()
    open = serializers.BooleanField(help_text="Les étapes d'avant sont levées (RG-CLA-03)")


class ClosingCheck(serializers.Serializer):
    step = serializers.ChoiceField(closing.STEPS)
    code = serializers.CharField()
    blocking = serializers.BooleanField(help_text="Sinon, à justifier")
    detail = serializers.CharField(allow_blank=True)


class WorkEntry(serializers.Serializer):
    id = serializers.UUIDField()
    reference = serializers.CharField()
    label = serializers.CharField()
    status = serializers.ChoiceField(choices=Entry.Status.choices)
    total = LegalAmount()
    reverses_on = serializers.DateField(allow_null=True)


class InventoryWorkSerializer(serializers.Serializer):
    code = serializers.CharField()
    label = serializers.CharField()
    form = serializers.ChoiceField(FORMS)
    reverses = serializers.BooleanField(help_text="Extourne proposée à l'ouverture")
    state = serializers.ChoiceField(InventoryWork.State.choices, allow_blank=True)
    reason = serializers.CharField(allow_blank=True)
    by = serializers.SerializerMethodField()
    at = serializers.DateTimeField(allow_null=True)
    entries = WorkEntry(many=True)

    def get_by(self, row) -> str:
        return self.context["names"].get(row["by"], "")


class ClosingRequest(serializers.Serializer):
    requested_at = serializers.DateTimeField()
    requested_by = serializers.SerializerMethodField()
    requested_by_me = serializers.SerializerMethodField()
    justifications = serializers.SerializerMethodField()
    version = serializers.IntegerField()

    def get_requested_by(self, row) -> str:
        return self.context["names"].get(row.requested_by_id, "")

    def get_requested_by_me(self, row) -> bool:
        return row.requested_by_id == self.context["user_id"]

    def get_justifications(self, row) -> dict[str, str]:
        return row.content.get("justifications", {})


class ClosingDone(ClosingRequest):
    sealed_at = serializers.DateTimeField()
    sealed_by = serializers.SerializerMethodField()
    hash = serializers.CharField()
    books = serializers.SerializerMethodField()
    result_entry = serializers.SerializerMethodField()

    def get_sealed_by(self, row) -> str:
        return self.context["names"].get(row.sealed_by_id, "")

    def get_books(self, row) -> list[str]:
        kept = {book.kind for book in row.books.all()}
        return [kind for kind in SealedBook.Kind.values if kind in kept]

    def get_result_entry(self, row) -> str:
        return row.content.get("result_entry", "")


class ResultAppropriation(serializers.Serializer):
    amount = LegalAmount(help_text="Positif : un bénéfice")
    entry_id = serializers.UUIDField(allow_null=True)
    reference = serializers.CharField(allow_blank=True)
    status = serializers.ChoiceField(Entry.Status.choices, allow_blank=True)


class YearClosingSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    starts_on = serializers.DateField()
    ends_on = serializers.DateField()
    closed = serializers.BooleanField()
    due_on = serializers.DateField(help_text="Quatre mois après la fin de l'exercice")
    days_left = serializers.IntegerField()
    currency = serializers.CharField()
    result = LegalAmount(help_text="Produits moins charges, écritures validées")
    steps = ClosingStep(many=True)
    checks = ClosingCheck(many=True)
    works = InventoryWorkSerializer(many=True)
    reviewed_at = serializers.DateTimeField(allow_null=True)
    reviewed_by = serializers.CharField(allow_blank=True)
    review_note = serializers.CharField(allow_blank=True)
    missing_notes = serializers.ListField(
        child=serializers.CharField(), help_text="Notes annexes pas encore rédigées"
    )
    result_accounts = ChosenAccount(many=True, help_text="Le plus probable d'abord")
    pending = ClosingRequest(allow_null=True)
    done = ClosingDone(allow_null=True)
    appropriation = ResultAppropriation(allow_null=True)


class ClosingView(AccountingView):
    """Un exercice se lit et se clôture pour toute la société (RG-ETA-04)."""

    strong = True

    def year(self, pk) -> FiscalYear:
        ledger = self.owned(FiscalYear, pk)
        self.across(ledger.legal_entity_id)
        return FiscalYear.objects.select_related("ledger__legal_entity", "seal").get(pk=pk)

    def reserved(self, ledger) -> bool:
        return self.sites("ledger.manage", ledger.legal_entity_id) >= self.sites(
            CREATE, ledger.legal_entity_id
        )

    def shown(self, pk, status=200):
        year = FiscalYear.objects.select_related("ledger__legal_entity", "seal").get(pk=pk)
        ledger, closed = year.ledger, year.status == FiscalYear.Status.CLOSED
        checks = [] if closed else closing.checks(ledger, year)
        sites = closing.sites_of(ledger)
        waiting, done = closing.pending(year), year.seal
        works = inventory.situation(year)
        if closed:
            result = sum((row["amount"] for row in openings.settled_result(year)), closing.ZERO)
        else:
            result = openings.unsettled(ledger, year, sites)
        people = [year.reviewed_by_id, *(work["by"] for work in works)]
        for seal in (waiting, done):
            people += [seal.requested_by_id, seal.sealed_by_id] if seal else []
        context = {
            "unit": unit(ledger.currency),
            "names": names(people),
            "user_id": self.request.user.pk,
        }
        body = {
            "id": year.pk,
            "starts_on": year.starts_on,
            "ends_on": year.ends_on,
            "closed": closed,
            "due_on": closing.deadline(year),
            "days_left": (closing.deadline(year) - periods.today()).days,
            "currency": ledger.currency,
            "result": result,
            "steps": closing.steps(checks, year),
            "checks": checks,
            "works": works,
            "reviewed_at": year.reviewed_at,
            "reviewed_by": context["names"].get(year.reviewed_by_id, ""),
            "review_note": year.review_note,
            "missing_notes": year_notes.missing(year),
            "result_accounts": closing.result_accounts(ledger, result),
            "pending": waiting,
            "done": done,
            "appropriation": closing.appropriation(ledger, year),
        }
        return Response(YearClosingSerializer(body, context=context).data, status=status)


class YearClosingInput(serializers.Serializer):
    result_account_id = serializers.UUIDField()
    justifications = serializers.DictField(
        child=serializers.CharField(max_length=300, allow_blank=True), required=False
    )


@headers
class YearClosingView(ClosingView):
    required = {"GET": VIEW, "POST": CLOSE}

    @extend_schema(responses=YearClosingSerializer)
    def get(self, request, pk):
        self.year(pk)
        return self.shown(pk)

    @extend_schema(request=YearClosingInput, responses={201: YearClosingSerializer})
    def post(self, request, pk):
        """Demande la clôture ; une autre personne la prononce."""
        year = self.year(pk)
        closing.request(year.ledger_id, pk, **valid(YearClosingInput, request))
        return self.shown(pk, 201)


@headers
class YearClosingConfirmView(ClosingView):
    required = {"POST": CLOSE}

    @extend_schema(request=VersionInput, responses=YearClosingSerializer)
    def post(self, request, pk):
        year = self.year(pk)
        data = valid(VersionInput, request)
        closing.confirm(year.ledger_id, pk, expected_version=data["version"])
        return self.shown(pk)


@headers
class YearClosingCancelView(ClosingView):
    required = {"POST": CLOSE}

    @extend_schema(request=VersionInput, responses=YearClosingSerializer)
    def post(self, request, pk):
        year = self.year(pk)
        data = valid(VersionInput, request)
        closing.cancel(year.ledger_id, pk, expected_version=data["version"])
        return self.shown(pk)


class YearReviewInput(serializers.Serializer):
    note = serializers.CharField(max_length=500, required=False, allow_blank=True, default="")


@headers
class YearReviewView(ClosingView):
    required = {"POST": CLOSE}

    @extend_schema(request=YearReviewInput, responses=YearClosingSerializer)
    def post(self, request, pk):
        """Les états provisoires ont été relus et acceptés."""
        year = self.year(pk)
        closing.review(year.ledger_id, pk, **valid(YearReviewInput, request))
        return self.shown(pk)


# Travaux d'inventaire.


class DoubtfulParty(serializers.Serializer):
    label = serializers.CharField()
    code = serializers.CharField()
    amount = LegalAmount(help_text="Solde dû, taxes comprises")
    older = LegalAmount(help_text="Échu depuis plus de 90 jours")


class ConversionGap(serializers.Serializer):
    account_number = serializers.CharField(source="account.number")
    name = serializers.CharField()
    currency = serializers.CharField()
    original = serializers.DecimalField(24, 4)
    rate = serializers.DecimalField(20, 10)
    value = LegalAmount(help_text="En compte")
    closing = LegalAmount(help_text="Au taux de clôture")
    gap = LegalAmount(help_text="Positif : un gain")
    treasury = serializers.BooleanField(help_text="Banque ou caisse : porté au résultat")


class WorkProposal(serializers.Serializer):
    code = serializers.CharField()
    label = serializers.CharField()
    form = serializers.ChoiceField(FORMS)
    reverses = serializers.BooleanField()
    debit = ChosenAccount(allow_null=True)
    credit = ChosenAccount(allow_null=True)
    loss = ChosenAccount(allow_null=True)
    gain = ChosenAccount(allow_null=True)
    bases = DoubtfulParty(many=True, help_text="Clients à examiner")
    gaps = ConversionGap(many=True)
    missing = serializers.ListField(
        child=serializers.CharField(), help_text="Devises sans taux de clôture"
    )


class WorkRow(serializers.Serializer):
    debit_account_id = serializers.UUIDField()
    credit_account_id = serializers.UUIDField()
    debit_party_id = serializers.UUIDField(required=False, allow_null=True)
    credit_party_id = serializers.UUIDField(required=False, allow_null=True)
    establishment_id = serializers.UUIDField()
    department_id = serializers.UUIDField(required=False, allow_null=True)
    label = serializers.CharField(max_length=150, required=False, allow_blank=True)
    amount = serializers.DecimalField(20, 4, required=False, allow_null=True)
    base = serializers.DecimalField(20, 4, required=False, allow_null=True)
    percent = serializers.DecimalField(
        7, 4, required=False, allow_null=True, min_value=0, max_value=100
    )
    starts_on = serializers.DateField(required=False, allow_null=True)
    ends_on = serializers.DateField(required=False, allow_null=True)


class WorkEntryInput(serializers.Serializer):
    label = serializers.CharField(max_length=200, required=False, allow_blank=True, default="")
    reverses = serializers.BooleanField(required=False, allow_null=True, default=None)
    rows = WorkRow(many=True)


class YearConversionInput(serializers.Serializer):
    debit_id = serializers.UUIDField(help_text="Perte latente, 478")
    credit_id = serializers.UUIDField(help_text="Gain latent, 479")
    loss_id = serializers.UUIDField(required=False, allow_null=True)
    gain_id = serializers.UUIDField(required=False, allow_null=True)
    department_id = serializers.UUIDField(required=False, allow_null=True)


class WorkMarkInput(serializers.Serializer):
    state = serializers.ChoiceField(InventoryWork.State.choices, allow_blank=True)
    reason = serializers.CharField(max_length=300, required=False, allow_blank=True, default="")


CODE = OpenApiParameter("code", str, OpenApiParameter.PATH)


@headers
class InventoryWorkView(ClosingView):
    required = {"GET": VIEW, "POST": CREATE, "PUT": CREATE}
    strong = False

    @extend_schema(parameters=[CODE], responses=WorkProposal)
    def get(self, request, pk, code):
        """Comptes proposés, et ce que Nodinno sait calculer."""
        year = self.year(pk)
        found = inventory.propose(year.ledger, year, code, closing.sites_of(year.ledger))
        context = {"unit": unit(year.ledger.currency)}
        return Response(WorkProposal(found, context=context).data)

    @extend_schema(
        parameters=[CODE], request=WorkEntryInput, responses={201: YearClosingSerializer}
    )
    def post(self, request, pk, code):
        """L'écriture proposée, en brouillard : elle suit le circuit de toute saisie."""
        year = self.year(pk)
        data = valid(WorkEntryInput, request)
        data["rows"] = [dict(row) for row in data["rows"]]
        reserved = self.reserved(year.ledger)
        inventory.write(year.ledger_id, pk, code, reserved=reserved, **data)
        return self.shown(pk, 201)

    @extend_schema(parameters=[CODE], request=WorkMarkInput, responses=YearClosingSerializer)
    def put(self, request, pk, code):
        """Fait, sans objet avec un motif, ou à reprendre."""
        year = self.year(pk)
        inventory.mark(year.ledger_id, pk, code, **valid(WorkMarkInput, request))
        return self.shown(pk)


@headers
class YearConversionView(ClosingView):
    required = {"POST": CREATE}
    strong = False

    @extend_schema(request=YearConversionInput, responses={201: YearClosingSerializer})
    def post(self, request, pk):
        """Écarts de conversion au taux de clôture du Socle."""
        year = self.year(pk)
        inventory.write_conversion(year.ledger_id, pk, **valid(YearConversionInput, request))
        return self.shown(pk, 201)


# À-nouveaux et affectation.


class OpeningRow(serializers.Serializer):
    account_id = serializers.UUIDField(allow_null=True)
    number = serializers.CharField()
    label = serializers.CharField()
    parties = serializers.IntegerField(help_text="Tiers qui détaillent le solde")
    lines = serializers.IntegerField()
    debit = LegalAmount()
    credit = LegalAmount()


class YearOpeningSerializer(serializers.Serializer):
    definitive = serializers.BooleanField(help_text="Faux : recalculés jusqu'à la clôture")
    currency = serializers.CharField()
    rows = OpeningRow(many=True)
    debit = LegalAmount()
    credit = LegalAmount()


@headers
class YearOpeningView(ClosingView):
    """Ce que l'exercice suivant reprend de celui-ci."""

    required = {"GET": VIEW}

    @extend_schema(responses=YearOpeningSerializer)
    def get(self, request, pk):
        year = self.year(pk)
        found = openings.show(year.ledger, year, closing.sites_of(year.ledger))
        context = {"unit": unit(year.ledger.currency)}
        body = {**found, "currency": year.ledger.currency}
        return Response(YearOpeningSerializer(body, context=context).data)


class AppropriationLine(serializers.Serializer):
    account_id = serializers.UUIDField()
    third_party_id = serializers.UUIDField(required=False, allow_null=True)
    amount = serializers.DecimalField(20, 4)


class AppropriationInput(serializers.Serializer):
    day = serializers.DateField()
    label = serializers.CharField(max_length=200, required=False, allow_blank=True, default="")
    lines = AppropriationLine(many=True, allow_empty=False)


@headers
class YearAppropriationView(ClosingView):
    required = {"POST": CREATE}
    strong = False

    @extend_schema(request=AppropriationInput, responses={201: YearClosingSerializer})
    def post(self, request, pk):
        """L'affectation décidée par l'assemblée, en brouillard dans l'exercice suivant."""
        year = self.year(pk)
        data = valid(AppropriationInput, request)
        data["lines"] = [dict(line) for line in data["lines"]]
        closing.appropriate(year.ledger_id, pk, reserved=self.reserved(year.ledger), **data)
        return self.shown(pk, 201)


# Flux de trésorerie et notes annexes.


class CashFlowAccount(serializers.Serializer):
    account_id = serializers.UUIDField()
    number = serializers.CharField()
    label = serializers.CharField()
    amount = serializers.CharField()


class CashFlowRow(serializers.Serializer):
    code = serializers.CharField()
    label = serializers.CharField()
    kind = serializers.ChoiceField([cash_flows.ITEM, cash_flows.TOTAL])
    amount = serializers.CharField()
    previous = serializers.CharField(allow_null=True)
    accounts = CashFlowAccount(many=True)


class NoteRow(serializers.Serializer):
    number = serializers.CharField(allow_blank=True)
    label = serializers.CharField()
    amounts = serializers.ListField(child=serializers.CharField(allow_null=True))


class YearNoteSerializer(serializers.Serializer):
    number = serializers.IntegerField(help_text="Numérotation de Nodinno")
    code = serializers.CharField()
    label = serializers.CharField()
    kind = serializers.ChoiceField(
        [year_notes.TEXT, year_notes.MOVES, year_notes.AMOUNTS, year_notes.DUE]
    )
    text = serializers.CharField(allow_blank=True)
    head = serializers.ListField(child=serializers.CharField())
    rows = NoteRow(many=True)
    total = serializers.ListField(child=serializers.CharField(allow_null=True))


class YearAnnexesSerializer(serializers.Serializer):
    definitive = serializers.BooleanField()
    currency = serializers.CharField()
    kept_from = serializers.DateField(help_text="Premier jour tenu ici : les flux en partent")
    starts_on = serializers.DateField()
    ends_on = serializers.DateField()
    flows = CashFlowRow(many=True)
    problems = StatementProblem(many=True)
    notes = YearNoteSerializer(many=True)


class AnnexesView(ClosingView):
    strong = False

    def annexes(self, pk):
        year = FiscalYear.objects.select_related("ledger__legal_entity", "seal").get(pk=pk)
        ledger = year.ledger
        flows, notes = closing.shown_annexes(ledger, year, closing.sites_of(ledger))
        body = {
            "definitive": year.status == FiscalYear.Status.CLOSED,
            "currency": ledger.currency,
            "kept_from": year.kept_from,
            "starts_on": year.starts_on,
            "ends_on": year.ends_on,
            "flows": flows["rows"],
            "problems": flows["problems"],
            "notes": notes,
        }
        digits = unit(ledger.currency)
        return Response(YearAnnexesSerializer(closing.as_text(body, digits)).data)


@headers
class YearAnnexesView(AnnexesView):
    required = {"GET": VIEW}

    @extend_schema(responses=YearAnnexesSerializer)
    def get(self, request, pk):
        self.year(pk)
        return self.annexes(pk)


class YearNoteInput(serializers.Serializer):
    text = serializers.CharField(max_length=year_notes.MAX_TEXT, allow_blank=True)


@headers
class YearNoteView(AnnexesView):
    required = {"PUT": CREATE}

    @extend_schema(parameters=[CODE], request=YearNoteInput, responses=YearAnnexesSerializer)
    def put(self, request, pk, code):
        """Le texte d'une note ; ses montants ne se saisissent pas (RG-ETA-05)."""
        year = self.year(pk)
        year_notes.write(year.ledger_id, pk, code, valid(YearNoteInput, request)["text"])
        return self.annexes(pk)


@headers
class YearBookView(ClosingView):
    """Flux et notes, livre d'inventaire ou à-nouveaux en PDF : conservé, ou provisoire."""

    required = {"GET": EXPORT}

    @extend_schema(
        parameters=[
            OpenApiParameter(
                "kind",
                str,
                OpenApiParameter.PATH,
                enum=[kind.value for kind in editions.ANNUAL],
            )
        ],
        responses={(200, "application/pdf"): OpenApiTypes.BINARY},
    )
    def get(self, request, pk, kind):
        kind = serializers.ChoiceField([k.value for k in editions.ANNUAL]).run_validation(kind)
        year = self.year(pk)
        content, kept = closing.book(year.ledger, year, SealedBook.Kind(kind))
        if not kept:
            days = {"start": year.starts_on, "end": year.ends_on}
            exports.keep(year.ledger, kind, exports.PDF, content, **days)
        return pdf_response(content, f"{kind}-{year.ends_on.year}.pdf")
