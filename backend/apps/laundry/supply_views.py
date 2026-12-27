"""Programmes, uniformes, rachats et rapport : /api/v1/laundry/… (E191, E192, E197, 6.5)."""

import json

from django.http import HttpResponse
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import serializers
from rest_framework.response import Response

from apps.core.services import files, images

from .models import Cause, DoseBasis, ListStatus, Program, UniformIssue
from .services import programs, reports, restock, stock, uniforms
from .views import (
    CONFIG,
    MOVE,
    PIECES,
    VIEW,
    LaundryView,
    LinenArchivedFilter,
    LinenArchiveInput,
    asked,
    headers,
    names,
    valid,
)


def plain(value) -> str:
    return f"{value.normalize():f}"


# Stock et Achats.


class LinenStockPlaceSerializer(serializers.Serializer):
    warehouse_id = serializers.UUIDField()
    name = serializers.CharField()
    quantity = serializers.CharField()


class LinenStockItemSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    name = serializers.CharField()
    unit = serializers.CharField()
    units = serializers.ListField(
        child=serializers.CharField(), help_text="Unités dans lesquelles une dose peut s'écrire"
    )
    places = LinenStockPlaceSerializer(many=True, help_text="Dépôts où il en reste")


class LinenDepartmentSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    name = serializers.CharField()


class LinenSupplySerializer(serializers.Serializer):
    stock = serializers.BooleanField(help_text="Le module Stock est actif")
    items = LinenStockItemSerializer(many=True)
    departments = LinenDepartmentSerializer(
        many=True, help_text="Services qui demandent un achat ; vide sans le module Achats"
    )


@headers
class SupplyView(LaundryView):
    required = {"GET": VIEW}

    @extend_schema(responses=LinenSupplySerializer)
    def get(self, request):
        here = self.establishment_id
        found = {
            "stock": stock.active(here),
            "items": stock.choices(here),
            "departments": restock.departments(here),
        }
        return Response(LinenSupplySerializer(found).data)


class LinenPurchaseLine(serializers.Serializer):
    linen_type_id = serializers.UUIDField()
    quantity = serializers.IntegerField(min_value=1, max_value=PIECES)


class LinenPurchaseInput(serializers.Serializer):
    operation_id = serializers.UUIDField()
    department_id = serializers.UUIDField()
    needed_on = serializers.DateField()
    lines = LinenPurchaseLine(many=True, max_length=50)


class LinenPurchaseSerializer(serializers.Serializer):
    number = serializers.CharField()


@headers
class PurchaseView(LaundryView):
    """Linge à racheter : la demande suit le circuit des Achats."""

    required = {"POST": MOVE}

    @extend_schema(request=LinenPurchaseInput, responses={201: LinenPurchaseSerializer})
    def post(self, request):
        number = restock.ask(self.establishment_id, **valid(LinenPurchaseInput, request))
        return Response(LinenPurchaseSerializer({"number": number}).data, status=201)


# Programmes.


class LaundryProgramProductSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    item_id = serializers.UUIDField(allow_null=True, help_text="Vide : hors du stock")
    name = serializers.CharField()
    unit = serializers.ChoiceField(choices=stock.UNITS)
    dose = serializers.CharField()


class LaundryProgramSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    name = serializers.CharField()
    basis = serializers.ChoiceField(choices=DoseBasis.choices)
    products = LaundryProgramProductSerializer(many=True)
    status = serializers.ChoiceField(choices=ListStatus.choices)
    version = serializers.IntegerField()


class LaundryProgramProductInput(serializers.Serializer):
    item_id = serializers.UUIDField(required=False, allow_null=True)
    name = serializers.CharField(max_length=100, required=False, allow_blank=True)
    unit = serializers.ChoiceField(choices=stock.UNITS)
    dose = serializers.DecimalField(max_digits=12, decimal_places=4)

    def validate_dose(self, value):
        if value <= 0:
            raise serializers.ValidationError("Une dose est supérieure à zéro.")
        return value


