"""Salariés : /api/v1/hr/… (spécifications RH, section 13.1)."""

from django.http import HttpResponse
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import serializers
from rest_framework.parsers import MultiPartParser
from rest_framework.response import Response

from apps.core.context import get_correlation_id
from apps.core.models import Establishment
from apps.core.pagination import DefaultPagination
from apps.core.services import files, images, modules
from apps.core.services.rights import EVERYWHERE
from apps.core.tenant import ESTABLISHMENT_HEADER, HEADER, TenantAPIView

from .models import Department, Employee, EmployeeBank, ListStatus, Position
from .services import accounts, assignments, bank, employees, private, scope

headers = extend_schema(
    parameters=[
        OpenApiParameter(HEADER, str, OpenApiParameter.HEADER, required=True),
        OpenApiParameter(ESTABLISHMENT_HEADER, str, OpenApiParameter.HEADER, required=True),
    ]
)
VIEW, EDIT, CREATE = "employee.view", "employee.edit", "employee.create"
PRIVATE = "employee.view_private"
SEE_BANK, EDIT_BANK, APPROVE_BANK = (
    "employee.view_bank",
    "employee.edit_bank",
    "employee.approve_bank",
)


def valid(serializer_class, request) -> dict:
    serializer = serializer_class(data=request.data)
    serializer.is_valid(raise_exception=True)
    return dict(serializer.validated_data)


def asked(serializer_class, request) -> dict:
    serializer = serializer_class(data=request.query_params)
    serializer.is_valid(raise_exception=True)
    return dict(serializer.validated_data)


def named(user) -> str:
    return f"{user.first_name} {user.last_name}".strip() if user else ""


class HrView(TenantAPIView):
    module = "hr"

    def employee(self, pk, code=VIEW) -> Employee:
        """Dossier où la personne exerce ce droit ; sinon, il n'existe pas pour elle."""
        return scope.employees(self.rights, code).get(pk=pk)

    def allowed(self, *codes) -> str:
        """Au moins un de ces droits ici, en plus de celui de la route."""
        for code in codes:
            if self.rights.has(code, self.establishment_id):
                return code
        return self.deny(self.membership, codes[0])

    def no_support(self, code) -> None:
        """Le support Nodinno ne lit ni n'écrit les données sensibles, même avec tous les droits."""
        if self.support is not None:
            self.deny(self.membership, code)


# Annuaire.


class EmployeePlaceSerializer(serializers.Serializer):
    establishment = serializers.CharField()
    department = serializers.CharField()
    position = serializers.CharField()
    starts_on = serializers.DateField()
    ends_on = serializers.DateField(allow_null=True)


class EmployeeRowSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    number = serializers.CharField(help_text="Matricule")
    first_name = serializers.CharField()
    last_name = serializers.CharField()
    phone = serializers.CharField()
    status = serializers.ChoiceField(choices=ListStatus.choices)
    has_photo = serializers.BooleanField()
    place = EmployeePlaceSerializer(allow_null=True, help_text="En cours, sinon la plus proche")


class EmployeeFilter(serializers.Serializer):
    q = serializers.CharField(required=False, allow_blank=True, default="")
    status = serializers.ChoiceField(
        choices=ListStatus.choices, required=False, default=ListStatus.ACTIVE
    )
    place = serializers.UUIDField(required=False, help_text="Établissement")
    department = serializers.UUIDField(required=False)
    position = serializers.UUIDField(required=False)


class AssignmentCreateInput(serializers.Serializer):
    department_id = serializers.UUIDField()
    position_id = serializers.UUIDField()
    starts_on = serializers.DateField()
    ends_on = serializers.DateField(required=False, allow_null=True)


class EmployeeCreateInput(serializers.Serializer):
    first_name = serializers.CharField(max_length=150)
    last_name = serializers.CharField(max_length=150)
    number = serializers.CharField(
        max_length=30, required=False, allow_blank=True, help_text="Vide : donné par l'ERP"
    )
    phone = serializers.CharField(max_length=30, required=False, allow_blank=True)
    birth_date = serializers.DateField(required=False, allow_null=True)
    assignment = AssignmentCreateInput()
    force = serializers.BooleanField(required=False, default=False)


class EmployeeCandidateSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    number = serializers.CharField()
    name = serializers.CharField()
    archived = serializers.BooleanField()
    same_birth_date = serializers.BooleanField()
    visible = serializers.BooleanField(help_text="La personne qui saisit peut ouvrir ce dossier")


class EmployeeDuplicateSerializer(serializers.Serializer):
    code = serializers.CharField()
    message = serializers.CharField()
    candidates = EmployeeCandidateSerializer(many=True)
    correlation_id = serializers.UUIDField()


def place_shown(row) -> dict | None:
    if row is None:
        return None
    return {
        "establishment": row.establishment.name,
        "department": row.department.name,
        "position": row.position.name,
        "starts_on": row.starts_on,
        "ends_on": row.ends_on,
    }


def row_shown(employee, place) -> dict:
    return {
        "id": employee.pk,
        "number": employee.number,
        "first_name": employee.first_name,
        "last_name": employee.last_name,
        "phone": employee.phone,
        "status": employee.status,
        "has_photo": employee.photo_id is not None,
        "place": place_shown(place),
    }


# Dossier.


class HrAssignmentSerializer(EmployeePlaceSerializer):
    id = serializers.UUIDField()
    department_id = serializers.UUIDField()
    position_id = serializers.UUIDField()
    is_main = serializers.BooleanField()
    seconded = serializers.BooleanField()
    version = serializers.IntegerField()


class EmployeeAccountSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    name = serializers.CharField()
    login = serializers.CharField()
    status = serializers.CharField()


class EmployeeSerializer(EmployeeRowSerializer):
    version = serializers.IntegerField()
    whole = serializers.BooleanField(help_text="Vue complète, et non celle d'un chef de service")
    account = EmployeeAccountSerializer(allow_null=True)
    assignments = HrAssignmentSerializer(many=True)


class EmployeeEditInput(serializers.Serializer):
    version = serializers.IntegerField()
    first_name = serializers.CharField(max_length=150)
    last_name = serializers.CharField(max_length=150)
    phone = serializers.CharField(max_length=30, required=False, allow_blank=True)


class HrArchiveInput(serializers.Serializer):
    version = serializers.IntegerField()
    archived = serializers.BooleanField()


def account_shown(member) -> dict:
    return {
        "id": member.pk,
        "name": named(member.user),
        "login": member.user.email or member.local_username or "",
        "status": member.status,
    }


class FileView(HrView):
    def shown(self, pk, status=200, after=True):
        """`after` : droit vérifié avant l'écriture, qui a pu sortir le dossier de la vue."""
        employee = Employee.objects.get(pk=pk) if after else self.employee(pk)
        rows = employees.history(self.rights, employee)
        whole = scope.whole(self.rights).filter(pk=pk).exists()
        body = {
            **row_shown(employee, employees.places(self.rights, [employee]).get(employee.pk)),
            "version": employee.version,
            "whole": whole,
            "account": (
                account_shown(employee.membership) if whole and employee.membership_id else None
            ),
            "assignments": [
                {
                    **place_shown(row),
                    "id": row.pk,
                    "department_id": row.department_id,
                    "position_id": row.position_id,
                    "is_main": row.is_main,
                    "seconded": row.seconded,
                    "version": row.version,
                }
                for row in rows
            ],
        }
        return Response(EmployeeSerializer(body).data, status=status)


