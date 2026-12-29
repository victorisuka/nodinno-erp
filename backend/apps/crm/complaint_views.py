"""Réclamations et tableau de bord : /api/v1/crm/complaints… (spécifications du CRM, 9 et 13.2)."""

from django.http import HttpResponse
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.exceptions import PermissionDenied
from rest_framework.parsers import MultiPartParser
from rest_framework.response import Response

from apps.core.errors import NotFound
from apps.core.services import approvals, files, notifications, parameters, uploads
from apps.socle.services import money

from .models import Campaign, Complaint, ComplaintGesture, ComplaintPhoto, ComplaintStep
from .services import complaints, dashboard, profiles
from .views import CrmView, asked, headers, valid

REPORT_REPAIR = "maintenance_request.create"
STATES = ["live", "late", "done"]


def named(user) -> str:
    return f"{user.first_name} {user.last_name}".strip() if user else ""


class ComplaintRowSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    number = serializers.CharField()
    status = serializers.ChoiceField(choices=Complaint.Status.choices)
    priority = serializers.ChoiceField(choices=Complaint.Priority.choices)
    category = serializers.ChoiceField(choices=Complaint.Category.choices, allow_blank=True)
    description = serializers.SerializerMethodField()
    customer_id = serializers.UUIDField(allow_null=True)
    who = serializers.SerializerMethodField(help_text="Le client, ou la personne à retrouver.")
    place = serializers.CharField()
    present = serializers.BooleanField()
    reserved = serializers.BooleanField(help_text="La direction répond elle-même.")
    owner = serializers.SerializerMethodField()
    opened_at = serializers.DateTimeField(source="created_at")
    due_at = serializers.SerializerMethodField(help_text="Échéance qui court, s'il y en a une.")
    escalated = serializers.SerializerMethodField()
    reopened = serializers.IntegerField()

    def _said(self, value) -> str:
        # Un accès du support ne lit pas les réclamations (15.3).
        return "" if self.context.get("support") else value

    def get_description(self, row) -> str:
        return self._said(row.description)

    def get_who(self, row) -> str:
        return self._said(row.customer.display_name if row.customer_id else row.contact_name)

    def get_owner(self, row) -> str:
        return named(row.owner)

    def get_due_at(self, row) -> serializers.DateTimeField(allow_null=True):
        return complaints.due_at(row)

    def get_escalated(self, row) -> bool:
        return row.escalated_at is not None


class ComplaintStepSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    kind = serializers.ChoiceField(choices=ComplaintStep.Kind.choices)
    body = serializers.SerializerMethodField()
    detail = serializers.CharField()
    author = serializers.SerializerMethodField()
    at = serializers.DateTimeField(source="created_at")

    def get_body(self, row) -> str:
        return "" if self.context.get("support") else row.body

    def get_author(self, row) -> str:
        return named(row.author)


class ComplaintGestureSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    kind = serializers.ChoiceField(choices=ComplaintGesture.Kind.choices)
    amount = serializers.SerializerMethodField()
    currency = serializers.CharField()
    reason = serializers.SerializerMethodField()
    status = serializers.ChoiceField(choices=ComplaintGesture.Status.choices)
    reference = serializers.CharField()
    requested_by = serializers.SerializerMethodField()

    def get_amount(self, row) -> str:
        return str(money.quantize(row.amount, row.currency))

    def get_reason(self, row) -> str:
        return "" if self.context.get("support") else row.reason

    def get_requested_by(self, row) -> str:
        return named(row.requested_by)


