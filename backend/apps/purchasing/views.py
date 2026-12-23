"""Fournisseurs, articles fournis et prix : /api/v1/purchasing/… (spécifications, section 14)."""

from django.http import HttpResponse
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema, extend_schema_field
from rest_framework import serializers
from rest_framework.parsers import MultiPartParser
from rest_framework.response import Response

from apps.core.errors_identity import Refused
from apps.core.models import Establishment, User
from apps.core.pagination import DefaultPagination
from apps.core.services import files
from apps.core.tenant import ESTABLISHMENT_HEADER, HEADER, TenantAPIView
from apps.inventory.models import StockStatus, Unit
from apps.inventory.services import movements
from apps.socle.models import Currency
from apps.socle.services.languages import CHOICES as LANGUAGES
from apps.socle.views import CandidateSerializer, DuplicateErrorSerializer, TaxIdentifierSerializer

from .models import (
    ListStatus,
    PaymentTerm,
    Supplier,
    SupplierAddress,
    SupplierBankAccount,
    SupplierCategory,
    SupplierDocument,
    SupplierItem,
    SupplierPrice,
)
from .services import bank, imports, lists, papers, suppliers, supplies

headers = extend_schema(
    parameters=[
        OpenApiParameter(HEADER, str, OpenApiParameter.HEADER, required=True),
        OpenApiParameter(ESTABLISHMENT_HEADER, str, OpenApiParameter.HEADER, required=True),
    ]
)
archived_filter = OpenApiParameter("archived", bool)
MONEY = {"max_digits": 18, "decimal_places": 2}


def valid(serializer_class, request, **options):
    serializer = serializer_class(data=request.data, **options)
    serializer.is_valid(raise_exception=True)
    return dict(serializer.validated_data)


def flag(request, name) -> bool:
    return request.query_params.get(name) in ("1", "true")


class FigureField(serializers.DecimalField):
    def __init__(self, **options):
        super().__init__(max_digits=18, decimal_places=6, **options)


class PurchasingView(TenantAPIView):
    module = "purchasing"

    def across(self, supplier, code) -> None:
        """Le geste touche tous les établissements qui utilisent ce fournisseur : il faut le droit
        dans chacun d'eux."""
        ids = supplier.places.exclude(establishment_id=self.establishment_id).values_list(
            "establishment_id", flat=True
        )
        missing = [pk for pk in ids if not self.rights.has(code, pk)]
        if missing:
            names = Establishment.objects.filter(pk__in=missing).order_by("name")
            raise Refused(
                f"Ce fournisseur sert aussi à {', '.join(e.name for e in names)}, où vous "
                "n'avez pas ce droit.",
                code="DROIT_INSUFFISANT",
            )

    def supplier(self, pk, *, across="") -> Supplier:
        """Le fournisseur, ouvert ici s'il doit changer."""
        found = Supplier.objects.get(pk=pk)
        if across:
            self.across(found, across)
        if self.request.method != "GET" and not suppliers.is_open(found, self.establishment_id):
            raise Refused(
                f"{found.name} n'est pas ouvert à cet établissement.",
                code="FOURNISSEUR_INDISPONIBLE",
            )
        return found

    def line(self, pk) -> SupplierItem:
        return SupplierItem.objects.get(pk=pk, stock_item__establishment_id=self.establishment_id)


def names(rows, *fields) -> dict:
    ids = {getattr(row, field) for row in rows for field in fields}
    return {
        user.pk: f"{user.first_name} {user.last_name}".strip()
        for user in User.objects.filter(pk__in=ids - {None})
    }


# Listes de l'organisation.


class SupplierCategorySerializer(serializers.ModelSerializer):
    class Meta:
        model = SupplierCategory
        fields = ["id", "name", "status", "version"]


class PaymentTermSerializer(serializers.ModelSerializer):
    class Meta:
        model = PaymentTerm
        fields = ["id", "name", "days", "end_of_month", "status", "version"]


class SupplierCategoryInput(serializers.Serializer):
    name = serializers.CharField(max_length=60)


class PaymentTermInput(SupplierCategoryInput):
    days = serializers.IntegerField(min_value=0, max_value=365)
    end_of_month = serializers.BooleanField(default=False)


