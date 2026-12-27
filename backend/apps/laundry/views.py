"""Linge de l'hôtel : /api/v1/laundry/… (spécifications, section 14)."""

from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import serializers
from rest_framework.response import Response

from apps.core.models import Establishment, User
from apps.core.pagination import DefaultPagination
from apps.core.tenant import ESTABLISHMENT_HEADER, HEADER, TenantAPIView
from apps.socle.services import money

from .models import (
    Allotment,
    Cause,
    Discard,
    LinenType,
    ListStatus,
    Movement,
    Place,
    PriceBasis,
    State,
)
from .services import board, common, discards, movements, places, types

headers = extend_schema(
    parameters=[
        OpenApiParameter(HEADER, str, OpenApiParameter.HEADER, required=True),
        OpenApiParameter(ESTABLISHMENT_HEADER, str, OpenApiParameter.HEADER, required=True),
    ]
)
VIEW, MOVE, COUNT = "linen.view", "linen.move", "linen.count"
CONFIG = "laundry_config.manage"
PIECES = 1_000_000


def valid(serializer_class, request) -> dict:
    serializer = serializer_class(data=request.data)
    serializer.is_valid(raise_exception=True)
    return dict(serializer.validated_data)


def asked(serializer_class, request) -> dict:
    serializer = serializer_class(data=request.query_params)
    serializer.is_valid(raise_exception=True)
    return dict(serializer.validated_data)


def names(user_ids) -> dict:
    return {
        user.pk: f"{user.first_name} {user.last_name}".strip()
        for user in User.objects.filter(pk__in=set(user_ids) - {None})
    }


class LaundryView(TenantAPIView):
    module = "laundry"

    def here(self, model, pk):
        """Objet de cet établissement ; ailleurs, 404."""
        return model.objects.get(pk=pk, establishment_id=self.establishment_id)

    def currency(self) -> str:
        return Establishment.objects.get(pk=self.establishment_id).main_currency

    def paged(self, request, rows, show):
        paginator = DefaultPagination()
        page = paginator.paginate_queryset(rows, request, view=self)
        return paginator.get_paginated_response(show(page))


class LinenArchiveInput(serializers.Serializer):
    version = serializers.IntegerField()
    archived = serializers.BooleanField()


class LinenArchivedFilter(serializers.Serializer):
    archived = serializers.BooleanField(required=False, default=False)


# Tableau.


class LinenStateQuantitySerializer(serializers.Serializer):
    state = serializers.ChoiceField(choices=State.choices)
    quantity = serializers.IntegerField()


class LinenAskedSerializer(serializers.Serializer):
    number = serializers.CharField()
    quantity = serializers.IntegerField()


class LinenNeedSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    name = serializers.CharField()
    need = serializers.IntegerField(allow_null=True, help_text="Vide : aucune dotation")
    total = serializers.IntegerField(help_text="Pièces en circulation, somme des états")
    missing = serializers.IntegerField(allow_null=True)
    states = LinenStateQuantitySerializer(many=True)
    waiting = serializers.IntegerField(help_text="Pièces dont la sortie attend un accord")
    asked = LinenAskedSerializer(many=True, help_text="Demandes d'achat encore attendues")
    linked = serializers.BooleanField(help_text="Le linge neuf se prend dans le Stock")
    uniform = serializers.BooleanField()


class LinenLineSerializer(serializers.Serializer):
    linen_type_id = serializers.UUIDField()
    quantity = serializers.IntegerField()


class LinenPlaceContentSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    name = serializers.CharField()
    state = serializers.ChoiceField(choices=State.choices)
    counting = serializers.BooleanField(help_text="Un inventaire y est en cours")
    lines = LinenLineSerializer(many=True)


class LinenLossSerializer(serializers.Serializer):
    name = serializers.CharField(help_text="Prestataire ou buanderie")
    sent = serializers.IntegerField()
    missing = serializers.IntegerField(help_text="Manquants non revenus")
    damaged = serializers.IntegerField()
    percent = serializers.CharField(help_text="Manquants sur envoyés")
    high = serializers.BooleanField(help_text="Au-dessus du taux d'alerte de l'établissement")