class ComplaintSerializer(ComplaintRowSerializer):
    version = serializers.IntegerField()
    origin = serializers.ChoiceField(choices=Complaint.Origin.choices)
    contact_name = serializers.SerializerMethodField()
    opened_by = serializers.SerializerMethodField()
    photos = serializers.SerializerMethodField()
    # Le reste ne se lit qu'avec le droit de traiter.
    full = serializers.SerializerMethodField(help_text="Le lecteur traite les réclamations.")
    may_reply = serializers.SerializerMethodField()
    owner_id = serializers.SerializerMethodField()
    implicated_id = serializers.SerializerMethodField()
    implicated = serializers.SerializerMethodField()
    cause = serializers.SerializerMethodField()
    repair_ref = serializers.CharField()
    steps = serializers.SerializerMethodField()
    gestures = serializers.SerializerMethodField()

    @property
    def handles(self) -> bool:
        return self.context["handles"]

    def get_contact_name(self, row) -> str:
        return self._said(row.contact_name)

    def get_opened_by(self, row) -> str:
        return named(row.opened_by)

    def get_photos(self, row) -> serializers.ListField(child=serializers.UUIDField()):
        if self.context.get("support"):
            return []
        return [photo.pk for photo in row.photos.order_by("created_at")]

    def get_full(self, row) -> bool:
        return self.handles

    def get_may_reply(self, row) -> bool:
        return self.handles and (not row.reserved or self.context["directs"])

    def get_owner_id(self, row) -> serializers.UUIDField(allow_null=True):
        return row.owner_id if self.handles else None

    def get_implicated_id(self, row) -> serializers.UUIDField(allow_null=True):
        return row.implicated_id if self.handles else None

    def get_implicated(self, row) -> str:
        return named(row.implicated) if self.handles else ""

    def get_cause(self, row) -> str:
        return self._said(row.cause) if self.handles else ""

    def get_steps(self, row) -> ComplaintStepSerializer(many=True):
        rows = row.steps.select_related("author").order_by("created_at", "pk")
        found = rows if self.handles else []
        return ComplaintStepSerializer(found, many=True, context=self.context).data

    def get_gestures(self, row) -> ComplaintGestureSerializer(many=True):
        rows = row.gestures.select_related("requested_by").order_by("created_at")
        found = rows if self.handles else []
        return ComplaintGestureSerializer(found, many=True, context=self.context).data


class ComplaintFilter(serializers.Serializer):
    state = serializers.ChoiceField(choices=STATES, required=False, default="")
    mine = serializers.BooleanField(required=False, default=False)
    customer = serializers.UUIDField(required=False, default=None)
    search = serializers.CharField(required=False, default="", allow_blank=True, max_length=100)


class ComplaintInput(serializers.Serializer):
    description = serializers.CharField(max_length=1000)
    place = serializers.CharField(max_length=100)
    customer_id = serializers.UUIDField(required=False, allow_null=True, default=None)
    contact_name = serializers.CharField(
        max_length=100, required=False, allow_blank=True, default=""
    )
    origin = serializers.ChoiceField(
        choices=Complaint.Origin.choices, required=False, default=Complaint.Origin.SPOKEN
    )
    category = serializers.ChoiceField(
        choices=Complaint.Category.choices, required=False, allow_blank=True, default=""
    )
    present = serializers.BooleanField(required=False, default=True)
    danger = serializers.BooleanField(required=False, default=False, help_text="Sécurité ou vol")
    blocking = serializers.BooleanField(
        required=False, default=False, help_text="Chambre inutilisable"
    )
    reserved = serializers.BooleanField(
        required=False, default=False, help_text="Blessure, indemnité ou menace de procédure"
    )
    source_module = serializers.ChoiceField(
        choices=complaints.SOURCES, required=False, allow_blank=True, default=""
    )
    source_ref = serializers.CharField(max_length=100, required=False, allow_blank=True, default="")


class ComplaintVersionInput(serializers.Serializer):
    version = serializers.IntegerField()


class ComplaintEdit(ComplaintVersionInput):
    category = serializers.ChoiceField(choices=Complaint.Category.choices, allow_blank=True)
    priority = serializers.ChoiceField(choices=Complaint.Priority.choices)
    place = serializers.CharField(max_length=100)
    reserved = serializers.BooleanField()
    customer_id = serializers.UUIDField(required=False, allow_null=True, default=None)
    contact_name = serializers.CharField(
        max_length=100, required=False, allow_blank=True, default=""
    )
    implicated_id = serializers.UUIDField(required=False, allow_null=True, default=None)


class ComplaintAssignInput(ComplaintVersionInput):
    owner_id = serializers.UUIDField(
        required=False, allow_null=True, default=None, help_text="Vide : soi-même"
    )


class ComplaintActionInput(ComplaintVersionInput):
    body = serializers.CharField(max_length=1000)


class ComplaintReplyInput(ComplaintActionInput):
    channel = serializers.ChoiceField(choices=complaints.CHANNELS)


