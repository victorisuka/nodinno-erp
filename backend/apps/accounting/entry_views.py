"""Écritures et tiers : /api/v1/accounting/entries, /third-parties (sections 6 et 15.5).

Une écriture se lit, se saisit et se valide avec le droit dans chaque établissement de ses lignes.
"""

import datetime
import re
from decimal import Decimal, InvalidOperation

from django.db.models import Count, Exists, OuterRef, Q
from django.http import HttpResponse
from django.utils import timezone
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema, extend_schema_field
from rest_framework import serializers
from rest_framework.parsers import MultiPartParser
from rest_framework.response import Response

from apps.core.errors_identity import Refused
from apps.core.pagination import DefaultPagination
from apps.core.services import files, parameters, uploads
from apps.socle.models import Currency
from apps.socle.services import money

from .models import Entry, EntryFile, EntryLine, Period, ThirdParty
from .services import chain, entries, ledgers, periods, reports, third_parties
from .views import AccountingView, VersionInput, headers, names, valid

VIEW, CREATE, EDIT = "journal_entry.view", "journal_entry.create", "journal_entry.edit"
VALIDATE, CORRECT = "journal_entry.validate", "journal_entry.correct"


# « OD-B12 », « OD-12 » ou « OD-2026-000012 ».
REFERENCE = re.compile(r"([A-Z0-9]{1,6})-(?:(\d{4})-)?(B?)(\d{1,9})")


def unit(currency) -> Decimal:
    found = Currency.objects.filter(code=currency).values_list("decimals", flat=True).first()
    return Decimal(1).scaleb(-(2 if found is None else found))


class LegalAmount(serializers.DecimalField):
    """Montant en monnaie légale, à sa précision."""

    def __init__(self, **options):
        super().__init__(max_digits=24, decimal_places=4, **options)

    def to_representation(self, value):
        return str(value.quantize(self.context["unit"]))


class EntriesView(AccountingView):
    def readable(self):
        """Dossier et écritures que la personne peut lire entièrement."""
        found = ledgers.of(self.establishment_id)
        if found is None:
            return None, Entry.objects.none()
        return found, reports.visible(found, self.sites(VIEW, found.legal_entity_id))

    def entry(self, pk) -> Entry:
        """L'écriture ; pour agir dessus, le droit dans chaque établissement de ses lignes."""
        _, rows = self.readable()
        row = rows.select_related("ledger", "journal", "year", "period", "source").get(pk=pk)
        if self.request.method != "GET":
            self.everywhere(set(row.lines.values_list("establishment_id", flat=True)))
        return row

    def everywhere(self, sites) -> None:
        code = self.required[self.request.method]
        if any(not self.rights.has(code, site) for site in sites):
            raise Refused(
                "Cette écriture touche un établissement où vous n'avez pas ce droit.",
                code="DROIT_INSUFFISANT",
            )

    def reserved(self, sites) -> bool:
        return all(self.rights.has("ledger.manage", site) for site in sites)

    def ceiling(self, sites) -> Decimal | None:
        """Le plus bas des plafonds de validation dans ces établissements."""
        limits = [self.rights.limit(VALIDATE, site) for site in sites]
        limits = [limit for limit in limits if limit is not None]
        return min(limits) if limits else None

    def cap(self, sites) -> Decimal | None:
        """Sans le droit de valider partout, tout passe par une autre personne."""
        if any(not self.rights.has(VALIDATE, site) for site in sites):
            return Decimal(0)
        return self.ceiling(sites)

    def content(self, data) -> dict:
        lines = [dict(line) for line in data["lines"]]
        self.everywhere({line["establishment_id"] for line in lines})
        return {**data, "lines": lines}

    def shown(self, pk, status=200):
        row = Entry.objects.select_related("ledger", "journal", "year", "period", "source").get(
            pk=pk
        )
        lines = row.lines.select_related("account", "third_party", "department", "establishment")
        linked = Entry.objects.filter(Q(source=row) | Q(pk=row.source_id)).select_related(
            "journal", "year"
        )
        context = {
            "unit": unit(row.ledger.currency),
            "names": names([row.created_by_id, row.edited_by_id, row.validated_by_id]),
            "lines": lines.order_by("position"),
            "linked": linked.order_by("created_at"),
        }
        return Response(EntrySerializer(row, context=context).data, status=status)


