"""Lettrage, balance âgée et reprise des soldes (spécifications, sections 4.1 et 8)."""

from django.db.models import Prefetch
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import serializers
from rest_framework.parsers import MultiPartParser
from rest_framework.response import Response

from apps.core.pagination import DefaultPagination
from apps.socle.services import money

from .entry_views import LegalAmount, unit
from .models import Matching, MatchingLine, ThirdParty
from .report_views import ReportsView
from .services import chain, ledgers, matchings, opening, periods
from .views import AccountingView, headers, names, valid

VIEW, MATCH, UNMATCH = "third_party.view", "third_party.match", "third_party.unmatch"


# Lettrage.


class OpenEntryLineSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    entry_id = serializers.UUIDField()
    reference = serializers.SerializerMethodField()
    entry_date = serializers.DateField(source="entry.entry_date")
    document_number = serializers.CharField(source="entry.document_number")
    label = serializers.SerializerMethodField()
    establishment = serializers.CharField(source="establishment.name")
    due_on = serializers.DateField(allow_null=True)
    side = serializers.SerializerMethodField(help_text="debit ou credit")
    amount = serializers.SerializerMethodField(help_text="Montant de la ligne, monnaie légale")
    left = serializers.SerializerMethodField(help_text="Reste à lettrer, monnaie légale")
    currency = serializers.CharField(help_text="Devise d'origine ; vide : monnaie légale")
    left_original = serializers.SerializerMethodField(
        help_text="Reste à lettrer dans la devise d'origine"
    )

    def get_reference(self, line) -> str:
        return chain.name(line.entry)

    def get_label(self, line) -> str:
        return line.label or line.entry.label

    def get_side(self, line) -> str:
        return "debit" if line.left > 0 else "credit"

    def get_amount(self, line) -> str:
        return str(abs(line.debit - line.credit).quantize(self.context["unit"]))

    def get_left(self, line) -> str:
        return str(abs(line.left).quantize(self.context["unit"]))

    def get_left_original(self, line) -> str | None:
        return (
            str(money.quantize(abs(line.left_original), line.currency)) if line.currency else None
        )


class MatchingProposalSerializer(serializers.Serializer):
    reason = serializers.CharField(help_text="reference, montant ou somme")
    line_ids = serializers.ListField(child=serializers.UUIDField())
    currency = serializers.CharField(allow_blank=True)
    gap = serializers.SerializerMethodField(help_text="Reste après lettrage ; zéro : tout se solde")

    def get_gap(self, row) -> str:
        code = row["currency"] or self.context["currency"]
        return str(money.quantize(row["gap"], code))


class OpenLinesSerializer(serializers.Serializer):
    currency = serializers.CharField()
    tolerance = LegalAmount(help_text="Plus grand écart de règlement accepté")
    account_number = serializers.CharField()
    account_label = serializers.CharField()
    code = serializers.CharField(allow_blank=True)
    name = serializers.CharField(allow_blank=True)
    truncated = serializers.BooleanField(help_text="Seules les plus anciennes lignes sont rendues")
    lines = OpenEntryLineSerializer(many=True)
    proposals = MatchingProposalSerializer(many=True)


class WaitingSerializer(serializers.Serializer):
    account_id = serializers.UUIDField()
    number = serializers.CharField()
    label = serializers.CharField()
    third_party_id = serializers.UUIDField(allow_null=True)
    code = serializers.CharField(allow_blank=True)
    name = serializers.CharField(allow_blank=True)
    debits = serializers.IntegerField()
    credits = serializers.IntegerField()
    debit = LegalAmount()
    credit = LegalAmount()


class WaitingListSerializer(serializers.Serializer):
    currency = serializers.CharField()
    rows = WaitingSerializer(many=True)


