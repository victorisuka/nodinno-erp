"""Consolidation de gestion (section 13.4). La lire ou la tenir demande le droit dans tous les
établissements de toutes les sociétés qu'elle réunit."""

from django.http import HttpResponse
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.response import Response

from apps.core.errors import NotFound

from .entry_views import LegalAmount, unit
from .export_views import file_response
from .models import Consolidation, Elimination, GroupParty, Ledger
from .services import consolidations, ledgers, periods
from .views import AccountingView, headers, valid

VIEW, MANAGE = "consolidation.view", "consolidation.manage"
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


class GroupView(AccountingView):
    def reachable(self) -> list[Ledger]:
        """Dossiers actifs dont la personne a ce droit partout."""
        code, found = self.required[self.request.method], []
        rows = Ledger.objects.filter(status=Ledger.Status.ACTIVE).select_related("legal_entity")
        for ledger in rows.order_by("legal_entity__legal_name"):
            places = [place.pk for place in ledgers.places(ledger.legal_entity_id)]
            if places and all(self.rights.has(code, place) for place in places):
                found.append(ledger)
        return found

    def home(self) -> Ledger:
        """Le dossier qui tient la consolidation : celui de l'établissement choisi."""
        found = ledgers.required(self.establishment_id)
        self.across(found.legal_entity_id)
        return found

    def allowed(self, member_ids) -> None:
        if not set(member_ids) <= {ledger.pk for ledger in self.reachable()}:
            raise NotFound

    def consolidation(self, pk) -> Consolidation:
        row = Consolidation.objects.select_related("ledger__legal_entity").get(
            pk=pk, ledger=ledgers.of(self.establishment_id)
        )
        self.allowed(row.members.values_list("ledger", flat=True))
        return row


class CompanySerializer(serializers.Serializer):
    ledger_id = serializers.UUIDField(source="pk")
    name = serializers.CharField(source="legal_entity.legal_name")
    currency = serializers.CharField()


class ConsolidationRow(serializers.Serializer):
    id = serializers.UUIDField()
    label = serializers.CharField()
    starts_on = serializers.DateField()
    ends_on = serializers.DateField()
    currency = serializers.CharField()
    member_ids = serializers.SerializerMethodField()
    version = serializers.IntegerField()

    def get_member_ids(self, row) -> list[str]:
        return [str(member.ledger_id) for member in row.members.all()]


class GroupPartySerializer(serializers.Serializer):
    id = serializers.UUIDField()
    code = serializers.CharField(source="third_party.code")
    name = serializers.CharField(source="third_party.name")
    account = serializers.CharField(source="third_party.account.number")
    ledger_id = serializers.UUIDField()
    company = serializers.CharField(source="ledger.legal_entity.legal_name")


class ConsolidationListSerializer(serializers.Serializer):
    today = serializers.DateField()
    home = serializers.UUIDField(help_text="Dossier de la société choisie")
    companies = CompanySerializer(many=True, help_text="Sociétés que la personne peut réunir")
    consolidations = ConsolidationRow(many=True)
    parties = GroupPartySerializer(many=True, help_text="Tiers qui désignent une autre société")


class ConsolidationInput(serializers.Serializer):
    label = serializers.CharField(max_length=100)
    starts_on = serializers.DateField()
    ends_on = serializers.DateField()
    currency = serializers.CharField(max_length=3)
    member_ids = serializers.ListField(child=serializers.UUIDField(), max_length=50)


class ConsolidationEdit(ConsolidationInput):
    version = serializers.IntegerField()


@headers
class ConsolidationListView(GroupView):
    required = {"GET": VIEW, "POST": MANAGE}

    @extend_schema(
        operation_id="accounting_consolidations_list",
        responses={200: ConsolidationListSerializer, 204: None},
    )
    def get(self, request):
        found = ledgers.of(self.establishment_id)
        if found is None or found.status != "actif":
            return Response(status=204)
        self.across(found.legal_entity_id)
        companies = self.reachable()
        known = {ledger.pk for ledger in companies}
        rows = Consolidation.objects.filter(ledger=found).prefetch_related("members")
        body = {
            "today": periods.today(),
            "home": found.pk,
            "companies": companies,
            "consolidations": [
                row
                for row in rows.order_by("-ends_on", "label")
                if {member.ledger_id for member in row.members.all()} <= known
            ],
            "parties": GroupParty.objects.filter(third_party__ledger=found, ledger__in=known)
            .select_related("third_party__account", "ledger__legal_entity")
            .order_by("third_party__name"),
        }
        return Response(ConsolidationListSerializer(body).data)

    @extend_schema(request=ConsolidationInput, responses={201: ConsolidationRow})
    def post(self, request):
        found, data = self.home(), valid(ConsolidationInput, request)
        self.allowed(data["member_ids"])
        row = consolidations.save(found.pk, **data)
        return Response(ConsolidationRow(row).data, status=201)


class ConsolidationMemberFigures(CompanySerializer):
    ledger_id = serializers.UUIDField(source="ledger.pk")
    name = serializers.CharField(source="ledger.legal_entity.legal_name")
    currency = serializers.CharField(source="ledger.currency")
    closing = serializers.CharField(help_text="Taux de clôture")
    average = serializers.CharField(help_text="Taux moyen de la période")
    conversion = LegalAmount(help_text="Écart de conversion")


class ConsolidatedLine(serializers.Serializer):
    code = serializers.CharField()
    label = serializers.CharField()
    kind = serializers.CharField(help_text="poste, total ou total_general")
    values = serializers.ListField(child=LegalAmount(), help_text="Dans l'ordre des sociétés")
    eliminated = LegalAmount()
    total = LegalAmount()


