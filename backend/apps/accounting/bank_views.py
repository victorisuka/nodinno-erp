"""Banque, cartes et monnaie électronique : relevés et rapprochement (section 9)."""

import datetime
from collections import defaultdict
from decimal import Decimal
from types import SimpleNamespace

from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import serializers
from rest_framework.parsers import MultiPartParser
from rest_framework.response import Response

from apps.socle.services import money

from .entry_views import LegalAmount, unit
from .models import BankAccount, Entry, Journal, PointedEntryLine, Pointing, TreasuryStatement
from .report_views import VIEW, ReportsView
from .services import bank_entries, bank_files, chain, posting, treasury
from .views import VersionInput, headers, names, valid

MANAGE = treasury.MANAGE
MONEY = {"max_digits": 20, "decimal_places": 4}


class PointingReasonInput(serializers.Serializer):
    reason = serializers.CharField(max_length=300)


# Trésorerie.


class TreasuryStatementRow(serializers.Serializer):
    id = serializers.UUIDField()
    journal_id = serializers.UUIDField()
    name = serializers.CharField()
    currency = serializers.CharField()
    starts_on = serializers.DateField()
    ends_on = serializers.DateField()
    opening_balance = serializers.SerializerMethodField()
    closing_balance = serializers.SerializerMethodField()
    status = serializers.ChoiceField(choices=TreasuryStatement.Status.choices)
    closed_at = serializers.DateTimeField(allow_null=True)
    version = serializers.IntegerField()

    def get_opening_balance(self, row) -> str:
        return str(money.quantize(row.opening_balance, row.currency))

    def get_closing_balance(self, row) -> str:
        return str(money.quantize(row.closing_balance, row.currency))


class TreasuryAccountSerializer(serializers.Serializer):
    journal_id = serializers.UUIDField()
    code = serializers.CharField()
    label = serializers.CharField()
    type = serializers.ChoiceField(choices=Journal.Type.choices)
    account_id = serializers.UUIDField()
    account_number = serializers.CharField()
    currency = serializers.CharField()
    balance = serializers.SerializerMethodField(help_text="Solde comptable validé")
    bank = serializers.CharField(allow_blank=True)
    hint = serializers.CharField(allow_blank=True, help_text="Quatre derniers signes du numéro")
    waiting = serializers.IntegerField(help_text="Lignes de relevé à pointer")
    statement = TreasuryStatementRow(allow_null=True, help_text="Dernier relevé importé")
    till = serializers.SerializerMethodField(help_text="Espèces des caisses, sessions validées")
    till_gap = serializers.SerializerMethodField(help_text="Solde comptable moins espèces")

    def _shown(self, row, name):
        value = row[name]
        return None if value is None else str(money.quantize(value, row["currency"]))

    def get_balance(self, row) -> str:
        return self._shown(row, "balance")

    def get_till(self, row) -> str | None:
        return self._shown(row, "till")

    def get_till_gap(self, row) -> str | None:
        return self._shown(row, "till_gap")


class ClearingBalance(serializers.Serializer):
    account_id = serializers.UUIDField()
    number = serializers.CharField()
    label = serializers.CharField(source="title")
    balance = LegalAmount()


class TreasurySerializer(serializers.Serializer):
    currency = serializers.CharField(help_text="Monnaie légale des comptes de passage")
    accounts = TreasuryAccountSerializer(many=True)
    clearing = ClearingBalance(many=True, help_text="Comptes de passage qui ne sont pas à zéro")


class TreasuryAccountInput(serializers.Serializer):
    bank = serializers.CharField(max_length=100, allow_blank=True)
    number = serializers.CharField(
        max_length=60, required=False, allow_blank=True, help_text="Absent : inchangé"
    )


class TreasuryAccountDetail(serializers.Serializer):
    bank = serializers.CharField()
    hint = serializers.CharField()


