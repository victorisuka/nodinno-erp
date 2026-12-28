"""Utilisateurs, rôles et affectations (spécifications CORE, 12.5).

Dans ces routes, {id} d'un utilisateur désigne l'adhésion, jamais l'identité globale.
"""

from django.db.models import Count, OuterRef, Q, Subquery
from django.db.models.functions import Coalesce
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import serializers
from rest_framework.response import Response

from . import catalogue
from .errors_identity import Refused
from .models import Establishment, Membership, Role, RoleAssignment, User
from .pagination import DefaultPagination
from .services import accounts, modules, parameters, rights, roles, sessions, users
from .services.rights import EVERYWHERE
from .tenant import ESTABLISHMENT_HEADER, HEADER, TenantAPIView

header = extend_schema(
    parameters=[OpenApiParameter(HEADER, str, OpenApiParameter.HEADER, required=True)]
)


class PlaceSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    code = serializers.CharField()
    name = serializers.CharField()
    type = serializers.CharField()
    status = serializers.CharField()


class MenuItemSerializer(serializers.Serializer):
    label = serializers.CharField()
    route = serializers.CharField()


class MenuSerializer(serializers.Serializer):
    module = serializers.CharField()
    items = MenuItemSerializer(many=True)


class EstablishmentContextSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    permissions = serializers.ListField(child=serializers.CharField())
    modules = serializers.DictField(child=serializers.CharField())


class SupportBannerSerializer(serializers.Serializer):
    level = serializers.CharField()
    ends_at = serializers.DateTimeField()


class ContextSerializer(serializers.Serializer):
    membership_id = serializers.UUIDField(allow_null=True)
    support = SupportBannerSerializer(allow_null=True)
    permissions = serializers.ListField(child=serializers.CharField())
    establishments = PlaceSerializer(many=True)
    menus = MenuSerializer(many=True)
    establishment = EstablishmentContextSerializer(allow_null=True)
    # Réglage « Format des dates » appliqué par l'interface.
    date_format = serializers.CharField()


class UserSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    first_name = serializers.CharField()
    last_name = serializers.CharField()
    email = serializers.EmailField(allow_null=True)
    local_username = serializers.CharField(allow_null=True)
    job_title = serializers.CharField()
    status = serializers.ChoiceField(choices=Membership.Status.values)
    access_ends_at = serializers.DateTimeField(allow_null=True)


class AssignmentInput(serializers.Serializer):
    role_id = serializers.UUIDField()
    scope = serializers.ChoiceField(choices=RoleAssignment.Scope.values)
    establishment_ids = serializers.ListField(child=serializers.UUIDField(), required=False)
    include_children = serializers.BooleanField(required=False)
    valid_from = serializers.DateTimeField(required=False, allow_null=True)
    valid_to = serializers.DateTimeField(required=False, allow_null=True)


class UserCreateSerializer(serializers.Serializer):
    first_name = serializers.CharField(max_length=150)
    last_name = serializers.CharField(max_length=150)
    job_title = serializers.CharField(max_length=150, required=False, allow_blank=True)
    email = serializers.EmailField(required=False, allow_blank=True)
    username = serializers.CharField(max_length=150, required=False, allow_blank=True)
    # Un rôle est exigé dès la création (workflow 10.4).
    assignment = AssignmentInput()


class UserCreatedSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    provisional_password = serializers.CharField(required=False)


class UserEditSerializer(serializers.Serializer):
    job_title = serializers.CharField(max_length=150, allow_blank=True)


class PasswordSerializer(serializers.Serializer):
    provisional_password = serializers.CharField()


class AssignmentSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    role_id = serializers.UUIDField()
    role_name = serializers.CharField()
    scope = serializers.CharField()
    establishment_ids = serializers.ListField(child=serializers.UUIDField())
    include_children = serializers.BooleanField()
    valid_from = serializers.DateTimeField(allow_null=True)
    valid_to = serializers.DateTimeField(allow_null=True)


class AssignmentCreatedSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    warnings = serializers.ListField(child=serializers.CharField())


class EffectiveSerializer(serializers.Serializer):
    permission = serializers.CharField()
    role = serializers.CharField()
    everywhere = serializers.BooleanField()
    establishment_ids = serializers.ListField(child=serializers.UUIDField())
    limit = serializers.CharField(allow_null=True)


class RoleSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    name = serializers.CharField()
    description = serializers.CharField()
    is_locked = serializers.BooleanField()
    status = serializers.CharField()
    people = serializers.IntegerField(required=False)


class RoleDetailSerializer(RoleSerializer):
    permissions = serializers.DictField(child=serializers.CharField(allow_null=True))
    groups = serializers.ListField(child=serializers.CharField())


class RoleInput(serializers.Serializer):
    name = serializers.CharField(max_length=150)
    description = serializers.CharField(required=False, allow_blank=True)
    permissions = serializers.DictField(
        child=serializers.DecimalField(max_digits=18, decimal_places=4, allow_null=True)
    )
    groups = serializers.ListField(child=serializers.CharField(), required=False)


class ImpactSerializer(serializers.Serializer):
    people = serializers.IntegerField()
    gained = serializers.ListField(child=serializers.CharField())
    lost = serializers.ListField(child=serializers.CharField())


class PermissionSerializer(serializers.Serializer):
    code = serializers.CharField()
    module = serializers.CharField()
    scope = serializers.CharField()
    sensitive = serializers.BooleanField()
    accepts_limit = serializers.BooleanField()


class GroupSerializer(serializers.Serializer):
    code = serializers.CharField()
    name = serializers.CharField()
    module = serializers.CharField()
    permissions = serializers.ListField(child=serializers.CharField())


def valid(serializer_class, request):
    serializer = serializer_class(data=request.data)
    serializer.is_valid(raise_exception=True)
    return serializer.validated_data


def user_rows(memberships):
    """Les identités sont lues à part : la RLS ne montre que les membres de l'organisation."""
    identities = User.objects.in_bulk([m.user_id for m in memberships])
    return [
        {
            "id": m.pk,
            "first_name": identities[m.user_id].first_name,
            "last_name": identities[m.user_id].last_name,
            "email": identities[m.user_id].email,
            "local_username": m.local_username,
            "job_title": m.job_title,
            "status": m.status,
            "access_ends_at": m.valid_to,
        }
        for m in memberships
    ]


def role_data(role, *, detail=False):
    data = {
        "id": role.pk,
        "name": role.name,
        "description": role.description,
        "is_locked": role.is_locked,
        "status": role.status,
        "people": role.people
        if hasattr(role, "people")
        else RoleAssignment.objects.filter(role=role, revoked_at=None)
        .values("membership_id")
        .distinct()
        .count(),
    }
    if not detail:
        return RoleSerializer(data).data
    if role.is_locked:
        data["permissions"] = {code: None for code in catalogue.PERMISSIONS}
    else:
        data["permissions"] = {
            p.code: None if p.limit_value is None else str(p.limit_value)
            for p in role.permissions.all()
        }
    data["groups"] = [g.group_code for g in role.groups.all()]
    return RoleDetailSerializer(data).data


@header
class ContextView(TenantAPIView):
    """Établissements, menus et droits du contexte, pour adapter l'interface (12.2).

    Avec l'en-tête X-Establishment-Id, ajoute les droits effectifs et les modules de cet
    établissement. Le serveur revérifie chaque appel : ces listes ne protègent rien.
    """

    required = {"GET": None}

    def places(self):
        perimeter = self.rights.perimeter()
        queryset = Establishment.objects.order_by("name", "id")
        if perimeter != EVERYWHERE:
            queryset = queryset.filter(pk__in=perimeter)
        for establishment in queryset:
            # Brouillon : administrateurs seulement ; fermé : en lecture pour qui contrôle.
            if establishment.status == Establishment.Status.DRAFT:
                needed = ["establishment.edit"]
            elif establishment.status == Establishment.Status.CLOSED:
                needed = ["establishment.edit", "audit.view"]
            else:
                needed = []
            if not needed or any(self.rights.has(c, establishment.pk) for c in needed):
                yield establishment

    @extend_schema(
        parameters=[OpenApiParameter(ESTABLISHMENT_HEADER, str, OpenApiParameter.HEADER)],
        responses=ContextSerializer,
    )
    def get(self, request):
        places = list(self.places())
        situation = modules.situation()
        chosen = None
        raw = request.headers.get(ESTABLISHMENT_HEADER)
        if raw:
            chosen = next((p for p in places if str(p.pk) == raw), None)
            if chosen is None:
                raise Establishment.DoesNotExist
        data = {
            "membership_id": self.rights.membership_id,
            # Bandeau permanent pendant une intervention de l'équipe Nodinno (4.4).
            "support": None
            if self.support is None
            else {"level": self.support.level, "ends_at": self.support.ends_at},
            "permissions": self.rights.codes(),
            "establishments": PlaceSerializer(places, many=True).data,
            "menus": modules.menus(self.rights, situation, chosen and chosen.pk),
            "establishment": None,
            "date_format": parameters.get("locale.date_format", chosen and chosen.pk),
        }
        if chosen:
            data["establishment"] = {
                "id": chosen.pk,
                "permissions": modules.effective_codes(self.rights, chosen.pk, situation),
                "modules": {code: situation.state(chosen.pk, code) for code in catalogue.MODULES},
            }
        return Response(ContextSerializer(data).data)