@headers
class EmployeeListView(FileView):
    required = {"GET": VIEW, "POST": CREATE}

    @extend_schema(
        parameters=[EmployeeFilter, OpenApiParameter("page", int)],
        responses=EmployeeRowSerializer(many=True),
    )
    def get(self, request):
        rows = employees.search(self.rights, **asked(EmployeeFilter, request))
        paginator = DefaultPagination()
        page = paginator.paginate_queryset(rows, request, view=self)
        places = employees.places(self.rights, page)
        return paginator.get_paginated_response(
            EmployeeRowSerializer([row_shown(e, places.get(e.pk)) for e in page], many=True).data
        )

    @extend_schema(
        request=EmployeeCreateInput,
        responses={201: EmployeeSerializer, 409: EmployeeDuplicateSerializer},
    )
    def post(self, request):
        data = valid(EmployeeCreateInput, request)
        data["assignment"] = dict(data["assignment"])
        if data.get("birth_date"):
            self.no_support(PRIVATE)
        try:
            employee = employees.create(self.rights, **data)
        except employees.Duplicate as error:
            seen = scope.employees(self.rights).filter(pk__in=[c["id"] for c in error.candidates])
            visible = set(seen.values_list("pk", flat=True))
            body = {
                "code": "DOUBLON_PROBABLE",
                "message": "Un dossier porte déjà ce nom. Un salarié réembauché garde le sien.",
                "candidates": [{**c, "visible": c["id"] in visible} for c in error.candidates],
                "correlation_id": str(get_correlation_id()),
            }
            return Response(EmployeeDuplicateSerializer(body).data, status=409)
        return self.shown(employee.pk, 201)


@headers
class EmployeeDetailView(FileView):
    required = {"GET": VIEW, "PATCH": EDIT}

    @extend_schema(responses=EmployeeSerializer)
    def get(self, request, pk):
        return self.shown(pk, after=False)

    @extend_schema(request=EmployeeEditInput, responses=EmployeeSerializer)
    def patch(self, request, pk):
        self.employee(pk, EDIT)
        data = valid(EmployeeEditInput, request)
        employees.update(pk, expected_version=data.pop("version"), **data)
        return self.shown(pk)


@headers
class EmployeeArchiveView(FileView):
    required = {"POST": EDIT}

    @extend_schema(request=HrArchiveInput, responses=EmployeeSerializer)
    def post(self, request, pk):
        self.employee(pk, EDIT)
        data = valid(HrArchiveInput, request)
        employees.set_archived(pk, expected_version=data["version"], archived=data["archived"])
        return self.shown(pk)


class EmployeePhotoInput(serializers.Serializer):
    file = serializers.FileField()


@headers
class EmployeePhotoView(FileView):
    required = {"GET": VIEW, "POST": EDIT, "DELETE": EDIT}
    parser_classes = [MultiPartParser]

    @extend_schema(responses={(200, "image/jpeg"): OpenApiTypes.BINARY, 204: None})
    def get(self, request, pk):
        photo = self.employee(pk).photo
        if photo is None:
            return Response(status=204)
        response = HttpResponse(files.read(photo), content_type=photo.content_type)
        response["X-Content-Type-Options"] = "nosniff"
        return response

    @extend_schema(
        request={"multipart/form-data": EmployeePhotoInput}, responses=EmployeeSerializer
    )
    def post(self, request, pk):
        self.employee(pk, EDIT)
        content = valid(EmployeePhotoInput, request)["file"].read(images.MAX_BYTES + 1)
        employees.set_photo(pk, content)
        return self.shown(pk)

    @extend_schema(responses={204: None})
    def delete(self, request, pk):
        self.employee(pk, EDIT)
        employees.set_photo(pk, None)
        return Response(status=204)


# Affectations.


class AssignmentAddInput(AssignmentCreateInput):
    is_main = serializers.BooleanField(required=False, default=True)
    seconded = serializers.BooleanField(
        required=False, default=False, help_text="Mise à disposition d'une autre société du groupe"
    )


class AssignmentEditInput(serializers.Serializer):
    version = serializers.IntegerField()
    position_id = serializers.UUIDField()
    starts_on = serializers.DateField()
    ends_on = serializers.DateField(allow_null=True)
    is_main = serializers.BooleanField()


@headers
class AssignmentListView(FileView):
    required = {"POST": EDIT}

    @extend_schema(request=AssignmentAddInput, responses={201: EmployeeSerializer})
    def post(self, request, pk):
        employee = self.employee(pk, EDIT)
        assignments.add(employee, self.rights, **valid(AssignmentAddInput, request))
        return self.shown(pk, 201)