class BankView(ReportsView):
    """Un compte de banque est à toute la société : il faut le droit partout (K9)."""

    def whole(self):
        found, _ = self.scope({})
        return found


@headers
class TreasuryView(BankView):
    required = {"GET": VIEW}

    @extend_schema(responses=TreasurySerializer)
    def get(self, request):
        found = self.whole()
        if found is None:
            return Response(status=204)
        data = {"currency": found.currency, **treasury.overview(found)}
        return Response(TreasurySerializer(data, context={"unit": unit(found.currency)}).data)


@headers
class TreasuryAccountView(BankView):
    required = {"PUT": MANAGE}

    @extend_schema(request=TreasuryAccountInput, responses=TreasuryAccountDetail)
    def put(self, request, pk):
        found = self.owned(Journal, pk)
        row = treasury.set_account(found.pk, pk, **valid(TreasuryAccountInput, request))
        return Response(TreasuryAccountDetail(row).data)


class FileInput(serializers.Serializer):
    file = serializers.FileField()

    def validate_file(self, value):
        return value.read(bank_files.MAX_BYTES + 1)


class StatementReadInput(FileInput):
    header_row = serializers.IntegerField(
        required=False, min_value=1, max_value=bank_files.MAX_HEAD, help_text="Rang des titres"
    )


class StatementTemplate(serializers.Serializer):
    columns = serializers.DictField(
        child=serializers.CharField(max_length=200, allow_blank=True),
        help_text=f"Titre de la colonne de chaque champ : {', '.join(bank_files.FIELDS)}",
    )
    header_row = serializers.IntegerField(min_value=1, max_value=bank_files.MAX_HEAD, default=1)
    month_first = serializers.BooleanField(default=False, help_text="Dates en mois/jour/année")

    def validate_columns(self, value):
        if unknown := set(value) - set(bank_files.FIELDS):
            raise serializers.ValidationError(f"Champ inconnu : {', '.join(sorted(unknown))}.")
        return value


class StatementReadSerializer(serializers.Serializer):
    header_row = serializers.IntegerField()
    header = serializers.ListField(child=serializers.CharField())
    sample = serializers.ListField(
        child=serializers.ListField(child=serializers.CharField(allow_blank=True))
    )
    columns = serializers.DictField(child=serializers.CharField(), help_text="Colonnes reconnues")
    template = StatementTemplate(allow_null=True, help_text="Modèle du dernier import")


@headers
class TreasuryReadView(BankView):
    """Titres et premières lignes d'un fichier, avant son import. Rien n'est enregistré."""

    required = {"POST": MANAGE}
    parser_classes = [MultiPartParser]

    @extend_schema(
        request={"multipart/form-data": StatementReadInput}, responses=StatementReadSerializer
    )
    def post(self, request, pk):
        self.owned(Journal, pk)
        data = valid(StatementReadInput, request)
        saved = BankAccount.objects.filter(journal=pk).values_list("template", flat=True).first()
        rank = data.get("header_row") or (saved or {}).get("header_row")
        body = bank_files.preview(data["file"], rank)
        return Response(StatementReadSerializer({**body, "template": saved or None}).data)


# Relevés.


class TreasuryStatementFilters(serializers.Serializer):
    journal = serializers.UUIDField()


class TreasuryImportInput(FileInput):
    journal_id = serializers.UUIDField()
    name = serializers.CharField(max_length=200, required=False, allow_blank=True, default="")
    template = serializers.JSONField(help_text="Modèle de colonnes : StatementTemplate en JSON")
    starts_on = serializers.DateField(required=False)
    ends_on = serializers.DateField(required=False)
    opening = serializers.DecimalField(
        **MONEY, required=False, help_text="Absent : lu dans le fichier, ou le relevé précédent"
    )
    closing = serializers.DecimalField(**MONEY, required=False)

    def validate_template(self, value):
        serializer = StatementTemplate(data=value)
        serializer.is_valid(raise_exception=True)
        return dict(serializer.validated_data)


class TreasuryLineSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    date = serializers.DateField()
    amount = LegalAmount(help_text="Positif : entré sur le compte")
    reference = serializers.CharField(allow_blank=True)
    label = serializers.CharField(allow_blank=True)
    note = serializers.CharField(allow_blank=True)
    opening = serializers.SerializerMethodField(help_text="Solde de départ du premier relevé")
    earlier = serializers.SerializerMethodField(help_text="Restée en suspens d'un relevé d'avant")

    def get_opening(self, line) -> bool:
        return line.position == 0

    def get_earlier(self, line) -> bool:
        return line.statement_id != self.context.get("statement_id", line.statement_id)


class BankBookLineSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    entry_id = serializers.UUIDField()
    date = serializers.DateField(source="entry.entry_date")
    reference = serializers.SerializerMethodField()
    document_number = serializers.CharField(source="entry.document_number")
    label = serializers.SerializerMethodField()
    amount = LegalAmount(source="native", help_text="Positif au débit, dans la devise du compte")

    def get_reference(self, line) -> str:
        return chain.name(line.entry)

    def get_label(self, line) -> str:
        return line.label or line.entry.label


class PointingProposalSerializer(serializers.Serializer):
    reason = serializers.CharField(help_text="reference, depart, montant, journee ou annulation")
    confidence = serializers.CharField(help_text="forte, moyenne ou faible")
    line_ids = serializers.ListField(child=serializers.UUIDField())
    entry_ids = serializers.ListField(child=serializers.UUIDField())


class PointingSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    origin = serializers.ChoiceField(choices=Pointing.Origin.choices)
    created_at = serializers.DateTimeField()
    created_by = serializers.CharField(allow_blank=True)
    entry_id = serializers.UUIDField(allow_null=True, help_text="Écriture créée depuis la ligne")
    draft = serializers.BooleanField(help_text="Cette écriture reste à valider")
    closed = serializers.BooleanField(help_text="Retenu par un état arrêté")
    bank_lines = TreasuryLineSerializer(many=True)
    book_lines = BankBookLineSerializer(many=True)


class FrozenBankLine(serializers.Serializer):
    id = serializers.UUIDField()
    date = serializers.DateField()
    reference = serializers.CharField(allow_blank=True)
    label = serializers.CharField(allow_blank=True)
    amount = LegalAmount()
    note = serializers.CharField(allow_blank=True)


class FrozenBookLine(serializers.Serializer):
    id = serializers.UUIDField()
    entry_id = serializers.UUIDField()
    date = serializers.DateField()
    reference = serializers.CharField(allow_blank=True)
    label = serializers.CharField(allow_blank=True)
    amount = LegalAmount()


class ReconciliationSerializer(serializers.Serializer):
    """État à la fin du relevé : solde de la banque et solde comptable, expliqués l'un par
    l'autre. Arrêté, il est rendu tel qu'il a été gardé."""

    bank = LegalAmount()
    book = LegalAmount()
    gap = LegalAmount()
    drafts = serializers.IntegerField(help_text="Écritures créées d'ici, à valider")
    bank_lines = FrozenBankLine(many=True, help_text="Au relevé, pas dans les livres")
    book_lines = FrozenBookLine(many=True, help_text="Dans les livres, pas au relevé")


class FeeAccount(serializers.Serializer):
    account_id = serializers.UUIDField()
    department_id = serializers.UUIDField(allow_null=True)


