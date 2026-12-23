"""Points de vente, terminaux et carte : /api/v1/pos/… (section 12.1 ; lot V-L1)."""

from uuid import UUID

from django.http import HttpResponse
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema, extend_schema_field
from rest_framework import serializers
from rest_framework.parsers import MultiPartParser
from rest_framework.response import Response

from apps.core.context import current, switch_context
from apps.core.errors import NotFound
from apps.core.errors_identity import Refused
from apps.core.models import Establishment
from apps.core.services import files, images, parameters, rights
from apps.core.tenant import ESTABLISHMENT_HEADER, HEADER, TenantAPIView
from apps.socle.models import CashRegister, SalesFamily

from .models import (
    Category,
    Meal,
    MenuItem,
    OptionGroup,
    OrderLine,
    Outlet,
    RecordStatus,
    Station,
    Terminal,
)
from .services import menu, outlets, pins, recipes, stations, terminals

TERMINAL_HEADER = "X-Terminal-Key"
SERVER_HEADER = "X-Server-Token"
headers = extend_schema(
    parameters=[
        OpenApiParameter(HEADER, str, OpenApiParameter.HEADER, required=True),
        OpenApiParameter(ESTABLISHMENT_HEADER, str, OpenApiParameter.HEADER, required=True),
    ]
)
archived_filter = OpenApiParameter("archived", bool)
HOUR = r"^([01]\d|2[0-3]):[0-5]\d$"
CODE = r"^[A-Za-z0-9_-]{1,20}$"


def valid(serializer_class, request, **options):
    serializer = serializer_class(data=request.data, **options)
    serializer.is_valid(raise_exception=True)
    return dict(serializer.validated_data)


class PosView(TenantAPIView):
    """Route du point de vente. Un serveur identifié par son PIN y remplace la personne connectée :
    ses droits, réduits à la salle, et son nom dans le journal (8.5)."""

    module = "pos"
    model = None  # Modèle des routes sur un seul objet.
    server = None  # PIN du serveur identifié sur le terminal.

    def terminal(self):
        """Terminal déclaré de l'appareil ; un PIN ne vaut rien ailleurs (14.5)."""
        key = self.request.headers.get(TERMINAL_HEADER)
        if not key:
            raise Refused(
                "Un code PIN ne sert que sur un terminal déclaré.", code="TERMINAL_REQUIS"
            )
        return terminals.identify(self.establishment_id, key)

    def enter_establishment(self, membership, code):
        self.person_id = self.request.user.pk
        token = self.request.headers.get(SERVER_HEADER)
        if token:
            membership = self.become_server(token)
        super().enter_establishment(membership, self.needed(code))

    def needed(self, code):
        """Permission exigée, une fois connue la personne qui agit."""
        return code

    def become_server(self, token):
        try:
            self.establishment_id = UUID(self.request.headers.get(ESTABLISHMENT_HEADER) or "")
        except ValueError:
            raise NotFound from None
        # Le compte de la tablette doit lui-même avoir accès au lieu.
        perimeter = self.rights.perimeter()
        if perimeter != rights.EVERYWHERE and self.establishment_id not in perimeter:
            raise NotFound
        self.server = pins.acting(self.terminal(), token)
        self.rights = pins.rights_of(self.server)
        self.person_id = self.server.membership.user_id
        switch_context(organisation_id=current().organisation_id, user_id=self.person_id)
        return self.server.membership

    def here(self, model=None):
        return (model or self.model).objects.filter(establishment_id=self.establishment_id)

    def listed(self, request, model):
        rows = self.here(model)
        if request.query_params.get("archived") not in ("1", "true"):
            rows = rows.filter(status=RecordStatus.ACTIVE)
        return rows

    def change(self, request, pk, serializer_class, update):
        """Modification partielle : objet d'ici, version attendue, puis service."""
        self.here().get(pk=pk)
        data = valid(serializer_class, request, partial=True)
        return update(pk, expected_version=data.pop("version", -1), **data)


class StatusView(PosView):
    """Archivage ou réactivation, selon la route."""

    archived = True
    perform = None  # Fonction (identifiant, archivé) -> objet.
    output = None

    def post(self, request, pk):
        self.here().get(pk=pk)
        return Response(self.output(type(self).perform(pk, self.archived)).data)


# Postes de préparation.


