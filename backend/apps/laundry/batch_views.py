"""Lots de lavage : /api/v1/laundry/batches… (E192)."""

from decimal import Decimal

from django.db.models import Prefetch
from django.http import HttpResponse
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import serializers
from rest_framework.response import Response

from apps.socle.services import money

from .models import Batch, BatchLine, PriceBasis
from .services import batches, billing, slips
from .views import PIECES, VIEW, LaundryView, LinenReasonInput, asked, headers, names, valid

MANAGE, BILL = batches.MANAGE, billing.BILL


class LinenBatchRowSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    number = serializers.CharField()
    status = serializers.ChoiceField(choices=Batch.Status.choices)
    carrier = serializers.CharField(help_text="Prestataire ou buanderie")
    pieces = serializers.IntegerField()
    created_at = serializers.DateTimeField()
    sent_at = serializers.DateTimeField(allow_null=True)
    due_at = serializers.DateTimeField(allow_null=True)
    received_at = serializers.DateTimeField(allow_null=True)
    late = serializers.BooleanField()
    to_claim = serializers.IntegerField(help_text="Pièces manquantes sans réponse")


class LinenBatchLineSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    linen_type_id = serializers.UUIDField()
    linen = serializers.CharField()
    sent = serializers.IntegerField()
    clean = serializers.IntegerField(allow_null=True, help_text="Vide : pas encore reçu")
    rewash = serializers.IntegerField(allow_null=True)
    damaged = serializers.IntegerField(allow_null=True)
    missing = serializers.IntegerField(allow_null=True)
    extra = serializers.IntegerField(help_text="Rendu en trop, hors du total")
    found = serializers.IntegerField(help_text="Manquants revenus depuis")
    lost = serializers.IntegerField(help_text="Manquants sortis en perte")
    waiting = serializers.IntegerField(help_text="Pertes qui attendent un accord")
    to_claim = serializers.IntegerField()


class LinenBatchProductSerializer(serializers.Serializer):
    name = serializers.CharField()
    unit = serializers.CharField()
    planned = serializers.CharField()
    used = serializers.CharField()
    warehouse = serializers.CharField(help_text="Vide : rien n'est sorti du stock")
    cost = serializers.CharField(allow_null=True)


class LinenBatchSerializer(LinenBatchRowSerializer):
    from_place_id = serializers.UUIDField()
    from_place = serializers.CharField()
    to_place_id = serializers.UUIDField()
    to_place = serializers.CharField()
    outside = serializers.BooleanField(help_text="Confié à un prestataire")
    weight = serializers.CharField(allow_null=True, help_text="En kilos")
    note = serializers.CharField()
    lines = LinenBatchLineSerializer(many=True)
    price_basis = serializers.ChoiceField(choices=PriceBasis.choices, allow_null=True)
    unit_price = serializers.CharField(allow_null=True)
    expected_cost = serializers.CharField(
        allow_null=True, help_text="Hors taxe, au prix convenu ; vide : inconnu"
    )
    loss_cost = serializers.CharField(
        allow_null=True, help_text="Coût de remplacement du linge sorti ; vide : inconnu"
    )
    currency = serializers.CharField()
    invoice = serializers.CharField(allow_null=True)
    program = serializers.CharField(help_text="Programme suivi à l'hôtel")
    cycles = serializers.IntegerField(allow_null=True)
    products = LinenBatchProductSerializer(many=True)
    created_by = serializers.CharField(allow_null=True)
    sent_by = serializers.CharField(allow_null=True)
    received_by = serializers.CharField(allow_null=True)
    closed_at = serializers.DateTimeField(allow_null=True)
    closed_by = serializers.CharField(allow_null=True)
    reason = serializers.CharField()
    obstacles = serializers.ListField(
        child=serializers.CharField(), help_text="Ce qui empêche de clore le lot"
    )
    version = serializers.IntegerField()


class LinenBatchFilter(serializers.Serializer):
    status = serializers.ChoiceField(choices=Batch.Status.choices, required=False)
    ongoing = serializers.BooleanField(
        required=False, default=False, help_text="Seulement les lots à envoyer, partis ou reçus"
    )


class LinenBatchLineInput(serializers.Serializer):
    linen_type_id = serializers.UUIDField()
    quantity = serializers.IntegerField(min_value=1, max_value=PIECES)


