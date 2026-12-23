"""Demandes d'achat : /api/v1/purchasing/requests… (spécifications, sections 4 et 14.1)."""

from decimal import Decimal

from django.db.models import Q
from django.http import HttpResponse
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema, extend_schema_field
from rest_framework import serializers
from rest_framework.parsers import MultiPartParser
from rest_framework.response import Response

from apps.core.errors_identity import Refused
from apps.core.models import Establishment
from apps.core.pagination import DefaultPagination
from apps.core.services import files
from apps.inventory.models import Unit
from apps.inventory.services import warehouses
from apps.inventory.services.units import PRECISION

from .models import PurchaseOrder, PurchaseRequest, PurchaseRequestFile
from .order_views import (
    DeliveryPlaceSerializer,
    DepartmentSerializer,
    OrderReasonInput,
    OrderView,
    PricedSerializer,
    PurchaseVersionInput,
    decimals,
)
from .receipt_views import EXTENSIONS
from .services import lists, papers, requests
from .views import FigureField, headers, names, valid

Status = PurchaseRequest.Status


def figure(value) -> str | None:
    return None if value is None else str(Decimal(value).quantize(PRECISION))


# Ce que l'écran de saisie propose.


class RequestItemSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    code = serializers.CharField()
    name = serializers.CharField()
    unit = serializers.ChoiceField(choices=Unit.choices)
    purchase_unit = serializers.CharField()
    purchase_factor = FigureField(allow_null=True)
    alert_threshold = FigureField(allow_null=True)
    total = FigureField()
    low = serializers.BooleanField(help_text="Sous le seuil, tous dépôts confondus")
    incoming = FigureField(help_text="Déjà commandé et pas encore reçu")
    lead_time_days = serializers.IntegerField(allow_null=True)
    stock = serializers.SerializerMethodField(help_text="Quantité par dépôt")

    @extend_schema_field(serializers.DictField(child=serializers.CharField()))
    def get_stock(self, item):
        return {str(pk): figure(quantity) for pk, quantity in item.levels_by_place.items()}


class RequestSetupSerializer(serializers.Serializer):
    departments = DepartmentSerializer(many=True)
    warehouses = DeliveryPlaceSerializer(many=True)
    items = RequestItemSerializer(many=True)
    currency = serializers.CharField()
    # Faux : les prix estimés restent cachés à cette personne.
    priced = serializers.BooleanField()


# Lecture.


class RequestOrderSerializer(serializers.Serializer):
    """Commande qui sert une ligne : le demandeur suit sa ligne jusqu'à la réception."""

    id = serializers.UUIDField(source="order.pk")
    number = serializers.CharField(source="order.number")
    status = serializers.ChoiceField(source="order.status", choices=PurchaseOrder.Status.choices)
    promised_on = serializers.DateField(source="order.promised_on", allow_null=True)


class RequestLineSerializer(PricedSerializer):
    priced = ("estimated_price",)

    id = serializers.UUIDField()
    stock_item_id = serializers.UUIDField(allow_null=True)
    label = serializers.CharField()
    quantity = FigureField()
    approved_quantity = FigureField(allow_null=True)
    unit = serializers.CharField()
    factor = FigureField()
    stock_unit = serializers.ChoiceField(
        source="stock_item.unit", choices=Unit.choices, default=None, allow_null=True
    )
    estimated_price = FigureField(allow_null=True)
    # En unité demandée.
    ordered = serializers.SerializerMethodField()
    received = serializers.SerializerMethodField()
    dropped = serializers.SerializerMethodField()
    orders = serializers.SerializerMethodField()
    # Repères, en unité de stock ; vides une fois la demande close.
    stock = serializers.SerializerMethodField()
    threshold = serializers.SerializerMethodField()
    incoming = serializers.SerializerMethodField()
    # Le fournisseur préféré met plus longtemps que la date de besoin ne le permet.
    short_notice = serializers.SerializerMethodField()

    def _figures(self, line):
        return self.context["figures"][line.pk]

    def _asked(self, line, quantity) -> str:
        return figure(quantity / line.factor)

    def get_ordered(self, line) -> str:
        return self._asked(line, self._figures(line).ordered)

    def get_received(self, line) -> str:
        return self._asked(line, self._figures(line).received)

    def get_dropped(self, line) -> str:
        return self._asked(line, line.dropped)

    @extend_schema_field(RequestOrderSerializer(many=True))
    def get_orders(self, line):
        # Une commande encore en préparation n'a pas de numéro : elle se dit, sans lien.
        return RequestOrderSerializer(self._figures(line).parts, many=True).data

    def _mark(self, line, name):
        return self.context["marks"].get(line.pk, {}).get(name)

    def get_stock(self, line) -> str | None:
        return figure(self._mark(line, "stock"))

    def get_threshold(self, line) -> str | None:
        return figure(self._mark(line, "threshold"))

    def get_incoming(self, line) -> str | None:
        return figure(self._mark(line, "incoming"))

    def get_short_notice(self, line) -> bool:
        return requests.soon(line.request, self._mark(line, "lead_time_days"))


class RequestFileSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    name = serializers.CharField()


class RequestRowSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    number = serializers.CharField()
    status = serializers.ChoiceField(choices=Status.choices)
    department = serializers.CharField(source="department.name")
    requested_by = serializers.SerializerMethodField()
    needed_on = serializers.DateField(allow_null=True)
    urgent = serializers.BooleanField()
    lines = serializers.SerializerMethodField(help_text="Libellés des lignes")
    created_at = serializers.DateTimeField()

    def get_requested_by(self, request) -> str:
        return self.context["names"].get(request.requested_by_id, "")

    def get_lines(self, request) -> list[str]:
        return [line.label for line in sorted(request.lines.all(), key=lambda row: row.position)]


class RequestPage(serializers.Serializer):
    count = serializers.IntegerField()
    next = serializers.CharField(allow_null=True)
    previous = serializers.CharField(allow_null=True)
    results = RequestRowSerializer(many=True)


class PurchaseRequestSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    number = serializers.CharField()
    status = serializers.ChoiceField(choices=Status.choices)
    department_id = serializers.UUIDField()
    department = serializers.CharField(source="department.name")
    warehouse_id = serializers.UUIDField(allow_null=True)
    warehouse = serializers.CharField(source="warehouse.name", default="")
    needed_on = serializers.DateField(allow_null=True)
    urgent = serializers.BooleanField()
    urgency_reason = serializers.CharField()
    note = serializers.CharField()
    currency = serializers.CharField()
    requested_by = serializers.SerializerMethodField()
    decided_by = serializers.SerializerMethodField()
    submitted_at = serializers.DateTimeField(allow_null=True)
    decided_at = serializers.DateTimeField(allow_null=True)
    reason = serializers.CharField()
    version = serializers.IntegerField()
    priced = serializers.SerializerMethodField()
    # Total des prix estimés connus ; nul si aucun, ou caché.
    estimate = serializers.SerializerMethodField()
    mine = serializers.SerializerMethodField()
    can_answer = serializers.SerializerMethodField()
    # Il reste quelque chose à annuler.
    cancellable = serializers.SerializerMethodField()
    files = serializers.SerializerMethodField(help_text="Vide si la personne ne peut les ouvrir")
    lines = serializers.SerializerMethodField()

    def get_requested_by(self, request) -> str:
        return self.context["names"].get(request.requested_by_id, "")

    def get_decided_by(self, request) -> str:
        return self.context["names"].get(request.decided_by_id, "")

    def get_priced(self, request) -> bool:
        return self.context["priced"]

    def get_estimate(self, request) -> str | None:
        known = [
            (line.quantity if line.approved_quantity is None else line.approved_quantity)
            * line.estimated_price
            for line in self.context["lines"]
            if line.estimated_price is not None
        ]
        if not known or not self.context["priced"]:
            return None
        places = self.context["decimals"].get(request.currency, 2)
        return str(sum(known).quantize(Decimal(1).scaleb(-places)))

    def get_mine(self, request) -> bool:
        return request.requested_by_id == self.context["user_id"]

    def get_can_answer(self, request) -> bool:
        return (
            request.status == Status.SUBMITTED
            and self.context["approver"]
            and not self.get_mine(request)
        )

    def get_cancellable(self, request) -> bool:
        if request.status == Status.SUBMITTED:
            return True
        if request.status == Status.DRAFT:
            return bool(request.number)
        return request.status in (Status.APPROVED, Status.ORDERED) and any(
            row.left for row in self.context["figures"].values()
        )

    @extend_schema_field(RequestFileSerializer(many=True))
    def get_files(self, request):
        rows = request.files.order_by("created_at") if self.context["files"] else []
        return RequestFileSerializer(rows, many=True).data

    @extend_schema_field(RequestLineSerializer(many=True))
    def get_lines(self, request):
        return RequestLineSerializer(self.context["lines"], many=True, context=self.context).data


# Saisie.