class TreasuryStatementSerializer(TreasuryStatementRow):
    journal_code = serializers.CharField(source="journal.code")
    journal_label = serializers.CharField(source="journal.label")
    closed_by = serializers.CharField(allow_blank=True)
    last = serializers.BooleanField(help_text="Aucun relevé ne le suit")
    reconciliation = ReconciliationSerializer()
    bank_lines = TreasuryLineSerializer(many=True, help_text="À pointer")
    book_lines = BankBookLineSerializer(many=True, help_text="Écritures à pointer")
    truncated = serializers.BooleanField(help_text="Seules les plus anciennes sont rendues")
    proposals = PointingProposalSerializer(many=True)
    pointings = PointingSerializer(many=True)
    fee = FeeAccount(allow_null=True, help_text="Compte proposé pour une commission")


class MatchInput(serializers.Serializer):
    line_ids = serializers.ListField(
        child=serializers.UUIDField(), max_length=treasury.MAX_POINTED, allow_empty=True
    )
    entry_line_ids = serializers.ListField(
        child=serializers.UUIDField(), max_length=treasury.MAX_POINTED, allow_empty=True
    )


class MatchedCount(serializers.Serializer):
    count = serializers.IntegerField()


class CounterpartInput(serializers.Serializer):
    account_id = serializers.UUIDField()
    amount = serializers.DecimalField(
        **MONEY, help_text="Dans le sens du relevé : une commission retenue est négative"
    )
    department_id = serializers.UUIDField(required=False, allow_null=True)
    third_party_id = serializers.UUIDField(required=False, allow_null=True)
    tax = serializers.CharField(max_length=40, required=False, allow_blank=True)
    tax_amount = serializers.DecimalField(**MONEY, required=False)
    line_ids = serializers.ListField(
        child=serializers.UUIDField(),
        required=False,
        max_length=bank_entries.MAX_SETTLED,
        help_text="Encaissements en attente que cette somme solde",
    )


class BankEntryInput(serializers.Serializer):
    line_id = serializers.UUIDField()
    label = serializers.CharField(max_length=200, required=False, allow_blank=True, default="")
    parts = CounterpartInput(many=True)


class ClearingLineSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    account_id = serializers.UUIDField()
    account_number = serializers.CharField(source="account.number")
    account_label = serializers.CharField(source="account.label")
    date = serializers.DateField(source="entry.entry_date")
    reference = serializers.SerializerMethodField()
    document_number = serializers.CharField(source="entry.document_number")
    label = serializers.SerializerMethodField()
    amount = serializers.SerializerMethodField(help_text="Reste, devise du relevé")

    def get_reference(self, line) -> str:
        return chain.name(line.entry)

    def get_label(self, line) -> str:
        return line.label or line.entry.label

    def get_amount(self, line) -> str:
        left = bank_entries.left_of(line, self.context["currency"], self.context["legal"])
        return str(left.quantize(self.context["unit"]))


class StatementNote(serializers.Serializer):
    line_id = serializers.UUIDField()
    note = serializers.CharField(max_length=300, allow_blank=True)


class StatementCloseInput(VersionInput):
    notes = StatementNote(many=True, required=False, max_length=treasury.MAX_SHOWN)


class StatementsView(BankView):
    def shown(self, found, pk, status=200):
        statement = TreasuryStatement.objects.select_related("journal__account").get(pk=pk)
        unit_ = unit(statement.currency)
        body = _detail(found, statement)
        context = {"unit": unit_, "statement_id": statement.pk}
        return Response(TreasuryStatementSerializer(body, context=context).data, status=status)