class LinenBatchInput(serializers.Serializer):
    from_place_id = serializers.UUIDField()
    to_place_id = serializers.UUIDField()
    due_at = serializers.DateTimeField(
        required=False, allow_null=True, help_text="Obligatoire pour envoyer"
    )
    weight = serializers.DecimalField(
        max_digits=9, decimal_places=2, required=False, allow_null=True, min_value=0
    )
    note = serializers.CharField(max_length=200, required=False, allow_blank=True)
    lines = LinenBatchLineInput(many=True, max_length=100)

    def validate_weight(self, value):
        if value is not None and value <= 0:
            raise serializers.ValidationError("Un poids est supérieur à zéro.")
        return value


class LinenBatchEdit(LinenBatchInput):
    version = serializers.IntegerField()


class LinenBatchVersion(serializers.Serializer):
    version = serializers.IntegerField()


class LinenBatchUsedInput(serializers.Serializer):
    product_id = serializers.UUIDField()
    used = serializers.DecimalField(max_digits=18, decimal_places=4, min_value=0)


class LinenBatchCloseInput(LinenBatchVersion):
    program_id = serializers.UUIDField(
        required=False, allow_null=True, help_text="Lavage à l'hôtel ; vide : sans produit"
    )
    weight = serializers.DecimalField(
        max_digits=9,
        decimal_places=2,
        required=False,
        allow_null=True,
        min_value=Decimal("0.01"),
        help_text="Si le lot n'a pas encore été pesé",
    )
    cycles = serializers.IntegerField(required=False, allow_null=True, min_value=1, max_value=1000)
    warehouse_id = serializers.UUIDField(
        required=False, allow_null=True, help_text="Dépôt d'où sortent les produits"
    )
    products = LinenBatchUsedInput(
        many=True, required=False, max_length=20, help_text="Quantités vraiment versées"
    )


class LinenBatchReturnLine(serializers.Serializer):
    line_id = serializers.UUIDField()
    clean = serializers.IntegerField(min_value=0, max_value=PIECES)
    rewash = serializers.IntegerField(min_value=0, max_value=PIECES)
    damaged = serializers.IntegerField(min_value=0, max_value=PIECES)
    missing = serializers.IntegerField(min_value=0, max_value=PIECES)
    extra = serializers.IntegerField(min_value=0, max_value=PIECES, required=False, default=0)


class LinenBatchReturnInput(LinenBatchVersion):
    lines = LinenBatchReturnLine(many=True, max_length=100)
    clean_place_id = serializers.UUIDField(required=False, allow_null=True)
    rewash_place_id = serializers.UUIDField(required=False, allow_null=True)
    damaged_place_id = serializers.UUIDField(required=False, allow_null=True)
    scrap_damaged = serializers.BooleanField(
        required=False, default=True, help_text="Demander aussi la sortie du linge abîmé"
    )


class LinenBatchSettleInput(serializers.Serializer):
    gesture_id = serializers.UUIDField()
    line_id = serializers.UUIDField()
    outcome = serializers.ChoiceField(choices=batches.OUTCOMES)
    quantity = serializers.IntegerField(min_value=1, max_value=PIECES)
    clean_place_id = serializers.UUIDField(required=False, allow_null=True)
    reason = serializers.CharField(max_length=200, required=False, allow_blank=True)


