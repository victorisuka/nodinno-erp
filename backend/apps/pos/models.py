"""Points de vente, terminaux, carte, salle et commandes (spécifications du POS, 3 et 4)."""

from django.db import models

from apps.core.models import Establishment, Membership, StoredFile, TenantModel
from apps.socle.models import CashRegister, CashSession


class RecordStatus(models.TextChoices):
    ACTIVE = "actif"
    ARCHIVED = "archive"


ACTIVE = models.Q(status="actif")


def org_id(name):
    return models.UniqueConstraint(fields=["organisation", "id"], name=f"pos_{name}_org_id")


class Station(TenantModel):
    """Poste de préparation : cuisine chaude, bar, pâtisserie (section 2.1)."""

    establishment = models.ForeignKey(Establishment, on_delete=models.PROTECT, related_name="+")
    name = models.CharField(max_length=60)
    status = models.CharField(max_length=20, choices=RecordStatus, default=RecordStatus.ACTIVE)
    version = models.PositiveIntegerField(default=1)

    class Meta:
        constraints = [
            org_id("station"),
            models.UniqueConstraint(
                fields=["organisation", "establishment", "name"],
                condition=ACTIVE,
                name="pos_station_name",
            ),
        ]

    def __str__(self):
        return self.name


class Outlet(TenantModel):
    """Lieu de vente d'un établissement (EF-POS-01, décision V1)."""

    class Kind(models.TextChoices):
        ROOM = "salle"
        TERRACE = "terrasse"
        BAR = "bar"
        COUNTER = "comptoir"
        ROOM_SERVICE = "service_en_chambre"

    establishment = models.ForeignKey(Establishment, on_delete=models.PROTECT, related_name="+")
    code = models.CharField(max_length=20)
    name = models.CharField(max_length=100)
    kind = models.CharField(max_length=20, choices=Kind)
    # [{"name": "Midi", "start": "11:00", "end": "15:00"}] : découpage des rapports.
    services = models.JSONField(default=list, blank=True)
    status = models.CharField(max_length=20, choices=RecordStatus, default=RecordStatus.ACTIVE)
    version = models.PositiveIntegerField(default=1)

    class Meta:
        constraints = [
            org_id("outlet"),
            models.UniqueConstraint(
                fields=["organisation", "establishment", "code"], name="pos_outlet_code"
            ),
        ]

    def __str__(self):
        return self.code


class OutletRegister(TenantModel):
    """Caisse du Socle utilisée dans un point de vente (décision V6)."""

    outlet = models.ForeignKey(Outlet, on_delete=models.CASCADE, related_name="register_links")
    register = models.ForeignKey(CashRegister, on_delete=models.PROTECT, related_name="+")

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["organisation", "outlet", "register"], name="pos_outlet_register"
            )
        ]

    def __str__(self):
        return f"{self.outlet_id} {self.register_id}"


class Pin(TenantModel):
    """Code PIN personnel d'un membre (8.5) ; la base n'en garde que l'empreinte."""

    membership = models.ForeignKey(Membership, on_delete=models.CASCADE, related_name="+")
    pin_hash = models.CharField(max_length=200)
    set_at = models.DateTimeField()

    class Meta:
        constraints = [
            org_id("pin"),
            models.UniqueConstraint(fields=["organisation", "membership"], name="pos_pin_member"),
        ]

    def __str__(self):
        return str(self.membership_id)