class ConsolidatedHotelLine(serializers.Serializer):
    code = serializers.CharField(help_text="income, gross, after, below ou net")
    values = serializers.ListField(child=LegalAmount())
    total = LegalAmount()


class EliminationSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    kind = serializers.ChoiceField(choices=Elimination.Kind.choices)
    creditor = serializers.CharField(source="creditor.legal_entity.legal_name")
    debtor = serializers.CharField(source="debtor.legal_entity.legal_name")
    amount = LegalAmount()
    gap = LegalAmount()
    reason = serializers.CharField()
    stale = serializers.BooleanField(help_text="Les livres ont changé depuis : à reconfirmer")


class EliminationProposal(serializers.Serializer):
    kind = serializers.ChoiceField(choices=Elimination.Kind.choices)
    creditor_id = serializers.UUIDField(source="creditor.pk")
    creditor = serializers.CharField(source="creditor.legal_entity.legal_name")
    debtor_id = serializers.UUIDField(source="debtor.pk")
    debtor = serializers.CharField(source="debtor.legal_entity.legal_name")
    creditor_amount = LegalAmount()
    debtor_amount = LegalAmount()
    amount = LegalAmount(help_text="Le plus petit des deux")
    gap = LegalAmount()


class ConsolidationProblem(serializers.Serializer):
    code = serializers.CharField()
    company = serializers.CharField()
    detail = serializers.CharField()


class ConsolidationSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    label = serializers.CharField()
    starts_on = serializers.DateField()
    ends_on = serializers.DateField()
    currency = serializers.CharField()
    version = serializers.IntegerField()
    members = ConsolidationMemberFigures(many=True)
    assets = ConsolidatedLine(many=True)
    liabilities = ConsolidatedLine(many=True)
    income = ConsolidatedLine(many=True)
    conversion = LegalAmount(help_text="Actif moins passif : l'écart de conversion")
    hotel = ConsolidatedHotelLine(many=True)
    eliminations = EliminationSerializer(many=True)
    proposals = EliminationProposal(many=True)
    problems = ConsolidationProblem(many=True)


@headers
class ConsolidationView(GroupView):
    required = {"GET": VIEW, "PUT": MANAGE, "DELETE": MANAGE}

    @extend_schema(responses=ConsolidationSerializer)
    def get(self, request, pk):
        row = self.consolidation(pk)
        found = consolidations.show(row)
        states = found["statements"]
        body = {
            **found,
            **{name: getattr(row, name) for name in ("id", "label", "starts_on", "ends_on",
                                                     "currency", "version")},
            "assets": states[consolidations.ASSETS],
            "liabilities": states[consolidations.LIABILITIES],
            "income": states[consolidations.INCOME],
        }  # fmt: skip
        context = {"unit": unit(row.currency)}
        return Response(ConsolidationSerializer(body, context=context).data)

    @extend_schema(request=ConsolidationEdit, responses=ConsolidationRow)
    def put(self, request, pk):
        row = self.consolidation(pk)
        data = valid(ConsolidationEdit, request)
        self.allowed(data["member_ids"])
        row = consolidations.save(
            row.ledger_id, consolidation_id=pk, expected_version=data.pop("version"), **data
        )
        return Response(ConsolidationRow(row).data)

    @extend_schema(responses={204: None})
    def delete(self, request, pk):
        consolidations.remove(self.consolidation(pk).ledger_id, pk)
        return Response(status=204)


@headers
class ConsolidationFileView(GroupView):
    required = {"GET": VIEW}

    @extend_schema(responses={(200, XLSX): OpenApiTypes.BINARY})
    def get(self, request, pk) -> HttpResponse:
        row = self.consolidation(pk)
        return file_response(
            consolidations.workbook(row), f"consolidation-{row.ends_on}.xlsx", XLSX
        )


class EliminationInput(serializers.Serializer):
    kind = serializers.ChoiceField(choices=Elimination.Kind.choices)
    creditor_id = serializers.UUIDField()
    debtor_id = serializers.UUIDField()
    reason = serializers.CharField(max_length=300, required=False, allow_blank=True)


@headers
class EliminationListView(GroupView):
    required = {"POST": MANAGE}

    @extend_schema(request=EliminationInput, responses={204: None})
    def post(self, request, pk):
        row = self.consolidation(pk)
        consolidations.eliminate(row.ledger_id, pk, **valid(EliminationInput, request))
        return Response(status=204)


@headers
class EliminationView(GroupView):
    required = {"DELETE": MANAGE}

    @extend_schema(responses={204: None})
    def delete(self, request, pk, elimination_id):
        consolidations.restore(self.consolidation(pk).ledger_id, pk, elimination_id)
        return Response(status=204)


class GroupPartyInput(serializers.Serializer):
    third_party_id = serializers.UUIDField()
    ledger_id = serializers.UUIDField()


@headers
class GroupPartyListView(GroupView):
    required = {"POST": MANAGE}

    @extend_schema(request=GroupPartyInput, responses={201: GroupPartySerializer})
    def post(self, request):
        found, data = self.home(), valid(GroupPartyInput, request)
        self.allowed([data["ledger_id"]])
        row = consolidations.link(
            found.pk, third_party_id=data["third_party_id"], other_id=data["ledger_id"]
        )
        return Response(GroupPartySerializer(row).data, status=201)


@headers
class GroupPartyView(GroupView):
    required = {"DELETE": MANAGE}

    @extend_schema(responses={204: None})
    def delete(self, request, pk):
        consolidations.unlink(self.owned(GroupParty, pk, path="third_party__ledger").pk, pk)
        return Response(status=204)