class LinenRoomProblemSerializer(serializers.Serializer):
    room = serializers.CharField()
    problem = serializers.CharField()


class LinenCleaningSerializer(serializers.Serializer):
    automatic = serializers.BooleanField(help_text="Le linge bouge à la fin de chaque ménage")
    rooms = serializers.IntegerField(help_text="Chambres servies aujourd'hui")
    problems = LinenRoomProblemSerializer(many=True)


class LinenBoardSerializer(serializers.Serializer):
    types = LinenNeedSerializer(many=True)
    places = LinenPlaceContentSerializer(many=True)
    late_batches = serializers.IntegerField(help_text="Lots de lavage non revenus à temps")
    to_claim = serializers.IntegerField(help_text="Pièces manquantes sans réponse")
    losses = LinenLossSerializer(many=True, help_text="Lots reçus depuis 90 jours")
    cleaning = LinenCleaningSerializer()


@headers
class BalanceView(LaundryView):
    required = {"GET": VIEW}

    @extend_schema(responses=LinenBoardSerializer)
    def get(self, request):
        return Response(LinenBoardSerializer(board.of(self.establishment_id)).data)


# Types et dotations.


class LinenAllotmentSerializer(serializers.Serializer):
    target = serializers.ChoiceField(choices=Allotment.Target.choices)
    target_ref = serializers.UUIDField(allow_null=True)
    target_name = serializers.CharField()
    units = serializers.IntegerField(
        allow_null=True, help_text="Chambres, tables ou personnes ; vide : ne se compte plus"
    )
    counted = serializers.BooleanField(help_text="Compté dans l'hébergement, non saisi")
    quantity = serializers.IntegerField()
    sets = serializers.IntegerField(allow_null=True, help_text="Vide : le nombre habituel")


class LinenTypeSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    name = serializers.CharField()
    size = serializers.CharField()
    colour = serializers.CharField()
    label = serializers.CharField(help_text="Nom, taille et couleur")
    life_washes = serializers.IntegerField(allow_null=True)
    replacement_cost = serializers.CharField(allow_null=True)
    stock_item_id = serializers.UUIDField(allow_null=True, help_text="Article du Stock")
    stock_item_name = serializers.CharField()
    uniform = serializers.BooleanField(help_text="Se remet à une personne contre signature")
    need = serializers.IntegerField(allow_null=True)
    allotments = LinenAllotmentSerializer(many=True)
    status = serializers.ChoiceField(choices=ListStatus.choices)
    version = serializers.IntegerField()


class LinenAllotmentInput(serializers.Serializer):
    target = serializers.ChoiceField(choices=Allotment.Target.choices)
    target_ref = serializers.UUIDField(required=False, allow_null=True)
    target_name = serializers.CharField(max_length=100, required=False, allow_blank=True)
    units = serializers.IntegerField(
        required=False, allow_null=True, min_value=0, max_value=100_000
    )
    quantity = serializers.IntegerField(min_value=1, max_value=1000)
    sets = serializers.IntegerField(required=False, allow_null=True, min_value=1, max_value=10)


class LinenTypeInput(serializers.Serializer):
    name = serializers.CharField(max_length=60)
    size = serializers.CharField(max_length=30, required=False, allow_blank=True)
    colour = serializers.CharField(max_length=30, required=False, allow_blank=True)
    life_washes = serializers.IntegerField(
        required=False, allow_null=True, min_value=1, max_value=10_000
    )
    replacement_cost = serializers.DecimalField(
        max_digits=20, decimal_places=4, min_value=0, required=False, allow_null=True
    )
    stock_item_id = serializers.UUIDField(required=False, allow_null=True)
    uniform = serializers.BooleanField(required=False, default=False)
    allotments = LinenAllotmentInput(many=True, max_length=50)


class LinenTypeEdit(LinenTypeInput):
    version = serializers.IntegerField()