class Terminal(TenantModel):
    """Appareil déclaré par un responsable ; seule l'empreinte de sa clé est gardée (14.5)."""

    class Status(models.TextChoices):
        PENDING = "a_associer"
        ACTIVE = "actif"
        REVOKED = "revoque"

    establishment = models.ForeignKey(Establishment, on_delete=models.PROTECT, related_name="+")
    outlet = models.ForeignKey(Outlet, on_delete=models.PROTECT, related_name="terminals")
    register = models.ForeignKey(
        CashRegister, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    name = models.CharField(max_length=60)
    status = models.CharField(max_length=20, choices=Status, default=Status.PENDING)
    pairing_hash = models.CharField(max_length=64, blank=True)
    pairing_expires_at = models.DateTimeField(null=True, blank=True)
    key_hash = models.CharField(max_length=64, blank=True)
    last_seen_at = models.DateTimeField(null=True, blank=True)
    # Serveur identifié par son PIN : un seul à la fois, jusqu'au verrouillage.
    server_pin = models.ForeignKey(
        Pin, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    server_token_hash = models.CharField(max_length=64, blank=True)
    server_since = models.DateTimeField(null=True, blank=True)
    version = models.PositiveIntegerField(default=1)

    class Meta:
        constraints = [
            org_id("terminal"),
            models.UniqueConstraint(
                fields=["organisation", "key_hash"],
                condition=~models.Q(key_hash=""),
                name="pos_terminal_key",
            ),
            models.UniqueConstraint(
                fields=["organisation", "establishment", "name"],
                condition=~models.Q(status="revoque"),
                name="pos_terminal_name",
            ),
        ]

    def __str__(self):
        return self.name


class PinAttempt(TenantModel):
    """Échecs d'un PIN sur un terminal : cinq le bloquent ici, pas ailleurs (8.5)."""

    pin = models.ForeignKey(Pin, on_delete=models.CASCADE, related_name="attempts")
    terminal = models.ForeignKey(Terminal, on_delete=models.CASCADE, related_name="+")
    failed_count = models.PositiveSmallIntegerField(default=0)
    locked_until = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["organisation", "pin", "terminal"], name="pos_pin_attempt"
            )
        ]

    def __str__(self):
        return f"{self.pin_id} {self.terminal_id}"


class Category(TenantModel):
    """Famille de la carte : couleur du bouton, poste et famille de vente (3.2, décision C4)."""

    establishment = models.ForeignKey(Establishment, on_delete=models.PROTECT, related_name="+")
    name = models.CharField(max_length=60)
    translations = models.JSONField(default=dict, blank=True)
    color = models.CharField(max_length=7, default="#2563eb")
    sales_family = models.CharField(max_length=40)  # Code d'une famille de vente du Socle.
    # Vide : les articles de la famille ne se préparent pas.
    station = models.ForeignKey(
        Station, null=True, blank=True, on_delete=models.PROTECT, related_name="categories"
    )
    display_order = models.PositiveSmallIntegerField(default=0)
    status = models.CharField(max_length=20, choices=RecordStatus, default=RecordStatus.ACTIVE)
    version = models.PositiveIntegerField(default=1)

    class Meta:
        constraints = [
            org_id("category"),
            models.UniqueConstraint(
                fields=["organisation", "establishment", "name"],
                condition=ACTIVE,
                name="pos_category_name",
            ),
        ]

    def __str__(self):
        return self.name


class OptionGroup(TenantModel):
    """Options réutilisables sur plusieurs articles (EF-POS-03)."""

    class Kind(models.TextChoices):
        CHOICE = "choix"  # Cuisson, accompagnement, supplément.
        REMOVAL = "retrait"  # Sans oignon : mis en évidence en cuisine, jamais payant.

    establishment = models.ForeignKey(Establishment, on_delete=models.PROTECT, related_name="+")
    name = models.CharField(max_length=60)
    kind = models.CharField(max_length=20, choices=Kind, default=Kind.CHOICE)
    minimum = models.PositiveSmallIntegerField(default=0)
    maximum = models.PositiveSmallIntegerField(null=True, blank=True)  # Vide : sans limite.
    status = models.CharField(max_length=20, choices=RecordStatus, default=RecordStatus.ACTIVE)
    version = models.PositiveIntegerField(default=1)

    class Meta:
        constraints = [
            org_id("optiongroup"),
            models.UniqueConstraint(
                fields=["organisation", "establishment", "name"],
                condition=ACTIVE,
                name="pos_option_group_name",
            ),
            models.CheckConstraint(
                condition=models.Q(maximum__isnull=True)
                | (models.Q(maximum__gte=1) & models.Q(maximum__gte=models.F("minimum"))),
                name="pos_option_group_bounds",
            ),
        ]

    def __str__(self):
        return self.name


class Option(TenantModel):
    """Choix d'un groupe. Retirée du groupe, elle s'archive : des ventes la citent."""

    group = models.ForeignKey(OptionGroup, on_delete=models.PROTECT, related_name="options")
    name = models.CharField(max_length=60)
    price = models.DecimalField(max_digits=18, decimal_places=4, default=0)
    position = models.PositiveSmallIntegerField(default=0)
    status = models.CharField(max_length=20, choices=RecordStatus, default=RecordStatus.ACTIVE)

    class Meta:
        constraints = [
            org_id("option"),
            models.CheckConstraint(condition=models.Q(price__gte=0), name="pos_option_price"),
        ]

    def __str__(self):
        return self.name