def _detail(ledger, statement) -> dict:
    opened = statement.status == TreasuryStatement.Status.OPEN
    limit = treasury.MAX_SHOWN
    bank = list(treasury.open_bank(statement)[:limit]) if opened else []
    book = list(treasury.open_book(ledger, statement)[:limit]) if opened else []
    if opened:
        found = treasury.state(ledger, statement)
        reconciliation = {**treasury.frozen(found), "gap": found.gap, "drafts": found.drafts}
    else:
        reconciliation = {**statement.state, "gap": "0", "drafts": 0}
    last = TreasuryStatement.objects.filter(
        journal=statement.journal, starts_on__gt=statement.starts_on
    )
    row = {
        name: getattr(statement, name)
        for name in (
            "id",
            "journal_id",
            "journal",
            "name",
            "currency",
            "starts_on",
            "ends_on",
            "opening_balance",
            "closing_balance",
            "status",
            "closed_at",
            "version",
        )
    }
    return Row(
        **row,
        closed_by=names([statement.closed_by_id]).get(statement.closed_by_id, ""),
        last=not last.exists(),
        reconciliation=_numbers(reconciliation),
        bank_lines=bank,
        book_lines=book,
        truncated=len(bank) == limit or len(book) == limit,
        proposals=treasury.proposals(bank, book),
        pointings=_pointings(ledger, statement),
        fee=_fee(ledger, statement) if opened else None,
    )


class Row(SimpleNamespace):
    """Relevé complété de ce que l'écran montre."""


def _numbers(value) -> dict:
    """Un état gardé en JSON redevient des nombres et des dates."""

    def line(row):
        return {
            **row,
            "amount": Decimal(row["amount"]),
            "date": datetime.date.fromisoformat(row["date"]),
        }

    return {
        **value,
        **{name: Decimal(value[name]) for name in ("bank", "book", "gap")},
        "bank_lines": [line(row) for row in value["bank_lines"]],
        "book_lines": [line(row) for row in value["book_lines"]],
    }


def _pointings(ledger, statement) -> list[dict]:
    rows = treasury.pointings(statement)[: treasury.MAX_SHOWN]
    rows = list(rows)
    book = defaultdict(list)
    lines = treasury.lines_of(ledger, statement.journal.account).filter(pointed__pointing__in=rows)
    owners = dict(
        PointedEntryLine.objects.filter(pointing__in=rows).values_list("line_id", "pointing_id")
    )
    for line in lines.select_related("entry__journal", "entry__year"):
        book[owners[line.pk]].append(line)
    people = names([row.created_by_id for row in rows])
    return [
        {
            "id": row.pk,
            "origin": row.origin,
            "created_at": row.created_at,
            "created_by": people.get(row.created_by_id, ""),
            "entry_id": row.entry_id,
            "draft": row.entry is not None and row.entry.status in Entry.DRAFTS,
            "closed": row.closed_with_id is not None,
            "bank_lines": [link.line for link in row.bank_lines.all()],
            "book_lines": book[row.pk],
        }
        for row in rows
    ]


def _fee(ledger, statement) -> dict | None:
    """Compte des commissions, d'après la règle publiée ; sans elle, à choisir."""
    versions = posting.Rules(ledger).by_kind["bank_fee"]
    for version in versions:
        line = version.lines.all()[0]
        if line.account_id:
            return {"account_id": line.account_id, "department_id": line.department_id}
    return None


@headers
class TreasuryStatementListView(StatementsView):
    required = {"GET": VIEW, "POST": MANAGE}
    parser_classes = [MultiPartParser]

    @extend_schema(
        operation_id="accounting_bank_statements_list",
        parameters=[TreasuryStatementFilters],
        responses=TreasuryStatementRow(many=True),
    )
    def get(self, request):
        serializer = TreasuryStatementFilters(data=request.query_params)
        serializer.is_valid(raise_exception=True)
        found = self.whole()
        if found is None:
            return Response([])
        self.owned(Journal, serializer.validated_data["journal"])
        rows = TreasuryStatement.objects.filter(journal=serializer.validated_data["journal"])
        return Response(TreasuryStatementRow(rows.order_by("-starts_on"), many=True).data)

    @extend_schema(
        request={"multipart/form-data": TreasuryImportInput},
        responses={201: TreasuryStatementSerializer},
    )
    def post(self, request):
        found = self.ledger()
        data = valid(TreasuryImportInput, request)
        row = treasury.import_statement(
            found.pk, data.pop("journal_id"), content=data.pop("file"), **data
        )
        return self.shown(found, row.pk, 201)