class RequestLineInput(serializers.Serializer):
    # Vide : une description libre.
    stock_item_id = serializers.UUIDField(required=False, allow_null=True)
    label = serializers.CharField(max_length=200, required=False, allow_blank=True)
    quantity = FigureField()
    unit = serializers.CharField(max_length=30, required=False, allow_blank=True)
    by_purchase_unit = serializers.BooleanField(
        required=False, help_text="Quantité en unité d'achat de l'article, sinon en unité de stock"
    )
    estimated_price = FigureField(
        required=False,
        allow_null=True,
        min_value=0,
        help_text="Vide : le dernier prix payé. Ignoré sans le droit de voir les prix",
    )


class RequestFields(serializers.Serializer):
    warehouse_id = serializers.UUIDField(required=False, allow_null=True)
    needed_on = serializers.DateField(required=False, allow_null=True)
    urgent = serializers.BooleanField(required=False)
    urgency_reason = serializers.CharField(max_length=300, required=False, allow_blank=True)
    note = serializers.CharField(max_length=1000, required=False, allow_blank=True)
    lines = RequestLineInput(many=True, required=False)


class PurchaseRequestInput(RequestFields):
    department_id = serializers.UUIDField()


class PurchaseRequestEdit(RequestFields, PurchaseVersionInput):
    department_id = serializers.UUIDField(required=False)


class RequestGrantInput(serializers.Serializer):
    id = serializers.UUIDField()
    quantity = FigureField(min_value=0)


class RequestApproveInput(PurchaseVersionInput):
    lines = RequestGrantInput(
        many=True, required=False, help_text="Lignes réduites ; zéro retire la ligne"
    )


class RequestFileInput(serializers.Serializer):
    name = serializers.CharField(max_length=100)
    file = serializers.FileField()


class RequestView(OrderView):
    def request_of(self, pk) -> PurchaseRequest:
        return requests.of_place(self.establishment_id, self.request.user.pk).get(pk=pk)

    @property
    def approver(self) -> bool:
        return self.rights.has(requests.APPROVE, self.establishment_id)

    def opens(self, row) -> bool:
        """Un devis porte des prix : son auteur, le responsable et l'acheteur l'ouvrent (16.5)."""
        return self.priced or self.approver or row.requested_by_id == self.request.user.pk

    def written(self, serializer) -> dict:
        data = valid(serializer, self.request)
        if "lines" in data:
            data["lines"] = [dict(row) for row in data["lines"]]
            if not self.priced:
                for row in data["lines"]:
                    row.pop("estimated_price", None)
        return data

    def shown(self, pk, status=200):
        row = (
            PurchaseRequest.objects.filter(establishment_id=self.establishment_id)
            .select_related("department", "warehouse")
            .get(pk=pk)
        )
        lines = list(row.lines.select_related("stock_item", "request").order_by("position"))
        context = {
            "priced": self.priced,
            "approver": self.approver,
            "files": self.opens(row),
            "user_id": self.request.user.pk,
            "decimals": decimals(),
            "names": names([row], "requested_by_id", "decided_by_id"),
            "lines": lines,
            "figures": requests.figures(lines),
            "marks": requests.marks(row, lines),
        }
        return Response(PurchaseRequestSerializer(row, context=context).data, status=status)


@headers
class RequestSetupView(RequestView):
    required = {"GET": "purchase_request.create"}

    @extend_schema(responses=RequestSetupSerializer)
    def get(self, request):
        place = self.establishment_id
        found = {
            "departments": lists.departments(place),
            "warehouses": warehouses.active(place),
            "items": requests.choices(place),
            "currency": Establishment.objects.get(pk=place).main_currency,
            "priced": self.priced,
        }
        return Response(RequestSetupSerializer(found).data)


@headers
class RequestListView(RequestView):
    required = {"GET": "purchase_request.view", "POST": "purchase_request.create"}

    @extend_schema(
        operation_id="purchasing_requests_list",
        parameters=[
            OpenApiParameter("q", str),
            OpenApiParameter("status", str, enum=Status.values),
            OpenApiParameter("department", OpenApiTypes.UUID),
            OpenApiParameter("mine", bool),
            OpenApiParameter("page", int),
        ],
        responses=RequestPage,
    )
    def get(self, request):
        rows = requests.of_place(self.establishment_id, request.user.pk)
        asked = request.query_params
        if q := asked.get("q", "").strip():
            named = PurchaseRequest.objects.filter(lines__label__icontains=q).values("pk")
            rows = rows.filter(
                Q(number__icontains=q) | Q(department__name__icontains=q) | Q(pk__in=named)
            )
        if asked.get("status") in Status.values:
            rows = rows.filter(status=asked["status"])
        if asked.get("department"):
            department_id = serializers.UUIDField().run_validation(asked["department"])
            rows = rows.filter(department_id=department_id)
        if asked.get("mine") in ("1", "true"):
            rows = rows.filter(requested_by_id=request.user.pk)
        rows = rows.select_related("department").prefetch_related("lines")
        pages = DefaultPagination()
        page = pages.paginate_queryset(rows.order_by("-created_at", "pk"), request, view=self)
        context = {"names": names(page, "requested_by_id")}
        return pages.get_paginated_response(
            RequestRowSerializer(page, many=True, context=context).data
        )

    @extend_schema(request=PurchaseRequestInput, responses={201: PurchaseRequestSerializer})
    def post(self, request):
        data = self.written(PurchaseRequestInput)
        made = requests.create(establishment_id=self.establishment_id, **data)
        return self.shown(made.pk, 201)