@headers
class AssignmentDetailView(FileView):
    required = {"PATCH": EDIT, "DELETE": EDIT}

    def found(self, pk):
        """Un établissement ne corrige que les affectations de ses propres services."""
        row = scope.assignments(self.rights, EDIT).get(pk=pk)
        scope.departments(self.rights, EDIT).get(pk=row.department_id)
        self.employee(row.employee_id, EDIT)
        return row

    @extend_schema(request=AssignmentEditInput, responses=EmployeeSerializer)
    def patch(self, request, pk):
        row = self.found(pk)
        data = valid(AssignmentEditInput, request)
        assignments.update(pk, expected_version=data.pop("version"), **data)
        return self.shown(row.employee_id)

    @extend_schema(
        parameters=[OpenApiParameter("version", int, required=True)], responses={204: None}
    )
    def delete(self, request, pk):
        self.found(pk)
        assignments.remove(pk, expected_version=asked(HrVersionFilter, request)["version"])
        return Response(status=204)


class HrVersionFilter(serializers.Serializer):
    version = serializers.IntegerField()


# Compte de la personne.


class EmployeeAccountInput(serializers.Serializer):
    version = serializers.IntegerField()
    membership_id = serializers.UUIDField(allow_null=True, help_text="Vide : détacher le compte")


class EmployeeInvitationInput(serializers.Serializer):
    version = serializers.IntegerField()
    email = serializers.EmailField()


@headers
class FreeAccountView(HrView):
    """Comptes que l'on peut lier à un salarié."""

    required = {"GET": EDIT}

    @extend_schema(responses=EmployeeAccountSerializer(many=True))
    def get(self, request):
        rows = [account_shown(member) for member in accounts.free()]
        rows.sort(key=lambda row: row["name"].lower())
        return Response(EmployeeAccountSerializer(rows, many=True).data)


@headers
class EmployeeAccountView(FileView):
    required = {"PUT": EDIT}

    @extend_schema(request=EmployeeAccountInput, responses=EmployeeSerializer)
    def put(self, request, pk):
        self.employee(pk, EDIT)
        data = valid(EmployeeAccountInput, request)
        accounts.link(pk, expected_version=data["version"], membership_id=data["membership_id"])
        return self.shown(pk)


@headers
class EmployeeInvitationView(FileView):
    required = {"POST": EDIT}

    @extend_schema(request=EmployeeInvitationInput, responses=EmployeeSerializer)
    def post(self, request, pk):
        self.employee(pk, EDIT)
        self.allowed("user.create")  # Créer un compte reste un droit du CORE.
        data = valid(EmployeeInvitationInput, request)
        accounts.invite(pk, expected_version=data["version"], email=data["email"])
        return self.shown(pk)


# Données privées.


class DependantSerializer(serializers.Serializer):
    name = serializers.CharField(max_length=120)
    relation = serializers.CharField(max_length=60, required=False, allow_blank=True)
    birth_date = serializers.DateField(required=False, allow_null=True)


class EmployeePrivateSerializer(serializers.Serializer):
    version = serializers.IntegerField(help_text="0 : rien n'est encore enregistré")
    birth_date = serializers.DateField(required=False, allow_null=True)
    address = serializers.CharField(max_length=300, required=False, allow_blank=True)
    nationality = serializers.CharField(max_length=60, required=False, allow_blank=True)
    document_type = serializers.CharField(max_length=60, required=False, allow_blank=True)
    document_number = serializers.CharField(max_length=60, required=False, allow_blank=True)
    social_number = serializers.CharField(max_length=60, required=False, allow_blank=True)
    emergency_name = serializers.CharField(max_length=120, required=False, allow_blank=True)
    emergency_relation = serializers.CharField(max_length=60, required=False, allow_blank=True)
    emergency_phone = serializers.CharField(max_length=30, required=False, allow_blank=True)
    dependants = DependantSerializer(many=True, required=False, max_length=20)


@headers
class EmployeePrivateView(HrView):
    """Route à part : ces données ne figurent dans aucune liste, et chaque lecture se note."""

    required = {"GET": PRIVATE, "PUT": PRIVATE}

    @extend_schema(responses=EmployeePrivateSerializer)
    def get(self, request, pk):
        self.no_support(PRIVATE)
        return Response(EmployeePrivateSerializer(private.read(self.employee(pk, PRIVATE))).data)

    @extend_schema(request=EmployeePrivateSerializer, responses=EmployeePrivateSerializer)
    def put(self, request, pk):
        self.no_support(PRIVATE)
        self.allowed(EDIT)
        self.employee(pk, PRIVATE)
        self.employee(pk, EDIT)
        data = valid(EmployeePrivateSerializer, request)
        saved = private.write(pk, expected_version=data.pop("version"), **data)
        return Response(EmployeePrivateSerializer(saved).data)