class MatchedPartSerializer(serializers.Serializer):
    entry_id = serializers.UUIDField(source="line.entry_id")
    reference = serializers.SerializerMethodField()
    entry_date = serializers.DateField(source="line.entry.entry_date")
    label = serializers.SerializerMethodField()
    amount = LegalAmount(help_text="Positif au débit, négatif au crédit")
    whole = serializers.SerializerMethodField(help_text="La ligne entière est dans ce groupe")

    def get_reference(self, part) -> str:
        return chain.name(part.line.entry)

    def get_label(self, part) -> str:
        return part.line.label or part.line.entry.label

    def get_whole(self, part) -> bool:
        return part.amount == part.line.debit - part.line.credit


class MatchingSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    letters = serializers.SerializerMethodField()
    account_number = serializers.CharField(source="account.number")
    third_party = serializers.CharField(source="third_party.name", default="")
    origin = serializers.ChoiceField(choices=Matching.Origin.choices)
    settled_on = serializers.DateField()
    gap_entry_id = serializers.UUIDField(allow_null=True)
    created_at = serializers.DateTimeField()
    created_by = serializers.SerializerMethodField()
    undone_at = serializers.DateTimeField(allow_null=True)
    undone_by = serializers.SerializerMethodField()
    undone_reason = serializers.CharField(allow_blank=True)
    parts = MatchedPartSerializer(many=True)

    def get_letters(self, row) -> str:
        return matchings.letters(row.number)

    def get_created_by(self, row) -> str:
        return self.context["names"].get(row.created_by_id, "")

    def get_undone_by(self, row) -> str:
        return self.context["names"].get(row.undone_by_id, "")


class MatchingPage(serializers.Serializer):
    count = serializers.IntegerField()
    next = serializers.CharField(allow_null=True)
    previous = serializers.CharField(allow_null=True)
    results = MatchingSerializer(many=True)


class MatchingInput(serializers.Serializer):
    line_ids = serializers.ListField(
        child=serializers.UUIDField(), allow_empty=False, max_length=matchings.MAX_LINES
    )
    mode = serializers.ChoiceField(
        choices=matchings.MODES,
        default=matchings.EXACT,
        help_text="partiel : le reste demeure dû ; solde : l'écart passe en écriture",
    )


class MatchingUndo(serializers.Serializer):
    reason = serializers.CharField(max_length=300)


class MatchingTarget(serializers.Serializer):
    account = serializers.UUIDField()
    third_party = serializers.UUIDField(
        required=False, help_text="Absent : compte sans détail par tiers"
    )


class BlockedSerializer(serializers.Serializer):
    message = serializers.CharField()
    count = serializers.IntegerField()


class MatchingReportSerializer(serializers.Serializer):
    matched = serializers.IntegerField()
    blocked = BlockedSerializer(many=True)


class MatchingsView(AccountingView):
    def target(self, request):
        """Dossier actif, compte et tiers demandés, et lignes que la personne peut lire."""
        serializer = MatchingTarget(data=request.query_params)
        serializer.is_valid(raise_exception=True)
        asked = serializer.validated_data
        ledger = ledgers.required(self.establishment_id)
        account = ledger.accounts.get(pk=asked["account"])
        party = None
        if "third_party" in asked:
            party = ThirdParty.objects.get(pk=asked["third_party"], account=account)
        return ledger, account, party

    def shown(self, rows, currency):
        rows = list(rows)
        people = names({pk for row in rows for pk in (row.created_by_id, row.undone_by_id)})
        context = {"unit": unit(currency), "names": people}
        return MatchingSerializer(rows, many=True, context=context).data

    def one(self, pk, status=200):
        row = self.full(Matching.objects.filter(pk=pk)).get()
        return Response(self.shown([row], row.ledger.currency)[0], status=status)

    @staticmethod
    def full(rows):
        parts = MatchingLine.objects.select_related("line__entry__journal", "line__entry__year")
        order = ("line__entry__entry_date", "line__entry__created_at", "-amount", "pk")
        return rows.select_related("ledger", "account", "third_party").prefetch_related(
            Prefetch("parts", parts.order_by(*order))
        )