class SupplierCategoryEdit(serializers.Serializer):
    version = serializers.IntegerField()
    name = serializers.CharField(max_length=60, required=False)
    status = serializers.ChoiceField(choices=ListStatus.choices, required=False)


class PaymentTermEdit(SupplierCategoryEdit):
    days = serializers.IntegerField(min_value=0, max_value=365, required=False)
    end_of_month = serializers.BooleanField(required=False)


class PurchasingSetupSerializer(serializers.Serializer):
    """Ce que les écrans proposent de choisir."""

    today = serializers.DateField()
    currency = serializers.CharField()
    currencies = serializers.ListField(child=serializers.CharField())
    categories = SupplierCategorySerializer(many=True)
    terms = PaymentTermSerializer(many=True)


@headers
class SetupView(PurchasingView):
    required = {"GET": "supplier.view"}

    @extend_schema(responses=PurchasingSetupSerializer)
    def get(self, request):
        found = {
            "today": movements.day_of(self.establishment_id),
            "currency": Establishment.objects.get(pk=self.establishment_id).main_currency,
            "currencies": Currency.objects.order_by("code").values_list("code", flat=True),
            "categories": lists.rows(SupplierCategory),
            "terms": lists.rows(PaymentTerm),
        }
        return Response(PurchasingSetupSerializer(found).data)


@headers
class CategoryListView(PurchasingView):
    required = {"POST": "purchase_config.manage"}

    @extend_schema(request=SupplierCategoryInput, responses={201: SupplierCategorySerializer})
    def post(self, request):
        row = lists.create(SupplierCategory, **valid(SupplierCategoryInput, request))
        return Response(SupplierCategorySerializer(row).data, status=201)


@headers
class CategoryView(PurchasingView):
    required = {"PATCH": "purchase_config.manage"}

    @extend_schema(request=SupplierCategoryEdit, responses=SupplierCategorySerializer)
    def patch(self, request, pk):
        data = valid(SupplierCategoryEdit, request)
        row = lists.update(SupplierCategory, pk, expected_version=data.pop("version"), **data)
        return Response(SupplierCategorySerializer(row).data)


@headers
class TermListView(PurchasingView):
    required = {"POST": "purchase_config.manage"}

    @extend_schema(request=PaymentTermInput, responses={201: PaymentTermSerializer})
    def post(self, request):
        row = lists.create(PaymentTerm, **valid(PaymentTermInput, request))
        return Response(PaymentTermSerializer(row).data, status=201)


@headers
class TermView(PurchasingView):
    required = {"PATCH": "purchase_config.manage"}

    @extend_schema(request=PaymentTermEdit, responses=PaymentTermSerializer)
    def patch(self, request, pk):
        data = valid(PaymentTermEdit, request)
        row = lists.update(PaymentTerm, pk, expected_version=data.pop("version"), **data)
        return Response(PaymentTermSerializer(row).data)


# Fournisseurs.


class SupplierContactSerializer(serializers.Serializer):
    name = serializers.CharField(max_length=100, required=False, allow_blank=True)
    role = serializers.CharField(max_length=60, required=False, allow_blank=True)
    phone = serializers.CharField(max_length=30, required=False, allow_blank=True)
    email = serializers.CharField(max_length=254, required=False, allow_blank=True)
    is_primary = serializers.BooleanField(required=False)


class SupplierAddressSerializer(serializers.Serializer):
    kind = serializers.ChoiceField(choices=SupplierAddress.Kind.choices)
    lines = serializers.CharField(max_length=300)
    city = serializers.CharField(max_length=100, required=False, allow_blank=True)
    country = serializers.CharField(max_length=2, required=False, allow_blank=True)


class SupplierRowSerializer(serializers.ModelSerializer):
    category = serializers.CharField(source="category.name", default="")
    phone = serializers.SerializerMethodField()
    email = serializers.SerializerMethodField()
    open_here = serializers.SerializerMethodField()

    class Meta:
        model = Supplier
        fields = ["id", "code", "name", "category", "phone", "email", "status", "open_here"]

    def _contact(self, supplier, field) -> str:
        rows = sorted(supplier.contacts.all(), key=lambda c: (not c.is_primary, c.position))
        return next((getattr(row, field) for row in rows if getattr(row, field)), "")

    def get_phone(self, supplier) -> str:
        return self._contact(supplier, "phone")

    def get_email(self, supplier) -> str:
        return self._contact(supplier, "email")

    def get_open_here(self, supplier) -> bool:
        here = self.context["establishment_id"]
        return any(place.establishment_id == here for place in supplier.places.all())