# Compte de paiement.


class EmployeeBankSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    kind = serializers.ChoiceField(choices=EmployeeBank.Kind.choices)
    hint = serializers.CharField(help_text="Quatre derniers caractères")
    status = serializers.ChoiceField(choices=EmployeeBank.Status.choices)
    proposed_by = serializers.CharField()
    created_at = serializers.DateTimeField()
    decided_by = serializers.CharField()
    decided_at = serializers.DateTimeField(allow_null=True)
    mine = serializers.BooleanField(help_text="Proposé par la personne connectée")
    readable = serializers.BooleanField(help_text="Peut s'afficher en clair")
    decidable = serializers.BooleanField(help_text="Attend l'accord de la personne connectée")


class EmployeeBankListSerializer(serializers.Serializer):
    accounts = EmployeeBankSerializer(many=True)
    told = serializers.BooleanField(help_text="Le salarié a un compte : il est prévenu ici")


class EmployeeBankInput(serializers.Serializer):
    kind = serializers.ChoiceField(choices=EmployeeBank.Kind.choices)
    holder = serializers.CharField(max_length=120)
    institution = serializers.CharField(max_length=120, help_text="Banque, ou opérateur mobile")
    account = serializers.CharField(max_length=60, help_text="Numéro de compte ou de téléphone")


class EmployeeBankDetailsSerializer(serializers.Serializer):
    holder = serializers.CharField()
    institution = serializers.CharField()
    account = serializers.CharField()


class PendingBankSerializer(serializers.Serializer):
    employee_id = serializers.UUIDField()
    name = serializers.CharField()
    created_at = serializers.DateTimeField()


class BankView(HrView):
    def can(self, code, employee) -> bool:
        if not self.rights.has(code, self.establishment_id):
            return False
        return scope.employees(self.rights, code).filter(pk=employee.pk).exists()

    def readable(self, row) -> bool:
        """La personne désignée ; et celle qui doit accorder un changement, tant qu'il attend."""
        return self.can(SEE_BANK, row.employee) or (
            row.status == EmployeeBank.Status.PENDING and self.can(APPROVE_BANK, row.employee)
        )

    def own(self, employee) -> bool:
        return self.membership is not None and employee.membership_id == self.membership.pk

    def row(self, pk) -> EmployeeBank:
        """Une ligne d'un dossier que la personne voit ; sinon 404."""
        row = EmployeeBank.objects.select_related("employee").get(pk=pk)
        self.employee(row.employee_id)
        return row

    def shown(self, employee, status=200):
        me = str(self.request.user.pk)
        see, approve = self.can(SEE_BANK, employee), self.can(APPROVE_BANK, employee)
        rows = []
        for row in bank.rows(employee):
            pending = row.status == EmployeeBank.Status.PENDING
            mine = str(row.proposed_by_id) == me
            rows.append(
                {
                    "id": row.pk,
                    "kind": row.kind,
                    "hint": row.hint,
                    "status": row.status,
                    "proposed_by": named(row.proposed_by),
                    "created_at": row.created_at,
                    "decided_by": named(row.decided_by),
                    "decided_at": row.decided_at,
                    "mine": mine,
                    "readable": see or (pending and approve),
                    "decidable": pending and approve and not mine and not self.own(employee),
                }
            )
        body = {"accounts": rows, "told": bank.tells(employee)}
        return Response(EmployeeBankListSerializer(body).data, status=status)