class LaundryProgramInput(serializers.Serializer):
    name = serializers.CharField(max_length=60)
    basis = serializers.ChoiceField(choices=DoseBasis.choices)
    products = LaundryProgramProductInput(many=True, max_length=20)


class LaundryProgramEdit(LaundryProgramInput):
    version = serializers.IntegerField()


class ProgramView(LaundryView):
    def show(self, rows) -> list:
        found = [
            {
                "id": row.pk,
                "name": row.name,
                "basis": row.basis,
                "products": [
                    {
                        "id": p.pk,
                        "item_id": p.item_ref,
                        "name": p.name,
                        "unit": p.unit,
                        "dose": plain(p.dose),
                    }
                    for p in row.products.order_by("position")
                ],
                "status": row.status,
                "version": row.version,
            }
            for row in rows
        ]
        return LaundryProgramSerializer(found, many=True).data


@headers
class ProgramListView(ProgramView):
    required = {"GET": VIEW, "POST": CONFIG}

    @extend_schema(parameters=[LinenArchivedFilter], responses=LaundryProgramSerializer(many=True))
    def get(self, request):
        rows = Program.objects.filter(establishment_id=self.establishment_id).order_by("name")
        if not asked(LinenArchivedFilter, request)["archived"]:
            rows = rows.filter(status=ListStatus.ACTIVE)
        return Response(self.show(rows))

    @extend_schema(request=LaundryProgramInput, responses={201: LaundryProgramSerializer})
    def post(self, request):
        row = programs.create(self.establishment_id, **valid(LaundryProgramInput, request))
        return Response(self.show([row])[0], status=201)


@headers
class ProgramDetailView(ProgramView):
    required = {"PUT": CONFIG}

    @extend_schema(request=LaundryProgramEdit, responses=LaundryProgramSerializer)
    def put(self, request, pk):
        self.here(Program, pk)
        data = valid(LaundryProgramEdit, request)
        row = programs.update(pk, expected_version=data.pop("version"), **data)
        return Response(self.show([row])[0])


@headers
class ProgramArchiveView(ProgramView):
    required = {"POST": CONFIG}

    @extend_schema(request=LinenArchiveInput, responses=LaundryProgramSerializer)
    def post(self, request, pk):
        self.here(Program, pk)
        data = valid(LinenArchiveInput, request)
        row = programs.set_archived(pk, expected_version=data["version"], archived=data["archived"])
        return Response(self.show([row])[0])


# Uniformes.


class UniformIssueSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    linen = serializers.CharField()
    person = serializers.CharField()
    has_account = serializers.BooleanField()
    left = serializers.BooleanField(help_text="Son compte n'est plus actif")
    place = serializers.CharField()
    quantity = serializers.IntegerField()
    returned = serializers.IntegerField()
    lost = serializers.IntegerField()
    held = serializers.IntegerField(help_text="Encore chez la personne")
    note = serializers.CharField()
    signed = serializers.BooleanField(help_text="Signé à l'écran ; sinon, sur papier")
    issued_at = serializers.DateTimeField()
    issued_by = serializers.CharField(allow_null=True)
    returned_at = serializers.DateTimeField(allow_null=True)


class UniformFilter(serializers.Serializer):
    everything = serializers.BooleanField(
        required=False, default=False, help_text="Aussi les uniformes entièrement rendus"
    )
    search = serializers.CharField(max_length=100, required=False, allow_blank=True)


class UniformIssueInput(serializers.Serializer):
    gesture_id = serializers.UUIDField()
    linen_type_id = serializers.UUIDField()
    from_place_id = serializers.UUIDField()
    place_id = serializers.UUIDField(help_text="Lieu de linge en service où il reste compté")
    quantity = serializers.IntegerField(min_value=1, max_value=1000)
    member_id = serializers.UUIDField(required=False, allow_null=True)
    person_name = serializers.CharField(
        max_length=150, required=False, allow_blank=True, help_text="Sans compte dans Nodinno"
    )
    note = serializers.CharField(max_length=200, required=False, allow_blank=True)
    on_paper = serializers.BooleanField(required=False, default=False)


