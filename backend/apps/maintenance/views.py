"""Lieux, familles, équipes et équipements : /api/v1/maintenance/… (spécifications, section 14)."""

from django.http import HttpResponse
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema, extend_schema_field
from rest_framework import serializers
from rest_framework.parsers import MultiPartParser
from rest_framework.response import Response

from apps.core.models import User
from apps.core.pagination import DefaultPagination
from apps.core.services import files, uploads
from apps.core.tenant import ESTABLISHMENT_HEADER, HEADER, TenantAPIView
from apps.socle.services import money

from .models import Equipment, Family, ListStatus, Location, Team
from .services import common, contracts, equipment, lists, locations

headers = extend_schema(
    parameters=[
        OpenApiParameter(HEADER, str, OpenApiParameter.HEADER, required=True),
        OpenApiParameter(ESTABLISHMENT_HEADER, str, OpenApiParameter.HEADER, required=True),
    ]
)
VIEW, EDIT, CONFIG = "equipment.view", "equipment.edit", "maintenance_config.manage"


def valid(serializer_class, request) -> dict:
    serializer = serializer_class(data=request.data)
    serializer.is_valid(raise_exception=True)
    return dict(serializer.validated_data)


def asked(serializer_class, request) -> dict:
    serializer = serializer_class(data=request.query_params)
    serializer.is_valid(raise_exception=True)
    return dict(serializer.validated_data)


def names(user_ids) -> dict:
    return {
        user.pk: f"{user.first_name} {user.last_name}".strip()
        for user in User.objects.filter(pk__in=set(user_ids) - {None})
    }


def sent(stored):
    """Fichier rattaché à un objet, lu avec le droit de cet objet ; 204 : rien à montrer."""
    if stored is None:
        return Response(status=204)
    response = HttpResponse(files.read(stored), content_type=stored.content_type)
    response["X-Content-Type-Options"] = "nosniff"
    response["Content-Disposition"] = f'inline; filename="{stored.pk}"'
    return response


class MaintenanceVersionInput(serializers.Serializer):
    version = serializers.IntegerField()


class MaintenanceFileInput(serializers.Serializer):
    file = serializers.FileField()

    @staticmethod
    def content(request) -> bytes:
        return valid(MaintenanceFileInput, request)["file"].read(uploads.MAX_BYTES + 1)


class MaintenanceView(TenantAPIView):
    module = "maintenance"

    def here(self, model, pk):
        """Objet de cet établissement ; ailleurs, 404."""
        return model.objects.get(pk=pk, establishment_id=self.establishment_id)

    def paged(self, request, rows, show):
        paginator = DefaultPagination()
        page = paginator.paginate_queryset(rows, request, view=self)
        return paginator.get_paginated_response(show(page))

    def paths(self) -> dict:
        return locations.paths(self.establishment_id)


# Lieux.


class LocationSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    parent_id = serializers.UUIDField(allow_null=True)
    kind = serializers.ChoiceField(choices=Location.Kind.choices)
    name = serializers.CharField()
    path = serializers.CharField()
    depth = serializers.IntegerField()
    from_pms = serializers.BooleanField(help_text="Tenu par l'hébergement : non modifiable ici")
    equipment = serializers.IntegerField(help_text="Équipements présents à cet endroit même")
    status = serializers.ChoiceField(choices=ListStatus.choices)
    version = serializers.IntegerField()


class LocationInput(serializers.Serializer):
    name = serializers.CharField(max_length=80)
    kind = serializers.ChoiceField(choices=Location.Kind.choices)
    parent_id = serializers.UUIDField(required=False, allow_null=True)


class LocationEdit(LocationInput, MaintenanceVersionInput):
    pass


class LocationArchiveInput(MaintenanceVersionInput):
    move_to = serializers.UUIDField(
        required=False, allow_null=True, help_text="Où va ce que le lieu contient"
    )


class ArchivedFilter(serializers.Serializer):
    archived = serializers.BooleanField(required=False, default=False)


