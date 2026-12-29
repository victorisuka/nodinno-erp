"""Segments de clients : /api/v1/crm/segments… (spécifications du CRM, 6 et 13.2)."""

from decimal import Decimal

from django.http import HttpResponse
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.response import Response

from apps.core.errors import NotFound
from apps.socle.services import customers as customer_files
from apps.socle.services import history

from .complaint_views import named
from .models import Purpose, Segment
from .services import criteria, profiles, segments
from .views import CrmView, asked, headers, valid

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


# Règle.


class SegmentCriterionSerializer(serializers.Serializer):
    # Un code inconnu est refusé par le service, avec sa raison (CRITERE_INTERDIT).
    criterion = serializers.CharField(max_length=30)
    op = serializers.ChoiceField(choices=criteria.OPERATORS, required=False)
    value = serializers.RegexField(r"^\d{1,10}(\.\d{1,4})?$", required=False)
    unit = serializers.ChoiceField(choices=criteria.UNITS, required=False)
    months = serializers.IntegerField(required=False, allow_null=True)
    choices = serializers.ListField(
        child=serializers.CharField(max_length=120), required=False, max_length=100
    )


class SegmentGroupSerializer(serializers.Serializer):
    match = serializers.ChoiceField(choices=criteria.MATCHES)
    exclude = serializers.BooleanField()
    criteria = SegmentCriterionSerializer(many=True, max_length=50)


class SegmentRuleSerializer(serializers.Serializer):
    match = serializers.ChoiceField(choices=criteria.MATCHES)
    groups = SegmentGroupSerializer(many=True, max_length=50)

    def validate(self, rule):
        for group in rule["groups"]:
            for row in group["criteria"]:
                if "value" in row:
                    row["value"] = Decimal(row["value"])
        return rule


# Lecture.


class SegmentRowSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    name = serializers.CharField()
    status = serializers.ChoiceField(choices=Segment.Status.choices)
    establishment = serializers.SerializerMethodField(help_text="Vide : tout le groupe.")
    size = serializers.IntegerField(allow_null=True)
    counted_at = serializers.DateTimeField(allow_null=True)
    entered = serializers.IntegerField(help_text="Entrés depuis trente jours.")
    left = serializers.IntegerField(help_text="Sortis depuis trente jours.")
    lists = serializers.IntegerField(source="frozen", help_text="Listes figées.")

    def get_establishment(self, row) -> str:
        return row.establishment.name if row.establishment_id else ""


class SegmentPaidSerializer(serializers.Serializer):
    amount = serializers.CharField()
    currency = serializers.CharField()
    complete = serializers.BooleanField(
        help_text="Faux : une facture sans taux de change n'est pas comptée."
    )


class SegmentFrozenListSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    name = serializers.CharField()
    size = serializers.IntegerField()
    created_at = serializers.DateTimeField()
    author = serializers.SerializerMethodField()

    def get_author(self, row) -> str:
        return named(row.author)


class SegmentSerializer(SegmentRowSerializer):
    version = serializers.IntegerField()
    rule = SegmentRuleSerializer()
    rule_version = serializers.IntegerField()
    labels = serializers.SerializerMethodField(help_text="Nom de chaque valeur citée.")
    paid = serializers.SerializerMethodField(help_text="Payé sur douze mois, dès cinq personnes.")
    currency = serializers.SerializerMethodField(help_text="Devise des montants de la règle.")
    frozen_lists = SegmentFrozenListSerializer(source="shown_lists", many=True)
    may_edit = serializers.SerializerMethodField()
    may_export = serializers.SerializerMethodField()
    may_see_people = serializers.SerializerMethodField()

    def _may(self, code, row) -> bool:
        return segments.may(self.context["rights"], code, row.establishment_id)

    def get_labels(self, row) -> dict[str, str]:
        return segments.labels(row)

    def get_currency(self, row) -> str:
        return history.base_currency()

    def get_paid(self, row) -> SegmentPaidSerializer(allow_null=True):
        return segments.total_paid(self.context["rights"], row)

    def get_may_edit(self, row) -> bool:
        return self._may(segments.CREATE, row)

    def get_may_export(self, row) -> bool:
        return self._may(segments.EXPORT, row)

    def get_may_see_people(self, row) -> bool:
        return self._may(profiles.VIEW, row)


class SegmentFilter(serializers.Serializer):
    status = serializers.ChoiceField(choices=Segment.Status.choices, required=False, default="")


class SegmentInput(serializers.Serializer):
    name = serializers.CharField(max_length=80)
    rule = SegmentRuleSerializer()
    group = serializers.BooleanField(
        default=False, help_text="Tout le groupe, au lieu de l'établissement de l'en-tête."
    )


class SegmentUpdate(serializers.Serializer):
    name = serializers.CharField(max_length=80)
    rule = SegmentRuleSerializer()
    version = serializers.IntegerField()