@header
class UserListView(TenantAPIView):
    required = {"GET": "user.view", "POST": "user.create"}

    @extend_schema(
        parameters=[OpenApiParameter("search", str), OpenApiParameter("page", int)],
        responses=UserSerializer(many=True),
    )
    def get(self, request):
        queryset = users.visible(self.rights, "user.view").order_by("created_at", "id")
        search = request.query_params.get("search", "").strip()
        if search:
            found = User.objects.filter(
                Q(first_name__icontains=search)
                | Q(last_name__icontains=search)
                | Q(email__icontains=search)
            )
            queryset = queryset.filter(Q(user__in=found) | Q(local_username__icontains=search))
        paginator = DefaultPagination()
        page = paginator.paginate_queryset(queryset, request, view=self)
        return paginator.get_paginated_response(UserSerializer(user_rows(page), many=True).data)

    @extend_schema(request=UserCreateSerializer, responses={201: UserCreatedSerializer})
    def post(self, request):
        data = valid(UserCreateSerializer, request)
        email, username = data.get("email", ""), data.get("username", "")
        if bool(email) == bool(username):
            raise Refused("Indiquez soit un e-mail, soit un identifiant.")
        allowed = self.rights.scope("user.create")
        assignment = data["assignment"]
        if allowed != EVERYWHERE and (
            assignment["scope"] == RoleAssignment.Scope.ORGANISATION
            or not set(assignment.get("establishment_ids", [])) <= allowed
        ):
            raise Refused("Ce périmètre dépasse le vôtre.", code="PERIMETRE_DEPASSE")
        names = {
            "first_name": data["first_name"],
            "last_name": data["last_name"],
            "job_title": data.get("job_title", ""),
        }
        result = {}
        if email:
            membership = accounts.invite(email=email, **names)
        else:
            membership, password = accounts.create_local_account(username=username, **names)
            result["provisional_password"] = password
        # Même transaction : une affectation refusée annule aussi la création.
        roles.assign(actor=self.rights, membership_id=membership.pk, **data["assignment"])
        return Response({"id": membership.pk, **result}, status=201)


@header
class UserDetailView(TenantAPIView):
    required = {"GET": "user.view", "PATCH": "user.edit"}

    @extend_schema(responses=UserSerializer)
    def get(self, request, pk):
        membership = users.visible(self.rights, "user.view").get(pk=pk)
        return Response(UserSerializer(user_rows([membership])[0]).data)

    @extend_schema(request=UserEditSerializer, responses=UserSerializer)
    def patch(self, request, pk):
        membership = users.manageable(self.rights, pk, "user.edit")
        membership.job_title = valid(UserEditSerializer, request)["job_title"]
        membership.save()
        return Response(UserSerializer(user_rows([membership])[0]).data)


class _UserAction(TenantAPIView):
    required = {"POST": "user.suspend"}
    status: str

    @extend_schema(request=None, responses={204: None})
    def post(self, request, pk):
        membership = users.manageable(self.rights, pk, self.required["POST"])
        users.set_status(membership, self.status)
        return Response(status=204)