def type_rows(rows, currency, needs) -> list[dict]:
    return [
        {
            "id": row.pk,
            "name": row.name,
            "size": row.size,
            "colour": row.colour,
            "label": str(row),
            "life_washes": row.life_washes,
            "replacement_cost": None
            if row.replacement_cost is None
            else str(money.quantize(row.replacement_cost, currency)),
            "stock_item_id": row.stock_item_ref,
            "stock_item_name": row.stock_item_name,
            "uniform": row.uniform,
            "need": needs.of(row.allotments.all()),
            "allotments": [
                {
                    "target": item.target,
                    "target_ref": item.target_ref,
                    "target_name": item.target_name,
                    "units": needs.units(item),
                    "counted": item.units is None
                    or item.target == Allotment.Target.ROOM
                    and needs.rooms is not None,
                    "quantity": item.quantity,
                    "sets": item.sets,
                }
                for item in sorted(row.allotments.all(), key=lambda a: a.position)
            ],
            "status": row.status,
            "version": row.version,
        }
        for row in rows
    ]


class TypeView(LaundryView):
    def shown(self, pk, status=200):
        rows = LinenType.objects.filter(pk=pk).prefetch_related("allotments")
        data = type_rows(rows, self.currency(), types.Needs(self.establishment_id))[0]
        return Response(LinenTypeSerializer(data).data, status=status)


@headers
class LinenTypeListView(TypeView):
    required = {"GET": VIEW, "POST": CONFIG}

    @extend_schema(parameters=[LinenArchivedFilter], responses=LinenTypeSerializer(many=True))
    def get(self, request):
        rows = LinenType.objects.filter(establishment_id=self.establishment_id)
        if not asked(LinenArchivedFilter, request)["archived"]:
            rows = rows.filter(status=ListStatus.ACTIVE)
        found = type_rows(
            rows.prefetch_related("allotments").order_by("name", "size", "colour"),
            self.currency(),
            types.Needs(self.establishment_id),
        )
        return Response(LinenTypeSerializer(found, many=True).data)

    @extend_schema(request=LinenTypeInput, responses={201: LinenTypeSerializer})
    def post(self, request):
        row = types.create(self.establishment_id, **valid(LinenTypeInput, request))
        return self.shown(row.pk, 201)


@headers
class LinenTypeDetailView(TypeView):
    required = {"PUT": CONFIG}

    @extend_schema(request=LinenTypeEdit, responses=LinenTypeSerializer)
    def put(self, request, pk):
        self.here(LinenType, pk)
        data = valid(LinenTypeEdit, request)
        types.update(pk, expected_version=data.pop("version"), **data)
        return self.shown(pk)


@headers
class LinenTypeArchiveView(TypeView):
    required = {"POST": CONFIG}

    @extend_schema(request=LinenArchiveInput, responses=LinenTypeSerializer)
    def post(self, request, pk):
        self.here(LinenType, pk)
        data = valid(LinenArchiveInput, request)
        types.set_archived(pk, expected_version=data["version"], archived=data["archived"])
        return self.shown(pk)


# Lieux.


class LinenPlaceSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    name = serializers.CharField()
    state = serializers.ChoiceField(choices=State.choices)
    provider_id = serializers.UUIDField(allow_null=True, help_text="Fiche fournisseur des Achats")
    provider_name = serializers.CharField(help_text="Vide : la buanderie de l'hôtel")
    provider_contact = serializers.CharField()
    price_basis = serializers.ChoiceField(choices=PriceBasis.choices, allow_null=True)
    unit_price = serializers.CharField(allow_null=True, help_text="Hors taxe")
    after_cleaning = serializers.BooleanField(help_text="Sert aux chambres après le ménage")
    floor = serializers.CharField(help_text="Étage servi ; vide : tous les autres")
    status = serializers.ChoiceField(choices=ListStatus.choices)
    version = serializers.IntegerField()