class MenuItem(TenantModel):
    """Article vendu (EF-POS-02). Il s'archive, il ne se supprime pas (RG-CAR-01)."""

    establishment = models.ForeignKey(Establishment, on_delete=models.PROTECT, related_name="+")
    category = models.ForeignKey(Category, on_delete=models.PROTECT, related_name="items")
    name = models.CharField(max_length=100)
    short_name = models.CharField(max_length=30)  # Imprimé en cuisine.
    translations = models.JSONField(default=dict, blank=True)
    description = models.TextField(blank=True)
    allergens = models.JSONField(default=list, blank=True)
    # Dans la devise principale ; taxes comprises ou non selon `pos.prices_include_tax`.
    price = models.DecimalField(max_digits=18, decimal_places=4, null=True, blank=True)
    open_price = models.BooleanField(default=False)
    # Famille de vente à emporter, si la taxe y diffère (décision C5).
    takeaway_family = models.CharField(max_length=40, blank=True)
    # Faux : rien à préparer. Vrai sans poste : celui de la famille.
    prepared = models.BooleanField(default=True)
    station = models.ForeignKey(
        Station, null=True, blank=True, on_delete=models.PROTECT, related_name="items"
    )
    photo = models.ForeignKey(
        StoredFile, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    # [{"days": [1, 2], "start": "07:00", "end": "11:00"}], lundi = 1 ; vide : toujours en vente.
    hours = models.JSONField(default=list, blank=True)
    sold_out = models.BooleanField(default=False)
    remaining_quantity = models.PositiveIntegerField(null=True, blank=True)
    # Journée où l'état ci-dessus vaut ; vide : jusqu'à nouvel ordre.
    availability_day = models.DateField(null=True, blank=True)
    display_order = models.PositiveSmallIntegerField(default=0)
    status = models.CharField(max_length=20, choices=RecordStatus, default=RecordStatus.ACTIVE)
    version = models.PositiveIntegerField(default=1)

    class Meta:
        constraints = [
            org_id("menuitem"),
            models.UniqueConstraint(
                fields=["organisation", "establishment", "name"],
                condition=ACTIVE,
                name="pos_menu_item_name",
            ),
            models.CheckConstraint(
                condition=models.Q(price__isnull=True) | models.Q(price__gte=0),
                name="pos_menu_item_price",
            ),
        ]

    def __str__(self):
        return self.name


class MenuItemOutlet(TenantModel):
    """Lieu où l'article se vend ; sans aucune ligne, il se vend partout."""

    item = models.ForeignKey(MenuItem, on_delete=models.CASCADE, related_name="outlet_links")
    outlet = models.ForeignKey(Outlet, on_delete=models.CASCADE, related_name="+")

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["organisation", "item", "outlet"], name="pos_item_outlet"
            )
        ]

    def __str__(self):
        return f"{self.item_id} {self.outlet_id}"


class MenuItemOptionGroup(TenantModel):
    """Groupe d'options proposé sur un article, dans l'ordre d'affichage."""

    item = models.ForeignKey(MenuItem, on_delete=models.CASCADE, related_name="group_links")
    group = models.ForeignKey(OptionGroup, on_delete=models.PROTECT, related_name="item_links")
    position = models.PositiveSmallIntegerField(default=0)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["organisation", "item", "group"], name="pos_item_option_group"
            )
        ]

    def __str__(self):
        return f"{self.item_id} {self.group_id}"


# Salle et commandes (section 4 ; lot V-L2).


class Area(TenantModel):
    """Zone du plan de salle d'un point de vente (4.1)."""

    outlet = models.ForeignKey(Outlet, on_delete=models.PROTECT, related_name="areas")
    name = models.CharField(max_length=60)
    position = models.PositiveSmallIntegerField(default=0)
    status = models.CharField(max_length=20, choices=RecordStatus, default=RecordStatus.ACTIVE)

    class Meta:
        constraints = [
            org_id("area"),
            models.UniqueConstraint(
                fields=["organisation", "outlet", "name"], condition=ACTIVE, name="pos_area_name"
            ),
        ]

    def __str__(self):
        return self.name