class ComplaintReasonInput(ComplaintVersionInput):
    reason = serializers.CharField(max_length=1000)


class ComplaintResolveInput(ComplaintVersionInput):
    category = serializers.ChoiceField(choices=Complaint.Category.choices)
    cause = serializers.CharField(max_length=500, allow_blank=True)


class ComplaintGestureInput(ComplaintVersionInput):
    kind = serializers.ChoiceField(choices=ComplaintGesture.Kind.choices)
    amount = serializers.DecimalField(max_digits=16, decimal_places=2)
    reason = serializers.CharField(max_length=300)


class GestureDoneInput(serializers.Serializer):
    reference = serializers.CharField(max_length=100)


class ComplaintRepairInput(ComplaintVersionInput):
    description = serializers.CharField(max_length=500)
    location_id = serializers.UUIDField()
    family_id = serializers.UUIDField()
    blocking = serializers.BooleanField(required=False, default=False)


class ComplaintPhotoInput(serializers.Serializer):
    file = serializers.FileField()


class ComplaintBase(CrmView):
    def handles(self) -> bool:
        return self.rights.has(complaints.HANDLE, self.establishment_id)

    def directs(self) -> bool:
        return self.rights.has(complaints.DIRECT, self.establishment_id)

    def readable(self):
        return complaints.readable(self.rights, self.request.user.pk, self.establishment_id)

    def own(self, pk):
        """Un dossier se traite depuis son établissement ; illisible, il n'existe pas."""
        if not self.readable().filter(pk=pk).exists():
            raise NotFound
        return pk

    @property
    def seen(self) -> dict:
        return {
            "support": self.support is not None,
            "handles": self.handles(),
            "directs": self.directs(),
        }

    def shown(self, pk, status=200):
        # Relu sans filtre : qui vient de citer une personne garde sa réponse.
        rows = Complaint.objects.select_related(
            "customer", "owner", "opened_by", "implicated", "establishment"
        )
        return Response(ComplaintSerializer(rows.get(pk=pk), context=self.seen).data, status=status)


@headers
class ComplaintListView(ComplaintBase):
    required = {"GET": complaints.VIEW, "POST": complaints.CREATE}

    @extend_schema(parameters=[ComplaintFilter], responses=ComplaintRowSerializer(many=True))
    def get(self, request):
        wanted = asked(ComplaintFilter, request)
        rows = complaints.listing(
            self.readable(),
            state=wanted["state"],
            mine=wanted["mine"],
            customer_id=wanted["customer"],
            search=wanted["search"],
            user_id=request.user.pk,
        )
        return self.paged(
            request,
            rows,
            lambda page: ComplaintRowSerializer(page, many=True, context=self.seen).data,
        )

    @extend_schema(request=ComplaintInput, responses={201: ComplaintSerializer})
    def post(self, request):
        row = complaints.create(self.establishment_id, **valid(ComplaintInput, request))
        return self.shown(row.pk, 201)


class ComplaintPersonSerializer(serializers.Serializer):
    id = serializers.UUIDField(source="user_id")
    name = serializers.SerializerMethodField()

    def get_name(self, member) -> str:
        return named(member.user)


class ComplaintOptionsSerializer(serializers.Serializer):
    owners = ComplaintPersonSerializer(many=True, help_text="Qui peut traiter un dossier.")
    staff = ComplaintPersonSerializer(many=True, help_text="Qui peut être mis en cause.")
    currency = serializers.CharField()
    threshold = serializers.CharField(help_text="Au-dessus, un geste demande un accord.")
    repairs = serializers.BooleanField(help_text="Le lecteur peut signaler une panne ici.")


@headers
class ComplaintOptionsView(ComplaintBase):
    required = {"GET": complaints.HANDLE}

    @extend_schema(responses=ComplaintOptionsSerializer)
    def get(self, request):
        here = self.establishment_id
        return Response(
            ComplaintOptionsSerializer(
                {
                    "owners": notifications.holders(complaints.HANDLE, here),
                    "staff": notifications.holders(complaints.CREATE, here),
                    "currency": approvals.currency_of(here),
                    "threshold": str(parameters.get(complaints.THRESHOLD, here)),
                    "repairs": complaints.repairs_here(here)
                    and self.rights.has(REPORT_REPAIR, here),
                }
            ).data
        )