class SupplierDocumentSerializer(serializers.ModelSerializer):
    content_type = serializers.CharField(source="file.content_type")

    class Meta:
        model = SupplierDocument
        fields = ["id", "name", "content_type", "expires_on", "created_at"]


class SupplierSerializer(SupplierRowSerializer):
    contacts = serializers.SerializerMethodField()
    addresses = serializers.SerializerMethodField()
    documents = serializers.SerializerMethodField()
    # Établissements qui l'utilisent, par leur nom.
    establishments = serializers.SerializerMethodField()
    tax_identifiers = TaxIdentifierSerializer(many=True)
    delivery_days = serializers.ListField(child=serializers.IntegerField())
    merged_into_name = serializers.CharField(source="merged_into.name", default="")

    class Meta:
        model = Supplier
        fields = [
            *SupplierRowSerializer.Meta.fields,
            "tax_identifiers",
            "category_id",
            "payment_term_id",
            "currency",
            "language",
            "lead_time_days",
            "delivery_days",
            "minimum_order",
            "notes",
            "block_reason",
            "block_invoices",
            "merged_into_id",
            "merged_into_name",
            "contacts",
            "addresses",
            "documents",
            "establishments",
            "version",
        ]

    @extend_schema_field(SupplierContactSerializer(many=True))
    def get_contacts(self, supplier):
        rows = sorted(supplier.contacts.all(), key=lambda c: c.position)
        return SupplierContactSerializer(rows, many=True).data

    @extend_schema_field(SupplierAddressSerializer(many=True))
    def get_addresses(self, supplier):
        rows = sorted(supplier.addresses.all(), key=lambda a: a.position)
        return SupplierAddressSerializer(rows, many=True).data

    @extend_schema_field(SupplierDocumentSerializer(many=True))
    def get_documents(self, supplier):
        rows = supplier.documents.select_related("file").order_by("expires_on", "name")
        return SupplierDocumentSerializer(rows, many=True).data

    def get_establishments(self, supplier) -> list[str]:
        return sorted(place.establishment.name for place in supplier.places.all())


class SupplierPage(serializers.Serializer):
    count = serializers.IntegerField()
    next = serializers.CharField(allow_null=True)
    previous = serializers.CharField(allow_null=True)
    results = SupplierRowSerializer(many=True)


class SupplierFields(serializers.Serializer):
    tax_identifiers = TaxIdentifierSerializer(many=True, required=False)
    category_id = serializers.UUIDField(required=False, allow_null=True)
    payment_term_id = serializers.UUIDField(required=False, allow_null=True)
    currency = serializers.CharField(max_length=3, required=False, allow_blank=True)
    language = serializers.ChoiceField(choices=LANGUAGES, required=False)
    lead_time_days = serializers.IntegerField(
        min_value=0, max_value=365, required=False, allow_null=True
    )
    delivery_days = serializers.ListField(
        child=serializers.IntegerField(min_value=0, max_value=6), required=False
    )
    minimum_order = serializers.DecimalField(**MONEY, min_value=0, required=False, allow_null=True)
    notes = serializers.CharField(max_length=2000, required=False, allow_blank=True)
    contacts = SupplierContactSerializer(many=True, required=False)
    addresses = SupplierAddressSerializer(many=True, required=False)


class SupplierInput(SupplierFields):
    name = serializers.CharField(max_length=120)
    code = serializers.CharField(max_length=20, required=False, allow_blank=True)
    # Vrai : créer malgré les fiches proches signalées.
    force = serializers.BooleanField(default=False)


class SupplierEdit(SupplierFields):
    version = serializers.IntegerField()
    name = serializers.CharField(max_length=120, required=False)


def nested(data) -> dict:
    for name in ("contacts", "addresses", "tax_identifiers"):
        if name in data:
            data[name] = [dict(row) for row in data[name]]
    return data


class SupplierView(PurchasingView):
    def shown(self, pk, status=200):
        rows = Supplier.objects.select_related("category", "merged_into").prefetch_related(
            "contacts", "addresses", "places__establishment"
        )
        context = {"establishment_id": self.establishment_id}
        return Response(SupplierSerializer(rows.get(pk=pk), context=context).data, status=status)