@headers
class TreasuryStatementView(StatementsView):
    required = {"GET": VIEW, "DELETE": MANAGE}

    @extend_schema(responses=TreasuryStatementSerializer)
    def get(self, request, pk):
        self.whole()
        return self.shown(self.owned(TreasuryStatement, pk), pk)

    @extend_schema(responses={204: None})
    def delete(self, request, pk):
        treasury.remove(self.owned(TreasuryStatement, pk).pk, pk)
        return Response(status=204)


@headers
class TreasuryMatchView(StatementsView):
    required = {"POST": MANAGE}

    @extend_schema(request=MatchInput, responses=TreasuryStatementSerializer)
    def post(self, request, pk):
        found = self.owned(TreasuryStatement, pk)
        treasury.point(found.pk, pk, **valid(MatchInput, request))
        return self.shown(found, pk)


@headers
class TreasuryMatchExactView(StatementsView):
    """Pointe d'un geste tout ce qui a la même référence et le même montant."""

    required = {"POST": MANAGE}

    @extend_schema(request=None, responses=MatchedCount)
    def post(self, request, pk):
        found = self.owned(TreasuryStatement, pk)
        return Response({"count": treasury.point_exact(found.pk, pk)})


@headers
class TreasuryEntryView(StatementsView):
    """Écriture depuis une ligne du relevé ; elle s'impute à l'établissement de l'en-tête."""

    required = {"POST": MANAGE}

    @extend_schema(request=BankEntryInput, responses=TreasuryStatementSerializer)
    def post(self, request, pk):
        found = self.owned(TreasuryStatement, pk)
        data = valid(BankEntryInput, request)
        bank_entries.create(
            found.pk,
            pk,
            data.pop("line_id"),
            establishment_id=self.establishment_id,
            reserved=self.rights.has("ledger.manage", self.establishment_id),
            **data,
        )
        return self.shown(found, pk)


@headers
class TreasuryClearingView(StatementsView):
    """Chèques, cartes et virements internes en attente, dans la devise du relevé."""

    required = {"GET": VIEW}

    @extend_schema(
        parameters=[OpenApiParameter("account", str, description="Un seul compte de passage")],
        responses=ClearingLineSerializer(many=True),
    )
    def get(self, request, pk):
        self.whole()
        found = self.owned(TreasuryStatement, pk)
        statement = TreasuryStatement.objects.get(pk=pk)
        rows = treasury.clearing_lines(found)
        if account := request.query_params.get("account"):
            rows = rows.filter(account=serializers.UUIDField().run_validation(account))
        if statement.currency != found.currency:
            rows = rows.filter(currency=statement.currency)
        rows = rows.select_related("entry__journal", "entry__year", "account").order_by(
            "account__number", "entry__entry_date", "entry__number", "position"
        )[: treasury.MAX_SHOWN]
        context = {
            "unit": unit(statement.currency),
            "currency": statement.currency,
            "legal": found.currency,
        }
        return Response(ClearingLineSerializer(rows, many=True, context=context).data)


@headers
class TreasuryCloseView(StatementsView):
    required = {"POST": MANAGE}

    @extend_schema(request=StatementCloseInput, responses=TreasuryStatementSerializer)
    def post(self, request, pk):
        found = self.owned(TreasuryStatement, pk)
        data = valid(StatementCloseInput, request)
        notes = {row["line_id"]: row["note"] for row in data.get("notes", ())}
        treasury.close(found.pk, pk, expected_version=data["version"], notes=notes)
        return self.shown(found, pk)


@headers
class PointingUndoView(BankView):
    required = {"POST": MANAGE}

    @extend_schema(request=PointingReasonInput, responses={204: None})
    def post(self, request, pk):
        found = self.owned(Pointing, pk)
        treasury.undo(found.pk, pk, **valid(PointingReasonInput, request))
        return Response(status=204)