# Saisie.


class EntryLineInput(serializers.Serializer):
    account_id = serializers.UUIDField()
    third_party_id = serializers.UUIDField(required=False, allow_null=True)
    establishment_id = serializers.UUIDField()
    department_id = serializers.UUIDField(required=False, allow_null=True)
    label = serializers.CharField(max_length=200, required=False, allow_blank=True)
    debit = serializers.DecimalField(20, 4, required=False, allow_null=True)
    credit = serializers.DecimalField(20, 4, required=False, allow_null=True)
    currency = serializers.CharField(max_length=3, required=False, allow_blank=True)
    original_amount = serializers.DecimalField(20, 4, required=False, allow_null=True)
    rate = serializers.DecimalField(20, 10, required=False, allow_null=True)
    rate_date = serializers.DateField(required=False, allow_null=True)
    due_on = serializers.DateField(required=False, allow_null=True)


class EntryContent(serializers.Serializer):
    journal_id = serializers.UUIDField()
    document_date = serializers.DateField()
    document_number = serializers.CharField(max_length=60, required=False, allow_blank=True)
    label = serializers.CharField(max_length=200)
    reverses = serializers.BooleanField(
        default=False, help_text="Extourne au premier jour du mois suivant"
    )
    lines = EntryLineInput(many=True)


class EntryInput(EntryContent):
    entry_date = serializers.DateField()
    inventory = serializers.BooleanField(
        default=False, help_text="Dans la période d'inventaire, au dernier jour de l'exercice"
    )


class EntryEdit(EntryInput):
    version = serializers.IntegerField()


class EntryReasonInput(VersionInput):
    reason = serializers.CharField(max_length=300)


class EntryCorrectInput(EntryReasonInput):
    entry_date = serializers.DateField(required=False, help_text="Aujourd'hui par défaut")
    exact = EntryContent(
        required=False, allow_null=True, help_text="Absente : l'écriture est seulement annulée"
    )


class EntryLineSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    account_id = serializers.UUIDField()
    account_number = serializers.CharField(source="account.number")
    account_label = serializers.CharField(source="account.label")
    third_party_id = serializers.UUIDField(allow_null=True)
    third_party = serializers.CharField(source="third_party.name", default="")
    establishment_id = serializers.UUIDField()
    establishment = serializers.CharField(source="establishment.name")
    department_id = serializers.UUIDField(allow_null=True)
    department = serializers.CharField(source="department.label", default="")
    label = serializers.CharField()
    debit = LegalAmount()
    credit = LegalAmount()
    currency = serializers.CharField()
    original_amount = serializers.DecimalField(20, 4, allow_null=True)
    rate = serializers.DecimalField(20, 10, allow_null=True)
    rate_date = serializers.DateField(allow_null=True)
    due_on = serializers.DateField(allow_null=True)


class EntryFileSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    name = serializers.CharField()


class LinkedEntrySerializer(serializers.Serializer):
    id = serializers.UUIDField()
    reference = serializers.SerializerMethodField()
    origin = serializers.ChoiceField(choices=Entry.Origin.choices)
    status = serializers.ChoiceField(choices=Entry.Status.choices)

    def get_reference(self, row) -> str:
        return chain.name(row)