@headers
class EmployeeBankView(BankView):
    required = {"GET": VIEW, "POST": EDIT_BANK}

    @extend_schema(responses=EmployeeBankListSerializer)
    def get(self, request, pk):
        self.no_support(SEE_BANK)
        self.allowed(SEE_BANK, EDIT_BANK, APPROVE_BANK)
        return self.shown(self.employee(pk))

    @extend_schema(request=EmployeeBankInput, responses={201: EmployeeBankListSerializer})
    def post(self, request, pk):
        self.no_support(EDIT_BANK)
        employee = self.employee(pk, EDIT_BANK)
        bank.propose(pk, **valid(EmployeeBankInput, request))
        return self.shown(employee, 201)


@headers
class PendingBankView(BankView):
    """Changements qui attendent un accord, pour ne pas dépendre d'une notification lue."""

    required = {"GET": APPROVE_BANK}

    @extend_schema(responses=PendingBankSerializer(many=True))
    def get(self, request):
        self.no_support(APPROVE_BANK)
        rows = EmployeeBank.objects.filter(
            status=EmployeeBank.Status.PENDING,
            employee__in=scope.employees(self.rights, APPROVE_BANK),
        ).exclude(proposed_by=request.user)
        found = [
            {"employee_id": r.employee_id, "name": str(r.employee), "created_at": r.created_at}
            for r in rows.select_related("employee").order_by("created_at")
            if not self.own(r.employee)
        ]
        return Response(PendingBankSerializer(found, many=True).data)


@headers
class BankRevealView(BankView):
    required = {"POST": VIEW}

    @extend_schema(request=None, responses=EmployeeBankDetailsSerializer)
    def post(self, request, pk):
        self.no_support(SEE_BANK)
        row = self.row(pk)
        if not self.readable(row):
            self.deny(self.membership, SEE_BANK)
        return Response(EmployeeBankDetailsSerializer(bank.reveal(row)).data)


@headers
class BankConfirmView(BankView):
    required = {"POST": APPROVE_BANK}

    @extend_schema(request=None, responses=EmployeeBankListSerializer)
    def post(self, request, pk):
        self.no_support(APPROVE_BANK)
        row = self.row(pk)
        self.employee(row.employee_id, APPROVE_BANK)
        bank.decide(pk, accepted=True)
        return self.shown(row.employee)


@headers
class BankRejectView(BankView):
    """Refuser, ou retirer sa propre proposition."""

    required = {"POST": VIEW}

    @extend_schema(request=None, responses=EmployeeBankListSerializer)
    def post(self, request, pk):
        self.no_support(APPROVE_BANK)
        row = self.row(pk)
        mine = str(row.proposed_by_id) == str(request.user.pk)
        if not (mine and self.can(EDIT_BANK, row.employee)) and not self.can(
            APPROVE_BANK, row.employee
        ):
            self.deny(self.membership, APPROVE_BANK)
        bank.decide(pk, accepted=False)
        return self.shown(row.employee)


# Choix des formulaires et des filtres.


class HrDepartmentOptionSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    name = serializers.CharField()
    establishment_id = serializers.UUIDField()


class HrOptionSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    name = serializers.CharField()


class HrOptionsSerializer(serializers.Serializer):
    whole = serializers.BooleanField(help_text="Vue complète, et non celle d'un chef de service")
    establishments = HrOptionSerializer(many=True)
    departments = HrDepartmentOptionSerializer(many=True)
    positions = HrOptionSerializer(many=True)


@headers
class HrOptionsView(HrView):
    required = {"GET": VIEW}

    @extend_schema(responses=HrOptionsSerializer)
    def get(self, request):
        rows = scope.departments(self.rights).filter(status=ListStatus.ACTIVE).order_by("name")
        situation = modules.situation()
        reached = scope.wide(self.rights)
        ids = {row.establishment_id for row in rows}
        places = [
            place
            for place in Establishment.objects.order_by("name")
            if situation.state(place.pk, "hr") == modules.State.ACTIVE
            and (reached == EVERYWHERE or place.pk in reached or place.pk in ids)
        ]
        body = {
            "whole": bool(reached),
            "establishments": places,
            "departments": Department.objects.filter(
                pk__in=[r.pk for r in rows], establishment__in=places
            ).order_by("name"),
            "positions": Position.objects.filter(status=ListStatus.ACTIVE).order_by("name"),
        }
        return Response(HrOptionsSerializer(body).data)