class SegmentBase(CrmView):
    def own(self, pk):
        """Un segment qu'on ne peut pas lire n'existe pas."""
        if not segments.readable(self.rights).filter(pk=pk).exists():
            raise NotFound
        return pk

    def shown(self, pk, status=200):
        row = segments.one(self.rights, pk)
        return Response(SegmentSerializer(row, context={"rights": self.rights}).data, status)


@headers
class SegmentListView(SegmentBase):
    required = {"GET": segments.VIEW, "POST": segments.CREATE}

    @extend_schema(parameters=[SegmentFilter], responses=SegmentRowSerializer(many=True))
    def get(self, request):
        rows = segments.listing(self.rights, **asked(SegmentFilter, request))
        return self.paged(request, rows, lambda page: SegmentRowSerializer(page, many=True).data)

    @extend_schema(request=SegmentInput, responses={201: SegmentSerializer})
    def post(self, request):
        data = valid(SegmentInput, request)
        row = segments.create(
            self.rights,
            name=data["name"],
            rule=data["rule"],
            establishment_id=None if data["group"] else self.establishment_id,
        )
        return self.shown(row.pk, 201)


# Composer.


class SegmentCriterionShapeSerializer(serializers.Serializer):
    code = serializers.CharField()
    family = serializers.CharField()
    count = serializers.BooleanField(help_text="« au moins 4 »")
    since = serializers.BooleanField(help_text="« depuis moins de 60 jours »")
    period = serializers.BooleanField(help_text="Accepte « sur 12 mois ».")
    choices = serializers.CharField(help_text="Liste où prendre les valeurs ; vide : aucune.")
    optional = serializers.BooleanField(help_text="Sans valeur choisie : toutes.")


class SegmentProvidedSerializer(serializers.Serializer):
    code = serializers.CharField()
    rule = SegmentRuleSerializer()


class SegmentOptionsSerializer(serializers.Serializer):
    choices = serializers.DictField(
        child=serializers.DictField(child=serializers.CharField(allow_blank=True)),
        help_text="Par liste, chaque valeur et son nom ; vide : l'écran le traduit.",
    )
    criteria = SegmentCriterionShapeSerializer(many=True)
    provided = SegmentProvidedSerializer(many=True)
    currency = serializers.CharField()
    group = serializers.BooleanField(help_text="Peut porter sur tout le groupe.")
    assessed = serializers.BooleanField(help_text="L'analyse d'impact est déclarée faite.")


class SegmentScope(serializers.Serializer):
    group = serializers.BooleanField(required=False, default=False)


@headers
class SegmentOptionsView(SegmentBase):
    required = {"GET": segments.CREATE}

    @extend_schema(parameters=[SegmentScope], responses=SegmentOptionsSerializer)
    def get(self, request):
        group = asked(SegmentScope, request)["group"]
        found = segments.offered(self.rights, None if group else self.establishment_id)
        return Response(SegmentOptionsSerializer(found).data)


class SegmentPreviewInput(serializers.Serializer):
    rule = SegmentRuleSerializer()
    group = serializers.BooleanField(default=False)


class SegmentPersonSerializer(serializers.Serializer):
    customer_id = serializers.UUIDField(source="pk")
    number = serializers.CharField()
    name = serializers.CharField(source="display_name")


class SegmentPreviewSerializer(serializers.Serializer):
    size = serializers.IntegerField()
    examples = SegmentPersonSerializer(many=True)
    paid = SegmentPaidSerializer(allow_null=True)


@headers
class SegmentPreviewView(SegmentBase):
    """Compte pendant la saisie ; rien n'est gardé."""

    required = {"POST": segments.CREATE}

    @extend_schema(request=SegmentPreviewInput, responses=SegmentPreviewSerializer)
    def post(self, request):
        data = valid(SegmentPreviewInput, request)
        found = segments.preview(
            self.rights, data["rule"], None if data["group"] else self.establishment_id
        )
        return Response(SegmentPreviewSerializer(found).data)


# Un segment.


@headers
class SegmentView(SegmentBase):
    required = {"GET": segments.VIEW, "PUT": segments.CREATE, "DELETE": segments.CREATE}

    @extend_schema(responses=SegmentSerializer)
    def get(self, request, pk):
        return self.shown(self.own(pk))

    @extend_schema(request=SegmentUpdate, responses=SegmentSerializer)
    def put(self, request, pk):
        self.own(pk)
        data = valid(SegmentUpdate, request)
        segments.update(
            self.rights,
            pk,
            name=data["name"],
            rule=data["rule"],
            expected_version=data["version"],
        )
        return self.shown(pk)

    @extend_schema(responses={204: None})
    def delete(self, request, pk):
        segments.discard(self.rights, self.own(pk))
        return Response(status=204)