class EntrySerializer(serializers.Serializer):
    id = serializers.UUIDField()
    reference = serializers.SerializerMethodField()
    status = serializers.ChoiceField(choices=Entry.Status.choices)
    origin = serializers.ChoiceField(choices=Entry.Origin.choices)
    journal_id = serializers.UUIDField()
    journal = serializers.CharField(source="journal.label")
    entry_date = serializers.DateField()
    inventory = serializers.SerializerMethodField()
    document_date = serializers.DateField()
    document_number = serializers.CharField()
    is_late = serializers.BooleanField(help_text="Pièce d'un mois déjà fermé")
    label = serializers.CharField()
    reverses_on = serializers.DateField(allow_null=True)
    reason = serializers.CharField()
    reason_back = serializers.CharField(help_text="Motif du dernier renvoi au brouillard")
    currency = serializers.CharField(source="ledger.currency")
    total = LegalAmount()
    created_by = serializers.SerializerMethodField()
    edited_by = serializers.SerializerMethodField()
    validated_by = serializers.SerializerMethodField()
    validated_at = serializers.DateTimeField(allow_null=True)
    hash = serializers.CharField()
    needs_other = serializers.SerializerMethodField(
        help_text="Vous l'avez saisie, au-dessus du seuil : une autre personne la valide"
    )
    proof_missing = serializers.SerializerMethodField(help_text="Justificatif exigé et absent")
    lines = serializers.SerializerMethodField()
    files = EntryFileSerializer(many=True)
    linked = serializers.SerializerMethodField()
    version = serializers.IntegerField()

    def get_reference(self, row) -> str:
        return chain.name(row)

    def get_inventory(self, row) -> bool:
        return row.period.kind == Period.Kind.INVENTORY

    def get_created_by(self, row) -> str:
        return self.context["names"].get(row.created_by_id, "")

    def get_edited_by(self, row) -> str:
        return self.context["names"].get(row.edited_by_id, "")

    def get_validated_by(self, row) -> str:
        return self.context["names"].get(row.validated_by_id, "")

    def get_needs_other(self, row) -> bool:
        return row.status in Entry.DRAFTS and entries.needs_other(row)

    def get_proof_missing(self, row) -> bool:
        return row.status in Entry.DRAFTS and entries.proof_missing(row)

    @extend_schema_field(EntryLineSerializer(many=True))
    def get_lines(self, row):
        return EntryLineSerializer(self.context["lines"], many=True, context=self.context).data

    @extend_schema_field(LinkedEntrySerializer(many=True))
    def get_linked(self, row):
        return LinkedEntrySerializer(self.context["linked"], many=True).data


class EntryRowSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    reference = serializers.SerializerMethodField()
    status = serializers.ChoiceField(choices=Entry.Status.choices)
    origin = serializers.ChoiceField(choices=Entry.Origin.choices)
    journal_code = serializers.CharField(source="journal.code")
    entry_date = serializers.DateField()
    document_number = serializers.CharField()
    label = serializers.CharField()
    total = LegalAmount()
    created_by = serializers.SerializerMethodField()
    file_count = serializers.IntegerField()

    def get_reference(self, row) -> str:
        return chain.name(row)

    def get_created_by(self, row) -> str:
        return self.context["names"].get(row.created_by_id, "")


class EntryPage(serializers.Serializer):
    count = serializers.IntegerField()
    next = serializers.CharField(allow_null=True)
    previous = serializers.CharField(allow_null=True)
    results = EntryRowSerializer(many=True)


class EntryFilters(serializers.Serializer):
    status = serializers.ChoiceField(choices=Entry.Status.choices, required=False)
    journal = serializers.UUIDField(required=False)
    start = serializers.DateField(required=False)
    end = serializers.DateField(required=False)
    search = serializers.CharField(required=False, allow_blank=True)