class StationSerializer(serializers.ModelSerializer):
    class Meta:
        model = Station
        fields = ["id", "name", "warehouse_id", "status", "version"]


class StationInput(serializers.Serializer):
    name = serializers.CharField(max_length=60)


class StationEdit(serializers.Serializer):
    version = serializers.IntegerField()
    name = serializers.CharField(max_length=60, required=False)
    # Dépôt du module Stock où le poste se sert ; vide : celui par défaut.
    warehouse_id = serializers.UUIDField(required=False, allow_null=True)


@headers
class StationListView(PosView):
    required = {"GET": "menu_item.view", "POST": "pos_config.manage"}

    @extend_schema(parameters=[archived_filter], responses=StationSerializer(many=True))
    def get(self, request):
        rows = self.listed(request, Station).order_by("name")
        return Response(StationSerializer(rows, many=True).data)

    @extend_schema(request=StationInput, responses={201: StationSerializer})
    def post(self, request):
        station = stations.create(
            establishment_id=self.establishment_id, **valid(StationInput, request)
        )
        return Response(StationSerializer(station).data, status=201)


@headers
class StationDetailView(PosView):
    model = Station
    required = {"PATCH": "pos_config.manage"}

    @extend_schema(request=StationEdit, responses=StationSerializer)
    def patch(self, request, pk):
        station = self.change(request, pk, StationEdit, stations.update)
        return Response(StationSerializer(station).data)


@headers
@extend_schema(request=None, responses=StationSerializer)
class StationStatusView(StatusView):
    model, output = Station, StationSerializer
    required = {"POST": "pos_config.manage"}
    perform = stations.set_archived


# Points de vente.


class ServicePeriod(serializers.Serializer):
    name = serializers.CharField(max_length=40)
    start = serializers.RegexField(HOUR)
    end = serializers.RegexField(HOUR)


class OutletSerializer(serializers.ModelSerializer):
    services = ServicePeriod(many=True)
    register_ids = serializers.SerializerMethodField()

    class Meta:
        model = Outlet
        fields = [
            "id",
            "code",
            "name",
            "kind",
            "services",
            "register_ids",
            "pay_first",
            "reservation_notice",
            "tray_item_id",
            "status",
            "version",
        ]

    @extend_schema_field(serializers.ListField(child=serializers.UUIDField()))
    def get_register_ids(self, outlet):
        return outlets.register_ids(outlet)


class OutletInput(serializers.Serializer):
    code = serializers.RegexField(CODE)
    name = serializers.CharField(max_length=100)
    kind = serializers.ChoiceField(choices=Outlet.Kind.choices)
    services = ServicePeriod(many=True, required=False)
    register_ids = serializers.ListField(child=serializers.UUIDField(), required=False)
    # Au comptoir : le paiement avant la préparation.
    pay_first = serializers.BooleanField(required=False)


class OutletEdit(serializers.Serializer):
    version = serializers.IntegerField()
    # Minutes avant l'heure où une table réservée se montre sur le plan.
    reservation_notice = serializers.IntegerField(min_value=0, max_value=720, required=False)
    # Article ajouté seul à une commande en chambre ; vide : aucun.
    tray_item_id = serializers.UUIDField(required=False, allow_null=True)
    name = serializers.CharField(max_length=100, required=False)
    kind = serializers.ChoiceField(choices=Outlet.Kind.choices, required=False)
    services = ServicePeriod(many=True, required=False)
    register_ids = serializers.ListField(child=serializers.UUIDField(), required=False)
    # Au comptoir : le paiement avant la préparation.
    pay_first = serializers.BooleanField(required=False)


@headers
class OutletListView(PosView):
    required = {"GET": "menu_item.view", "POST": "pos_config.manage"}

    @extend_schema(parameters=[archived_filter], responses=OutletSerializer(many=True))
    def get(self, request):
        rows = self.listed(request, Outlet).prefetch_related("register_links").order_by("code")
        return Response(OutletSerializer(rows, many=True).data)

    @extend_schema(request=OutletInput, responses={201: OutletSerializer})
    def post(self, request):
        outlet = outlets.create(
            establishment_id=self.establishment_id, **valid(OutletInput, request)
        )
        return Response(OutletSerializer(outlet).data, status=201)