class Table(TenantModel):
    """Table du plan ; son état se calcule, personne ne le saisit (4.1)."""

    class Shape(models.TextChoices):
        SQUARE = "carree"
        ROUND = "ronde"
        LONG = "longue"

    outlet = models.ForeignKey(Outlet, on_delete=models.PROTECT, related_name="tables")
    area = models.ForeignKey(Area, on_delete=models.PROTECT, related_name="tables")
    number = models.CharField(max_length=10)
    seats = models.PositiveSmallIntegerField(default=4)
    shape = models.CharField(max_length=10, choices=Shape, default=Shape.SQUARE)
    # Case du coin haut gauche, sur la grille de la zone.
    x = models.PositiveSmallIntegerField(default=0)
    y = models.PositiveSmallIntegerField(default=0)
    status = models.CharField(max_length=20, choices=RecordStatus, default=RecordStatus.ACTIVE)

    class Meta:
        constraints = [
            org_id("table"),
            models.UniqueConstraint(
                fields=["organisation", "outlet", "number"],
                condition=ACTIVE,
                name="pos_table_number",
            ),
            models.CheckConstraint(condition=models.Q(seats__gte=1), name="pos_table_seats"),
        ]

    def __str__(self):
        return self.number


class Order(TenantModel):
    """Ce que les clients ont demandé (décision V2). Le numéro n'est pas fiscal."""

    class Mode(models.TextChoices):
        TABLE = "sur_place"
        COUNTER = "comptoir"

    class Status(models.TextChoices):
        OPEN = "ouverte"
        CANCELLED = "annulee"

    establishment = models.ForeignKey(Establishment, on_delete=models.PROTECT, related_name="+")
    outlet = models.ForeignKey(Outlet, on_delete=models.PROTECT, related_name="orders")
    table = models.ForeignKey(
        Table, null=True, blank=True, on_delete=models.PROTECT, related_name="orders"
    )
    session = models.ForeignKey(CashSession, on_delete=models.PROTECT, related_name="+")
    # Unique serveur responsable (RG-CMD-02) ; chaque ligne garde qui l'a saisie.
    server = models.ForeignKey("core.User", on_delete=models.PROTECT, related_name="+")
    business_date = models.DateField()
    number = models.PositiveIntegerField()
    mode = models.CharField(max_length=20, choices=Mode)
    covers = models.PositiveSmallIntegerField(null=True, blank=True)
    currency = models.CharField(max_length=3)
    # Copié à l'ouverture : changer le réglage ne change pas une commande en cours (V4).
    prices_include_tax = models.BooleanField()
    status = models.CharField(max_length=20, choices=Status, default=Status.OPEN)
    opened_at = models.DateTimeField()
    closed_at = models.DateTimeField(null=True, blank=True)
    cancel_reason = models.CharField(max_length=300, blank=True)
    idempotency_key = models.CharField(max_length=100)
    version = models.PositiveIntegerField(default=1)

    class Meta:
        constraints = [
            org_id("order"),
            models.UniqueConstraint(
                fields=["organisation", "outlet", "business_date", "number"],
                name="pos_order_number",
            ),
            models.UniqueConstraint(
                fields=["organisation", "idempotency_key"], name="pos_order_idempotency"
            ),
            models.CheckConstraint(
                condition=models.Q(mode="sur_place", table__isnull=False, covers__gte=1)
                | models.Q(mode="comptoir", table__isnull=True),
                name="pos_order_place",
            ),
        ]
        indexes = [models.Index(fields=["organisation", "outlet", "status"])]

    def __str__(self):
        return str(self.number)


class PreparationTicket(TenantModel):
    """Envoi : lignes transmises ensemble à un poste (5.1)."""

    class Status(models.TextChoices):
        SENT = "envoye"
        STARTED = "commence"
        READY = "pret"
        SERVED = "servi"
        CANCELLED = "annule"

    establishment = models.ForeignKey(Establishment, on_delete=models.PROTECT, related_name="+")
    order = models.ForeignKey(Order, on_delete=models.PROTECT, related_name="tickets")
    station = models.ForeignKey(Station, on_delete=models.PROTECT, related_name="tickets")
    number = models.PositiveSmallIntegerField()  # Dans la commande.
    status = models.CharField(max_length=20, choices=Status, default=Status.SENT)
    sent_by = models.ForeignKey("core.User", on_delete=models.PROTECT, related_name="+")
    sent_at = models.DateTimeField()
    started_at = models.DateTimeField(null=True, blank=True)
    ready_at = models.DateTimeField(null=True, blank=True)
    served_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            org_id("ticket"),
            models.UniqueConstraint(
                fields=["organisation", "order", "number"], name="pos_ticket_number"
            ),
        ]
        indexes = [models.Index(fields=["organisation", "establishment", "status"])]

    def __str__(self):
        return str(self.number)