@headers
class MatchingListView(MatchingsView):
    required = {"GET": VIEW, "POST": MATCH}

    @extend_schema(
        parameters=[MatchingTarget, OpenApiParameter("page", int)], responses=MatchingPage
    )
    def get(self, request):
        """Lettrages d'un tiers, défaits compris, du plus récent au plus ancien."""
        ledger, account, party = self.target(request)
        self.across(ledger.legal_entity_id)
        rows = matchings.of_party(
            Matching.objects.filter(ledger=ledger, account=account), party and party.pk
        )
        pagination = DefaultPagination()
        page = pagination.paginate_queryset(self.full(rows.order_by("-number")), request)
        return pagination.get_paginated_response(self.shown(page, ledger.currency))

    @extend_schema(request=MatchingInput, responses={201: MatchingSerializer})
    def post(self, request):
        data = valid(MatchingInput, request)
        group = matchings.match(self.ledger().pk, data["line_ids"], mode=data["mode"])
        return self.one(group.pk, 201)


@headers
class OpenLineListView(MatchingsView):
    """Lignes ouvertes d'un compte et d'un tiers, et groupes proposés."""

    required = {"GET": VIEW}
    LIMIT = 500

    @extend_schema(parameters=[MatchingTarget], responses=OpenLinesSerializer)
    def get(self, request):
        ledger, account, party = self.target(request)
        rows = matchings.of_party(
            matchings.open_lines(ledger).filter(
                account=account, establishment_id__in=self.sites(VIEW, ledger.legal_entity_id)
            ),
            party and party.pk,
        ).select_related("establishment")
        lines = list(rows[: self.LIMIT + 1])
        data = {
            "currency": ledger.currency,
            "tolerance": matchings.tolerance(),
            "account_number": account.number,
            "account_label": account.label,
            "code": party.code if party else "",
            "name": party.name if party else "",
            "truncated": len(lines) > self.LIMIT,
            "lines": lines[: self.LIMIT],
            "proposals": matchings.proposals(lines[: self.LIMIT]),
        }
        context = {"unit": unit(ledger.currency), "currency": ledger.currency}
        return Response(OpenLinesSerializer(data, context=context).data)


@headers
class MatchingWaitingView(MatchingsView):
    """Comptes et tiers qui ont des lignes ouvertes au débit et au crédit."""

    required = {"GET": VIEW}

    @extend_schema(responses=WaitingListSerializer)
    def get(self, request):
        found = ledgers.of(self.establishment_id)
        if found is None or not found.currency:
            return Response(status=204)
        rows = matchings.waiting(found, self.sites(VIEW, found.legal_entity_id))
        context = {"unit": unit(found.currency)}
        data = {"currency": found.currency, "rows": rows}
        return Response(WaitingListSerializer(data, context=context).data)


@headers
class MatchingAutoView(MatchingsView):
    required = {"POST": MATCH}

    @extend_schema(
        operation_id="accounting_matchings_auto", request=None, responses=MatchingReportSerializer
    )
    def post(self, request):
        return Response(MatchingReportSerializer(matchings.run(self.ledger().pk)).data)


@headers
class MatchingUndoView(MatchingsView):
    required = {"POST": UNMATCH}

    @extend_schema(request=MatchingUndo, responses=MatchingSerializer)
    def post(self, request, pk):
        ledger = self.owned(Matching, pk)
        reason = valid(MatchingUndo, request)["reason"]
        return self.one(matchings.undo(ledger.pk, pk, reason=reason).pk)


# Balance âgée.


class AgingFilters(serializers.Serializer):
    side = serializers.ChoiceField(choices=tuple(matchings.SIDES), default=matchings.CUSTOMERS)
    on = serializers.DateField(required=False, help_text="Aujourd'hui par défaut")
    establishment = serializers.UUIDField(
        required=False, help_text="Un seul établissement ; sinon toute la société"
    )


class AgingAmounts(serializers.Serializer):
    not_due = LegalAmount()
    days_30 = LegalAmount(help_text="Échu de 1 à 30 jours")
    days_60 = LegalAmount(help_text="Échu de 31 à 60 jours")
    days_90 = LegalAmount(help_text="Échu de 61 à 90 jours")
    older = LegalAmount(help_text="Échu depuis plus de 90 jours")
    unallocated = LegalAmount(help_text="Règlements et avoirs à rapprocher, en négatif")
    total = LegalAmount()