class BatchView(LaundryView):
    def rows(self):
        lines = BatchLine.objects.select_related("linen_type").prefetch_related("discards")
        return (
            Batch.objects.filter(establishment_id=self.establishment_id)
            .select_related("from_place", "to_place")
            .prefetch_related(Prefetch("lines", queryset=lines))
        )

    def row(self, batch) -> dict:
        lines = batch.lines.all()
        return {
            "id": batch.pk,
            "number": batch.number,
            "status": batch.status,
            "carrier": batch.carrier,
            "pieces": sum(line.sent for line in lines),
            "created_at": batch.created_at,
            "sent_at": batch.sent_at,
            "due_at": batch.due_at,
            "received_at": batch.received_at,
            "late": batches.is_late(batch),
            "to_claim": sum(batches.loss(line)["to_claim"] for line in lines),
        }

    def list_rows(self, page) -> list:
        return LinenBatchRowSerializer([self.row(batch) for batch in page], many=True).data

    def shown(self, pk, status=200):
        batch, currency = self.rows().get(pk=pk), self.currency()
        people = names(
            [batch.created_by_id, batch.sent_by_id, batch.received_by_id, batch.closed_by_id]
        )
        cost, lost = batches.expected_cost(batch, currency), batches.loss_cost(batch, currency)
        found = {
            **self.row(batch),
            "from_place_id": batch.from_place_id,
            "from_place": batch.from_place.name,
            "to_place_id": batch.to_place_id,
            "to_place": batch.to_place.name,
            "outside": bool(batch.provider_name),
            "weight": None if batch.weight is None else str(batch.weight),
            "note": batch.note,
            "lines": [
                {
                    "id": line.pk,
                    "linen_type_id": line.linen_type_id,
                    "linen": str(line.linen_type),
                    "sent": line.sent,
                    "clean": line.clean,
                    "rewash": line.rewash,
                    "damaged": line.damaged,
                    "missing": line.missing,
                    "extra": line.extra,
                    **batches.loss(line),
                }
                for line in sorted(batch.lines.all(), key=lambda x: str(x.linen_type).lower())
            ],
            "price_basis": batch.price_basis or None,
            "unit_price": None if batch.unit_price is None else f"{batch.unit_price.normalize():f}",
            "expected_cost": None if cost is None else str(cost),
            "loss_cost": None if lost is None else str(lost),
            "currency": currency,
            "invoice": batch.invoice_label or None,
            "program": batch.program_name,
            "cycles": batch.cycles,
            "products": [
                {
                    "name": row.name,
                    "unit": row.unit,
                    "planned": f"{row.planned.normalize():f}",
                    "used": f"{row.used.normalize():f}",
                    "warehouse": row.warehouse_name,
                    "cost": None if row.cost is None else str(money.quantize(row.cost, currency)),
                }
                for row in batch.products.order_by("position")
            ],
            "created_by": people.get(batch.created_by_id),
            "sent_by": people.get(batch.sent_by_id),
            "received_by": people.get(batch.received_by_id),
            "closed_at": batch.closed_at,
            "closed_by": people.get(batch.closed_by_id),
            "reason": batch.reason,
            "obstacles": batches.obstacles(batch),
            "version": batch.version,
        }
        return Response(LinenBatchSerializer(found).data, status=status)


@headers
class BatchListView(BatchView):
    required = {"GET": VIEW, "POST": MANAGE}

    @extend_schema(
        parameters=[LinenBatchFilter, OpenApiParameter("page", int)],
        responses=LinenBatchRowSerializer(many=True),
    )
    def get(self, request):
        data = asked(LinenBatchFilter, request)
        rows = self.rows()
        if "status" in data:
            rows = rows.filter(status=data["status"])
        if data["ongoing"]:
            rows = rows.exclude(status__in=[Batch.Status.CLOSED, Batch.Status.CANCELLED])
        return self.paged(request, rows.order_by("-created_at", "pk"), self.list_rows)

    @extend_schema(request=LinenBatchInput, responses={201: LinenBatchSerializer})
    def post(self, request):
        batch = batches.create(self.establishment_id, **valid(LinenBatchInput, request))
        return self.shown(batch.pk, 201)


@headers
class BatchDetailView(BatchView):
    required = {"GET": VIEW, "PUT": MANAGE}

    @extend_schema(responses=LinenBatchSerializer)
    def get(self, request, pk):
        return self.shown(pk)

    @extend_schema(request=LinenBatchEdit, responses=LinenBatchSerializer)
    def put(self, request, pk):
        self.here(Batch, pk)
        data = valid(LinenBatchEdit, request)
        batches.update(pk, expected_version=data.pop("version"), **data)
        return self.shown(pk)


@headers
class BatchSendView(BatchView):
    required = {"POST": MANAGE}

    @extend_schema(request=LinenBatchVersion, responses=LinenBatchSerializer)
    def post(self, request, pk):
        self.here(Batch, pk)
        batches.send(pk, expected_version=valid(LinenBatchVersion, request)["version"])
        return self.shown(pk)


@headers
class BatchReceiveView(BatchView):
    required = {"POST": MANAGE}

    @extend_schema(request=LinenBatchReturnInput, responses=LinenBatchSerializer)
    def post(self, request, pk):
        self.here(Batch, pk)
        data = valid(LinenBatchReturnInput, request)
        batches.receive(pk, expected_version=data.pop("version"), **data)
        return self.shown(pk)