def filtered(rows, params):
    serializer = EntryFilters(data=params)
    serializer.is_valid(raise_exception=True)
    asked = serializer.validated_data
    if "status" in asked:
        rows = rows.filter(status=asked["status"])
    if "journal" in asked:
        rows = rows.filter(journal_id=asked["journal"])
    if "start" in asked:
        rows = rows.filter(entry_date__gte=asked["start"])
    if "end" in asked:
        rows = rows.filter(entry_date__lte=asked["end"])
    if text := asked.get("search", "").strip():
        lines = EntryLine.objects.filter(entry=OuterRef("pk"))
        found = (
            Q(label__icontains=text)
            | Q(document_number__icontains=text)
            | Exists(
                lines.filter(
                    Q(account__number__startswith=text)
                    | Q(third_party__name__icontains=text)
                    | Q(label__icontains=text)
                )
            )
        )
        # Un montant, ou la fin d'une référence « OD-2026-000012 ».
        try:
            amount = Decimal(text.replace(" ", "").replace(",", "."))
            if amount.is_finite():
                found |= Q(total=amount) | Exists(lines.filter(Q(debit=amount) | Q(credit=amount)))
        except InvalidOperation:
            pass
        if match := REFERENCE.fullmatch(text.upper()):
            journal, year, draft, number = match.groups()
            reference = Q(
                journal__code=journal, **{"provisional_number" if draft else "number": int(number)}
            )
            found |= reference & Q(year__ends_on__year=year) if year else reference
        rows = rows.filter(found)
    return rows


@headers
class EntryListView(EntriesView):
    required = {"GET": VIEW, "POST": CREATE}

    @extend_schema(
        operation_id="accounting_entries_list",
        parameters=[EntryFilters, OpenApiParameter("page", int)],
        responses=EntryPage,
    )
    def get(self, request):
        found, rows = self.readable()
        rows = filtered(rows, request.query_params)
        rows = rows.select_related("journal", "year").annotate(
            file_count=Count("files", distinct=True)
        )
        pagination = DefaultPagination()
        page = pagination.paginate_queryset(
            rows.order_by("-entry_date", "-provisional_number"), request
        )
        context = {
            "unit": unit(found.currency if found else ""),
            "names": names(row.created_by_id for row in page),
        }
        return pagination.get_paginated_response(
            EntryRowSerializer(page, many=True, context=context).data
        )

    @extend_schema(request=EntryInput, responses={201: EntrySerializer})
    def post(self, request):
        found = ledgers.required(self.establishment_id)
        data = self.content(valid(EntryInput, request))
        sites = {line["establishment_id"] for line in data["lines"]}
        row = entries.create(found.pk, data, reserved=self.reserved(sites))
        return self.shown(row.pk, 201)


class EntrySetupPlace(serializers.Serializer):
    id = serializers.UUIDField(source="pk")
    name = serializers.CharField()


class EntrySetupPeriod(serializers.Serializer):
    kind = serializers.ChoiceField(choices=Period.Kind.choices)
    starts_on = serializers.DateField()
    ends_on = serializers.DateField()


class EntrySetupSerializer(serializers.Serializer):
    """Ce que l'écran de saisie propose, et ce qui attend."""

    active = serializers.BooleanField()
    currency = serializers.CharField()
    decimals = serializers.IntegerField()
    today = serializers.DateField()
    establishments = EntrySetupPlace(many=True)
    currencies = serializers.ListField(child=serializers.CharField())
    periods = EntrySetupPeriod(many=True, help_text="Périodes ouvertes")
    drafts = serializers.IntegerField()
    submitted = serializers.IntegerField()
    oldest_days = serializers.IntegerField(allow_null=True)
    late = serializers.BooleanField(help_text="Un brouillard attend depuis trop longtemps")