class AgingRow(AgingAmounts):
    account_id = serializers.UUIDField()
    third_party_id = serializers.UUIDField()
    number = serializers.CharField()
    code = serializers.CharField()
    name = serializers.CharField()


class AgingSerializer(serializers.Serializer):
    currency = serializers.CharField()
    on = serializers.DateField()
    rows = AgingRow(many=True)
    totals = AgingAmounts()
    drafts = serializers.IntegerField(help_text="Lignes encore en brouillard, pas comptées")


@headers
class AgingView(ReportsView):
    required = {"GET": VIEW}

    @extend_schema(parameters=[AgingFilters], responses=AgingSerializer)
    def get(self, request):
        serializer = AgingFilters(data=request.query_params)
        serializer.is_valid(raise_exception=True)
        asked = serializer.validated_data
        place = asked.get("establishment")
        found, scope = self.scope({"establishment": place} if place else {})
        if found is None:
            return Response(status=204)
        data = matchings.aging(
            found, asked["side"], on=asked.get("on") or periods.today(), sites=scope["sites"]
        )
        context = {"unit": unit(found.currency)}
        return Response(AgingSerializer({"currency": found.currency, **data}, context=context).data)


# Reprise des soldes.


class OpeningSituationSerializer(serializers.Serializer):
    day = serializers.DateField(help_text="Premier jour tenu ici : la date de l'écriture")
    currency = serializers.CharField()
    entry_id = serializers.UUIDField(allow_null=True)
    reference = serializers.CharField(allow_blank=True)
    status = serializers.CharField(allow_blank=True)
    total = LegalAmount(allow_null=True)


class OpeningInput(serializers.Serializer):
    balance = serializers.FileField(help_text="Balance générale : compte, débit, crédit…")
    parties = serializers.FileField(
        required=False, help_text="Détail des comptes collectifs : compte, code tiers, débit…"
    )
    establishment_id = serializers.UUIDField(help_text="Pour les lignes qui n'en nomment pas")
    department_id = serializers.UUIDField(
        required=False, help_text="Service des charges et produits qui n'en nomment pas"
    )
    confirm = serializers.BooleanField(default=False)


class OpeningIssue(serializers.Serializer):
    file = serializers.CharField(help_text="balance ou tiers")
    line = serializers.IntegerField()
    number = serializers.CharField(allow_blank=True)
    message = serializers.CharField()


class OpeningControl(serializers.Serializer):
    number = serializers.CharField()
    balance = LegalAmount()
    detail = LegalAmount()
    gap = LegalAmount()


class OpeningReportSerializer(serializers.Serializer):
    day = serializers.DateField()
    currency = serializers.CharField()
    accounts = serializers.IntegerField()
    parties = serializers.IntegerField()
    debit = LegalAmount()
    credit = LegalAmount()
    controls = OpeningControl(many=True)
    issues = OpeningIssue(many=True)
    ready = serializers.BooleanField()
    entry_id = serializers.UUIDField(allow_null=True)


@headers
class OpeningView(AccountingView):
    required = {"GET": "account.view", "POST": "ledger.manage"}
    parser_classes = [MultiPartParser]

    @extend_schema(responses=OpeningSituationSerializer)
    def get(self, request):
        found = ledgers.of(self.establishment_id)
        if found is None or not found.currency:
            return Response(status=204)
        data = {"currency": found.currency, **opening.situation(found)}
        return Response(
            OpeningSituationSerializer(data, context={"unit": unit(found.currency)}).data
        )

    @extend_schema(request={"multipart/form-data": OpeningInput}, responses=OpeningReportSerializer)
    def post(self, request):
        found = self.ledger()
        data = valid(OpeningInput, request)
        content = {
            name: data.pop(name).read(opening.MAX_BYTES + 1)
            for name in ("balance", "parties")
            if data.get(name)
        }
        report = opening.run(found.pk, content["balance"], content.get("parties"), **data)
        context = {"unit": unit(found.currency)}
        return Response(
            OpeningReportSerializer({"currency": found.currency, **report}, context=context).data
        )