@headers
class OutletDetailView(PosView):
    model = Outlet
    required = {"PATCH": "pos_config.manage"}

    @extend_schema(request=OutletEdit, responses=OutletSerializer)
    def patch(self, request, pk):
        outlet = self.change(request, pk, OutletEdit, outlets.update)
        return Response(OutletSerializer(outlet).data)


@headers
@extend_schema(request=None, responses=OutletSerializer)
class OutletStatusView(StatusView):
    model, output = Outlet, OutletSerializer
    required = {"POST": "pos_config.manage"}
    perform = outlets.set_archived


# Terminaux.


class TerminalSerializer(serializers.ModelSerializer):
    outlet_name = serializers.CharField(source="outlet.name")
    register_name = serializers.SerializerMethodField()

    class Meta:
        model = Terminal
        fields = [
            "id",
            "name",
            "outlet_id",
            "outlet_name",
            "register_id",
            "register_name",
            "status",
            "last_seen_at",
            # Annoncées par l'appareil et pas encore envoyées.
            "pending_operations",
            "version",
        ]

    def get_register_name(self, terminal) -> str | None:
        return terminal.register.name if terminal.register_id else None


class TerminalCodeSerializer(serializers.Serializer):
    """Le code n'est montré qu'une fois."""

    terminal = TerminalSerializer()
    code = serializers.CharField()
    expires_at = serializers.DateTimeField()


class TerminalKeySerializer(serializers.Serializer):
    """La clé reste sur l'appareil ; elle ne se relit pas."""

    terminal = TerminalSerializer()
    key = serializers.CharField()


class TerminalInput(serializers.Serializer):
    name = serializers.CharField(max_length=60)
    outlet_id = serializers.UUIDField()
    register_id = serializers.UUIDField(required=False, allow_null=True)


class TerminalEdit(TerminalInput):
    version = serializers.IntegerField()


class TerminalRevokeInput(serializers.Serializer):
    # Obligatoire si des opérations hors ligne attendent encore.
    reason = serializers.CharField(max_length=300, required=False, allow_blank=True, default="")


class PairInput(serializers.Serializer):
    code = serializers.CharField(max_length=20)


def code_response(terminal, code, status=200):
    body = {"terminal": terminal, "code": code, "expires_at": terminal.pairing_expires_at}
    return Response(TerminalCodeSerializer(body).data, status=status)


@headers
class TerminalListView(PosView):
    required = {"GET": "pos_config.manage", "POST": "pos_config.manage"}

    @extend_schema(responses=TerminalSerializer(many=True))
    def get(self, request):
        rows = self.here(Terminal).select_related("outlet", "register").order_by("name")
        return Response(TerminalSerializer(rows, many=True).data)

    @extend_schema(request=TerminalInput, responses={201: TerminalCodeSerializer})
    def post(self, request):
        terminal, code = terminals.create(
            establishment_id=self.establishment_id, **valid(TerminalInput, request)
        )
        return code_response(terminal, code, 201)


@headers
class TerminalDetailView(PosView):
    model = Terminal
    required = {"PATCH": "pos_config.manage"}

    @extend_schema(request=TerminalEdit, responses=TerminalSerializer)
    def patch(self, request, pk):
        terminal = self.change(request, pk, TerminalEdit, terminals.update)
        return Response(TerminalSerializer(terminal).data)


@headers
class TerminalCodeView(PosView):
    model = Terminal
    required = {"POST": "pos_config.manage"}

    @extend_schema(request=None, responses=TerminalCodeSerializer)
    def post(self, request, pk):
        self.here().get(pk=pk)
        return code_response(*terminals.renew_code(pk))


@headers
class TerminalRevokeView(PosView):
    model = Terminal
    required = {"POST": "pos_config.manage"}

    @extend_schema(request=TerminalRevokeInput, responses=TerminalSerializer)
    def post(self, request, pk):
        self.here().get(pk=pk)
        terminal = terminals.revoke(pk, **valid(TerminalRevokeInput, request))
        return Response(TerminalSerializer(terminal).data)


@headers
class TerminalPairView(PosView):
    """L'appareil échange le code du responsable contre sa clé."""

    required = {"POST": "order.view"}

    @extend_schema(request=PairInput, responses=TerminalKeySerializer)
    def post(self, request):
        terminal, key = terminals.pair(self.establishment_id, valid(PairInput, request)["code"])
        return Response(TerminalKeySerializer({"terminal": terminal, "key": key}).data)