@header
class SuspendUserView(_UserAction):
    status = Membership.Status.SUSPENDED


@header
class ReactivateUserView(_UserAction):
    status = Membership.Status.ACTIVE


@header
class RevokeUserView(_UserAction):
    status = Membership.Status.REVOKED


@header
class ResendInvitationView(TenantAPIView):
    required = {"POST": "user.create"}

    @extend_schema(request=None, responses={204: None})
    def post(self, request, pk):
        users.manageable(self.rights, pk, "user.create")
        accounts.resend_invitation(pk)
        return Response(status=204)


@header
class ResetUserPasswordView(TenantAPIView):
    required = {"POST": "user.reset_password"}

    @extend_schema(request=None, responses=PasswordSerializer)
    def post(self, request, pk):
        users.manageable(self.rights, pk, "user.reset_password")
        return Response({"provisional_password": accounts.reset_local_password(pk)})


@header
class EffectivePermissionsView(TenantAPIView):
    required = {"GET": "user.view"}

    @extend_schema(responses=EffectiveSerializer(many=True))
    def get(self, request, pk):
        users.visible(self.rights, "user.view").get(pk=pk)
        rows = [
            {
                "permission": code,
                "role": grant.role_name,
                "everywhere": grant.establishments == EVERYWHERE,
                "establishment_ids": []
                if grant.establishments == EVERYWHERE
                else sorted(grant.establishments),
                "limit": None if limit is None else str(limit),
            }
            for grant in rights.for_membership(pk).grants
            for code, limit in grant.permissions.items()
            # RG-ROL-05 : ne pas annoncer un droit d'organisation sans effet.
            if grant.establishments == EVERYWHERE
            or catalogue.PERMISSIONS[code].scope == catalogue.ESTABLISHMENT
        ]
        rows.sort(key=lambda r: (r["permission"], r["role"]))
        return Response(EffectiveSerializer(rows, many=True).data)


@header
class UserAssignmentsView(TenantAPIView):
    required = {"GET": "user.view", "POST": "role.assign"}

    @extend_schema(responses=AssignmentSerializer(many=True))
    def get(self, request, pk):
        users.visible(self.rights, "user.view").get(pk=pk)
        rows = (
            RoleAssignment.objects.filter(membership_id=pk, revoked_at=None)
            .select_related("role")
            .prefetch_related("establishments")
            .order_by("created_at", "id")
        )
        data = [
            {
                "id": a.pk,
                "role_id": a.role_id,
                "role_name": a.role.name,
                "scope": a.scope,
                "establishment_ids": [e.establishment_id for e in a.establishments.all()],
                "include_children": a.include_children,
                "valid_from": a.valid_from,
                "valid_to": a.valid_to,
            }
            for a in rows
        ]
        return Response(AssignmentSerializer(data, many=True).data)

    @extend_schema(request=AssignmentInput, responses={201: AssignmentCreatedSerializer})
    def post(self, request, pk):
        users.visible(self.rights, "role.assign").get(pk=pk)
        assignment = roles.assign(
            actor=self.rights, membership_id=pk, **valid(AssignmentInput, request)
        )
        return Response({"id": assignment.pk, "warnings": roles.risks(pk)}, status=201)


@header
class AssignmentDetailView(TenantAPIView):
    required = {"DELETE": "role.assign"}

    @extend_schema(responses={204: None})
    def delete(self, request, pk):
        roles.revoke_assignment(pk, actor=self.rights)
        return Response(status=204)


@header
class AssignableRolesView(TenantAPIView):
    """Rôles proposés à qui peut affecter, sans exiger role.view (décision 0002)."""

    required = {"GET": "role.assign"}

    @extend_schema(responses=RoleSerializer(many=True))
    def get(self, request):
        queryset = Role.objects.filter(status=Role.Status.ACTIVE).order_by("name", "id")
        mine = self.rights.scope("role.assign")
        result = []
        for role in queryset.prefetch_related("permissions", "groups"):
            if mine != EVERYWHERE:
                # Proposé s'il est affectable sur au moins un de ses établissements.
                content = rights.role_permissions(role)
                if not any(
                    all(
                        self.rights.has(c, establishment)
                        for c in content
                        if catalogue.PERMISSIONS[c].scope == catalogue.ESTABLISHMENT
                    )
                    for establishment in mine
                ):
                    continue
            result.append(role)
        return Response(
            [
                RoleSerializer(
                    {
                        "id": r.pk,
                        "name": r.name,
                        "description": r.description,
                        "is_locked": r.is_locked,
                        "status": r.status,
                    }
                ).data
                for r in result
            ]
        )


