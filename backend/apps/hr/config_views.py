"""Services et fonctions : écran E232, Paramètres RH."""

from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.response import Response

from .models import Department, Position
from .services import lists
from .views import HrArchiveInput, HrOptionSerializer, HrView, headers, valid

CONFIG = "hr_config.manage"


class HrDepartmentSerializer(serializers.ModelSerializer):
    manager = serializers.SerializerMethodField()
    manager_has_account = serializers.SerializerMethodField(
        help_text="Sans compte, le chef ne voit pas son équipe dans l'ERP"
    )

    class Meta:
        model = Department
        fields = [
            "id",
            "name",
            "manager_id",
            "manager",
            "manager_has_account",
            "status",
            "version",
        ]

    def get_manager(self, row) -> str:
        return str(row.manager) if row.manager_id else ""

    def get_manager_has_account(self, row) -> bool:
        return bool(row.manager_id and row.manager.membership_id)


class HrDepartmentInput(serializers.Serializer):
    name = serializers.CharField(max_length=80)
    manager_id = serializers.UUIDField(required=False, allow_null=True)


class HrDepartmentEditInput(HrDepartmentInput):
    version = serializers.IntegerField()


class HrPositionSerializer(serializers.ModelSerializer):
    class Meta:
        model = Position
        fields = ["id", "name", "category", "status", "version"]


class HrPositionInput(serializers.Serializer):
    name = serializers.CharField(max_length=80)
    category = serializers.CharField(max_length=60, required=False, allow_blank=True)


class HrPositionEditInput(HrPositionInput):
    version = serializers.IntegerField()


class DepartmentBase(HrView):
    def found(self, pk) -> Department:
        """Service de cet établissement ; ailleurs, 404."""
        return Department.objects.select_related("manager").get(
            pk=pk, establishment_id=self.establishment_id
        )

    def shown(self, pk, status=200):
        return Response(HrDepartmentSerializer(self.found(pk)).data, status=status)


@headers
class DepartmentListView(DepartmentBase):
    required = {"GET": CONFIG, "POST": CONFIG}

    @extend_schema(responses=HrDepartmentSerializer(many=True))
    def get(self, request):
        rows = Department.objects.filter(establishment_id=self.establishment_id)
        rows = rows.select_related("manager").order_by("status", "name")
        return Response(HrDepartmentSerializer(rows, many=True).data)

    @extend_schema(request=HrDepartmentInput, responses={201: HrDepartmentSerializer})
    def post(self, request):
        row = lists.create_department(self.establishment_id, **valid(HrDepartmentInput, request))
        return self.shown(row.pk, 201)


@headers
class DepartmentDetailView(DepartmentBase):
    required = {"PATCH": CONFIG}

    @extend_schema(request=HrDepartmentEditInput, responses=HrDepartmentSerializer)
    def patch(self, request, pk):
        self.found(pk)
        data = valid(HrDepartmentEditInput, request)
        lists.update_department(pk, expected_version=data.pop("version"), **data)
        return self.shown(pk)


@headers
class DepartmentArchiveView(DepartmentBase):
    required = {"POST": CONFIG}

    @extend_schema(request=HrArchiveInput, responses=HrDepartmentSerializer)
    def post(self, request, pk):
        self.found(pk)
        data = valid(HrArchiveInput, request)
        lists.archive_department(pk, expected_version=data["version"], archived=data["archived"])
        return self.shown(pk)


@headers
class ManagerListView(HrView):
    """Salariés de l'établissement, l'un d'eux pouvant diriger un service."""

    required = {"GET": CONFIG}

    @extend_schema(responses=HrOptionSerializer(many=True))
    def get(self, request):
        rows = [
            {"id": row.pk, "name": f"{row} ({row.number})"}
            for row in lists.candidates(self.establishment_id)
        ]
        return Response(HrOptionSerializer(rows, many=True).data)


@headers
class PositionListView(HrView):
    required = {"GET": CONFIG, "POST": CONFIG}

    @extend_schema(responses=HrPositionSerializer(many=True))
    def get(self, request):
        rows = Position.objects.order_by("status", "name")
        return Response(HrPositionSerializer(rows, many=True).data)

    @extend_schema(request=HrPositionInput, responses={201: HrPositionSerializer})
    def post(self, request):
        row = lists.create_position(**valid(HrPositionInput, request))
        return Response(HrPositionSerializer(row).data, status=201)


@headers
class PositionDetailView(HrView):
    required = {"PATCH": CONFIG}

    @extend_schema(request=HrPositionEditInput, responses=HrPositionSerializer)
    def patch(self, request, pk):
        data = valid(HrPositionEditInput, request)
        row = lists.update_position(pk, expected_version=data.pop("version"), **data)
        return Response(HrPositionSerializer(row).data)


@headers
class PositionArchiveView(HrView):
    required = {"POST": CONFIG}

    @extend_schema(request=HrArchiveInput, responses=HrPositionSerializer)
    def post(self, request, pk):
        data = valid(HrArchiveInput, request)
        row = lists.archive_position(
            pk, expected_version=data["version"], archived=data["archived"]
        )
        return Response(HrPositionSerializer(row).data)