@headers
class ComplaintView(ComplaintBase):
    required = {"GET": complaints.VIEW, "PUT": complaints.HANDLE}

    @extend_schema(responses=ComplaintSerializer)
    def get(self, request, pk):
        return self.shown(self.own(pk))

    @extend_schema(request=ComplaintEdit, responses=ComplaintSerializer)
    def put(self, request, pk):
        complaints.edit(self.own(pk), directs=self.directs(), **valid(ComplaintEdit, request))
        return self.shown(pk)


@headers
class ComplaintAssignView(ComplaintBase):
    required = {"POST": complaints.HANDLE}

    @extend_schema(request=ComplaintAssignInput, responses=ComplaintSerializer)
    def post(self, request, pk):
        complaints.assign(self.own(pk), **valid(ComplaintAssignInput, request))
        return self.shown(pk)


@headers
class ComplaintActionView(ComplaintBase):
    required = {"POST": complaints.HANDLE}

    @extend_schema(request=ComplaintActionInput, responses=ComplaintSerializer)
    def post(self, request, pk):
        complaints.act(self.own(pk), **valid(ComplaintActionInput, request))
        return self.shown(pk)


@headers
class ComplaintReplyView(ComplaintBase):
    required = {"POST": complaints.HANDLE}

    @extend_schema(request=ComplaintReplyInput, responses=ComplaintSerializer)
    def post(self, request, pk):
        complaints.reply(
            self.own(pk), directs=self.directs(), **valid(ComplaintReplyInput, request)
        )
        return self.shown(pk)


@headers
class ComplaintResolveView(ComplaintBase):
    required = {"POST": complaints.HANDLE}

    @extend_schema(request=ComplaintResolveInput, responses=ComplaintSerializer)
    def post(self, request, pk):
        complaints.resolve(self.own(pk), **valid(ComplaintResolveInput, request))
        return self.shown(pk)


@headers
class ComplaintEscalateView(ComplaintBase):
    required = {"POST": complaints.HANDLE}

    @extend_schema(request=ComplaintReasonInput, responses=ComplaintSerializer)
    def post(self, request, pk):
        complaints.escalate(self.own(pk), **valid(ComplaintReasonInput, request))
        return self.shown(pk)


@headers
class ComplaintReopenView(ComplaintBase):
    required = {"POST": complaints.HANDLE}

    @extend_schema(request=ComplaintReasonInput, responses=ComplaintSerializer)
    def post(self, request, pk):
        complaints.reopen(self.own(pk), **valid(ComplaintReasonInput, request))
        return self.shown(pk)


@headers
class ComplaintCloseView(ComplaintBase):
    required = {"POST": complaints.CLOSE}

    @extend_schema(request=ComplaintVersionInput, responses=ComplaintSerializer)
    def post(self, request, pk):
        complaints.close(self.own(pk), **valid(ComplaintVersionInput, request))
        return self.shown(pk)


@headers
class ComplaintRepairView(ComplaintBase):
    """D'un geste, la demande de maintenance ; il faut aussi le droit de signaler une panne."""

    required = {"POST": complaints.HANDLE}

    @extend_schema(request=ComplaintRepairInput, responses=ComplaintSerializer)
    def post(self, request, pk):
        if not self.rights.has(REPORT_REPAIR, self.establishment_id):
            raise PermissionDenied
        complaints.repair(self.own(pk), **valid(ComplaintRepairInput, request))
        return self.shown(pk)


@headers
class ComplaintGestureView(ComplaintBase):
    required = {"POST": complaints.HANDLE}

    @extend_schema(request=ComplaintGestureInput, responses=ComplaintSerializer)
    def post(self, request, pk):
        complaints.ask_gesture(self.own(pk), **valid(ComplaintGestureInput, request))
        return self.shown(pk)


class _GestureView(ComplaintBase):
    def found(self, pk):
        gesture = ComplaintGesture.objects.get(pk=pk)
        self.own(gesture.complaint_id)
        return gesture