def location_rows(establishment_id, *, archived=False) -> list[dict]:
    rows = locations.of_place(establishment_id)
    if not archived:
        rows = rows.filter(status=ListStatus.ACTIVE)
    counts = {}
    for place in (
        equipment.of_place(establishment_id)
        .exclude(status=Equipment.Status.OUT)
        .values_list("location_id", flat=True)
    ):
        counts[place] = counts.get(place, 0) + 1
    return [
        {
            "id": row.pk,
            "parent_id": row.parent_id,
            "kind": row.kind,
            "name": row.name,
            "path": path,
            "depth": depth,
            "from_pms": bool(row.source_module),
            "equipment": counts.get(row.pk, 0),
            "status": row.status,
            "version": row.version,
        }
        for row, depth, path in locations.tree(list(rows))
    ]


class TreeView(MaintenanceView):
    """Toute écriture rend l'arbre : un geste peut déplacer plusieurs lieux."""

    def shown(self, status=200):
        rows = location_rows(self.establishment_id, archived=True)
        return Response(LocationSerializer(rows, many=True).data, status=status)


@headers
class LocationListView(TreeView):
    required = {"GET": VIEW, "POST": EDIT}

    @extend_schema(parameters=[ArchivedFilter], responses=LocationSerializer(many=True))
    def get(self, request):
        rows = location_rows(self.establishment_id, **asked(ArchivedFilter, request))
        return Response(LocationSerializer(rows, many=True).data)

    @extend_schema(request=LocationInput, responses={201: LocationSerializer(many=True)})
    def post(self, request):
        locations.create(self.establishment_id, **valid(LocationInput, request))
        return self.shown(201)


@headers
class LocationView(TreeView):
    required = {"PUT": EDIT, "DELETE": EDIT}

    @extend_schema(request=LocationEdit, responses=LocationSerializer(many=True))
    def put(self, request, pk):
        self.here(Location, pk)
        data = valid(LocationEdit, request)
        locations.update(pk, expected_version=data.pop("version"), **data)
        return self.shown()

    @extend_schema(responses={204: None})
    def delete(self, request, pk):
        self.here(Location, pk)
        locations.remove(pk)
        return Response(status=204)


@headers
class LocationArchiveView(TreeView):
    required = {"POST": EDIT}

    @extend_schema(request=LocationArchiveInput, responses=LocationSerializer(many=True))
    def post(self, request, pk):
        self.here(Location, pk)
        data = valid(LocationArchiveInput, request)
        locations.archive(pk, expected_version=data["version"], move_to=data.get("move_to"))
        return self.shown()


@headers
class LocationReactivateView(TreeView):
    required = {"POST": EDIT}

    @extend_schema(request=MaintenanceVersionInput, responses=LocationSerializer(many=True))
    def post(self, request, pk):
        self.here(Location, pk)
        locations.reactivate(
            pk, expected_version=valid(MaintenanceVersionInput, request)["version"]
        )
        return self.shown()


@headers
class LocationRoomsView(TreeView):
    """Reprend les chambres de l'hébergement, par exemple activé après la maintenance."""

    required = {"POST": EDIT}

    @extend_schema(request=None, responses=LocationSerializer(many=True))
    def post(self, request):
        locations.follow_rooms(self.establishment_id)
        return self.shown()


# Familles et équipes.


class MaintenanceFamilySerializer(serializers.ModelSerializer):
    class Meta:
        model = Family
        fields = ["id", "name", "status", "version"]


class MaintenanceFamilyInput(serializers.Serializer):
    name = serializers.CharField(max_length=60)


class MaintenanceFamilyEdit(MaintenanceFamilyInput, MaintenanceVersionInput):
    archived = serializers.BooleanField(required=False, default=False)


@headers
class FamilyListView(MaintenanceView):
    required = {"GET": CONFIG, "POST": CONFIG}

    @extend_schema(
        operation_id="maintenance_families_list",
        responses=MaintenanceFamilySerializer(many=True),
    )
    def get(self, request):
        rows = Family.objects.filter(establishment_id=self.establishment_id)
        return Response(
            MaintenanceFamilySerializer(rows.order_by("status", "name"), many=True).data
        )

    @extend_schema(request=MaintenanceFamilyInput, responses={201: MaintenanceFamilySerializer})
    def post(self, request):
        row = lists.save_family(self.establishment_id, **valid(MaintenanceFamilyInput, request))
        return Response(MaintenanceFamilySerializer(row).data, status=201)