@headers
class BatchSettleView(BatchView):
    required = {"POST": MANAGE}

    @extend_schema(request=LinenBatchSettleInput, responses=LinenBatchSerializer)
    def post(self, request, pk):
        self.here(Batch, pk)
        batches.settle(pk, **valid(LinenBatchSettleInput, request))
        return self.shown(pk)


@headers
class BatchCloseView(BatchView):
    required = {"POST": MANAGE}

    @extend_schema(request=LinenBatchCloseInput, responses=LinenBatchSerializer)
    def post(self, request, pk):
        self.here(Batch, pk)
        data = valid(LinenBatchCloseInput, request)
        batches.close(pk, expected_version=data.pop("version"), **data)
        return self.shown(pk)


@headers
class BatchCancelView(BatchView):
    required = {"POST": MANAGE}

    @extend_schema(request=LinenReasonInput, responses=LinenBatchSerializer)
    def post(self, request, pk):
        self.here(Batch, pk)
        batches.cancel(pk, **valid(LinenReasonInput, request))
        return self.shown(pk)


@headers
class BatchSlipView(LaundryView):
    """Bon du lot, à imprimer : au départ les quantités parties, puis le retour et les manquants."""

    required = {"GET": VIEW}

    @extend_schema(responses={(200, "application/pdf"): OpenApiTypes.BINARY})
    def get(self, request, pk):
        slip = slips.render(self.here(Batch, pk))
        response = HttpResponse(slip["pdf"], content_type="application/pdf")
        response["Content-Disposition"] = f'inline; filename="{slip["name"]}"'
        return response


# Facture du prestataire.


class LinenBillingProviderSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    name = serializers.CharField()
    waiting = serializers.IntegerField(help_text="Lots clos sans facture")


class LinenBilledBatchSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    number = serializers.CharField()
    sent_at = serializers.DateTimeField()
    pieces = serializers.IntegerField()
    weight = serializers.CharField(allow_null=True)
    expected = serializers.CharField(allow_null=True)


class LinenBillingInvoiceSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    number = serializers.CharField()
    invoiced_on = serializers.DateField()
    amount = serializers.CharField(help_text="Hors taxe récupérable")
    batches = LinenBilledBatchSerializer(many=True)
    expected = serializers.CharField(allow_null=True)
    gap = serializers.CharField(allow_null=True, help_text="Facturé moins attendu")


class LinenBillingSerializer(serializers.Serializer):
    batches = LinenBilledBatchSerializer(many=True, help_text="Lots clos sans facture")
    invoices = LinenBillingInvoiceSerializer(many=True)
    currency = serializers.CharField()


class LinenBillingFilter(serializers.Serializer):
    provider = serializers.UUIDField()


class LinenBillingInput(serializers.Serializer):
    provider_id = serializers.UUIDField()
    invoice_id = serializers.UUIDField()
    batch_ids = serializers.ListField(child=serializers.UUIDField(), min_length=1, max_length=200)


@headers
class BillingProvidersView(LaundryView):
    required = {"GET": BILL}

    @extend_schema(responses=LinenBillingProviderSerializer(many=True))
    def get(self, request):
        rows = billing.providers(self.establishment_id)
        return Response(LinenBillingProviderSerializer(rows, many=True).data)


@headers
class BillingView(LaundryView):
    required = {"GET": BILL, "POST": BILL}

    def shown(self, provider_id):
        return Response(LinenBillingSerializer(billing.of(self.establishment_id, provider_id)).data)

    @extend_schema(parameters=[LinenBillingFilter], responses=LinenBillingSerializer)
    def get(self, request):
        return self.shown(asked(LinenBillingFilter, request)["provider"])

    @extend_schema(request=LinenBillingInput, responses=LinenBillingSerializer)
    def post(self, request):
        data = valid(LinenBillingInput, request)
        provider_id = data.pop("provider_id")
        billing.match(self.establishment_id, **data)
        return self.shown(provider_id)


@headers
class BatchUnbillView(BatchView):
    required = {"POST": BILL}

    @extend_schema(request=None, responses=LinenBatchSerializer)
    def post(self, request, pk):
        self.here(Batch, pk)
        billing.unmatch(pk)
        return self.shown(pk)