@headers
class RequestDetailView(RequestView):
    required = {
        "GET": "purchase_request.view",
        "PATCH": "purchase_request.create",
        "DELETE": "purchase_request.create",
    }

    @extend_schema(responses=PurchaseRequestSerializer)
    def get(self, request, pk):
        self.request_of(pk)
        return self.shown(pk)

    @extend_schema(request=PurchaseRequestEdit, responses=PurchaseRequestSerializer)
    def patch(self, request, pk):
        self.request_of(pk)
        data = self.written(PurchaseRequestEdit)
        requests.update(pk, expected_version=data.pop("version"), **data)
        return self.shown(pk)

    @extend_schema(responses={204: None})
    def delete(self, request, pk):
        self.request_of(pk)
        requests.delete(pk)
        return Response(status=204)


class RequestActionView(RequestView):
    """POST : un changement d'état de la demande."""

    input = PurchaseVersionInput
    act = None

    def post(self, request, pk):
        self.request_of(pk)
        data = valid(self.input, request)
        type(self).act(pk, expected_version=data.pop("version"), **data)
        return self.shown(pk)


@headers
@extend_schema(request=PurchaseVersionInput, responses=PurchaseRequestSerializer)
class RequestSubmitView(RequestActionView):
    required = {"POST": "purchase_request.create"}
    act = requests.submit


@headers
@extend_schema(request=RequestApproveInput, responses=PurchaseRequestSerializer)
class RequestApproveView(RequestActionView):
    required = {"POST": requests.APPROVE}
    input = RequestApproveInput
    act = requests.approve


@headers
@extend_schema(request=OrderReasonInput, responses=PurchaseRequestSerializer)
class RequestRejectView(RequestActionView):
    required = {"POST": requests.APPROVE}
    input = OrderReasonInput
    act = requests.reject


@headers
class RequestReturnView(RequestActionView):
    """Renvoi en brouillon : la demande redevient visible de son seul auteur."""

    required = {"POST": requests.APPROVE}

    @extend_schema(request=OrderReasonInput, responses={204: None})
    def post(self, request, pk):
        self.request_of(pk)
        data = valid(OrderReasonInput, request)
        requests.send_back(pk, expected_version=data["version"], reason=data["reason"])
        return Response(status=204)


@headers
@extend_schema(request=OrderReasonInput, responses=PurchaseRequestSerializer)
class RequestCancelView(RequestActionView):
    required = {"POST": "purchase_request.cancel"}
    input = OrderReasonInput
    act = requests.cancel


@headers
class RequestDuplicateView(RequestView):
    required = {"POST": "purchase_request.create"}

    @extend_schema(request=None, responses={201: PurchaseRequestSerializer})
    def post(self, request, pk):
        self.request_of(pk)
        return self.shown(requests.duplicate(pk).pk, 201)


@headers
class RequestFileListView(RequestView):
    required = {"POST": "purchase_request.create"}
    parser_classes = [MultiPartParser]

    @extend_schema(
        request={"multipart/form-data": RequestFileInput}, responses=PurchaseRequestSerializer
    )
    def post(self, request, pk):
        self.request_of(pk)
        data = valid(RequestFileInput, request)
        content = data["file"].read(papers.MAX_BYTES + 1)
        requests.attach(pk, name=data["name"], content=content)
        return self.shown(pk)