@headers
class CurrentTerminalView(PosView):
    required = {"GET": "order.view"}

    @extend_schema(
        parameters=[OpenApiParameter(TERMINAL_HEADER, str, OpenApiParameter.HEADER)],
        responses={200: TerminalSerializer, 204: None},
    )
    def get(self, request):
        key = request.headers.get(TERMINAL_HEADER)
        if not key:
            return Response(status=204)  # Appareil jamais déclaré.
        return Response(TerminalSerializer(terminals.identify(self.establishment_id, key)).data)


# Familles de la carte.


class CategorySerializer(serializers.ModelSerializer):
    translations = serializers.DictField(child=serializers.CharField())
    station_name = serializers.SerializerMethodField()

    class Meta:
        model = Category
        fields = [
            "id",
            "name",
            "translations",
            "color",
            "sales_family",
            "station_id",
            "station_name",
            "display_order",
            "status",
            "version",
        ]

    def get_station_name(self, category) -> str | None:
        return category.station.name if category.station_id else None


class CategoryInput(serializers.Serializer):
    name = serializers.CharField(max_length=60)
    translations = serializers.DictField(child=serializers.CharField(max_length=60), required=False)
    color = serializers.RegexField(r"^#[0-9a-fA-F]{6}$", required=False)
    sales_family = serializers.CharField(max_length=40)
    station_id = serializers.UUIDField(required=False, allow_null=True)
    display_order = serializers.IntegerField(min_value=0, max_value=9999, required=False)


class CategoryEdit(CategoryInput):
    version = serializers.IntegerField()


@headers
class CategoryListView(PosView):
    required = {"GET": "menu_item.view", "POST": "menu_item.edit"}

    @extend_schema(parameters=[archived_filter], responses=CategorySerializer(many=True))
    def get(self, request):
        rows = self.listed(request, Category).select_related("station")
        rows = rows.order_by("display_order", "name")
        return Response(CategorySerializer(rows, many=True).data)

    @extend_schema(request=CategoryInput, responses={201: CategorySerializer})
    def post(self, request):
        category = menu.create_category(
            establishment_id=self.establishment_id, **valid(CategoryInput, request)
        )
        return Response(CategorySerializer(category).data, status=201)


@headers
class CategoryDetailView(PosView):
    model = Category
    required = {"PATCH": "menu_item.edit"}

    @extend_schema(request=CategoryEdit, responses=CategorySerializer)
    def patch(self, request, pk):
        category = self.change(request, pk, CategoryEdit, menu.update_category)
        return Response(CategorySerializer(category).data)


@headers
@extend_schema(request=None, responses=CategorySerializer)
class CategoryStatusView(StatusView):
    model, output = Category, CategorySerializer
    required = {"POST": "menu_item.edit"}
    perform = menu.set_category_archived


# Groupes d'options.


class OptionSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    name = serializers.CharField()
    price = serializers.DecimalField(max_digits=18, decimal_places=4)


class OptionGroupSerializer(serializers.ModelSerializer):
    options = serializers.SerializerMethodField()

    class Meta:
        model = OptionGroup
        fields = ["id", "name", "kind", "minimum", "maximum", "options", "status", "version"]

    @extend_schema_field(OptionSerializer(many=True))
    def get_options(self, group):
        rows = [o for o in group.options.all() if o.status == RecordStatus.ACTIVE]
        return OptionSerializer(sorted(rows, key=lambda o: o.position), many=True).data


class OptionInput(serializers.Serializer):
    id = serializers.UUIDField(required=False, allow_null=True)
    name = serializers.CharField(max_length=60)
    price = serializers.DecimalField(
        max_digits=18, decimal_places=4, min_value=0, required=False, default=0
    )


class OptionGroupInput(serializers.Serializer):
    name = serializers.CharField(max_length=60)
    kind = serializers.ChoiceField(choices=OptionGroup.Kind.choices, required=False)
    minimum = serializers.IntegerField(min_value=0, max_value=50, required=False)
    maximum = serializers.IntegerField(min_value=1, max_value=50, required=False, allow_null=True)
    options = OptionInput(many=True, allow_empty=False)


class OptionGroupEdit(OptionGroupInput):
    version = serializers.IntegerField()


