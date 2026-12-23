"""Mode hors ligne : /api/v1/pos/sync/… (section 9 ; lot V-L9)."""

from drf_spectacular.utils import OpenApiParameter, extend_schema, extend_schema_field
from rest_framework import serializers
from rest_framework.response import Response

from apps.core.models import Establishment
from apps.core.services import parameters

from .models import SyncOperation
from .order_views import OrderAccess, SaleMenuSerializer, ServiceSerializer, service_of
from .services import orders, sync
from .views import TERMINAL_HEADER, PosView, headers, valid

KEY = OpenApiParameter(TERMINAL_HEADER, str, OpenApiParameter.HEADER, required=True)


class OfflineMethodSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    name = serializers.CharField()
    currency = serializers.CharField()
    rate = serializers.DecimalField(max_digits=24, decimal_places=10)
    decimals = serializers.IntegerField()


class OfflineDrawerSerializer(serializers.Serializer):
    session_id = serializers.UUIDField()
    register_name = serializers.CharField()
    change_currencies = serializers.ListField(child=serializers.CharField())
    methods = OfflineMethodSerializer(many=True)


class BootstrapSerializer(serializers.Serializer):
    """Ce que l'appareil garde pour travailler sans réseau : aucun client (14.5)."""

    person_id = serializers.UUIDField()
    person_name = serializers.CharField()
    terminal_name = serializers.CharField()
    # Début des références des reçus provisoires.
    reference_prefix = serializers.CharField()
    max_hours = serializers.IntegerField()
    currency = serializers.CharField()
    prices_include_tax = serializers.BooleanField()
    service = ServiceSerializer()
    menu = SaleMenuSerializer()
    # Vide : la personne n'encaisse pas hors ligne.
    cash = OfflineDrawerSerializer(allow_null=True)


@headers
class BootstrapView(OrderAccess):
    required = {"GET": "order.create"}

    @extend_schema(parameters=[KEY], responses=BootstrapSerializer)
    def get(self, request):
        terminal, place = self.terminal(), self.establishment_id
        sync.met(terminal, self.person_id)
        found = orders.sale_menu(terminal.outlet)
        settles = self.rights.has("bill.settle", place)
        drawer = sync.drawer(terminal, self.person_id) if settles else None
        return Response(
            {
                "person_id": str(self.person_id),
                "person_name": orders.names([self.person_id]).get(self.person_id, ""),
                "terminal_name": terminal.name,
                "reference_prefix": sync.prefix(terminal),
                "max_hours": parameters.get("pos.offline_max_hours", place),
                "currency": Establishment.objects.get(pk=place).main_currency,
                "prices_include_tax": parameters.get("pos.prices_include_tax", place),
                "service": service_of(terminal.outlet, self.actor(request), []),
                "menu": SaleMenuSerializer(found, context={"state": found["state"]}).data,
                "cash": OfflineDrawerSerializer(drawer).data if drawer else None,
            }
        )


class NoticeSerializer(serializers.Serializer):
    kind = serializers.ChoiceField(
        choices=[
            "table_occupee",
            "table_archivee",
            "article_epuise",
            "article_archive",
            "prix_different",
            "en_retard",
            "compte_suspendu",
            "encaissement_interdit",
        ]
    )
    detail = serializers.CharField(allow_blank=True)


class OperationInput(serializers.Serializer):
    operation_id = serializers.UUIDField()
    kind = serializers.ChoiceField(choices=SyncOperation.Kind.choices)
    # Personne qui a fait le geste, donnée par `bootstrap`.
    user_id = serializers.UUIDField()
    entered_at = serializers.DateTimeField()
    # Identifiant de la commande, ou clé donnée à son ouverture.
    order_ref = serializers.CharField(max_length=100)
    payload = serializers.DictField()


class OperationsInput(serializers.Serializer):
    # Heure de l'appareil à l'envoi : son écart avec le serveur corrige l'heure de saisie.
    sent_at = serializers.DateTimeField()
    # Ce qui attend encore sur l'appareil après cet envoi.
    remaining = serializers.IntegerField(min_value=0)
    operations = OperationInput(many=True, max_length=50)


class OperationResultSerializer(serializers.ModelSerializer):
    order_id = serializers.UUIDField(allow_null=True)
    invoice_number = serializers.SerializerMethodField()

    class Meta:
        model = SyncOperation
        fields = [
            "operation_id",
            "order_ref",
            "order_id",
            "status",
            "refusal_message",
            "invoice_number",
        ]

    def get_invoice_number(self, op) -> str | None:
        return op.bill.invoice.number if op.bill_id and op.bill.invoice_id else None


@headers
class OperationsView(PosView):
    """La personne de chaque geste est vérifiée ici ; le terminal suffit pour envoyer."""

    required = {"POST": "order.view"}

    @extend_schema(
        parameters=[KEY],
        request=OperationsInput,
        responses=OperationResultSerializer(many=True),
    )
    def post(self, request):
        data = valid(OperationsInput, request)
        done = sync.receive(self.terminal(), **data)
        return Response(OperationResultSerializer(done, many=True).data)


class ConflictSerializer(serializers.ModelSerializer):
    terminal_name = serializers.CharField(source="terminal.name")
    author_name = serializers.SerializerMethodField()
    order_id = serializers.UUIDField(allow_null=True)
    order_number = serializers.SerializerMethodField()
    # « Table 4 » ; vide si la commande n'a pas pu être ouverte.
    place = serializers.SerializerMethodField()
    # Ce qui a été encaissé ou saisi, en une ligne.
    summary = serializers.SerializerMethodField()
    notices = NoticeSerializer(many=True)

    class Meta:
        model = SyncOperation
        fields = [
            "id",
            "kind",
            "status",
            "terminal_name",
            "author_name",
            "entered_at",
            "received_at",
            "order_ref",
            "order_id",
            "order_number",
            "place",
            "summary",
            "refusal_code",
            "refusal_message",
            "notices",
        ]

    def get_author_name(self, op) -> str:
        return self.context["names"].get(op.author_id, "")

    def get_order_number(self, op) -> int | None:
        return op.order.number if op.order_id else None

    def get_place(self, op) -> str:
        return orders.place(op.order) if op.order_id else ""

    @extend_schema_field(serializers.CharField())
    def get_summary(self, op):
        return sync.summary(op)


class ConflictResolveInput(serializers.Serializer):
    action = serializers.ChoiceField(choices=["acquitter", "rejouer", "ecarter"])
    # Obligatoire pour écarter.
    reason = serializers.CharField(max_length=300, required=False, allow_blank=True, default="")


class ConflictView(PosView):
    def shown(self, rows, many=True):
        found = rows if many else [rows]
        context = {"names": orders.names(op.author_id for op in found if op.author_id)}
        return Response(ConflictSerializer(rows, many=many, context=context).data)


@headers
class ConflictListView(ConflictView):
    required = {"GET": "sync_conflict.resolve"}

    @extend_schema(responses=ConflictSerializer(many=True))
    def get(self, request):
        return self.shown(list(sync.conflicts(self.establishment_id)))


@headers
class ConflictResolveView(ConflictView):
    model = SyncOperation
    required = {"POST": "sync_conflict.resolve"}

    @extend_schema(request=ConflictResolveInput, responses=ConflictSerializer)
    def post(self, request, pk):
        self.here().get(pk=pk)
        data = valid(ConflictResolveInput, request)
        return self.shown(sync.resolve(pk, user_id=self.person_id, **data), many=False)