@headers
class EntrySetupView(EntriesView):
    required = {"GET": VIEW}

    @extend_schema(responses=EntrySetupSerializer)
    def get(self, request):
        found, rows = self.readable()
        entity_id = found.legal_entity_id if found else None
        writable = self.sites(CREATE, entity_id)
        opened = Period.objects.filter(year__ledger=found, status=Period.Status.OPEN)
        currency = found.currency if found else ""
        data = {
            "active": bool(found) and found.status == "actif",
            "currency": currency,
            "decimals": -unit(currency).as_tuple().exponent,
            "today": periods.today(),
            "establishments": sorted(
                ledgers.places(entity_id).filter(pk__in=writable),
                # Celui où l'on travaille vient en tête : la saisie le propose.
                key=lambda place: (place.pk != self.establishment_id, place.name),
            )
            if found
            else [],
            "currencies": Currency.objects.order_by("code").values_list("code", flat=True),
            "periods": opened.order_by("starts_on", "kind"),
            **reports.pending(
                rows, periods.today(), parameters.get("accounting.draft_alert_days", None)
            ),
        }
        return Response(EntrySetupSerializer(data).data)


class EntryRateSerializer(serializers.Serializer):
    rate = serializers.DecimalField(20, 10)


@headers
class EntryRateView(EntriesView):
    """Taux du Socle à une date, proposé et modifiable."""

    required = {"GET": VIEW}

    @extend_schema(
        parameters=[
            OpenApiParameter("currency", str),
            OpenApiParameter("date", datetime.date, description="Aujourd'hui par défaut"),
        ],
        responses=EntryRateSerializer,
    )
    def get(self, request):
        found = ledgers.of(self.establishment_id)
        if found is None or not found.currency:
            return Response(status=204)
        asked = request.query_params
        day = periods.today()
        if "date" in asked:
            day = serializers.DateField().run_validation(asked["date"])
        moment = timezone.make_aware(datetime.datetime.combine(day, datetime.time.max))
        rate = money.rate(asked.get("currency") or found.currency, found.currency, moment)
        return Response(EntryRateSerializer({"rate": rate}).data)


@headers
class EntryView(EntriesView):
    required = {"GET": VIEW, "PUT": EDIT, "DELETE": EDIT}

    @extend_schema(responses=EntrySerializer)
    def get(self, request, pk):
        return self.shown(self.entry(pk).pk)

    @extend_schema(request=EntryEdit, responses=EntrySerializer)
    def put(self, request, pk):
        row = self.entry(pk)
        data = self.content(valid(EntryEdit, request))
        sites = {line["establishment_id"] for line in data["lines"]}
        entries.update(
            row.ledger_id,
            pk,
            data,
            expected_version=data.pop("version"),
            reserved=self.reserved(sites),
        )
        return self.shown(pk)

    @extend_schema(request=VersionInput, responses={204: None})
    def delete(self, request, pk):
        row = self.entry(pk)
        entries.remove(row.ledger_id, pk, expected_version=valid(VersionInput, request)["version"])
        return Response(status=204)


# Validation et correction.


@headers
class EntrySubmitView(EntriesView):
    required = {"POST": EDIT}

    @extend_schema(request=VersionInput, responses=EntrySerializer)
    def post(self, request, pk):
        row = self.entry(pk)
        entries.submit(row.ledger_id, pk, expected_version=valid(VersionInput, request)["version"])
        return self.shown(pk)


@headers
class EntryValidateView(EntriesView):
    required = {"POST": VALIDATE}
    strong = True

    @extend_schema(request=VersionInput, responses=EntrySerializer)
    def post(self, request, pk):
        row = self.entry(pk)
        entries.validate(
            row.ledger_id,
            pk,
            expected_version=valid(VersionInput, request)["version"],
            limit=self.ceiling,
        )
        return self.shown(pk)


@headers
class EntrySendBackView(EntriesView):
    required = {"POST": VALIDATE}

    @extend_schema(request=EntryReasonInput, responses=EntrySerializer)
    def post(self, request, pk):
        row = self.entry(pk)
        data = valid(EntryReasonInput, request)
        entries.send_back(
            row.ledger_id, pk, expected_version=data["version"], reason=data["reason"]
        )
        return self.shown(pk)