@headers
class SupplierListView(SupplierView):
    required = {"GET": "supplier.view", "POST": "supplier.create"}

    @extend_schema(
        operation_id="purchasing_suppliers_list",
        parameters=[
            OpenApiParameter("q", str),
            # Vrai : tous ceux de l'organisation, pas seulement ceux de l'établissement.
            OpenApiParameter("everywhere", bool),
            archived_filter,
            OpenApiParameter("page", int),
        ],
        responses=SupplierPage,
    )
    def get(self, request):
        statuses = [Supplier.Status.ACTIVE, Supplier.Status.BLOCKED]
        if flag(request, "archived"):
            statuses.append(Supplier.Status.ARCHIVED)
        rows = suppliers.search(
            request.query_params.get("q", ""),
            establishment_id=None if flag(request, "everywhere") else self.establishment_id,
            statuses=statuses,
        )
        rows = rows.select_related("category").prefetch_related("contacts", "places")
        pages = DefaultPagination()
        page = pages.paginate_queryset(rows, request, view=self)
        context = {"establishment_id": self.establishment_id}
        return pages.get_paginated_response(
            SupplierRowSerializer(page, many=True, context=context).data
        )

    @extend_schema(
        request=SupplierInput, responses={201: SupplierSerializer, 409: DuplicateErrorSerializer}
    )
    def post(self, request):
        data = nested(valid(SupplierInput, request))
        try:
            supplier = suppliers.create(establishment_id=self.establishment_id, **data)
        except suppliers.Duplicate as error:
            return Response(
                {
                    "code": "DOUBLON_PROBABLE",
                    "message": "Une fiche proche existe déjà.",
                    "candidates": CandidateSerializer(
                        [{**row, "number": row["code"]} for row in error.candidates], many=True
                    ).data,
                },
                status=409,
            )
        return self.shown(supplier.pk, 201)


@headers
class SupplierDetailView(SupplierView):
    required = {"GET": "supplier.view", "PATCH": "supplier.edit"}

    @extend_schema(responses=SupplierSerializer)
    def get(self, request, pk):
        return self.shown(pk)

    @extend_schema(request=SupplierEdit, responses=SupplierSerializer)
    def patch(self, request, pk):
        self.supplier(pk)
        data = nested(valid(SupplierEdit, request))
        suppliers.update(pk, expected_version=data.pop("version"), **data)
        return self.shown(pk)


@headers
@extend_schema(request=None, responses=SupplierSerializer)
class SupplierOpenView(SupplierView):
    """L'établissement actif se met, ou cesse, d'acheter chez ce fournisseur."""

    required = {"POST": "supplier.edit"}
    opened = True

    def post(self, request, pk):
        Supplier.objects.get(pk=pk)
        suppliers.set_open(pk, self.establishment_id, self.opened)
        return self.shown(pk)


class SupplierBlockInput(serializers.Serializer):
    reason = serializers.CharField(max_length=200)
    invoices = serializers.BooleanField(default=False)


@headers
class SupplierBlockView(SupplierView):
    required = {"POST": "supplier.block"}

    @extend_schema(request=SupplierBlockInput, responses=SupplierSerializer)
    def post(self, request, pk):
        self.supplier(pk, across="supplier.block")
        suppliers.block(pk, **valid(SupplierBlockInput, request))
        return self.shown(pk)


@headers
@extend_schema(request=None, responses=SupplierSerializer)
class SupplierUnblockView(SupplierView):
    required = {"POST": "supplier.block"}

    def post(self, request, pk):
        self.supplier(pk, across="supplier.block")
        suppliers.unblock(pk)
        return self.shown(pk)


@headers
@extend_schema(request=None, responses=SupplierSerializer)
class SupplierStatusView(SupplierView):
    required = {"POST": "supplier.archive"}
    archived = True

    def post(self, request, pk):
        self.supplier(pk, across="supplier.archive")
        suppliers.set_archived(pk, self.archived)
        return self.shown(pk)


class SupplierMergeInput(serializers.Serializer):
    duplicate_id = serializers.UUIDField(help_text="La fiche qui disparaît dans celle-ci")


