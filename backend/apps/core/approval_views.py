"""Boîte des approbations, circuits et délégations, communs aux modules (décision 0061)."""

from django.db import transaction
from django.db.models import Q
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import serializers
from rest_framework.response import Response

from . import catalogue
from .context import current, tenant_context
from .errors import NotFound
from .errors_identity import Refused
from .models import (
    Approval,
    ApprovalDecision,
    ApprovalDelegation,
    ApprovalPolicy,
    Establishment,
    Membership,
)
from .services import approvals, audit, modules, rights
from .settings_views import header, valid
from .tenant import REFUSALS, TenantAPIView

CLOSED_SHOWN = 100


class ApprovalStepSerializer(serializers.Serializer):
    position = serializers.IntegerField()
    role_name = serializers.CharField()
    asked_at = serializers.DateTimeField(allow_null=True)
    late = serializers.BooleanField()


class ApprovalDecisionSerializer(serializers.Serializer):
    position = serializers.IntegerField()
    outcome = serializers.ChoiceField(choices=ApprovalDecision.Outcome.choices)
    user_name = serializers.CharField()
    behalf_name = serializers.CharField()
    comment = serializers.CharField()
    decided_at = serializers.DateTimeField()


class ApprovalItemSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    kind = serializers.CharField()
    label = serializers.CharField()
    route = serializers.CharField()
    object_id = serializers.UUIDField()
    object_version = serializers.IntegerField()
    reference = serializers.CharField()
    title = serializers.CharField()
    amount = serializers.CharField()
    currency = serializers.CharField()
    establishment_name = serializers.CharField()
    requested_by_name = serializers.CharField()
    created_at = serializers.DateTimeField()
    closed_at = serializers.DateTimeField(allow_null=True)
    status = serializers.ChoiceField(choices=Approval.Status.choices)
    late = serializers.BooleanField()
    can_decide = serializers.BooleanField()
    behalf_name = serializers.CharField()
    steps = ApprovalStepSerializer(many=True)
    decisions = ApprovalDecisionSerializer(many=True)


class ApprovalAnswerInput(serializers.Serializer):
    outcome = serializers.ChoiceField(choices=ApprovalDecision.Outcome.choices)
    comment = serializers.CharField(max_length=500, required=False, allow_blank=True, default="")


class CircuitRoleSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    name = serializers.CharField()
    limit = serializers.CharField(allow_null=True)


class CircuitTierSerializer(serializers.Serializer):
    up_to = serializers.CharField(allow_null=True)
    steps = serializers.ListField(child=serializers.UUIDField())


class CircuitSerializer(serializers.Serializer):
    establishment_id = serializers.UUIDField(allow_null=True)
    establishment_name = serializers.CharField()
    currency = serializers.CharField()
    editable = serializers.BooleanField()
    version = serializers.IntegerField()
    tiers = CircuitTierSerializer(many=True)


class CircuitKindSerializer(serializers.Serializer):
    kind = serializers.CharField()
    label = serializers.CharField()
    roles = CircuitRoleSerializer(many=True)
    circuits = CircuitSerializer(many=True)


class CircuitTierInput(serializers.Serializer):
    up_to = serializers.DecimalField(max_digits=18, decimal_places=4, allow_null=True)
    steps = serializers.ListField(child=serializers.UUIDField())


class CircuitInput(serializers.Serializer):
    establishment_id = serializers.UUIDField(allow_null=True)
    version = serializers.IntegerField(min_value=0)
    # Vide : l'établissement reprend le circuit de l'organisation.
    tiers = CircuitTierInput(many=True)


class DelegationSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    delegator_name = serializers.CharField()
    delegate_name = serializers.CharField()
    mine = serializers.BooleanField()
    starts_on = serializers.DateField()
    ends_on = serializers.DateField()
    reason = serializers.CharField()


class DelegateSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    name = serializers.CharField()


class DelegationsSerializer(serializers.Serializer):
    today = serializers.DateField()
    delegations = DelegationSerializer(many=True)
    candidates = DelegateSerializer(many=True)


class DelegationInput(serializers.Serializer):
    delegate_id = serializers.UUIDField()
    starts_on = serializers.DateField()
    ends_on = serializers.DateField()
    reason = serializers.CharField(max_length=200, required=False, allow_blank=True, default="")


def text(value):
    return None if value is None else str(value)