class EntryBatchInput(serializers.Serializer):
    """Une sélection, ou tout ce qui attend dans un journal ou un mois (6.4)."""

    ids = serializers.ListField(
        child=serializers.UUIDField(), max_length=entries.MAX_BATCH, required=False
    )
    journal_id = serializers.UUIDField(required=False, allow_null=True)
    start = serializers.DateField(required=False, allow_null=True)
    end = serializers.DateField(required=False, allow_null=True)

    def validate(self, data):
        if not data.get("ids") and not (data.get("start") and data.get("end")):
            raise serializers.ValidationError("Choisissez des écritures ou une période.")
        return data


class EntryBatchRow(serializers.Serializer):
    id = serializers.UUIDField()
    reference = serializers.CharField()
    message = serializers.CharField(allow_blank=True, help_text="Vide : validée")


@headers
class EntryBatchView(EntriesView):
    required = {"POST": VALIDATE}
    strong = True

    @extend_schema(
        operation_id="accounting_entries_batch",
        request=EntryBatchInput,
        responses=EntryBatchRow(many=True),
    )
    def post(self, request):
        found = ledgers.required(self.establishment_id)
        data = valid(EntryBatchInput, request)
        # Seules les écritures que la personne peut lire et valider partout sont prises.
        sites = self.sites(VIEW, found.legal_entity_id) & self.sites(
            VALIDATE, found.legal_entity_id
        )
        rows = reports.visible(found, sites)
        if data.get("ids"):
            rows = rows.filter(pk__in=data["ids"])
        else:
            rows = rows.filter(entry_date__range=(data["start"], data["end"]))
            if data.get("journal_id"):
                rows = rows.filter(journal_id=data["journal_id"])
        report = entries.validate_many(found.pk, rows, limit=self.ceiling)
        return Response(EntryBatchRow(report, many=True).data)


@headers
class EntryCorrectView(EntriesView):
    """Répond l'écriture exacte, ou l'originale annulée."""

    required = {"POST": CORRECT}
    strong = True

    @extend_schema(request=EntryCorrectInput, responses=EntrySerializer)
    def post(self, request, pk):
        row = self.entry(pk)
        data = valid(EntryCorrectInput, request)
        exact, sites = None, set()
        if data.get("exact"):
            exact = self.content(dict(data["exact"]))
            sites = {line["establishment_id"] for line in exact["lines"]}
        _, replacement = entries.correct(
            row.ledger_id,
            pk,
            expected_version=data["version"],
            reason=data["reason"],
            exact=exact,
            entry_date=data.get("entry_date"),
            limit=self.cap,
            reserved=self.reserved(sites),
        )
        return self.shown(replacement.pk if replacement else pk)


# Justificatifs.


class EntryFileInput(serializers.Serializer):
    name = serializers.CharField(max_length=100)
    file = serializers.FileField()


@headers
class EntryFileListView(EntriesView):
    required = {"POST": EDIT}
    parser_classes = [MultiPartParser]

    @extend_schema(
        request={"multipart/form-data": EntryFileInput}, responses={201: EntrySerializer}
    )
    def post(self, request, pk):
        row = self.entry(pk)
        data = valid(EntryFileInput, request)
        content = data["file"].read(uploads.MAX_BYTES + 1)
        entries.attach(row.ledger_id, pk, name=data["name"], content=content)
        return self.shown(pk, 201)


@headers
class EntryFileView(EntriesView):
    required = {"GET": VIEW, "DELETE": EDIT}

    def row(self, pk) -> EntryFile:
        row = EntryFile.objects.select_related("file").get(pk=pk)
        self.entry(row.entry_id)
        return row

    @extend_schema(responses={(200, "application/pdf"): OpenApiTypes.BINARY})
    def get(self, request, pk):
        stored = self.row(pk).file
        response = HttpResponse(files.read(stored), content_type=stored.content_type)
        # Téléchargé, jamais ouvert dans la page : le fichier vient de l'extérieur.
        name = f"{pk}{uploads.EXTENSIONS[stored.content_type]}"
        response["Content-Disposition"] = f'attachment; filename="{name}"'
        response["X-Content-Type-Options"] = "nosniff"
        return response

    @extend_schema(responses=EntrySerializer)
    def delete(self, request, pk):
        self.row(pk)
        found = ledgers.required(self.establishment_id)
        return self.shown(entries.detach(found.pk, pk).pk)