@headers
class FamilyView(MaintenanceView):
    required = {"PUT": CONFIG}

    @extend_schema(request=MaintenanceFamilyEdit, responses=MaintenanceFamilySerializer)
    def put(self, request, pk):
        self.here(Family, pk)
        data = valid(MaintenanceFamilyEdit, request)
        row = lists.save_family(
            self.establishment_id, family_id=pk, expected_version=data.pop("version"), **data
        )
        return Response(MaintenanceFamilySerializer(row).data)


class MaintenancePersonSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    name = serializers.CharField()


class MaintenanceTeamSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    name = serializers.CharField()
    members = MaintenancePersonSerializer(many=True)
    status = serializers.ChoiceField(choices=ListStatus.choices)
    version = serializers.IntegerField()


class MaintenanceTeamInput(serializers.Serializer):
    name = serializers.CharField(max_length=60)
    user_ids = serializers.ListField(child=serializers.UUIDField(), max_length=100)


class MaintenanceTeamEdit(MaintenanceTeamInput, MaintenanceVersionInput):
    archived = serializers.BooleanField(required=False, default=False)


class MaintenanceTeamsSerializer(serializers.Serializer):
    teams = MaintenanceTeamSerializer(many=True)
    technicians = MaintenancePersonSerializer(many=True)


def technicians(establishment_id) -> list[dict]:
    return [
        {"id": m.user_id, "name": f"{m.user.first_name} {m.user.last_name}".strip()}
        for m in lists.technicians(establishment_id)
    ]


def team_rows(rows) -> list[dict]:
    rows = list(rows.order_by("status", "name").prefetch_related("members"))
    known = names(m.user_id for row in rows for m in row.members.all())
    return [
        {
            "id": row.pk,
            "name": row.name,
            "members": [
                {"id": m.user_id, "name": known.get(m.user_id, "")} for m in row.members.all()
            ],
            "status": row.status,
            "version": row.version,
        }
        for row in rows
    ]


class TeamsView(MaintenanceView):
    def shown(self, status=200):
        rows = team_rows(Team.objects.filter(establishment_id=self.establishment_id))
        body = {"teams": rows, "technicians": technicians(self.establishment_id)}
        return Response(MaintenanceTeamsSerializer(body).data, status=status)


@headers
class TeamListView(TeamsView):
    required = {"GET": CONFIG, "POST": CONFIG}

    @extend_schema(responses=MaintenanceTeamsSerializer)
    def get(self, request):
        return self.shown()

    @extend_schema(request=MaintenanceTeamInput, responses={201: MaintenanceTeamsSerializer})
    def post(self, request):
        lists.save_team(self.establishment_id, **valid(MaintenanceTeamInput, request))
        return self.shown(201)


@headers
class TeamView(TeamsView):
    required = {"PUT": CONFIG}

    @extend_schema(request=MaintenanceTeamEdit, responses=MaintenanceTeamsSerializer)
    def put(self, request, pk):
        self.here(Team, pk)
        data = valid(MaintenanceTeamEdit, request)
        lists.save_team(
            self.establishment_id, team_id=pk, expected_version=data.pop("version"), **data
        )
        return self.shown()


# Ce que les formulaires proposent.


class PlaceChoiceSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    path = serializers.CharField()
    kind = serializers.ChoiceField(choices=Location.Kind.choices)


class EquipmentChoiceSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    code = serializers.CharField()
    name = serializers.CharField()
    location_id = serializers.UUIDField()
    family_id = serializers.UUIDField()


class MaintenanceOptionsSerializer(serializers.Serializer):
    locations = PlaceChoiceSerializer(many=True)
    families = MaintenancePersonSerializer(many=True)
    equipment = EquipmentChoiceSerializer(many=True)


def options(establishment_id) -> dict:
    families = Family.objects.filter(establishment_id=establishment_id, status=ListStatus.ACTIVE)
    return {
        "locations": location_rows(establishment_id),
        "families": families.order_by("name"),
        "equipment": equipment.of_place(establishment_id)
        .exclude(status=Equipment.Status.OUT)
        .order_by("name", "code"),
    }


@headers
class ReportOptionsView(MaintenanceView):
    """Lieux, types de problème et équipements, pour qui signale une panne."""

    required = {"GET": "maintenance_request.create"}

    @extend_schema(responses=MaintenanceOptionsSerializer)
    def get(self, request):
        return Response(MaintenanceOptionsSerializer(options(self.establishment_id)).data)