class LinenPlaceInput(serializers.Serializer):
    name = serializers.CharField(max_length=60)
    state = serializers.ChoiceField(choices=State.choices)
    provider_id = serializers.UUIDField(required=False, allow_null=True)
    provider_name = serializers.CharField(max_length=150, required=False, allow_blank=True)
    provider_contact = serializers.CharField(max_length=150, required=False, allow_blank=True)
    price_basis = serializers.ChoiceField(
        choices=PriceBasis.choices, required=False, allow_null=True
    )
    unit_price = serializers.DecimalField(
        max_digits=20, decimal_places=4, min_value=0, required=False, allow_null=True
    )
    after_cleaning = serializers.BooleanField(required=False, default=False)
    floor = serializers.CharField(max_length=20, required=False, allow_blank=True)


class LinenPlaceEdit(LinenPlaceInput):
    version = serializers.IntegerField()


class PlaceView(LaundryView):
    def show(self, rows) -> list:
        found = [
            {
                "id": row.pk,
                "name": row.name,
                "state": row.state,
                "provider_id": row.provider_ref,
                "provider_name": row.provider_name,
                "provider_contact": row.provider_contact,
                "price_basis": row.price_basis or None,
                # Un prix au kilo peut être plus fin que la monnaie : tel que saisi.
                "unit_price": None if row.unit_price is None else f"{row.unit_price.normalize():f}",
                "after_cleaning": row.after_cleaning,
                "floor": row.floor,
                "status": row.status,
                "version": row.version,
            }
            for row in rows
        ]
        return LinenPlaceSerializer(found, many=True).data


@headers
class PlaceListView(PlaceView):
    required = {"GET": VIEW, "POST": CONFIG}

    @extend_schema(parameters=[LinenArchivedFilter], responses=LinenPlaceSerializer(many=True))
    def get(self, request):
        rows = Place.objects.filter(establishment_id=self.establishment_id).order_by("name")
        if not asked(LinenArchivedFilter, request)["archived"]:
            rows = rows.filter(status=ListStatus.ACTIVE)
        return Response(self.show(rows))

    @extend_schema(request=LinenPlaceInput, responses={201: LinenPlaceSerializer})
    def post(self, request):
        row = places.create(self.establishment_id, **valid(LinenPlaceInput, request))
        return Response(self.show([row])[0], status=201)


@headers
class PlaceDetailView(PlaceView):
    required = {"PUT": CONFIG}

    @extend_schema(request=LinenPlaceEdit, responses=LinenPlaceSerializer)
    def put(self, request, pk):
        self.here(Place, pk)
        data = valid(LinenPlaceEdit, request)
        row = places.update(pk, expected_version=data.pop("version"), **data)
        return Response(self.show([row])[0])


@headers
class PlaceArchiveView(PlaceView):
    required = {"POST": CONFIG}

    @extend_schema(request=LinenArchiveInput, responses=LinenPlaceSerializer)
    def post(self, request, pk):
        self.here(Place, pk)
        data = valid(LinenArchiveInput, request)
        row = places.set_archived(pk, expected_version=data["version"], archived=data["archived"])
        return Response(self.show([row])[0])


class LinenProviderSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    name = serializers.CharField()


@headers
class ProviderListView(LaundryView):
    """Fournisseurs des Achats, pour relier un lieu de lavage à son prestataire."""

    required = {"GET": CONFIG}

    @extend_schema(responses=LinenProviderSerializer(many=True))
    def get(self, request):
        rows = common.suppliers(self.establishment_id)
        return Response(LinenProviderSerializer(rows, many=True).data)


class LinenRoomTypeSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    name = serializers.CharField()
    rooms = serializers.IntegerField()


class LinenOptionsSerializer(serializers.Serializer):
    lodging = serializers.BooleanField(help_text="L'hébergement est actif : il compte les chambres")
    room_types = LinenRoomTypeSerializer(many=True)
    sets = serializers.IntegerField(help_text="Nombre de jeux habituel")
    approval_pieces = serializers.IntegerField(
        help_text="Au-delà, une sortie s'approuve et un écart s'explique"
    )
    currency = serializers.CharField()


@headers
class OptionsView(LaundryView):
    required = {"GET": VIEW}

    @extend_schema(responses=LinenOptionsSerializer)
    def get(self, request):
        here = self.establishment_id
        rooms = common.pms(here)
        found = {
            "lodging": rooms is not None,
            "room_types": rooms.counted(here) if rooms else [],
            "sets": types.Needs(here).sets,
            "approval_pieces": common.threshold(here),
            "currency": self.currency(),
        }
        return Response(LinenOptionsSerializer(found).data)