class UniformIssueForm(serializers.Serializer):
    data = serializers.CharField(help_text="La remise, en JSON : voir UniformIssueInput")
    signature = serializers.ImageField(required=False)

    def validate_data(self, value):
        try:
            found = UniformIssueInput(data=json.loads(value))
        except ValueError:
            raise serializers.ValidationError("Contenu illisible.") from None
        found.is_valid(raise_exception=True)
        return dict(found.validated_data)


class UniformPersonSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    name = serializers.CharField()


class UniformView(LaundryView):
    def rows(self):
        return UniformIssue.objects.filter(establishment_id=self.establishment_id).select_related(
            "linen_type", "place", "member"
        )

    def show(self, rows) -> list:
        people = names(row.issued_by_id for row in rows)
        found = [
            {
                "id": row.pk,
                "linen": str(row.linen_type),
                "person": row.person_name,
                "has_account": row.member_id is not None,
                "left": row.member is not None and row.member.status != "active",
                "place": row.place.name,
                "quantity": row.quantity,
                "returned": row.returned,
                "lost": row.lost,
                "held": row.held,
                "note": row.note,
                "signed": row.signature_id is not None,
                "issued_at": row.issued_at,
                "issued_by": people.get(row.issued_by_id),
                "returned_at": row.returned_at,
            }
            for row in rows
        ]
        return UniformIssueSerializer(found, many=True).data

    def shown(self, pk, status=200):
        return Response(self.show(list(self.rows().filter(pk=pk)))[0], status=status)


@headers
class UniformListView(UniformView):
    required = {"GET": MOVE, "POST": MOVE}

    @extend_schema(
        parameters=[UniformFilter, OpenApiParameter("page", int)],
        responses=UniformIssueSerializer(many=True),
    )
    def get(self, request):
        data, rows = asked(UniformFilter, request), self.rows()
        if not data["everything"]:
            rows = uniforms.outstanding(rows)
        if data.get("search"):
            rows = rows.filter(person_name__icontains=data["search"].strip())
        return self.paged(request, rows.order_by("person_name", "-issued_at", "pk"), self.show)

    @extend_schema(
        request={"multipart/form-data": UniformIssueForm}, responses={201: UniformIssueSerializer}
    )
    def post(self, request):
        data = valid(UniformIssueForm, request)
        drawn = data.get("signature")
        row = uniforms.issue(
            self.establishment_id,
            **data["data"],
            signature=drawn.read(images.MAX_BYTES + 1) if drawn else None,
        )
        return self.shown(row.pk, 201)


@headers
class UniformPeopleView(LaundryView):
    required = {"GET": MOVE}

    @extend_schema(responses=UniformPersonSerializer(many=True))
    def get(self, request):
        rows = [
            {"id": m.pk, "name": uniforms.name_of(m)} for m in uniforms.staff(self.establishment_id)
        ]
        return Response(UniformPersonSerializer(rows, many=True).data)


class UniformReturnInput(serializers.Serializer):
    gesture_id = serializers.UUIDField()
    quantity = serializers.IntegerField(min_value=1, max_value=1000)
    to_place_id = serializers.UUIDField()


class UniformSwapInput(serializers.Serializer):
    gesture_id = serializers.UUIDField()
    quantity = serializers.IntegerField(min_value=1, max_value=1000)
    dirty_place_id = serializers.UUIDField()
    clean_place_id = serializers.UUIDField()


class UniformLostInput(serializers.Serializer):
    gesture_id = serializers.UUIDField()
    quantity = serializers.IntegerField(min_value=1, max_value=1000)
    cause = serializers.ChoiceField(choices=Cause.choices)
    reason = serializers.CharField(max_length=200)


@headers
class UniformReturnView(UniformView):
    required = {"POST": MOVE}

    @extend_schema(request=UniformReturnInput, responses=UniformIssueSerializer)
    def post(self, request, pk):
        self.here(UniformIssue, pk)
        uniforms.give_back(pk, **valid(UniformReturnInput, request))
        return self.shown(pk)