@headers
class GestureDoneView(_GestureView):
    required = {"POST": complaints.HANDLE}

    @extend_schema(request=GestureDoneInput, responses=ComplaintSerializer)
    def post(self, request, pk):
        gesture = self.found(pk)
        complaints.end_gesture(gesture.pk, **valid(GestureDoneInput, request))
        return self.shown(gesture.complaint_id)


@headers
class GestureDropView(_GestureView):
    required = {"POST": complaints.HANDLE}

    @extend_schema(request=None, responses=ComplaintSerializer)
    def post(self, request, pk):
        gesture = self.found(pk)
        complaints.end_gesture(gesture.pk, dropped=True)
        return self.shown(gesture.complaint_id)


@headers
class ComplaintPhotoListView(ComplaintBase):
    required = {"POST": complaints.CREATE}
    parser_classes = [MultiPartParser]

    @extend_schema(
        request={"multipart/form-data": ComplaintPhotoInput}, responses=ComplaintSerializer
    )
    def post(self, request, pk):
        self.own(pk)
        content = valid(ComplaintPhotoInput, request)["file"].read(uploads.MAX_BYTES + 1)
        complaints.add_photo(pk, content)
        return self.shown(pk)


@headers
class ComplaintPhotoView(ComplaintBase):
    required = {"GET": complaints.VIEW}

    @extend_schema(responses={(200, "image/jpeg"): OpenApiTypes.BINARY})
    def get(self, request, pk):
        photo = ComplaintPhoto.objects.select_related("file").get(pk=pk)
        self.own(photo.complaint_id)
        if self.support is not None:
            raise NotFound
        response = HttpResponse(files.read(photo.file), content_type=photo.file.content_type)
        response["X-Content-Type-Options"] = "nosniff"
        response["Content-Disposition"] = f'inline; filename="{photo.pk}"'
        return response


# Tableau de bord (E233).


class ComplaintCategoryCountSerializer(serializers.Serializer):
    category = serializers.ChoiceField(choices=Complaint.Category.choices)
    count = serializers.IntegerField()


class DashboardComplaintsSerializer(serializers.Serializer):
    open = serializers.IntegerField(help_text="Sans responsable")
    live = serializers.IntegerField()
    late = serializers.IntegerField()
    rows = ComplaintRowSerializer(many=True, help_text="Les plus en retard")
    opened = serializers.IntegerField(help_text="Ouvertes sur la période")
    judged = serializers.IntegerField(help_text="Dont le délai de réponse est jugé")
    in_time = serializers.IntegerField()
    stays = serializers.IntegerField()
    per_100_stays = serializers.FloatField(allow_null=True)
    categories = ComplaintCategoryCountSerializer(many=True)


class DashboardRequestsSerializer(serializers.Serializer):
    open = serializers.IntegerField()
    due_on = serializers.DateField(allow_null=True)


class DashboardCampaignSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    name = serializers.CharField()
    status = serializers.ChoiceField(choices=Campaign.Status.choices)
    scheduled_at = serializers.DateTimeField(allow_null=True)
    reached = serializers.IntegerField()
    waiting = serializers.IntegerField()


class DashboardOpinionsSerializer(serializers.Serializer):
    count = serializers.IntegerField(help_text="Réponses de la période")
    weak = serializers.BooleanField()
    score = serializers.IntegerField(allow_null=True)
    to_read = serializers.IntegerField(help_text="Notes basses commentées, sans suite")
    to_answer = serializers.IntegerField(help_text="Avis publics sans réponse")


class CrmDashboardSerializer(serializers.Serializer):
    period_days = serializers.IntegerField()
    guests = serializers.IntegerField(help_text="Clients ayant séjourné en 12 mois")
    returning = serializers.IntegerField()
    complaints = DashboardComplaintsSerializer(allow_null=True)
    requests = DashboardRequestsSerializer(allow_null=True)
    campaigns = DashboardCampaignSerializer(many=True, allow_null=True)
    opinions = DashboardOpinionsSerializer(allow_null=True)


@headers
class DashboardView(ComplaintBase):
    required = {"GET": profiles.VIEW}

    @extend_schema(responses=CrmDashboardSerializer)
    def get(self, request):
        found = dashboard.of(self.establishment_id, self.rights, request.user.pk)
        return Response(CrmDashboardSerializer(found, context=self.seen).data)