@headers
class SupplierMergeView(SupplierView):
    required = {"POST": "supplier.merge"}

    @extend_schema(request=SupplierMergeInput, responses=SupplierSerializer)
    def post(self, request, pk):
        self.supplier(pk, across="supplier.merge")
        other = Supplier.objects.get(pk=valid(SupplierMergeInput, request)["duplicate_id"])
        self.across(other, "supplier.merge")
        suppliers.merge(pk, other.pk)
        return self.shown(pk)


class SupplierImportInput(serializers.Serializer):
    file = serializers.FileField()
    confirm = serializers.BooleanField(default=False, help_text="Faux : simuler sans rien garder")


class SupplierImportRow(serializers.Serializer):
    line = serializers.IntegerField()
    name = serializers.CharField()
    status = serializers.ChoiceField(choices=["a_creer", "doublon", "erreur"])
    message = serializers.CharField()


@headers
class SupplierImportView(PurchasingView):
    required = {"POST": "supplier.create"}
    parser_classes = [MultiPartParser]

    @extend_schema(
        request={"multipart/form-data": SupplierImportInput},
        responses=SupplierImportRow(many=True),
    )
    def post(self, request):
        data = valid(SupplierImportInput, request)
        content = data["file"].read(imports.MAX_BYTES + 1)
        report = imports.run(
            content, establishment_id=self.establishment_id, confirm=data["confirm"]
        )
        return Response(SupplierImportRow(report, many=True).data)


# Documents.


class SupplierDocumentInput(serializers.Serializer):
    file = serializers.FileField()
    name = serializers.CharField(max_length=100)
    expires_on = serializers.DateField(required=False, allow_null=True)


@headers
class SupplierDocumentListView(SupplierView):
    required = {"POST": "supplier.edit"}
    parser_classes = [MultiPartParser]

    @extend_schema(
        request={"multipart/form-data": SupplierDocumentInput}, responses={201: SupplierSerializer}
    )
    def post(self, request, pk):
        self.supplier(pk)
        data = valid(SupplierDocumentInput, request)
        content = data.pop("file").read(papers.MAX_BYTES + 1)
        papers.add(pk, content=content, **data)
        return self.shown(pk, 201)


@headers
class SupplierDocumentView(SupplierView):
    required = {"GET": "supplier.view", "DELETE": "supplier.edit"}

    @extend_schema(responses={(200, "application/pdf"): OpenApiTypes.BINARY})
    def get(self, request, pk):
        row = SupplierDocument.objects.select_related("file").get(pk=pk)
        response = HttpResponse(files.read(row.file), content_type=row.file.content_type)
        # Téléchargé, jamais ouvert dans la page : le fichier vient de l'extérieur.
        response["Content-Disposition"] = (
            f'attachment; filename="{row.pk}{EXTENSIONS[row.file.content_type]}"'
        )
        response["X-Content-Type-Options"] = "nosniff"
        return response

    @extend_schema(responses=SupplierSerializer)
    def delete(self, request, pk):
        row = SupplierDocument.objects.get(pk=pk)
        self.supplier(row.supplier_id)
        papers.remove(pk)
        return self.shown(row.supplier_id)


EXTENSIONS = {"application/pdf": ".pdf", "image/jpeg": ".jpg"}


# Coordonnées bancaires.


class BankAccountSerializer(serializers.ModelSerializer):
    proposed_by = serializers.SerializerMethodField()
    decided_by = serializers.SerializerMethodField()
    # Vrai : la personne connectée l'a proposé, elle ne peut pas le valider.
    mine = serializers.SerializerMethodField()

    class Meta:
        model = SupplierBankAccount
        fields = [
            "id",
            "hint",
            "status",
            "proposed_by",
            "created_at",
            "decided_by",
            "decided_at",
            "mine",
        ]

    def get_proposed_by(self, row) -> str:
        return self.context["names"].get(row.proposed_by_id, "")

    def get_decided_by(self, row) -> str:
        return self.context["names"].get(row.decided_by_id, "")

    def get_mine(self, row) -> bool:
        return row.proposed_by_id == self.context["user_id"]


class BankDetailsSerializer(serializers.Serializer):
    holder = serializers.CharField(max_length=120)
    bank = serializers.CharField(max_length=120)
    account = serializers.CharField(max_length=60)
    swift = serializers.CharField(max_length=20, required=False, allow_blank=True)