@headers
class OrderOptionsView(ReportOptionsView):
    """Les mêmes, pour qui crée un ordre."""

    required = {"GET": "work_order.create"}


class AssetChoiceSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    code = serializers.CharField()
    label = serializers.CharField()


class EquipmentOptionsSerializer(MaintenanceOptionsSerializer):
    suppliers = MaintenancePersonSerializer(many=True)
    assets = AssetChoiceSerializer(many=True)


@headers
class EquipmentOptionsView(MaintenanceView):
    required = {"GET": EDIT}

    @extend_schema(responses=EquipmentOptionsSerializer)
    def get(self, request):
        body = {
            **options(self.establishment_id),
            "suppliers": equipment.suppliers(self.establishment_id),
            "assets": equipment.assets(self.establishment_id),
        }
        return Response(EquipmentOptionsSerializer(body).data)


# Équipements.


class EquipmentRowSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    code = serializers.CharField()
    name = serializers.CharField()
    family_id = serializers.UUIDField()
    family = serializers.CharField(source="family.name")
    location_id = serializers.UUIDField()
    location = serializers.SerializerMethodField(help_text="Chemin complet du lieu")
    criticality = serializers.ChoiceField(choices=Equipment.Criticality.choices)
    status = serializers.ChoiceField(choices=Equipment.Status.choices)
    warranty_until = serializers.DateField(allow_null=True)
    under_warranty = serializers.SerializerMethodField()
    version = serializers.IntegerField()

    def get_location(self, row) -> str:
        return self.context["paths"].get(row.location_id, "")

    def get_under_warranty(self, row) -> bool:
        return equipment.under_warranty(row, self.context["today"])


class ContainedSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    code = serializers.CharField()
    name = serializers.CharField()


class EquipmentContractSerializer(serializers.Serializer):
    """Qui appeler, et sous quel délai ; le montant reste avec le contrat."""

    id = serializers.UUIDField()
    name = serializers.CharField()
    supplier_name = serializers.CharField()
    contact = serializers.CharField()
    response_hours = serializers.IntegerField(allow_null=True)
    ends_on = serializers.DateField(allow_null=True)


class EquipmentSerializer(EquipmentRowSerializer):
    parent = ContainedSerializer(allow_null=True)
    parts = ContainedSerializer(many=True)
    brand = serializers.CharField()
    model = serializers.CharField()
    serial_number = serializers.CharField()
    has_photo = serializers.SerializerMethodField()
    has_manual = serializers.SerializerMethodField()
    purchased_on = serializers.DateField(allow_null=True)
    purchase_value = serializers.SerializerMethodField(
        help_text="Devise de l'établissement ; vide sans le droit de modifier la fiche"
    )
    in_service_on = serializers.DateField(allow_null=True)
    warranty_from = serializers.DateField(allow_null=True)
    warranty_scope = serializers.CharField()
    warranty_contact = serializers.CharField()
    meter_unit = serializers.ChoiceField(choices=Equipment.Meter.choices, allow_blank=True)
    meter_value = serializers.DecimalField(max_digits=14, decimal_places=2, allow_null=True)
    supplier_id = serializers.UUIDField(source="supplier_ref", allow_null=True)
    supplier_name = serializers.CharField()
    asset_id = serializers.UUIDField(source="asset_ref", allow_null=True)
    asset_code = serializers.CharField()
    note = serializers.CharField()
    contracts = serializers.SerializerMethodField(help_text="Contrats en cours qui le couvrent")

    def get_purchase_value(self, row) -> str | None:
        if row.purchase_value is None or not self.context["edits"]:
            return None
        return str(money.quantize(row.purchase_value, row.establishment.main_currency))

    @extend_schema_field(EquipmentContractSerializer(many=True))
    def get_contracts(self, row):
        return EquipmentContractSerializer(contracts.covering(row), many=True).data

    def get_has_photo(self, row) -> bool:
        return row.photo_id is not None

    def get_has_manual(self, row) -> bool:
        return row.manual_id is not None


class EquipmentPage(serializers.Serializer):
    count = serializers.IntegerField()
    next = serializers.CharField(allow_null=True)
    previous = serializers.CharField(allow_null=True)
    results = EquipmentRowSerializer(many=True)