# Mouvements.


class LinenMovementSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    kind = serializers.ChoiceField(choices=Movement.Kind.choices)
    linen = serializers.CharField()
    quantity = serializers.IntegerField()
    from_place = serializers.CharField(allow_null=True)
    to_place = serializers.CharField(allow_null=True)
    cause = serializers.ChoiceField(choices=Cause.choices, allow_null=True)
    note = serializers.CharField()
    created_at = serializers.DateTimeField()
    created_by = serializers.CharField(allow_null=True)
    reversed = serializers.BooleanField()
    reversible = serializers.BooleanField(help_text="Par la personne qui lit")


class LinenMovementFilter(serializers.Serializer):
    linen_type = serializers.UUIDField(required=False)
    place = serializers.UUIDField(required=False)
    kind = serializers.ChoiceField(choices=Movement.Kind.choices, required=False)


class LinenLineInput(serializers.Serializer):
    linen_type_id = serializers.UUIDField()
    quantity = serializers.IntegerField(min_value=1, max_value=PIECES)


class LinenMovementInput(serializers.Serializer):
    gesture_id = serializers.UUIDField(help_text="Renvoyé, le même geste ne compte qu'une fois")
    from_place_id = serializers.UUIDField(
        required=False, allow_null=True, help_text="Vide : du linge entre en circulation"
    )
    to_place_id = serializers.UUIDField()
    warehouse_id = serializers.UUIDField(
        required=False, allow_null=True, help_text="Dépôt du Stock d'où sort le linge neuf"
    )
    already_ours = serializers.BooleanField(
        required=False, default=False, help_text="Déjà dans l'hôtel : rien ne sort du Stock"
    )
    lines = LinenLineInput(many=True, max_length=100)
    note = serializers.CharField(max_length=200, required=False, allow_blank=True)


class LinenReasonInput(serializers.Serializer):
    reason = serializers.CharField(max_length=200)


class MovementRowsView(LaundryView):
    def rows(self):
        return Movement.objects.filter(establishment_id=self.establishment_id).select_related(
            "linen_type", "from_place", "to_place", "reversal"
        )

    def show(self, rows) -> list:
        people = names(row.created_by_id for row in rows)
        total = self.rights.has(discards.APPROVE, self.establishment_id)
        move = self.rights.has(MOVE, self.establishment_id)
        kind = Movement.Kind
        found = [
            {
                "id": row.pk,
                "kind": row.kind,
                "linen": str(row.linen_type),
                "quantity": row.quantity,
                "from_place": row.from_place and row.from_place.name,
                "to_place": row.to_place and row.to_place.name,
                "cause": row.cause or None,
                "note": row.note,
                "created_at": row.created_at,
                "created_by": people.get(row.created_by_id),
                "reversed": hasattr(row, "reversal"),
                "reversible": move
                and not hasattr(row, "reversal")
                and row.source_type not in movements.TIED
                and (row.kind == kind.MOVE or total and row.kind in (kind.ENTRY, kind.EXIT)),
            }
            for row in rows
        ]
        return LinenMovementSerializer(found, many=True).data


@headers
class MovementListView(MovementRowsView):
    required = {"GET": VIEW, "POST": MOVE}

    @extend_schema(
        parameters=[LinenMovementFilter, OpenApiParameter("page", int)],
        responses=LinenMovementSerializer(many=True),
    )
    def get(self, request):
        data = asked(LinenMovementFilter, request)
        rows = self.rows()
        if "linen_type" in data:
            rows = rows.filter(linen_type_id=data["linen_type"])
        if "kind" in data:
            rows = rows.filter(kind=data["kind"])
        if "place" in data:
            rows = rows.filter(from_place_id=data["place"]) | rows.filter(to_place_id=data["place"])
        return self.paged(request, rows.order_by("-created_at", "pk"), self.show)

    @extend_schema(request=LinenMovementInput, responses={201: LinenBoardSerializer})
    def post(self, request):
        movements.move(self.establishment_id, **valid(LinenMovementInput, request))
        return Response(LinenBoardSerializer(board.of(self.establishment_id)).data, status=201)