class ApprovalBase(TenantAPIView):
    """Les droits dépendent du type de pièce : l'adhésion ouvre la route, le service filtre."""

    @property
    def membership_id(self):
        return self.membership.pk if self.membership else None

    def visible(self):
        """Demandes des lieux où la personne approuve, et celles qu'elle a faites."""
        situation = modules.situation()
        shown = Q(requested_by_id=current().user_id)
        for kind in catalogue.APPROVALS.values():
            places = [
                place
                for place in situation.places
                if modules.allows(self.rights, kind.permission, place, situation)
            ]
            shown |= Q(kind=kind.code, establishment_id__in=places)
        return Approval.objects.filter(shown)

    def shown(self, rows, people) -> list[dict]:
        rows = list(rows)
        people_ids = {row.requested_by_id for row in rows}
        for row in rows:
            for decision in row.decisions.all():
                people_ids |= {decision.user_id, decision.on_behalf_of_id}
        names = approvals.names(people_ids)
        situation = modules.situation()
        return [self.item(row, people, names, situation) for row in rows]

    def item(self, row, people, names, situation) -> dict:
        kind = catalogue.APPROVALS[row.kind]
        step = approvals.open_step(row)
        power = None
        if step and situation.refusal(kind.permission, row.establishment_id) is None:
            power = approvals.standing(row, step, self.membership_id, people)
        able = isinstance(power, approvals.Power)
        behalf = approvals.names([power.behalf.user_id]) if able and power.behalf else {}
        positions = {s.pk: s.position for s in row.steps.all()}
        return {
            "id": row.pk,
            "kind": row.kind,
            "label": kind.label,
            "route": kind.route,
            "object_id": row.object_id,
            "object_version": row.object_version,
            "reference": row.reference,
            "title": row.title,
            "amount": str(row.amount),
            "currency": row.currency,
            "establishment_name": row.establishment.name,
            "requested_by_name": names.get(row.requested_by_id, ""),
            "created_at": row.created_at,
            "closed_at": row.closed_at,
            "status": row.status,
            "late": bool(step and approvals.late(step)),
            "can_decide": able,
            "behalf_name": next(iter(behalf.values()), ""),
            "steps": [
                {
                    "position": s.position,
                    "role_name": s.role_name,
                    "asked_at": s.asked_at,
                    "late": approvals.late(s),
                }
                for s in row.steps.all()
            ],
            "decisions": [
                {
                    "position": positions[d.step_id],
                    "outcome": d.outcome,
                    "user_name": names.get(d.user_id, ""),
                    "behalf_name": names.get(d.on_behalf_of_id, ""),
                    "comment": d.comment,
                    "decided_at": d.created_at,
                }
                for d in row.decisions.all()
            ],
        }


@header
class ApprovalInboxView(ApprovalBase):
    required = {"GET": None}

    @extend_schema(
        operation_id="approvals_inbox",
        parameters=[
            OpenApiParameter(
                "view", str, enum=["todo", "pending", "closed"], description="todo par défaut"
            )
        ],
        responses=ApprovalItemSerializer(many=True),
    )
    def get(self, request):
        """À décider par moi, en attente, ou les 100 dernières closes."""
        view = request.query_params.get("view", "todo")
        rows = (
            self.visible()
            .select_related("establishment")
            .prefetch_related("steps", "decisions")
            .order_by("created_at")
        )
        if view == "closed":
            rows = rows.exclude(status="en_attente").order_by("-closed_at")[:CLOSED_SHOWN]
        else:
            rows = rows.filter(status="en_attente")
        found = self.shown(rows, approvals.People.load())
        if view == "todo":
            found = [row for row in found if row["can_decide"]]
        return Response(ApprovalItemSerializer(found, many=True).data)


@header
class ApprovalDecideView(ApprovalBase):
    required = {"POST": None}
    _attempt = None

    def dispatch(self, request, *args, **kwargs):
        response = super().dispatch(request, *args, **kwargs)
        # Une tentative refusée reste dans le journal, malgré l'annulation (Achats, 12.2).
        if self._attempt:
            organisation_id, approval, code = self._attempt
            with tenant_context(organisation_id=organisation_id, user_id=request.user.pk):
                audit.record("approval.denied", approval, after={"reason": code})
        return response

    @extend_schema(request=ApprovalAnswerInput, responses=ApprovalItemSerializer)
    def post(self, request, pk):
        data = valid(ApprovalAnswerInput, request)
        approval = self.visible().get(pk=pk)
        if self.membership is None:
            raise NotFound  # Un technicien n'approuve jamais à la place d'un membre.
        permission = catalogue.APPROVALS[approval.kind].permission
        refusal = modules.situation().refusal(permission, approval.establishment_id)
        if refusal:
            raise REFUSALS[refusal]
        try:
            decided = approvals.decide(
                pk, data["outcome"], membership_id=self.membership.pk, comment=data["comment"]
            )
        except Refused as error:
            code = error.get_codes()
            if code in approvals.REASONS:
                self._attempt = (current().organisation_id, approval, code)
            raise
        found = self.shown([decided], approvals.People.load())[0]
        return Response(ApprovalItemSerializer(found).data)