class EquipmentFilters(serializers.Serializer):
    search = serializers.CharField(required=False, allow_blank=True)
    family = serializers.UUIDField(required=False)
    location = serializers.UUIDField(required=False, help_text="Avec tout ce que le lieu contient")
    status = serializers.ChoiceField(choices=Equipment.Status.choices, required=False)
    warranty = serializers.BooleanField(
        required=False, default=False, help_text="Encore sous garantie"
    )


class EquipmentInput(serializers.Serializer):
    name = serializers.CharField(max_length=120)
    family_id = serializers.UUIDField()
    brand = serializers.CharField(max_length=60, required=False, allow_blank=True)
    model = serializers.CharField(max_length=60, required=False, allow_blank=True)
    serial_number = serializers.CharField(max_length=100, required=False, allow_blank=True)
    purchased_on = serializers.DateField(required=False, allow_null=True)
    purchase_value = serializers.DecimalField(
        max_digits=18, decimal_places=4, min_value=0, required=False, allow_null=True
    )
    in_service_on = serializers.DateField(required=False, allow_null=True)
    warranty_from = serializers.DateField(required=False, allow_null=True)
    warranty_until = serializers.DateField(required=False, allow_null=True)
    warranty_scope = serializers.CharField(max_length=300, required=False, allow_blank=True)
    warranty_contact = serializers.CharField(max_length=200, required=False, allow_blank=True)
    criticality = serializers.ChoiceField(choices=Equipment.Criticality.choices)
    meter_unit = serializers.ChoiceField(
        choices=Equipment.Meter.choices, required=False, allow_blank=True
    )
    supplier_id = serializers.UUIDField(required=False, allow_null=True)
    supplier_name = serializers.CharField(max_length=150, required=False, allow_blank=True)
    asset_id = serializers.UUIDField(required=False, allow_null=True)
    note = serializers.CharField(max_length=500, required=False, allow_blank=True)


class EquipmentPlaceInput(serializers.Serializer):
    """Un lieu, ou un autre équipement qui le contient."""

    location_id = serializers.UUIDField(required=False, allow_null=True)
    parent_id = serializers.UUIDField(required=False, allow_null=True)


class EquipmentCreate(EquipmentInput, EquipmentPlaceInput):
    code = serializers.CharField(
        max_length=40, required=False, allow_blank=True, help_text="Vide : numéro automatique"
    )


class EquipmentEdit(EquipmentInput, MaintenanceVersionInput):
    pass


class EquipmentMoveInput(EquipmentPlaceInput, MaintenanceVersionInput):
    pass


class EquipmentStatusInput(MaintenanceVersionInput):
    status = serializers.ChoiceField(choices=Equipment.Status.choices)
    reason = serializers.CharField(max_length=300, required=False, allow_blank=True)


class ReadingInput(serializers.Serializer):
    value = serializers.DecimalField(max_digits=14, decimal_places=2, min_value=0)
    replaced = serializers.BooleanField(required=False, default=False)
    read_at = serializers.DateTimeField(required=False, allow_null=True)
    note = serializers.CharField(max_length=200, required=False, allow_blank=True)


class EquipmentHistorySerializer(serializers.Serializer):
    kind = serializers.ChoiceField(
        choices=["ordre", "demande", "deplacement", "releve", "remplacement"]
    )
    at = serializers.DateTimeField()
    id = serializers.UUIDField(allow_null=True)
    label = serializers.CharField()
    detail = serializers.CharField()
    status = serializers.CharField()


class EquipmentBase(MaintenanceView):
    def context(self) -> dict:
        return {
            "paths": self.paths(),
            "today": common.today(self.establishment_id),
            "edits": self.rights.has(EDIT, self.establishment_id),
        }

    def shown(self, pk, status=200):
        row = Equipment.objects.select_related("family", "parent", "establishment").get(
            pk=pk, establishment_id=self.establishment_id
        )
        data = EquipmentSerializer(row, context=self.context()).data
        return Response(data, status=status)