@headers
class MovementReverseView(MovementRowsView):
    required = {"POST": MOVE}

    @extend_schema(request=LinenReasonInput, responses=LinenMovementSerializer)
    def post(self, request, pk):
        self.here(Movement, pk)
        row = movements.reverse(
            pk,
            note=valid(LinenReasonInput, request)["reason"],
            may_discard=self.rights.has(discards.APPROVE, self.establishment_id),
        )
        return Response(self.show(list(self.rows().filter(pk=row.pk)))[0])


# Sorties.


class LinenDiscardSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    linen = serializers.CharField()
    place = serializers.CharField()
    quantity = serializers.IntegerField()
    cause = serializers.ChoiceField(choices=Cause.choices)
    reason = serializers.CharField()
    status = serializers.ChoiceField(choices=Discard.Status.choices)
    requested_at = serializers.DateTimeField()
    requested_by = serializers.CharField(allow_null=True)
    decided_at = serializers.DateTimeField(allow_null=True)
    decided_by = serializers.CharField(allow_null=True)
    refusal = serializers.CharField()
    mine = serializers.BooleanField(help_text="Demandée par la personne qui lit")


class LinenDiscardInput(serializers.Serializer):
    gesture_id = serializers.UUIDField()
    linen_type_id = serializers.UUIDField()
    place_id = serializers.UUIDField()
    quantity = serializers.IntegerField(min_value=1, max_value=PIECES)
    cause = serializers.ChoiceField(choices=Cause.choices)
    reason = serializers.CharField(max_length=200)


class LinenDiscardFilter(serializers.Serializer):
    status = serializers.ChoiceField(choices=Discard.Status.choices, required=False)


class DiscardView(LaundryView):
    def show(self, rows) -> list:
        people = names(pk for row in rows for pk in (row.requested_by_id, row.decided_by_id))
        found = [
            {
                "id": row.pk,
                "linen": str(row.linen_type),
                "place": row.place.name,
                "quantity": row.quantity,
                "cause": row.cause,
                "reason": row.reason,
                "status": row.status,
                "requested_at": row.requested_at,
                "requested_by": people.get(row.requested_by_id),
                "decided_at": row.decided_at,
                "decided_by": people.get(row.decided_by_id),
                "refusal": row.refusal,
                "mine": row.requested_by_id == self.request.user.pk,
            }
            for row in rows
        ]
        return LinenDiscardSerializer(found, many=True).data


@headers
class DiscardListView(DiscardView):
    required = {"GET": VIEW, "POST": MOVE}

    @extend_schema(
        parameters=[LinenDiscardFilter, OpenApiParameter("page", int)],
        responses=LinenDiscardSerializer(many=True),
    )
    def get(self, request):
        rows = Discard.objects.filter(
            establishment_id=self.establishment_id, **asked(LinenDiscardFilter, request)
        ).select_related("linen_type", "place")
        return self.paged(request, rows.order_by("-requested_at", "pk"), self.show)

    @extend_schema(request=LinenDiscardInput, responses={201: LinenDiscardSerializer})
    def post(self, request):
        row = discards.request(self.establishment_id, **valid(LinenDiscardInput, request))
        return Response(self.show([row])[0], status=201)


@headers
class DiscardApproveView(DiscardView):
    required = {"POST": discards.APPROVE}

    @extend_schema(request=None, responses=LinenDiscardSerializer)
    def post(self, request, pk):
        self.here(Discard, pk)
        return Response(self.show([discards.approve(pk)])[0])


@headers
class DiscardRefuseView(DiscardView):
    required = {"POST": discards.APPROVE}

    @extend_schema(request=LinenReasonInput, responses=LinenDiscardSerializer)
    def post(self, request, pk):
        self.here(Discard, pk)
        return Response(self.show([discards.refuse(pk, **valid(LinenReasonInput, request))])[0])