@header
class RoleListView(TenantAPIView):
    required = {"GET": "role.view", "POST": "role.create"}

    @extend_schema(responses=RoleSerializer(many=True))
    def get(self, request):
        # Une seule requête : le décompte des personnes est fait par la base.
        people = (
            RoleAssignment.objects.filter(role=OuterRef("pk"), revoked_at=None)
            .values("role")
            .annotate(total=Count("membership", distinct=True))
            .values("total")
        )
        roles_ = Role.objects.annotate(people=Coalesce(Subquery(people), 0)).order_by("name", "id")
        return Response([role_data(r) for r in roles_])

    @extend_schema(request=RoleInput, responses={201: RoleDetailSerializer})
    def post(self, request):
        role = roles.create_role(actor=self.rights, **valid(RoleInput, request))
        return Response(role_data(role, detail=True), status=201)


@header
class RoleDetailView(TenantAPIView):
    required = {"GET": "role.view", "PATCH": "role.edit"}

    @extend_schema(responses=RoleDetailSerializer)
    def get(self, request, pk):
        return Response(role_data(Role.objects.get(pk=pk), detail=True))

    @extend_schema(request=RoleInput, responses=RoleDetailSerializer)
    def patch(self, request, pk):
        role = roles.update_role(pk, actor=self.rights, **valid(RoleInput, request))
        return Response(role_data(role, detail=True))


@header
class RoleImpactView(TenantAPIView):
    required = {"POST": "role.edit"}

    @extend_schema(request=RoleInput, responses=ImpactSerializer)
    def post(self, request, pk):
        data = valid(RoleInput, request)
        return Response(
            roles.impact(pk, permissions=data["permissions"], groups=data.get("groups", []))
        )


@header
class RoleArchiveView(TenantAPIView):
    required = {"POST": "role.archive"}

    @extend_schema(request=None, responses={204: None})
    def post(self, request, pk):
        roles.archive_role(pk, actor=self.rights)
        return Response(status=204)


@header
class PermissionCatalogueView(TenantAPIView):
    required = {"GET": "role.view"}

    @extend_schema(responses=PermissionSerializer(many=True))
    def get(self, request):
        return Response(PermissionSerializer(catalogue.PERMISSIONS.values(), many=True).data)


@header
class PermissionGroupView(TenantAPIView):
    required = {"GET": "role.view"}

    @extend_schema(responses=GroupSerializer(many=True))
    def get(self, request):
        data = [{"code": code, **group} for code, group in catalogue.GROUPS.items()]
        return Response(GroupSerializer(data, many=True).data)


class MemberSessionSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    user_agent = serializers.CharField()
    ip_address = serializers.IPAddressField(allow_null=True)
    created_at = serializers.DateTimeField()
    last_seen_at = serializers.DateTimeField()


class RevokedSerializer(serializers.Serializer):
    revoked = serializers.IntegerField()


@header
class UserSessionsView(TenantAPIView):
    required = {"GET": "session.view"}

    @extend_schema(responses=MemberSessionSerializer(many=True))
    def get(self, request, pk):
        membership = users.visible(self.rights, "session.view").get(pk=pk)
        rows = sessions.listing(membership.user_id)
        return Response(MemberSessionSerializer(rows, many=True).data)


@header
class RevokeUserSessionsView(TenantAPIView):
    """Ferme toutes les connexions d'un membre, dans toutes ses organisations (identité unique)."""

    required = {"POST": "session.revoke"}

    @extend_schema(request=None, responses=RevokedSerializer)
    def post(self, request, pk):
        membership = users.manageable(self.rights, pk, "session.revoke")
        count = sessions.revoke(membership.user_id)
        sessions.announce(membership.user_id)
        return Response({"revoked": count})