@headers
class EquipmentListView(EquipmentBase):
    required = {"GET": VIEW, "POST": EDIT}

    @extend_schema(
        operation_id="maintenance_equipment_list",
        parameters=[EquipmentFilters, OpenApiParameter("page", int)],
        responses=EquipmentPage,
    )
    def get(self, request):
        data = asked(EquipmentFilters, request)
        rows = equipment.search(self.establishment_id, data.pop("search", ""), **data)
        context = self.context()
        return self.paged(
            request,
            rows.select_related("family"),
            lambda page: EquipmentRowSerializer(page, many=True, context=context).data,
        )

    @extend_schema(request=EquipmentCreate, responses={201: EquipmentSerializer})
    def post(self, request):
        row = equipment.create(self.establishment_id, **valid(EquipmentCreate, request))
        return self.shown(row.pk, 201)


@headers
class EquipmentView(EquipmentBase):
    required = {"GET": VIEW, "PUT": EDIT, "DELETE": EDIT}

    @extend_schema(responses=EquipmentSerializer)
    def get(self, request, pk):
        return self.shown(pk)

    @extend_schema(request=EquipmentEdit, responses=EquipmentSerializer)
    def put(self, request, pk):
        self.here(Equipment, pk)
        data = valid(EquipmentEdit, request)
        equipment.update(pk, expected_version=data.pop("version"), **data)
        return self.shown(pk)

    @extend_schema(responses={204: None})
    def delete(self, request, pk):
        self.here(Equipment, pk)
        equipment.remove(pk)
        return Response(status=204)


@headers
class EquipmentMoveView(EquipmentBase):
    required = {"POST": EDIT}

    @extend_schema(request=EquipmentMoveInput, responses=EquipmentSerializer)
    def post(self, request, pk):
        self.here(Equipment, pk)
        data = valid(EquipmentMoveInput, request)
        equipment.move(pk, expected_version=data.pop("version"), **data)
        return self.shown(pk)


@headers
class EquipmentStatusView(EquipmentBase):
    required = {"POST": EDIT}

    @extend_schema(request=EquipmentStatusInput, responses=EquipmentSerializer)
    def post(self, request, pk):
        self.here(Equipment, pk)
        data = valid(EquipmentStatusInput, request)
        equipment.set_status(pk, data.pop("status"), expected_version=data.pop("version"), **data)
        return self.shown(pk)


@headers
class EquipmentHistoryView(MaintenanceView):
    required = {"GET": VIEW}

    @extend_schema(responses=EquipmentHistorySerializer(many=True))
    def get(self, request, pk):
        rows = equipment.history(self.here(Equipment, pk))
        return Response(EquipmentHistorySerializer(rows, many=True).data)


@headers
class EquipmentReadingView(EquipmentBase):
    """Un technicien relève le compteur devant la machine, sans pouvoir modifier la fiche."""

    required = {"POST": "work_order.execute"}

    @extend_schema(request=ReadingInput, responses={201: EquipmentSerializer})
    def post(self, request, pk):
        self.here(Equipment, pk)
        equipment.read_meter(pk, **valid(ReadingInput, request))
        return self.shown(pk, 201)


class EquipmentFileView(EquipmentBase):
    required = {"GET": VIEW, "POST": EDIT}
    parser_classes = [MultiPartParser]
    kind = ""

    def get(self, request, pk):
        return sent(getattr(self.here(Equipment, pk), self.kind))

    def post(self, request, pk):
        self.here(Equipment, pk)
        equipment.attach(pk, self.kind, MaintenanceFileInput.content(request))
        return self.shown(pk)


@headers
class EquipmentPhotoView(EquipmentFileView):
    kind = "photo"

    @extend_schema(responses={(200, "image/jpeg"): OpenApiTypes.BINARY, 204: None})
    def get(self, request, pk):
        return super().get(request, pk)

    @extend_schema(
        request={"multipart/form-data": MaintenanceFileInput}, responses=EquipmentSerializer
    )
    def post(self, request, pk):
        return super().post(request, pk)


@headers
class EquipmentManualView(EquipmentFileView):
    kind = "manual"

    @extend_schema(responses={(200, "application/pdf"): OpenApiTypes.BINARY, 204: None})
    def get(self, request, pk):
        return super().get(request, pk)

    @extend_schema(
        request={"multipart/form-data": MaintenanceFileInput}, responses=EquipmentSerializer
    )
    def post(self, request, pk):
        return super().post(request, pk)