class OrderLine(TenantModel):
    """Article demandé : nom, prix et taxes copiés à la saisie (V4, RG-CAR-03).

    Envoyée, la ligne est figée (V3, déclencheur en base) : seuls changent son état, son envoi
    et la quantité annulée.
    """

    class Status(models.TextChoices):
        ENTERED = "saisie"
        SENT = "envoyee"
        READY = "prete"
        SERVED = "servie"
        CANCELLED = "annulee"

    class Course(models.TextChoices):
        STARTER = "entree"
        MAIN = "plat"
        DESSERT = "dessert"

    order = models.ForeignKey(Order, on_delete=models.PROTECT, related_name="lines")
    item = models.ForeignKey(MenuItem, on_delete=models.PROTECT, related_name="+")
    name = models.CharField(max_length=100)
    short_name = models.CharField(max_length=30)
    unit_price = models.DecimalField(max_digits=18, decimal_places=4)  # Sans les options.
    sales_family = models.CharField(max_length=40)
    # [{"code", "name", "kind", "mode", "rate", "currency"}] en vigueur à la saisie.
    taxes = models.JSONField(default=list, blank=True)
    quantity = models.PositiveSmallIntegerField(default=1)
    guest = models.PositiveSmallIntegerField(null=True, blank=True)  # Vide : pour la table.
    course = models.CharField(max_length=10, choices=Course, blank=True)
    note = models.CharField(max_length=140, blank=True)
    allergy = models.CharField(max_length=140, blank=True)
    status = models.CharField(max_length=20, choices=Status, default=Status.ENTERED)
    cancelled_quantity = models.PositiveSmallIntegerField(default=0)
    # Vide une fois envoyée : l'article n'avait pas de poste (RG-PRE-02).
    ticket = models.ForeignKey(
        PreparationTicket, null=True, blank=True, on_delete=models.PROTECT, related_name="lines"
    )
    sent_at = models.DateTimeField(null=True, blank=True)
    created_by = models.ForeignKey("core.User", on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            org_id("orderline"),
            models.CheckConstraint(
                condition=models.Q(cancelled_quantity__lte=models.F("quantity")),
                name="pos_order_line_cancelled",
            ),
            models.CheckConstraint(
                condition=models.Q(quantity__gte=1) & models.Q(unit_price__gte=0),
                name="pos_order_line_amounts",
            ),
        ]

    def __str__(self):
        return self.name

    @property
    def active_quantity(self) -> int:
        return self.quantity - self.cancelled_quantity


class Cancellation(TenantModel):
    """Annulation après l'envoi : motif, demandeur, accord (4.5). Immuable, sauf sa lecture."""

    line = models.ForeignKey(OrderLine, on_delete=models.PROTECT, related_name="cancellations")
    quantity = models.PositiveSmallIntegerField()
    reason = models.CharField(max_length=300)
    prepared = models.BooleanField()  # Vrai : la marchandise est perdue.
    requested_by = models.ForeignKey("core.User", on_delete=models.PROTECT, related_name="+")
    # Vide : la personne annule de son propre droit.
    approved_by = models.ForeignKey(
        "core.User", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    seen_at = models.DateTimeField(null=True, blank=True)  # Lue par le poste.

    class Meta:
        constraints = [
            org_id("cancellation"),
            models.CheckConstraint(
                condition=models.Q(quantity__gte=1) & ~models.Q(reason=""),
                name="pos_cancellation_content",
            ),
        ]

    def __str__(self):
        return self.reason


class OrderLineOption(TenantModel):
    """Choix fait sur une ligne, avec son nom et son prix copiés."""

    line = models.ForeignKey(OrderLine, on_delete=models.CASCADE, related_name="options")
    option = models.ForeignKey(Option, on_delete=models.PROTECT, related_name="+")
    name = models.CharField(max_length=60)
    kind = models.CharField(max_length=20, choices=OptionGroup.Kind)
    price = models.DecimalField(max_digits=18, decimal_places=4, default=0)
    position = models.PositiveSmallIntegerField(default=0)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["organisation", "line", "option"], name="pos_order_line_option"
            )
        ]

    def __str__(self):
        return self.name


class OrderOperation(TenantModel):
    """Saisie déjà reçue d'un appareil : renvoyée, elle n'a pas de second effet (15.4)."""

    order = models.ForeignKey(Order, on_delete=models.PROTECT, related_name="operations")
    operation_id = models.UUIDField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["organisation", "operation_id"], name="pos_order_operation"
            )
        ]

    def __str__(self):
        return str(self.operation_id)