@headers
class OptionGroupListView(PosView):
    required = {"GET": "menu_item.view", "POST": "menu_item.edit"}

    @extend_schema(parameters=[archived_filter], responses=OptionGroupSerializer(many=True))
    def get(self, request):
        rows = self.listed(request, OptionGroup).prefetch_related("options").order_by("name")
        return Response(OptionGroupSerializer(rows, many=True).data)

    @extend_schema(request=OptionGroupInput, responses={201: OptionGroupSerializer})
    def post(self, request):
        group = menu.create_group(
            establishment_id=self.establishment_id, **valid(OptionGroupInput, request)
        )
        return Response(OptionGroupSerializer(group).data, status=201)


@headers
class OptionGroupDetailView(PosView):
    model = OptionGroup
    required = {"PATCH": "menu_item.edit"}

    @extend_schema(request=OptionGroupEdit, responses=OptionGroupSerializer)
    def patch(self, request, pk):
        group = self.change(request, pk, OptionGroupEdit, menu.update_group)
        return Response(OptionGroupSerializer(group).data)


@headers
@extend_schema(request=None, responses=OptionGroupSerializer)
class OptionGroupStatusView(StatusView):
    model, output = OptionGroup, OptionGroupSerializer
    required = {"POST": "menu_item.edit"}
    perform = menu.set_group_archived


# Articles.

SALE_BLOCKERS = ["archive", "sans_prix", "epuise", "hors_horaire"]


class SaleHours(serializers.Serializer):
    """Jours de 1 (lundi) à 7 ; une plage peut passer minuit."""

    days = serializers.ListField(
        child=serializers.IntegerField(min_value=1, max_value=7), allow_empty=False
    )
    start = serializers.RegexField(HOUR)
    end = serializers.RegexField(HOUR)


class PriceRuleSerializer(serializers.Serializer):
    """Prix pour un lieu, une période, ou les deux (3.5) ; vide : partout, ou tout le temps."""

    outlet_id = serializers.UUIDField(required=False, allow_null=True)
    days = serializers.ListField(
        child=serializers.IntegerField(min_value=1, max_value=7), required=False, default=list
    )
    start = serializers.RegexField(HOUR, required=False, allow_blank=True, default="")
    end = serializers.RegexField(HOUR, required=False, allow_blank=True, default="")
    price = serializers.DecimalField(max_digits=18, decimal_places=4, min_value=0)


class MenuStepChoiceInput(serializers.Serializer):
    item_id = serializers.UUIDField()
    supplement = serializers.DecimalField(
        max_digits=18, decimal_places=4, min_value=0, required=False, default=0
    )


class MenuStepInput(serializers.Serializer):
    name = serializers.CharField(max_length=60)
    course = serializers.ChoiceField(
        choices=OrderLine.Course.choices, required=False, allow_blank=True, default=""
    )
    choices = MenuStepChoiceInput(many=True, max_length=100)


class MenuStepChoiceSerializer(serializers.Serializer):
    item_id = serializers.UUIDField()
    name = serializers.CharField(source="item.name")
    supplement = serializers.DecimalField(max_digits=18, decimal_places=None)
    group_ids = serializers.SerializerMethodField()
    sold_out = serializers.SerializerMethodField()

    @extend_schema_field(serializers.ListField(child=serializers.UUIDField()))
    def get_group_ids(self, choice):
        links = sorted(choice.item.group_links.all(), key=lambda link: link.position)
        return [str(link.group_id) for link in links]

    def get_sold_out(self, choice) -> bool:
        return bool({"archive", "epuise"} & set(self.context["state"].blockers(choice.item)))


class MenuStepSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    name = serializers.CharField()
    course = serializers.ChoiceField(choices=OrderLine.Course.choices, allow_blank=True)
    choices = MenuStepChoiceSerializer(many=True)