class BankView(PurchasingView):
    def shown(self, supplier, status=200):
        rows = list(bank.rows(supplier))
        context = {
            "names": names(rows, "proposed_by_id", "decided_by_id"),
            "user_id": self.request.user.pk,
        }
        data = BankAccountSerializer(rows, many=True, context=context).data
        return Response(data, status=status)


@headers
class BankAccountListView(BankView):
    required = {"GET": "supplier.view_bank", "POST": "supplier.edit_bank"}

    @extend_schema(responses=BankAccountSerializer(many=True))
    def get(self, request, pk):
        return self.shown(Supplier.objects.get(pk=pk))

    @extend_schema(request=BankDetailsSerializer, responses={201: BankAccountSerializer(many=True)})
    def post(self, request, pk):
        supplier = self.supplier(pk)
        bank.propose(pk, **valid(BankDetailsSerializer, request))
        return self.shown(supplier, 201)


@headers
class BankAccountRevealView(BankView):
    """POST : chaque lecture en clair s'inscrit au journal."""

    required = {"POST": "supplier.view_bank"}

    @extend_schema(request=None, responses=BankDetailsSerializer)
    def post(self, request, pk):
        return Response(BankDetailsSerializer(bank.reveal(pk)).data)


@headers
@extend_schema(request=None, responses=BankAccountSerializer(many=True))
class BankAccountDecisionView(BankView):
    required = {"POST": "supplier.approve_bank"}
    accepted = True

    def post(self, request, pk):
        supplier = self.supplier(SupplierBankAccount.objects.get(pk=pk).supplier_id)
        bank.decide(pk, accepted=self.accepted)
        return self.shown(supplier)


# Articles fournis et prix convenus.


class SupplierPriceSerializer(serializers.ModelSerializer):
    # Ramené à l'unité de stock : la seule comparaison juste entre fournisseurs (10.2).
    unit_price = serializers.SerializerMethodField()
    state = serializers.SerializerMethodField()

    class Meta:
        model = SupplierPrice
        fields = [
            "id",
            "price",
            "currency",
            "from_quantity",
            "starts_on",
            "ends_on",
            "everywhere",
            "unit_price",
            "state",
        ]

    def get_unit_price(self, price) -> str:
        return f"{supplies.per_stock_unit(self.context['line'], price):f}"

    @extend_schema_field(serializers.ChoiceField(choices=["en_cours", "a_venir", "passe"]))
    def get_state(self, price):
        today = self.context["today"]
        if price.starts_on > today:
            return "a_venir"
        return "en_cours" if supplies.running(price, today) else "passe"


class SupplierItemSerializer(serializers.ModelSerializer):
    supplier_name = serializers.CharField(source="supplier.name")
    supplier_status = serializers.ChoiceField(
        source="supplier.status", choices=Supplier.Status.choices
    )
    item_code = serializers.CharField(source="stock_item.code")
    item_name = serializers.CharField(source="stock_item.name")
    unit = serializers.ChoiceField(source="stock_item.unit", choices=Unit.choices)
    item_archived = serializers.SerializerMethodField()
    # Vides sans le droit de voir les prix (16.5).
    prices = serializers.SerializerMethodField()
    current = serializers.SerializerMethodField()

    class Meta:
        model = SupplierItem
        fields = [
            "id",
            "supplier_id",
            "supplier_name",
            "supplier_status",
            "stock_item_id",
            "item_code",
            "item_name",
            "item_archived",
            "unit",
            "reference",
            "purchase_unit",
            "factor",
            "minimum",
            "multiple",
            "lead_time_days",
            "is_weighed",
            "is_cold",
            "is_preferred",
            "status",
            "version",
            "prices",
            "current",
        ]

    def get_item_archived(self, line) -> bool:
        return line.stock_item.status != StockStatus.ACTIVE

    def _shown(self, line, rows, **options):
        context = {"line": line, "today": self.context["today"]}
        return SupplierPriceSerializer(rows, context=context, **options).data

    @extend_schema_field(SupplierPriceSerializer(many=True))
    def get_prices(self, line):
        return self._shown(line, line.known_prices, many=True) if self.context["priced"] else []

    @extend_schema_field(SupplierPriceSerializer(allow_null=True))
    def get_current(self, line):
        """Le prix proposé aujourd'hui pour la plus petite commande."""
        if not self.context["priced"]:
            return None
        found = supplies.best(line, line.minimum or line.multiple or 1, self.context["today"])
        return self._shown(line, found) if found else None


