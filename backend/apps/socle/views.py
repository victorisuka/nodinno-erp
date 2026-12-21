"""Routes clients du socle : /api/v1/socle/customers (spécifications du Socle, 11.1).

Les clients appartiennent à toute l'organisation (S1), mais on y accède depuis un
établissement où le socle est actif, avec une permission customer.* dans cet établissement.
"""

from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import serializers
from rest_framework.response import Response

from apps.core.context import get_correlation_id
from apps.core.models import Establishment
from apps.core.pagination import DefaultPagination
from apps.core.tenant import ESTABLISHMENT_HEADER, HEADER, TenantAPIView

from .models import Customer, CustomerAddress, CustomerContact
from .services import customers

headers = extend_schema(
    parameters=[
        OpenApiParameter(HEADER, str, OpenApiParameter.HEADER, required=True),
        OpenApiParameter(ESTABLISHMENT_HEADER, str, OpenApiParameter.HEADER, required=True),
    ]
)


class ContactSerializer(serializers.Serializer):
    channel = serializers.ChoiceField(choices=CustomerContact.Channel.choices)
    value = serializers.CharField(max_length=254)
    is_primary = serializers.BooleanField(required=False, default=False)


class AddressSerializer(serializers.Serializer):
    kind = serializers.ChoiceField(choices=CustomerAddress.Kind.choices)
    lines = serializers.CharField()
    city = serializers.CharField(max_length=120, required=False, allow_blank=True)
    postal_code = serializers.CharField(max_length=20, required=False, allow_blank=True)
    country = serializers.CharField(max_length=2, required=False, allow_blank=True)


class TaxIdentifierSerializer(serializers.Serializer):
    type = serializers.CharField(max_length=50)
    value = serializers.CharField(max_length=100)


class CustomerInput(serializers.Serializer):
    kind = serializers.ChoiceField(choices=Customer.Kind.choices)
    category = serializers.ChoiceField(choices=Customer.Category.choices, required=False)
    first_name = serializers.CharField(max_length=150, required=False, allow_blank=True)
    last_name = serializers.CharField(max_length=150, required=False, allow_blank=True)
    company_name = serializers.CharField(max_length=200, required=False, allow_blank=True)
    company_id = serializers.UUIDField(required=False, allow_null=True)
    language = serializers.CharField(max_length=10, required=False, allow_blank=True)
    currency = serializers.CharField(max_length=3, required=False, allow_blank=True)
    tax_identifiers = TaxIdentifierSerializer(many=True, required=False)
    credit_limit = serializers.DecimalField(
        max_digits=18, decimal_places=4, required=False, allow_null=True, min_value=0
    )
    payment_days = serializers.IntegerField(
        min_value=0, max_value=365, required=False, allow_null=True
    )
    notes = serializers.CharField(required=False, allow_blank=True)
    contacts = ContactSerializer(many=True, required=False)
    addresses = AddressSerializer(many=True, required=False)


class CustomerCreate(CustomerInput):
    # Créer malgré un doublon probable, après l'avoir vu (RG-CLI-10).
    force = serializers.BooleanField(required=False, default=False)


class CustomerEdit(CustomerInput):
    version = serializers.IntegerField()


class CandidateSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    number = serializers.CharField()
    name = serializers.CharField()
    reasons = serializers.ListField(child=serializers.CharField())


class DuplicateErrorSerializer(serializers.Serializer):
    code = serializers.CharField()
    message = serializers.CharField()
    candidates = CandidateSerializer(many=True)
    correlation_id = serializers.UUIDField()


class CustomerRowSerializer(serializers.ModelSerializer):
    name = serializers.CharField(source="display_name")
    phone = serializers.SerializerMethodField()
    email = serializers.SerializerMethodField()

    class Meta:
        model = Customer
        fields = ["id", "number", "kind", "category", "name", "phone", "email", "status"]

    def _primary(self, customer, channel) -> str | None:
        for contact in customer.contacts.all():
            if contact.channel == channel and contact.is_primary:
                return contact.value
        return None

    def get_phone(self, customer) -> str | None:
        return self._primary(customer, "telephone")

    def get_email(self, customer) -> str | None:
        return self._primary(customer, "email")