@header
class ApprovalPolicyListView(ApprovalBase):
    required = {"GET": None}

    @extend_schema(responses=CircuitKindSerializer(many=True))
    def get(self, request):
        """Circuits des types de pièces que la personne règle quelque part."""
        return Response(CircuitKindSerializer(self.listing(), many=True).data)

    def listing(self) -> list[dict]:
        situation = modules.situation()
        found = []
        for kind in catalogue.APPROVALS.values():
            places = [
                row
                for row in Establishment.objects.order_by("name")
                if modules.allows(self.rights, kind.manage, row.pk, situation)
            ]
            if not places:
                continue
            policies = {
                row.establishment_id: row for row in ApprovalPolicy.objects.filter(kind=kind.code)
            }
            everywhere = self.rights.scope(kind.manage) == rights.EVERYWHERE
            found.append(
                {
                    "kind": kind.code,
                    "label": kind.label,
                    "roles": [
                        {"id": role.pk, "name": role.name, "limit": text(limit)}
                        for role, limit in approvals.eligible_roles(kind)
                    ],
                    "circuits": [
                        self.circuit(kind, None, "", policies.get(None), everywhere),
                        *(
                            self.circuit(kind, p.pk, p.name, policies.get(p.pk), True)
                            for p in places
                        ),
                    ],
                }
            )
        return found

    def circuit(self, kind, establishment_id, name, policy, editable) -> dict:
        return {
            "establishment_id": establishment_id,
            "establishment_name": name,
            "currency": approvals.unit_of(kind, establishment_id),
            "editable": editable,
            "version": policy.version if policy else 0,
            "tiers": [
                {"up_to": text(tier["up_to"]), "steps": [role.pk for role in tier["steps"]]}
                for tier in (approvals.tiers(policy) if policy else [])
            ],
        }


@header
class ApprovalPolicyView(ApprovalPolicyListView):
    http_method_names = ["put", "options"]
    required = {"PUT": None}

    @extend_schema(request=CircuitInput, responses=CircuitKindSerializer(many=True))
    def put(self, request, kind):
        data = valid(CircuitInput, request)
        found = catalogue.APPROVALS.get(kind)
        if found is None or not self.rights.has(found.manage):
            raise NotFound
        place = data["establishment_id"]
        if place is not None:
            self.in_perimeter(place, found.manage)
            refusal = modules.situation().refusal(found.manage, place)
            if refusal:
                raise REFUSALS[refusal]
        options = {"version": data["version"], "actor": self.rights}
        with transaction.atomic():
            if data["tiers"] or place is None:
                approvals.set_policy(kind, place, data["tiers"], **options)
            else:
                approvals.remove_policy(kind, place, **options)
        return Response(CircuitKindSerializer(self.listing(), many=True).data)


@header
class ApprovalDelegationListView(ApprovalBase):
    required = {"GET": None, "POST": None}

    def listing(self) -> dict:
        rows = ApprovalDelegation.objects.filter(
            revoked_at=None, ends_on__gte=approvals.today()
        ).order_by("starts_on")
        if not self.rights.is_admin:
            rows = rows.filter(
                Q(delegator_id=self.membership_id) | Q(delegate_id=self.membership_id)
            )
        candidates = approvals.delegates(self.membership_id) if self.membership else []
        rows = list(rows.select_related("delegator", "delegate"))
        members: list[Membership] = [*candidates]
        for row in rows:
            members += [row.delegator, row.delegate]
        names = approvals.names([m.user_id for m in members])
        return {
            "today": approvals.today(),
            "delegations": [
                {
                    "id": row.pk,
                    "delegator_name": names.get(row.delegator.user_id, ""),
                    "delegate_name": names.get(row.delegate.user_id, ""),
                    "mine": row.delegator_id == self.membership_id,
                    "starts_on": row.starts_on,
                    "ends_on": row.ends_on,
                    "reason": row.reason,
                }
                for row in rows
            ],
            "candidates": sorted(
                ({"id": m.pk, "name": names.get(m.user_id, "")} for m in candidates),
                key=lambda c: c["name"],
            ),
        }

    @extend_schema(responses=DelegationsSerializer)
    def get(self, request):
        return Response(DelegationsSerializer(self.listing()).data)

    @extend_schema(request=DelegationInput, responses={201: DelegationsSerializer})
    def post(self, request):
        data = valid(DelegationInput, request)
        if self.membership is None:
            raise NotFound
        approvals.delegate(self.membership, data.pop("delegate_id"), **data)
        return Response(DelegationsSerializer(self.listing()).data, status=201)


@header
class ApprovalDelegationRevokeView(ApprovalBase):
    required = {"POST": None}

    @extend_schema(request=None, responses={204: None})
    def post(self, request, pk):
        approvals.revoke(pk, membership_id=self.membership_id, is_admin=self.rights.is_admin)
        return Response(status=204)