@headers
class RequestFileView(RequestView):
    required = {"GET": "purchase_request.view", "DELETE": "purchase_request.create"}

    def row(self, pk) -> PurchaseRequestFile:
        row = PurchaseRequestFile.objects.select_related("file").get(pk=pk)
        found = self.request_of(row.request_id)
        if not self.opens(found):
            raise Refused("Il faut le droit de voir les prix.", code="DROIT_INSUFFISANT")
        return row

    @extend_schema(responses={(200, "application/pdf"): OpenApiTypes.BINARY})
    def get(self, request, pk):
        stored = self.row(pk).file
        response = HttpResponse(files.read(stored), content_type=stored.content_type)
        # Téléchargé, jamais ouvert dans la page : le fichier vient de l'extérieur.
        name = f"{pk}{EXTENSIONS[stored.content_type]}"
        response["Content-Disposition"] = f'attachment; filename="{name}"'
        response["X-Content-Type-Options"] = "nosniff"
        return response

    @extend_schema(responses=PurchaseRequestSerializer)
    def delete(self, request, pk):
        self.row(pk)
        return self.shown(requests.detach(pk).pk)


# Transformer en commandes.


class RequestSellerSerializer(serializers.Serializer):
    id = serializers.UUIDField(source="supplier_id")
    name = serializers.CharField(source="supplier.name")
    is_preferred = serializers.BooleanField()


class RequestToOrderSerializer(serializers.Serializer):
    line_id = serializers.UUIDField(source="pk")
    request_id = serializers.UUIDField()
    number = serializers.CharField(source="request.number")
    department = serializers.CharField(source="request.department.name")
    needed_on = serializers.DateField(source="request.needed_on")
    urgent = serializers.BooleanField(source="request.urgent")
    label = serializers.CharField()
    stocked = serializers.SerializerMethodField()
    left = serializers.SerializerMethodField(help_text="Reste à commander, en unité demandée")
    unit = serializers.CharField()
    stock_unit = serializers.ChoiceField(
        source="stock_item.unit", choices=Unit.choices, default=None, allow_null=True
    )
    sellers = RequestSellerSerializer(many=True)

    def get_stocked(self, line) -> bool:
        return line.stock_item_id is not None

    def get_left(self, line) -> str:
        return figure(line.left / line.factor)


class RequestPickInput(serializers.Serializer):
    line_id = serializers.UUIDField()
    supplier_id = serializers.UUIDField(
        required=False, allow_null=True, help_text="Vide : le fournisseur préféré de l'article"
    )
    quantity = FigureField(
        required=False, allow_null=True, help_text="En unité demandée ; vide : tout le reste"
    )


class RequestConvertInput(serializers.Serializer):
    lines = RequestPickInput(many=True)


class PlannedLineSerializer(serializers.Serializer):
    label = serializers.CharField()
    unit = serializers.CharField()
    factor = FigureField()
    stock_unit = serializers.ChoiceField(
        source="item.unit", choices=Unit.choices, default=None, allow_null=True
    )
    quantity = FigureField(help_text="À commander, en unité d'achat")
    need = FigureField(help_text="Demandé, en unité de stock")
    rounded = serializers.BooleanField(help_text="Arrondi au conditionnement du fournisseur")
    requests = serializers.SerializerMethodField()

    def get_requests(self, row) -> list[str]:
        return list(dict.fromkeys(line.request.number for line, _ in row.sources))


class PlannedOrderSerializer(serializers.Serializer):
    supplier = serializers.CharField(source="supplier.name")
    warehouse = serializers.CharField(source="warehouse.name")
    lines = PlannedLineSerializer(many=True)


class MadeOrderSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    supplier = serializers.CharField(source="supplier.name")


def picked(request) -> list[dict]:
    return [dict(row) for row in valid(RequestConvertInput, request)["lines"]]


@headers
class RequestToOrderView(RequestView):
    """Lignes validées qui attendent une commande."""

    required = {"GET": "purchase_order.create"}

    @extend_schema(responses=RequestToOrderSerializer(many=True))
    def get(self, request):
        rows = requests.to_order(self.establishment_id)
        return Response(RequestToOrderSerializer(rows, many=True).data)


@headers
class RequestPlanView(RequestView):
    """Montre les commandes qui seraient préparées ; n'écrit rien."""

    required = {"POST": "purchase_order.create"}

    @extend_schema(request=RequestConvertInput, responses=PlannedOrderSerializer(many=True))
    def post(self, request):
        made = requests.plan(self.establishment_id, picked(request))
        return Response(PlannedOrderSerializer(made, many=True).data)


@headers
class RequestConvertView(RequestView):
    required = {"POST": "purchase_order.create"}

    @extend_schema(request=RequestConvertInput, responses={201: MadeOrderSerializer(many=True)})
    def post(self, request):
        self.pricing()
        made = requests.convert(self.establishment_id, picked(request))
        return Response(MadeOrderSerializer(made, many=True).data, status=201)