# Tiers.


class ThirdPartySerializer(serializers.Serializer):
    id = serializers.UUIDField()
    kind = serializers.ChoiceField(choices=ThirdParty.Kind.choices)
    code = serializers.CharField()
    name = serializers.CharField()
    account_id = serializers.UUIDField()
    account_number = serializers.CharField(source="account.number")
    account_label = serializers.CharField(source="account.label")
    status = serializers.ChoiceField(choices=ThirdParty.Status.choices)
    version = serializers.IntegerField()


class ThirdPartyPage(serializers.Serializer):
    count = serializers.IntegerField()
    next = serializers.CharField(allow_null=True)
    previous = serializers.CharField(allow_null=True)
    results = ThirdPartySerializer(many=True)


class ThirdPartyInput(serializers.Serializer):
    kind = serializers.ChoiceField(choices=ThirdParty.Kind.choices)
    account_id = serializers.UUIDField()
    code = serializers.CharField(max_length=20)
    name = serializers.CharField(max_length=200)


class ThirdPartyEdit(VersionInput):
    kind = serializers.ChoiceField(choices=ThirdParty.Kind.choices, required=False)
    name = serializers.CharField(max_length=200, required=False)
    status = serializers.ChoiceField(choices=ThirdParty.Status.choices, required=False)


class ThirdPartyFilters(serializers.Serializer):
    account = serializers.UUIDField(required=False)
    status = serializers.ChoiceField(choices=ThirdParty.Status.choices, required=False)
    search = serializers.CharField(required=False, allow_blank=True)


class ThirdPartiesView(AccountingView):
    def found(self, pk, status=200):
        row = ThirdParty.objects.select_related("account").get(pk=pk)
        return Response(ThirdPartySerializer(row).data, status=status)


@headers
class ThirdPartyListView(ThirdPartiesView):
    required = {"GET": "third_party.view", "POST": "third_party.manage"}

    @extend_schema(
        parameters=[
            ThirdPartyFilters,
            OpenApiParameter("page", int),
            OpenApiParameter("page_size", int),
        ],
        responses=ThirdPartyPage,
    )
    def get(self, request):
        serializer = ThirdPartyFilters(data=request.query_params)
        serializer.is_valid(raise_exception=True)
        asked = serializer.validated_data
        rows = ThirdParty.objects.filter(ledger=ledgers.of(self.establishment_id))
        if "account" in asked:
            rows = rows.filter(account_id=asked["account"])
        if "status" in asked:
            rows = rows.filter(status=asked["status"])
        if text := asked.get("search", "").strip():
            rows = rows.filter(Q(name__icontains=text) | Q(code__istartswith=text))
        pagination = DefaultPagination()
        page = pagination.paginate_queryset(
            rows.select_related("account").order_by("name", "code", "pk"), request
        )
        return pagination.get_paginated_response(ThirdPartySerializer(page, many=True).data)

    @extend_schema(request=ThirdPartyInput, responses={201: ThirdPartySerializer})
    def post(self, request):
        data = valid(ThirdPartyInput, request)
        return self.found(third_parties.create(self.ledger().pk, **data).pk, 201)


@headers
class ThirdPartyView(ThirdPartiesView):
    required = {"PATCH": "third_party.manage"}

    @extend_schema(request=ThirdPartyEdit, responses=ThirdPartySerializer)
    def patch(self, request, pk):
        ledger = self.owned(ThirdParty, pk)
        data = valid(ThirdPartyEdit, request)
        third_parties.update(ledger.pk, pk, expected_version=data.pop("version"), **data)
        return self.found(pk)