class PosItemSerializer(serializers.ModelSerializer):
    category_name = serializers.CharField(source="category.name")
    translations = serializers.DictField(child=serializers.CharField())
    allergens = serializers.ListField(child=serializers.CharField())
    hours = SaleHours(many=True)
    # Prix en ce moment dans le lieu demandé ; hors d'un lieu, celui de la carte.
    current_price = serializers.SerializerMethodField()
    price_rules = PriceRuleSerializer(many=True)
    # Menu composé : ses étapes et ce qu'elles proposent.
    steps = MenuStepSerializer(many=True)
    # Poste effectif : celui de l'article, sinon celui de la famille.
    effective_station = serializers.SerializerMethodField()
    outlet_ids = serializers.SerializerMethodField()
    group_ids = serializers.SerializerMethodField()
    sold_out = serializers.SerializerMethodField()
    remaining_quantity = serializers.SerializerMethodField()
    blockers = serializers.SerializerMethodField()
    untaxed = serializers.SerializerMethodField()

    class Meta:
        model = MenuItem
        fields = [
            "id",
            "category_id",
            "category_name",
            "name",
            "short_name",
            "translations",
            "description",
            "allergens",
            "price",
            "current_price",
            "price_rules",
            "open_price",
            "is_menu",
            "steps",
            "takeaway_family",
            "meal",
            "prepared",
            "station_id",
            "effective_station",
            "photo_id",
            "hours",
            "outlet_ids",
            "group_ids",
            "sold_out",
            "remaining_quantity",
            "blockers",
            "untaxed",
            "display_order",
            "status",
            "version",
        ]

    def get_current_price(self, item) -> str | None:
        price = self.context["state"].price(item)
        return None if price is None else str(price)

    def get_effective_station(self, item) -> str | None:
        station = (item.station or item.category.station) if item.prepared else None
        return station.name if station else None

    @extend_schema_field(serializers.ListField(child=serializers.UUIDField()))
    def get_outlet_ids(self, item):
        return sorted(str(link.outlet_id) for link in item.outlet_links.all())

    @extend_schema_field(serializers.ListField(child=serializers.UUIDField()))
    def get_group_ids(self, item):
        links = sorted(item.group_links.all(), key=lambda link: link.position)
        return [str(link.group_id) for link in links]

    def get_sold_out(self, item) -> bool:
        return self.context["state"].availability(item)[0]

    def get_remaining_quantity(self, item) -> int | None:
        return self.context["state"].availability(item)[1]

    @extend_schema_field(serializers.ListField(child=serializers.ChoiceField(SALE_BLOCKERS)))
    def get_blockers(self, item):
        return self.context["state"].blockers(item)

    def get_untaxed(self, item) -> bool:
        families = {item.category.sales_family, item.takeaway_family or item.category.sales_family}
        return any(self.context["state"].untaxed(family) for family in families)


class PosItemInput(serializers.Serializer):
    category_id = serializers.UUIDField()
    name = serializers.CharField(max_length=100)
    short_name = serializers.CharField(max_length=30, required=False, allow_blank=True)
    translations = serializers.DictField(
        child=serializers.CharField(max_length=100), required=False
    )
    description = serializers.CharField(max_length=1000, required=False, allow_blank=True)
    allergens = serializers.ListField(
        child=serializers.ChoiceField(choices=menu.ALLERGENS), required=False
    )
    price = serializers.DecimalField(
        max_digits=18, decimal_places=4, min_value=0, required=False, allow_null=True
    )
    open_price = serializers.BooleanField(required=False)
    takeaway_family = serializers.CharField(max_length=40, required=False, allow_blank=True)
    meal = serializers.ChoiceField(choices=Meal.choices, required=False, allow_blank=True)
    prepared = serializers.BooleanField(required=False)
    station_id = serializers.UUIDField(required=False, allow_null=True)
    hours = SaleHours(many=True, required=False)
    # À la création seulement : un article ne devient pas un menu.
    is_menu = serializers.BooleanField(required=False)
    price_rules = PriceRuleSerializer(many=True, required=False, max_length=100)
    steps = MenuStepInput(many=True, required=False, max_length=20)
    display_order = serializers.IntegerField(min_value=0, max_value=9999, required=False)
    outlet_ids = serializers.ListField(child=serializers.UUIDField(), required=False)
    group_ids = serializers.ListField(child=serializers.UUIDField(), required=False)


class PosItemEdit(PosItemInput):
    version = serializers.IntegerField()


class AvailabilityInput(serializers.Serializer):
    sold_out = serializers.BooleanField()
    remaining_quantity = serializers.IntegerField(
        min_value=0, max_value=100000, required=False, allow_null=True
    )
    # Sinon l'état ne vaut que pour la journée d'exploitation.
    until_further_notice = serializers.BooleanField(required=False, default=False)


class ItemView(PosView):
    model = MenuItem

    def shown(self, item, status=200):
        context = {"state": menu.SaleState(self.establishment_id)}
        return Response(PosItemSerializer(item, context=context).data, status=status)