class CustomerSerializer(serializers.ModelSerializer):
    name = serializers.CharField(source="display_name")
    contacts = ContactSerializer(many=True)
    addresses = AddressSerializer(many=True)
    tax_identifiers = TaxIdentifierSerializer(many=True)
    company_id = serializers.UUIDField(allow_null=True)
    company_name_linked = serializers.SerializerMethodField()
    merged_into_id = serializers.UUIDField(allow_null=True)
    is_walk_in = serializers.SerializerMethodField()
    has_sensitive = serializers.SerializerMethodField()

    class Meta:
        model = Customer
        fields = [
            "id",
            "number",
            "kind",
            "category",
            "name",
            "first_name",
            "last_name",
            "company_name",
            "company_id",
            "company_name_linked",
            "language",
            "currency",
            "tax_identifiers",
            "credit_limit",
            "payment_days",
            "notes",
            "status",
            "merged_into_id",
            "is_walk_in",
            "has_sensitive",
            "origin_module",
            "contacts",
            "addresses",
            "created_at",
            "version",
        ]

    def get_company_name_linked(self, customer) -> str | None:
        if customer.company_id is None:
            return None
        company = Customer.objects.filter(pk=customer.company_id).first()
        return company.display_name if company else None

    def get_is_walk_in(self, customer) -> bool:
        return customer.walk_in_establishment_id is not None

    def get_has_sensitive(self, customer) -> bool:
        return bool(customer.birth_date or customer.nationality or customer.documents.exists())


class DocumentSerializer(serializers.Serializer):
    doc_type = serializers.CharField(max_length=30)
    number = serializers.CharField(max_length=100)
    valid_until = serializers.DateField(required=False, allow_null=True)
    country = serializers.CharField(max_length=2, required=False, allow_blank=True)


class SensitiveSerializer(serializers.Serializer):
    birth_date = serializers.DateField(allow_null=True)
    nationality = serializers.CharField(max_length=2, allow_blank=True)
    documents = DocumentSerializer(many=True)


class SensitiveInput(SensitiveSerializer):
    force = serializers.BooleanField(required=False, default=False)


class DuplicateCheckInput(serializers.Serializer):
    contacts = ContactSerializer(many=True, required=False)


def valid(serializer_class, request, **options):
    serializer = serializer_class(data=request.data, **options)
    serializer.is_valid(raise_exception=True)
    return dict(serializer.validated_data)


def prepared(data):
    """Listes imbriquées converties en dictionnaires simples pour le service."""
    for name in ("contacts", "addresses", "tax_identifiers"):
        if name in data:
            data[name] = [dict(item) for item in data[name]]
    return data


def duplicate_response(error):
    return Response(
        {
            "code": "DOUBLON_PROBABLE",
            "message": "Une fiche proche existe déjà. Utilisez-la, ou confirmez la création.",
            "candidates": CandidateSerializer(error.candidates, many=True).data,
            "correlation_id": str(get_correlation_id()),
        },
        status=409,
    )


class SocleView(TenantAPIView):
    module = "socle"

    def get_customer(self, pk):
        return Customer.objects.prefetch_related("contacts", "addresses").get(pk=pk)


@headers
class CustomerListView(SocleView):
    required = {"GET": "customer.view", "POST": "customer.create"}

    @extend_schema(
        parameters=[
            OpenApiParameter("q", str),
            OpenApiParameter("kind", str),
            OpenApiParameter("category", str),
            OpenApiParameter("status", str),
            OpenApiParameter("page", int),
        ],
        responses=CustomerRowSerializer(many=True),
    )
    def get(self, request):
        params = request.query_params
        status = params.get("status", "")
        queryset = customers.search(params.get("q", ""), include_archived=status == "archive")
        if status:
            queryset = queryset.filter(status=status)
        for name in ("kind", "category"):
            if params.get(name):
                queryset = queryset.filter(**{name: params[name]})
        queryset = queryset.prefetch_related("contacts").order_by("search_text", "number")
        paginator = DefaultPagination()
        page = paginator.paginate_queryset(queryset, request, view=self)
        return paginator.get_paginated_response(CustomerRowSerializer(page, many=True).data)

    @extend_schema(
        request=CustomerCreate,
        responses={201: CustomerSerializer, 409: DuplicateErrorSerializer},
    )
    def post(self, request):
        data = prepared(valid(CustomerCreate, request))
        try:
            customer = customers.create(origin_module="socle", **data)
        except customers.Duplicate as error:
            return duplicate_response(error)
        return Response(CustomerSerializer(self.get_customer(customer.pk)).data, status=201)