@headers
class SegmentActivateView(SegmentBase):
    required = {"POST": segments.CREATE}

    @extend_schema(request=None, responses=SegmentSerializer)
    def post(self, request, pk):
        segments.activate(self.rights, self.own(pk))
        return self.shown(pk)


@headers
class SegmentRefreshView(SegmentBase):
    required = {"POST": segments.VIEW}

    @extend_schema(request=None, responses=SegmentSerializer)
    def post(self, request, pk):
        segments.recount(self.own(pk))
        return self.shown(pk)


@headers
class SegmentArchiveView(SegmentBase):
    required = {"POST": segments.CREATE}

    @extend_schema(request=None, responses=SegmentSerializer)
    def post(self, request, pk):
        segments.archive(self.rights, self.own(pk))
        return self.shown(pk)


class SegmentFreezeInput(serializers.Serializer):
    name = serializers.CharField(max_length=80)


@headers
class SegmentFreezeView(SegmentBase):
    required = {"POST": segments.CREATE}

    @extend_schema(request=SegmentFreezeInput, responses={201: SegmentSerializer})
    def post(self, request, pk):
        self.own(pk)
        segments.freeze(
            self.rights, pk, user_id=request.user.pk, **valid(SegmentFreezeInput, request)
        )
        return self.shown(pk, 201)


class SegmentExportInput(serializers.Serializer):
    reason = serializers.CharField(max_length=200)
    purpose = serializers.ChoiceField(choices=Purpose.choices)
    list_id = serializers.UUIDField(required=False, allow_null=True, default=None)


@headers
class SegmentExportView(SegmentBase):
    """Fichier produit à chaque appel et journalisé ; jamais gardé."""

    required = {"POST": segments.EXPORT}

    @extend_schema(request=SegmentExportInput, responses={(200, XLSX): OpenApiTypes.BINARY})
    def post(self, request, pk):
        if self.support is not None:  # Le support ne lit pas les contacts (15.3).
            self.deny(None, segments.EXPORT)
        self.own(pk)
        name, content = segments.export(
            self.rights, pk, place=self.place, **valid(SegmentExportInput, request)
        )
        response = HttpResponse(content, content_type=XLSX)
        response["Content-Disposition"] = f'attachment; filename="{name}"'
        response["Cache-Control"] = "no-store"
        return response


# Les clients d'un segment.


class SegmentMemberSerializer(serializers.Serializer):
    customer_id = serializers.UUIDField()
    number = serializers.CharField(source="customer.number")
    name = serializers.CharField(source="customer.display_name")
    since = serializers.SerializerMethodField(help_text="Entrée ; vide dans une liste figée.")

    def get_since(self, row) -> serializers.DateTimeField(allow_null=True):
        return getattr(row, "entered_at", None)


class SegmentMemberFilter(serializers.Serializer):
    list = serializers.UUIDField(required=False, default=None, help_text="Une liste figée.")


class SegmentPeople(SegmentBase):
    """Des noms : il faut aussi le droit de lire les fiches."""

    def segment(self, pk) -> Segment:
        return segments.readable(self.rights, profiles.VIEW).get(pk=pk)


@headers
class SegmentMemberListView(SegmentPeople):
    required = {"GET": segments.VIEW}

    @extend_schema(parameters=[SegmentMemberFilter], responses=SegmentMemberSerializer(many=True))
    def get(self, request, pk):
        rows = segments.members(self.segment(pk), asked(SegmentMemberFilter, request)["list"])
        return self.paged(request, rows, lambda page: SegmentMemberSerializer(page, many=True).data)


class SegmentReasonSerializer(serializers.Serializer):
    rule = SegmentCriterionSerializer()
    count = serializers.IntegerField(allow_null=True)
    on = serializers.DateField(allow_null=True)
    amount = serializers.CharField(allow_null=True)


class SegmentReasonsSerializer(serializers.Serializer):
    labels = serializers.DictField(child=serializers.CharField())
    currency = serializers.CharField()
    reasons = SegmentReasonSerializer(
        many=True, help_text="Vide : il ne remplit plus la règle et sortira au prochain calcul."
    )


@headers
class SegmentReasonView(SegmentPeople):
    """Pourquoi ce client est dans ce segment (6.3)."""

    required = {"GET": segments.VIEW}

    @extend_schema(responses=SegmentReasonsSerializer)
    def get(self, request, pk, customer_id):
        found = segments.why(self.segment(pk), customer_files.resolve(customer_id))
        return Response(SegmentReasonsSerializer(found).data)


class CustomerSegmentSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    name = serializers.CharField()


@headers
class CustomerSegmentView(SegmentBase):
    required = {"GET": segments.VIEW}

    @extend_schema(responses=CustomerSegmentSerializer(many=True))
    def get(self, request, pk):
        rows = segments.of_customer(self.rights, customer_files.resolve(pk))
        return Response(CustomerSegmentSerializer(rows, many=True).data)