@headers
class MenuItemListView(ItemView):
    required = {"GET": "menu_item.view", "POST": "menu_item.edit"}

    @extend_schema(parameters=[archived_filter], responses=PosItemSerializer(many=True))
    def get(self, request):
        rows = menu.with_steps(menu.items()).filter(establishment_id=self.establishment_id)
        if request.query_params.get("archived") not in ("1", "true"):
            rows = rows.filter(status=RecordStatus.ACTIVE)
        rows = rows.order_by("category__display_order", "category__name", "display_order", "name")
        context = {"state": menu.SaleState(self.establishment_id)}
        return Response(PosItemSerializer(rows, many=True, context=context).data)

    @extend_schema(request=PosItemInput, responses={201: PosItemSerializer})
    def post(self, request):
        item = menu.create_item(
            establishment_id=self.establishment_id, **valid(PosItemInput, request)
        )
        return self.shown(item, 201)


@headers
class MenuItemDetailView(ItemView):
    required = {"PATCH": "menu_item.edit"}

    @extend_schema(request=PosItemEdit, responses=PosItemSerializer)
    def patch(self, request, pk):
        return self.shown(self.change(request, pk, PosItemEdit, menu.update_item))


@headers
class MenuItemStatusView(ItemView):
    archived = True
    required = {"POST": "menu_item.edit"}

    @extend_schema(request=None, responses=PosItemSerializer)
    def post(self, request, pk):
        self.here().get(pk=pk)
        return self.shown(menu.set_item_archived(pk, self.archived))


@headers
class AvailabilityView(ItemView):
    required = {"POST": "menu_item.set_availability"}

    @extend_schema(request=AvailabilityInput, responses=PosItemSerializer)
    def post(self, request, pk):
        self.here().get(pk=pk)
        return self.shown(menu.set_availability(pk, **valid(AvailabilityInput, request)))


class PhotoInput(serializers.Serializer):
    file = serializers.FileField()


@headers
class MenuItemPhotoView(ItemView):
    required = {"GET": "menu_item.view", "POST": "menu_item.edit", "DELETE": "menu_item.edit"}
    parser_classes = [MultiPartParser]

    @extend_schema(responses={(200, "image/jpeg"): OpenApiTypes.BINARY, 204: None})
    def get(self, request, pk):
        photo = self.here().select_related("photo").get(pk=pk).photo
        if photo is None:
            return Response(status=204)
        return HttpResponse(files.read(photo), content_type=photo.content_type)

    @extend_schema(request={"multipart/form-data": PhotoInput}, responses=PosItemSerializer)
    def post(self, request, pk):
        self.here().get(pk=pk)
        upload = valid(PhotoInput, request)["file"]
        return self.shown(menu.set_photo(pk, upload.read(images.MAX_BYTES + 1)))

    @extend_schema(responses=PosItemSerializer)
    def delete(self, request, pk):
        self.here().get(pk=pk)
        return self.shown(menu.set_photo(pk, None))


class NamedCode(serializers.Serializer):
    code = serializers.CharField()
    name = serializers.CharField()


class NamedRegister(serializers.Serializer):
    id = serializers.UUIDField()
    name = serializers.CharField()


class PosSetupSerializer(serializers.Serializer):
    currency = serializers.CharField()
    prices_include_tax = serializers.BooleanField()
    sales_families = NamedCode(many=True)
    registers = NamedRegister(many=True)
    # Dépôts où un poste peut se servir ; vide sans le module Stock.
    stock_places = NamedRegister(many=True)


@headers
class PosSetupView(PosView):
    """Ce que les écrans de réglage empruntent au Socle, sans exiger ses permissions."""

    required = {"GET": "menu_item.view"}

    @extend_schema(responses=PosSetupSerializer)
    def get(self, request):
        place = self.establishment_id
        registers = CashRegister.objects.filter(establishment_id=place, active=True)
        body = {
            "currency": Establishment.objects.get(pk=place).main_currency,
            "prices_include_tax": parameters.get("pos.prices_include_tax", place),
            "sales_families": SalesFamily.objects.order_by("name"),
            "registers": registers.order_by("name"),
            "stock_places": recipes.places(place),
        }
        return Response(PosSetupSerializer(body).data)