@headers
class UniformSwapView(UniformView):
    required = {"POST": MOVE}

    @extend_schema(request=UniformSwapInput, responses=UniformIssueSerializer)
    def post(self, request, pk):
        self.here(UniformIssue, pk)
        uniforms.swap(pk, **valid(UniformSwapInput, request))
        return self.shown(pk)


@headers
class UniformLostView(UniformView):
    required = {"POST": MOVE}

    @extend_schema(request=UniformLostInput, responses=UniformIssueSerializer)
    def post(self, request, pk):
        self.here(UniformIssue, pk)
        uniforms.lose(pk, **valid(UniformLostInput, request))
        return self.shown(pk)


@headers
class UniformSignatureView(LaundryView):
    required = {"GET": MOVE}

    @extend_schema(responses={(200, "image/jpeg"): OpenApiTypes.BINARY})
    def get(self, request, pk):
        row = self.here(UniformIssue, pk)
        if row.signature is None:
            return Response(status=404)
        response = HttpResponse(files.read(row.signature), content_type=row.signature.content_type)
        response["Content-Disposition"] = f'inline; filename="{row.pk}.jpg"'
        response["X-Content-Type-Options"] = "nosniff"
        return response


# Rapport.


class LaundryReportFilter(serializers.Serializer):
    start = serializers.DateField()
    end = serializers.DateField()


class LaundryReportProductSerializer(serializers.Serializer):
    name = serializers.CharField()
    unit = serializers.CharField()
    planned = serializers.CharField(help_text="Selon les doses")
    used = serializers.CharField(help_text="Vraiment versé")
    gap_percent = serializers.CharField(allow_null=True)
    per_kilo = serializers.CharField(allow_null=True, help_text="Vide : un lot n'a pas été pesé")
    cost = serializers.CharField(allow_null=True, help_text="Vide : inconnu")


class LaundryReportProgramSerializer(serializers.Serializer):
    name = serializers.CharField()
    batches = serializers.IntegerField()
    cycles = serializers.IntegerField(allow_null=True)
    weight = serializers.CharField(allow_null=True)
    products = LaundryReportProductSerializer(many=True)


class LaundryReportCauseSerializer(serializers.Serializer):
    cause = serializers.ChoiceField(choices=Cause.choices)
    quantity = serializers.IntegerField()


class LaundryReportLinenSerializer(serializers.Serializer):
    name = serializers.CharField()
    entered = serializers.IntegerField()
    left = LaundryReportCauseSerializer(many=True)
    gap = serializers.IntegerField(help_text="Écarts d'inventaire")
    cost = serializers.CharField(allow_null=True, help_text="Sorties et manquants ; vide : inconnu")
    washed = serializers.IntegerField(help_text="Pièces revenues de lavage")
    total = serializers.IntegerField(help_text="En circulation aujourd'hui")
    worn = serializers.IntegerField(
        allow_null=True, help_text="À remplacer pour usure, selon la durée de vie prévue"
    )


class LaundryReportSerializer(serializers.Serializer):
    currency = serializers.CharField()
    programs = LaundryReportProgramSerializer(many=True)
    without_program = serializers.IntegerField(help_text="Lots de l'hôtel clos sans produit")
    linen = LaundryReportLinenSerializer(many=True)


@headers
class ReportView(LaundryView):
    required = {"GET": VIEW}

    @extend_schema(parameters=[LaundryReportFilter], responses=LaundryReportSerializer)
    def get(self, request):
        data = reports.of(self.establishment_id, **asked(LaundryReportFilter, request))
        for program in data["programs"]:
            program["weight"] = None if program["weight"] is None else plain(program["weight"])
            for row in program["products"]:
                for key in ("planned", "used", "gap_percent", "per_kilo"):
                    row[key] = None if row[key] is None else plain(row[key])
        return Response(LaundryReportSerializer(data).data)