class SupplierItemFields(serializers.Serializer):
    reference = serializers.CharField(max_length=60, required=False, allow_blank=True)
    purchase_unit = serializers.CharField(max_length=30, required=False, allow_blank=True)
    factor = FigureField(required=False)
    minimum = FigureField(required=False, allow_null=True)
    multiple = FigureField(required=False, allow_null=True)
    lead_time_days = serializers.IntegerField(
        min_value=0, max_value=365, required=False, allow_null=True
    )
    is_weighed = serializers.BooleanField(required=False)
    is_cold = serializers.BooleanField(required=False)
    is_preferred = serializers.BooleanField(required=False)


class SupplierItemInput(SupplierItemFields):
    supplier_id = serializers.UUIDField()
    stock_item_id = serializers.UUIDField()


class SupplierItemEdit(SupplierItemFields):
    version = serializers.IntegerField()


class LineView(PurchasingView):
    def shown(self, line, status=200):
        many = isinstance(line, list)
        context = {
            "today": movements.day_of(self.establishment_id),
            "priced": self.rights.has("supplier_price.view", self.establishment_id),
        }
        data = SupplierItemSerializer(line, many=many, context=context).data
        return Response(data, status=status)


@headers
class SupplierItemListView(LineView):
    required = {"GET": "supplier.view", "POST": "supplier_price.edit"}

    @extend_schema(
        parameters=[OpenApiParameter("supplier", OpenApiTypes.UUID), archived_filter],
        responses=SupplierItemSerializer(many=True),
    )
    def get(self, request):
        asked = request.query_params.get("supplier")
        supplier_id = serializers.UUIDField().run_validation(asked) if asked else None
        return self.shown(
            supplies.rows(
                self.establishment_id, supplier_id=supplier_id, archived=flag(request, "archived")
            )
        )

    @extend_schema(request=SupplierItemInput, responses={201: SupplierItemSerializer})
    def post(self, request):
        line = supplies.create(
            establishment_id=self.establishment_id, **valid(SupplierItemInput, request)
        )
        return self.shown(line, 201)


@headers
class SupplierItemView(LineView):
    required = {"PATCH": "supplier_price.edit"}

    @extend_schema(request=SupplierItemEdit, responses=SupplierItemSerializer)
    def patch(self, request, pk):
        self.line(pk)
        data = valid(SupplierItemEdit, request)
        return self.shown(supplies.update(pk, expected_version=data.pop("version"), **data))


@headers
@extend_schema(request=None, responses=SupplierItemSerializer)
class SupplierItemStatusView(LineView):
    required = {"POST": "supplier_price.edit"}
    archived = True

    def post(self, request, pk):
        self.line(pk)
        return self.shown(supplies.set_archived(pk, self.archived))


class SupplierPriceInput(serializers.Serializer):
    price = FigureField()
    currency = serializers.CharField(max_length=3)
    from_quantity = FigureField(required=False)
    starts_on = serializers.DateField()
    ends_on = serializers.DateField(required=False, allow_null=True)
    everywhere = serializers.BooleanField(default=False)


@headers
class SupplierPriceListView(LineView):
    required = {"POST": "supplier_price.edit"}

    @extend_schema(request=SupplierPriceInput, responses={201: SupplierItemSerializer})
    def post(self, request, pk):
        line = self.line(pk)
        data = valid(SupplierPriceInput, request)
        if data["everywhere"]:
            self.across(line.supplier, "supplier_price.edit")
        return self.shown(supplies.add_price(pk, **data), 201)


class PriceEndInput(serializers.Serializer):
    ends_on = serializers.DateField(help_text="Dernier jour où ce prix s'applique")


@headers
class SupplierPriceEndView(LineView):
    required = {"POST": "supplier_price.edit"}

    @extend_schema(request=PriceEndInput, responses=SupplierItemSerializer)
    def post(self, request, pk):
        price = SupplierPrice.objects.select_related("supply__supplier").get(pk=pk)
        if price.everywhere:
            self.across(price.supply.supplier, "supplier_price.edit")
        else:
            self.line(price.supply_id)
        return self.shown(supplies.end_price(pk, on=valid(PriceEndInput, request)["ends_on"]))