@headers
class DuplicateCheckView(SocleView):
    """Doublons probables avant la création, pour les proposer à l'écran (section 3.2)."""

    required = {"POST": "customer.create"}

    @extend_schema(request=DuplicateCheckInput, responses=CandidateSerializer(many=True))
    def post(self, request):
        data = prepared(valid(DuplicateCheckInput, request))
        contacts = customers._clean_contacts(data.get("contacts", []))
        candidates = customers.find_duplicates(
            phones=[c["value"] for c in contacts if c["channel"] == "telephone"],
            emails=[c["value"] for c in contacts if c["channel"] == "email"],
        )
        return Response(CandidateSerializer(candidates, many=True).data)


@headers
class CustomerDetailView(SocleView):
    required = {"GET": "customer.view", "PATCH": "customer.edit"}

    @extend_schema(responses=CustomerSerializer)
    def get(self, request, pk):
        return Response(CustomerSerializer(self.get_customer(customers.resolve(pk).pk)).data)

    @extend_schema(request=CustomerEdit, responses=CustomerSerializer)
    def patch(self, request, pk):
        data = prepared(valid(CustomerEdit, request, partial=True))
        version = data.pop("version", None)
        customer = customers.update(pk, expected_version=-1 if version is None else version, **data)
        return Response(CustomerSerializer(self.get_customer(customer.pk)).data)


class _StatusView(SocleView):
    archived: bool

    @extend_schema(request=None, responses=CustomerSerializer)
    def post(self, request, pk):
        customer = customers.set_archived(pk, self.archived)
        return Response(CustomerSerializer(self.get_customer(customer.pk)).data)


@headers
class ArchiveCustomerView(_StatusView):
    required = {"POST": "customer.edit"}
    archived = True


@headers
class ReactivateCustomerView(_StatusView):
    required = {"POST": "customer.edit"}
    archived = False


@headers
class AnonymiseCustomerView(SocleView):
    required = {"POST": "customer.anonymise"}

    @extend_schema(request=None, responses=CustomerSerializer)
    def post(self, request, pk):
        customer = customers.anonymise(pk)
        return Response(CustomerSerializer(self.get_customer(customer.pk)).data)


@headers
class SensitiveView(SocleView):
    """Pièce d'identité, date de naissance, nationalité : lecture journalisée."""

    required = {"GET": "customer.sensitive", "PUT": "customer.sensitive"}

    @extend_schema(responses=SensitiveSerializer)
    def get(self, request, pk):
        return Response(SensitiveSerializer(customers.read_sensitive(pk)).data)

    @extend_schema(
        request=SensitiveInput, responses={200: SensitiveSerializer, 409: DuplicateErrorSerializer}
    )
    def put(self, request, pk):
        data = valid(SensitiveInput, request)
        data["documents"] = [dict(d) for d in data["documents"]]
        try:
            customers.update_sensitive(pk, **data)
        except customers.Duplicate as error:
            return duplicate_response(error)
        return Response(SensitiveSerializer(customers.read_sensitive(pk)).data)


@headers
class WalkInView(SocleView):
    """Client de passage de l'établissement de l'en-tête."""

    required = {"GET": "customer.view"}

    @extend_schema(responses=CustomerSerializer)
    def get(self, request):
        Establishment.objects.get(pk=self.establishment_id)
        customer = customers.walk_in(self.establishment_id)
        return Response(CustomerSerializer(self.get_customer(customer.pk)).data)
