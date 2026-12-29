"""Points de vente, terminaux, carte, salle et commandes (spécifications du POS, 3 et 4)."""

from django.db import models

from apps.core.models import Establishment, Membership, StoredFile, TenantModel
from apps.socle.models import CashRegister, CashSession, Customer, Invoice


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
    # Dépôt du module Stock où ce poste se sert ; vide : celui par défaut. Sans clé étrangère :
    # le point de vente vit sans ce module.
    warehouse_id = models.UUIDField(null=True, blank=True)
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
    # Au comptoir, la commande part en préparation une fois payée (6.4).
    pay_first = models.BooleanField(default=False)
    # Minutes avant l'heure où une table réservée se montre comme telle sur le plan (14.2).
    reservation_notice = models.PositiveSmallIntegerField(default=30)
    # Article ajouté seul à une commande en chambre (4.7) ; vide : aucun supplément.
    tray_item = models.ForeignKey(
        "MenuItem", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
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
    # Opérations hors ligne que l'appareil a annoncées et pas encore envoyées (RG-HLI-06).
    pending_operations = models.PositiveIntegerField(default=0)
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


class TerminalPresence(TenantModel):
    """Personne venue travailler sur ce terminal : elle seule y saisit hors ligne (9.4 et 14.5)."""

    terminal = models.ForeignKey(Terminal, on_delete=models.CASCADE, related_name="presences")
    user = models.ForeignKey("core.User", on_delete=models.PROTECT, related_name="+")
    last_seen_at = models.DateTimeField()

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["organisation", "terminal", "user"], name="pos_terminal_presence"
            )
        ]

    def __str__(self):
        return f"{self.terminal_id} {self.user_id}"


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


class Meal(models.TextChoices):
    """Repas qu'un séjour peut comprendre ; mêmes codes que le PMS, que ce module n'importe pas."""

    BREAKFAST = "petit_dejeuner", "Petit-déjeuner"
    LUNCH = "dejeuner", "Déjeuner"
    DINNER = "diner", "Dîner"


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
    # Menu composé (EF-POS-04) : un prix fixe et des étapes. Il se vend par ses articles.
    is_menu = models.BooleanField(default=False)
    # Famille de vente à emporter, si la taxe y diffère (décision C5).
    takeaway_family = models.CharField(max_length=40, blank=True)
    # Repas du séjour que l'article peut servir, sans rien payer (7.5) ; vide : aucun.
    meal = models.CharField(max_length=20, choices=Meal, blank=True)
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


class RecipeLine(TenantModel):
    """Ingrédient d'un article ou d'un choix, pour une portion vendue (EF-POS-06).

    `stock_item_id` désigne un article du module Stock, sans clé étrangère : le point de vente vit
    sans lui. Pour un retrait (« sans oignon »), la quantité est vide : tout l'ingrédient s'enlève.
    """

    item = models.ForeignKey(
        MenuItem, null=True, blank=True, on_delete=models.CASCADE, related_name="recipe"
    )
    option = models.ForeignKey(
        Option, null=True, blank=True, on_delete=models.CASCADE, related_name="recipe"
    )
    stock_item_id = models.UUIDField()
    quantity = models.DecimalField(max_digits=18, decimal_places=6, null=True, blank=True)
    unit = models.CharField(max_length=10, blank=True)
    position = models.PositiveSmallIntegerField(default=0)

    class Meta:
        constraints = [
            org_id("recipeline"),
            models.UniqueConstraint(
                fields=["organisation", "item", "stock_item_id"], name="pos_recipe_item"
            ),
            models.UniqueConstraint(
                fields=["organisation", "option", "stock_item_id"], name="pos_recipe_option"
            ),
            models.CheckConstraint(
                condition=models.Q(item__isnull=False, option__isnull=True, quantity__gt=0)
                | (
                    models.Q(item__isnull=True, option__isnull=False)
                    & (models.Q(quantity__isnull=True) | models.Q(quantity__gt=0))
                ),
                name="pos_recipe_content",
            ),
        ]

    def __str__(self):
        return str(self.stock_item_id)


class PriceRule(TenantModel):
    """Prix d'un article pour un lieu, une période, ou les deux (EF-POS-05).

    Aucune vente ne la cite : le prix est copié sur la ligne. La grille se remplace donc entière.
    """

    item = models.ForeignKey(MenuItem, on_delete=models.CASCADE, related_name="price_rules")
    outlet = models.ForeignKey(
        Outlet, null=True, blank=True, on_delete=models.CASCADE, related_name="+"
    )
    days = models.JSONField(default=list, blank=True)  # Lundi = 1 ; vide avec les heures.
    start = models.CharField(max_length=5, blank=True)
    end = models.CharField(max_length=5, blank=True)
    price = models.DecimalField(max_digits=18, decimal_places=4)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=models.Q(price__gte=0)
                & (models.Q(outlet__isnull=False) | ~models.Q(start="")),
                name="pos_price_rule_content",
            )
        ]

    def __str__(self):
        return str(self.price)


class MenuStep(TenantModel):
    """Étape d'un menu composé : le client y prend un article (EF-POS-04)."""

    menu = models.ForeignKey(MenuItem, on_delete=models.CASCADE, related_name="steps")
    name = models.CharField(max_length=60)
    # Étape du repas donnée à la ligne : elle peut s'envoyer à part.
    course = models.CharField(max_length=10, blank=True)
    position = models.PositiveSmallIntegerField(default=0)

    class Meta:
        constraints = [org_id("menustep")]

    def __str__(self):
        return self.name


class MenuStepItem(TenantModel):
    """Article possible à une étape, avec son supplément."""

    step = models.ForeignKey(MenuStep, on_delete=models.CASCADE, related_name="choices")
    item = models.ForeignKey(MenuItem, on_delete=models.PROTECT, related_name="menu_choices")
    supplement = models.DecimalField(max_digits=18, decimal_places=4, default=0)
    position = models.PositiveSmallIntegerField(default=0)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["organisation", "step", "item"], name="pos_menu_step_item"
            ),
            models.CheckConstraint(
                condition=models.Q(supplement__gte=0), name="pos_menu_step_supplement"
            ),
        ]

    def __str__(self):
        return f"{self.step_id} {self.item_id}"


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
        TAKEAWAY = "a_emporter"
        ROOM = "en_chambre"

    class Status(models.TextChoices):
        OPEN = "ouverte"
        # Toutes les parts sont réglées ; seule une imputation annulée la rouvre (7.4).
        CLOSED = "cloturee"
        CANCELLED = "annulee"
        # Ses lignes sont passées à une autre commande (4.6).
        MERGED = "fusionnee"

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
    # À emporter et en chambre (4.7) : qui vient la prendre, ou quelle chambre, et pour quand.
    contact_name = models.CharField(max_length=100, blank=True)
    contact_phone = models.CharField(max_length=30, blank=True)
    room = models.CharField(max_length=20, blank=True)
    due_at = models.DateTimeField(null=True, blank=True)
    # Événement servi, cité sans clé étrangère, avec le numéro et le nom qu'il avait.
    event_ref = models.UUIDField(null=True, blank=True)
    event_number = models.CharField(max_length=60, blank=True)
    event_title = models.CharField(max_length=150, blank=True)
    currency = models.CharField(max_length=3)
    # Copié à l'ouverture : changer le réglage ne change pas une commande en cours (V4).
    prices_include_tax = models.BooleanField()
    status = models.CharField(max_length=20, choices=Status, default=Status.OPEN)
    opened_at = models.DateTimeField()
    closed_at = models.DateTimeField(null=True, blank=True)
    cancel_reason = models.CharField(max_length=300, blank=True)
    merged_into = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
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
                | models.Q(mode="comptoir", table__isnull=True)
                | models.Q(mode="a_emporter", table__isnull=True, due_at__isnull=False)
                & ~models.Q(contact_name="")
                | models.Q(mode="en_chambre", table__isnull=True, due_at__isnull=False)
                & ~models.Q(room=""),
                name="pos_order_place",
            ),
            models.CheckConstraint(
                condition=models.Q(status="fusionnee", merged_into__isnull=False)
                | ~models.Q(status="fusionnee") & models.Q(merged_into__isnull=True),
                name="pos_order_merged",
            ),
        ]
        indexes = [
            models.Index(fields=["organisation", "outlet", "status"]),
            models.Index(
                fields=["organisation", "event_ref"],
                condition=models.Q(event_ref__isnull=False),
                name="pos_order_event",
            ),
        ]

    def __str__(self):
        return str(self.number)


class TableReservation(TenantModel):
    """Table promise à un client (EF-POS-17)."""

    class Status(models.TextChoices):
        UPCOMING = "a_venir"
        SEATED = "installee"
        CANCELLED = "annulee"
        NO_SHOW = "non_venue"

    establishment = models.ForeignKey(Establishment, on_delete=models.PROTECT, related_name="+")
    outlet = models.ForeignKey(Outlet, on_delete=models.PROTECT, related_name="reservations")
    # Facultative : elle se choisit au plus tard quand les clients s'installent.
    table = models.ForeignKey(
        Table, null=True, blank=True, on_delete=models.PROTECT, related_name="reservations"
    )
    starts_at = models.DateTimeField()
    ends_at = models.DateTimeField()  # Début et durée prévue.
    covers = models.PositiveSmallIntegerField()
    # Nom et coordonnées copiés, avec ou sans fiche client.
    customer = models.ForeignKey(
        Customer, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    name = models.CharField(max_length=100)
    phone = models.CharField(max_length=30, blank=True)
    email = models.EmailField(blank=True)
    note = models.CharField(max_length=300, blank=True)
    status = models.CharField(max_length=20, choices=Status, default=Status.UPCOMING)
    # Table trop petite ou déjà prise, acceptée par un responsable.
    forced = models.BooleanField(default=False)
    cancel_reason = models.CharField(max_length=300, blank=True)
    # Commande ouverte à l'arrivée des clients.
    order = models.OneToOneField(
        Order, null=True, blank=True, on_delete=models.PROTECT, related_name="reservation"
    )
    idempotency_key = models.CharField(max_length=100)
    version = models.PositiveIntegerField(default=1)

    class Meta:
        constraints = [
            org_id("tablereservation"),
            models.UniqueConstraint(
                fields=["organisation", "idempotency_key"], name="pos_reservation_idempotency"
            ),
            models.CheckConstraint(
                condition=models.Q(ends_at__gt=models.F("starts_at"), covers__gte=1),
                name="pos_reservation_slot",
            ),
            models.CheckConstraint(
                condition=models.Q(status="installee", order__isnull=False)
                | ~models.Q(status="installee") & models.Q(order__isnull=True),
                name="pos_reservation_seated",
            ),
        ]
        indexes = [models.Index(fields=["organisation", "outlet", "starts_at"])]

    def __str__(self):
        return self.name


class TableReminder(TenantModel):
    """Rappel par e-mail avant l'heure ; un seul par horaire annoncé (4.2)."""

    class Status(models.TextChoices):
        PENDING = "en_attente"
        SENT = "envoye"
        FAILED = "echec"

    reservation = models.ForeignKey(
        TableReservation, on_delete=models.PROTECT, related_name="reminders"
    )
    starts_at = models.DateTimeField()
    email = models.EmailField(blank=True)
    status = models.CharField(max_length=20, choices=Status)
    attempts = models.PositiveSmallIntegerField(default=0)
    next_attempt_at = models.DateTimeField(null=True, blank=True)
    sent_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            org_id("tablereminder"),
            models.UniqueConstraint(
                fields=["organisation", "reservation", "starts_at"], name="pos_reminder_once"
            ),
        ]

    def __str__(self):
        return self.email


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
    # D'où venaient les plats, tant que le poste n'a pas lu l'avis de changement (4.6).
    moved_from = models.CharField(max_length=60, blank=True)
    # Saisi pendant une coupure : la cuisine l'a sans doute déjà appris de vive voix (9.1).
    offline = models.BooleanField(default=False)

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


class OrderMenu(TenantModel):
    """Menu composé vendu : ses lignes se partagent son prix, exactement (RG-CAR-05)."""

    order = models.ForeignKey(Order, on_delete=models.PROTECT, related_name="menus")
    item = models.ForeignKey(MenuItem, on_delete=models.PROTECT, related_name="+")
    name = models.CharField(max_length=100)
    price = models.DecimalField(max_digits=18, decimal_places=4)  # Sans les suppléments.
    quantity = models.PositiveSmallIntegerField()
    created_by = models.ForeignKey("core.User", on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            org_id("ordermenu"),
            models.CheckConstraint(
                condition=models.Q(quantity__gte=1, price__gte=0), name="pos_order_menu_amounts"
            ),
        ]

    def __str__(self):
        return self.name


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
    # Menu dont la ligne fait partie ; son prix en est alors la part.
    menu = models.ForeignKey(
        OrderMenu, null=True, blank=True, on_delete=models.PROTECT, related_name="lines"
    )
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
    # Caisse de la commande à ce moment : un transfert ne déplace pas l'annulation (RG-SRV-03).
    session = models.ForeignKey(CashSession, on_delete=models.PROTECT, related_name="+")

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


class LineDiscount(TenantModel):
    """Remise ou offert sur une ligne (6.3) : motif, demandeur, accord. Se retire, reste écrit."""

    class Kind(models.TextChoices):
        DISCOUNT = "remise"
        OFFERED = "offert"

    line = models.ForeignKey(OrderLine, on_delete=models.PROTECT, related_name="discounts")
    kind = models.CharField(max_length=10, choices=Kind)
    # Unités offertes, ou unités à payer quand la remise a été accordée.
    quantity = models.PositiveSmallIntegerField()
    percent = models.DecimalField(max_digits=7, decimal_places=4, null=True, blank=True)
    # Dans la base du prix de la carte, taxes comprises ou non selon la commande.
    amount = models.DecimalField(max_digits=18, decimal_places=4)
    reason = models.CharField(max_length=300)
    requested_by = models.ForeignKey("core.User", on_delete=models.PROTECT, related_name="+")
    # Vide : la personne a agi de son propre droit.
    approved_by = models.ForeignKey(
        "core.User", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    session = models.ForeignKey(CashSession, on_delete=models.PROTECT, related_name="+")
    business_date = models.DateField()
    created_at = models.DateTimeField(auto_now_add=True)
    withdrawn_at = models.DateTimeField(null=True, blank=True)
    withdrawn_by = models.ForeignKey(
        "core.User", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )

    class Meta:
        constraints = [
            org_id("linediscount"),
            models.UniqueConstraint(
                fields=["organisation", "line"],
                condition=models.Q(withdrawn_at__isnull=True),
                name="pos_line_discount_once",
            ),
            models.CheckConstraint(
                condition=models.Q(quantity__gte=1, amount__gte=0) & ~models.Q(reason=""),
                name="pos_line_discount_content",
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


# Additions et règlements (section 6 ; lot V-L4).


class Bill(TenantModel):
    """Part de la commande à payer (décision V2). Réglée, elle est figée (RG-ADD-01)."""

    class Status(models.TextChoices):
        OPEN = "ouverte"  # Note demandée ; modifier la commande l'annule.
        SETTLED = "reglee"
        CANCELLED = "annulee"
        # Imputation sur chambre annulée : une copie, à payer, la remplace (7.4).
        ROOM_REVERSED = "imputation_annulee"

    establishment = models.ForeignKey(Establishment, on_delete=models.PROTECT, related_name="+")
    order = models.ForeignKey(Order, on_delete=models.PROTECT, related_name="bills")
    part = models.PositiveSmallIntegerField()  # Dans la commande.
    guest = models.PositiveSmallIntegerField(null=True, blank=True)  # Partage par convive.
    currency = models.CharField(max_length=3)
    total_ht = models.DecimalField(max_digits=18, decimal_places=4)
    total = models.DecimalField(max_digits=18, decimal_places=4)
    # Remise sur toute la part, taxes comprises, déjà déduite des totaux (6.3).
    discount = models.DecimalField(max_digits=18, decimal_places=4, default=0)
    discount_percent = models.DecimalField(max_digits=7, decimal_places=4, null=True, blank=True)
    discount_reason = models.CharField(max_length=300, blank=True)
    discounted_by = models.ForeignKey(
        "core.User", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    discount_approved_by = models.ForeignKey(
        "core.User", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    # Remise de fidélité, taxes comprises, déjà déduite elle aussi (CRM, 8.4). `customer` est alors
    # le membre, avant même le règlement.
    loyalty_ref = models.CharField(max_length=36, blank=True, default="", db_default="")
    loyalty_points = models.PositiveIntegerField(default=0, db_default=0)
    loyalty_discount = models.DecimalField(max_digits=18, decimal_places=4, default=0, db_default=0)
    status = models.CharField(max_length=20, choices=Status, default=Status.OPEN)
    created_by = models.ForeignKey("core.User", on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    # Une seule facture vivante ; refaite au nom d'un client, elle remplace la première (6.5).
    invoice = models.ForeignKey(
        Invoice, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    customer = models.ForeignKey(
        Customer, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    session = models.ForeignKey(
        CashSession, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    business_date = models.DateField(null=True, blank=True)  # Du règlement (14.3).
    settled_by = models.ForeignKey(
        "core.User", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    settled_at = models.DateTimeField(null=True, blank=True)
    # Parti sans tout payer : la facture reste due (6.6 et 14.3). Ou addition à zéro.
    left_due = models.BooleanField(default=False)
    # Portée sur un folio : aucune facture ici, le folio sera facturé (décision V5).
    charged_to_room = models.BooleanField(default=False)
    # Portée au compte d'un événement : sa facture finale la reprend (10.4).
    charged_to_event = models.BooleanField(default=False)
    reason = models.CharField(max_length=300, blank=True)
    idempotency_key = models.CharField(max_length=80, blank=True)
    ticket_printed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            org_id("bill"),
            models.CheckConstraint(
                condition=models.Q(discount=0)
                | models.Q(discount__gt=0, discounted_by__isnull=False)
                & ~models.Q(discount_reason=""),
                name="pos_bill_discount",
            ),
            models.UniqueConstraint(fields=["organisation", "order", "part"], name="pos_bill_part"),
            # Une réservation de points ne sert que sur une part.
            models.UniqueConstraint(
                fields=["organisation", "loyalty_ref"],
                condition=~models.Q(loyalty_ref="") & models.Q(status__in=["ouverte", "reglee"]),
                name="pos_bill_loyalty",
            ),
            models.UniqueConstraint(
                fields=["organisation", "idempotency_key"],
                condition=~models.Q(idempotency_key=""),
                name="pos_bill_idempotency",
            ),
            models.UniqueConstraint(
                fields=["organisation", "invoice"],
                condition=models.Q(invoice__isnull=False),
                name="pos_bill_invoice",
            ),
            models.CheckConstraint(
                condition=~models.Q(status__in=["reglee", "imputation_annulee"])
                | models.Q(
                    settled_at__isnull=False, settled_by__isnull=False, session__isnull=False
                )
                & (
                    models.Q(invoice__isnull=False, charged_to_room=False, charged_to_event=False)
                    | models.Q(invoice__isnull=True, charged_to_room=True, charged_to_event=False)
                    | models.Q(invoice__isnull=True, charged_to_room=False, charged_to_event=True)
                    | models.Q(total=0, charged_to_room=False, charged_to_event=False)
                    & ~models.Q(reason="")
                ),
                name="pos_bill_settled",
            ),
        ]
        indexes = [models.Index(fields=["organisation", "establishment", "business_date"])]

    def __str__(self):
        return str(self.part)


class BillLine(TenantModel):
    """Quantité d'une ligne portée par une part, avec ses montants et ses taxes, figés."""

    bill = models.ForeignKey(Bill, on_delete=models.PROTECT, related_name="lines")
    line = models.ForeignKey(OrderLine, on_delete=models.PROTECT, related_name="bill_lines")
    position = models.PositiveSmallIntegerField()
    label = models.CharField(max_length=300)
    quantity = models.DecimalField(max_digits=12, decimal_places=4)  # 0,3333 : partagée à trois.
    unit_ht = models.DecimalField(max_digits=18, decimal_places=4)
    total_ht = models.DecimalField(max_digits=18, decimal_places=4)
    total = models.DecimalField(max_digits=18, decimal_places=4)
    # [{"code", "name", "kind", "mode", "rate", "amount"}], comme sur la facture. Avec une remise
    # sur la part, "full" garde la taxe d'avant : le reste de la ligne n'en dépend pas.
    taxes = models.JSONField(default=list, blank=True)
    # Sa part des remises faites sur l'addition, taxes comprises ; `loyalty`, dont fidélité.
    discount = models.DecimalField(max_digits=18, decimal_places=4, default=0)
    loyalty = models.DecimalField(max_digits=18, decimal_places=4, default=0, db_default=0)
    # Toute remise, hors taxe, à montrer sur la facture : quantité × prix - remise = total.
    discount_ht = models.DecimalField(max_digits=18, decimal_places=4, default=0)

    class Meta:
        constraints = [
            org_id("billline"),
            models.UniqueConstraint(
                fields=["organisation", "bill", "position"], name="pos_bill_line_position"
            ),
            models.CheckConstraint(
                condition=models.Q(quantity__gt=0, total__gte=0), name="pos_bill_line_amounts"
            ),
        ]

    def __str__(self):
        return self.label


class BillRefund(TenantModel):
    """Remboursement d'une part réglée : l'avoir et l'argent rendu sont au Socle (6.7)."""

    bill = models.ForeignKey(Bill, on_delete=models.PROTECT, related_name="refunds")
    credit_note = models.ForeignKey(Invoice, on_delete=models.PROTECT, related_name="+")
    reason = models.CharField(max_length=300)
    # Vrai : rendu par le moyen d'origine ; faux : crédit laissé au client.
    given_back = models.BooleanField()
    restock = models.BooleanField(default=False)
    created_by = models.ForeignKey("core.User", on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    business_date = models.DateField()
    # Caisse ouverte de la personne qui rembourse ; vide si elle n'en tient pas.
    session = models.ForeignKey(
        CashSession, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    idempotency_key = models.CharField(max_length=80)

    class Meta:
        constraints = [
            org_id("billrefund"),
            models.UniqueConstraint(
                fields=["organisation", "idempotency_key"], name="pos_bill_refund_idempotency"
            ),
        ]

    def __str__(self):
        return self.reason


class BillSending(TenantModel):
    """Facture envoyée par e-mail au client, avec le suivi de l'envoi (6.5)."""

    class Status(models.TextChoices):
        PENDING = "en_attente"
        SENT = "envoye"
        FAILED = "echec"

    bill = models.ForeignKey(Bill, on_delete=models.PROTECT, related_name="sendings")
    invoice = models.ForeignKey(Invoice, on_delete=models.PROTECT, related_name="+")
    email = models.EmailField()
    status = models.CharField(max_length=20, choices=Status)
    attempts = models.PositiveSmallIntegerField(default=0)
    next_attempt_at = models.DateTimeField(null=True, blank=True)
    sent_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [org_id("billsending")]

    def __str__(self):
        return self.email


# Chambre du client (section 7 ; lot V-L6). Le séjour est au PMS, que ce module n'exige pas :
# il se cite par son identifiant, sans clé étrangère.


class RoomCharge(TenantModel):
    """Part portée sur le folio d'un séjour ; une seule fois par part (RG-IMP-04)."""

    bill = models.ForeignKey(Bill, on_delete=models.PROTECT, related_name="room_charges")
    # L'hôtel : celui du restaurant, ou celui auquel il est rattaché (7.3).
    hotel = models.ForeignKey(Establishment, on_delete=models.PROTECT, related_name="+")
    stay_id = models.UUIDField()
    room = models.CharField(max_length=20)
    guest = models.CharField(max_length=300)
    hotel_date = models.DateField()  # Date d'exploitation de l'hôtel (RG-IMP-05).
    # Annulation avant la facture du folio (7.4).
    reversed_at = models.DateTimeField(null=True, blank=True)
    reversed_by = models.ForeignKey(
        "core.User", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    reversal_reason = models.CharField(max_length=200, blank=True)
    reversal_date = models.DateField(null=True, blank=True)
    reversal_session = models.ForeignKey(
        CashSession, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )

    class Meta:
        constraints = [
            org_id("roomcharge"),
            models.UniqueConstraint(fields=["organisation", "bill"], name="pos_room_charge_once"),
            models.CheckConstraint(
                condition=models.Q(reversed_at__isnull=True)
                | models.Q(
                    reversed_by__isnull=False,
                    reversal_date__isnull=False,
                    reversal_session__isnull=False,
                )
                & ~models.Q(reversal_reason=""),
                name="pos_room_charge_reversal",
            ),
        ]

    def __str__(self):
        return self.room


class EventCharge(TenantModel):
    """Part portée au compte d'un événement ; une seule fois par part (RG-EXE-02)."""

    bill = models.ForeignKey(Bill, on_delete=models.PROTECT, related_name="event_charges")
    event_ref = models.UUIDField()
    event_number = models.CharField(max_length=60)
    event_title = models.CharField(max_length=150)
    # Annulation avant la facture de l'événement.
    reversed_at = models.DateTimeField(null=True, blank=True)
    reversed_by = models.ForeignKey(
        "core.User", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    reversal_reason = models.CharField(max_length=200, blank=True)
    reversal_date = models.DateField(null=True, blank=True)
    reversal_session = models.ForeignKey(
        CashSession, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )

    class Meta:
        constraints = [
            org_id("eventcharge"),
            models.UniqueConstraint(fields=["organisation", "bill"], name="pos_event_charge_once"),
            models.CheckConstraint(
                condition=models.Q(reversed_at__isnull=True)
                | models.Q(
                    reversed_by__isnull=False,
                    reversal_date__isnull=False,
                    reversal_session__isnull=False,
                )
                & ~models.Q(reversal_reason=""),
                name="pos_event_charge_reversal",
            ),
        ]

    def __str__(self):
        return self.event_number


class Inclusion(TenantModel):
    """Unités d'une ligne comprises dans un séjour (7.5), ou dans le forfait d'un événement :
    elles ne se paient pas."""

    line = models.ForeignKey(OrderLine, on_delete=models.PROTECT, related_name="inclusions")
    quantity = models.PositiveSmallIntegerField()
    meal = models.CharField(max_length=20, choices=Meal, blank=True)
    # Qui tient le droit : l'hôtel, ou l'établissement de l'événement.
    hotel = models.ForeignKey(Establishment, on_delete=models.PROTECT, related_name="+")
    stay_id = models.UUIDField(null=True, blank=True)
    room = models.CharField(max_length=20, blank=True)
    event_ref = models.UUIDField(null=True, blank=True)
    event_number = models.CharField(max_length=60, blank=True)
    guest = models.CharField(max_length=300)  # Nom du client, ou de l'événement.
    # Droits consommés au PMS, à rendre si on se ravise.
    uses = models.JSONField(default=list, blank=True)
    session = models.ForeignKey(CashSession, on_delete=models.PROTECT, related_name="+")
    business_date = models.DateField()
    withdrawn_at = models.DateTimeField(null=True, blank=True)
    withdrawn_by = models.ForeignKey(
        "core.User", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )

    class Meta:
        constraints = [
            org_id("inclusion"),
            models.CheckConstraint(
                condition=models.Q(quantity__gt=0), name="pos_inclusion_quantity"
            ),
            models.CheckConstraint(
                condition=models.Q(stay_id__isnull=False, event_ref__isnull=True)
                & ~models.Q(meal="")
                & ~models.Q(room="")
                | models.Q(stay_id__isnull=True, event_ref__isnull=False)
                & ~models.Q(event_number=""),
                name="pos_inclusion_owner",
            ),
        ]

    def __str__(self):
        return f"{self.quantity} {self.meal}"


# Fin de service (section 8 ; lot V-L5).


class SessionReport(TenantModel):
    """Rapport de fin de service, copié à la validation de la caisse : il ne change plus (8.4)."""

    session = models.ForeignKey(CashSession, on_delete=models.PROTECT, related_name="+")
    content = models.JSONField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            org_id("sessionreport"),
            models.UniqueConstraint(
                fields=["organisation", "session"], name="pos_session_report_once"
            ),
        ]

    def __str__(self):
        return str(self.session_id)


class SyncOperation(TenantModel):
    """Opération saisie hors ligne et reçue du terminal (9.3). Jamais effacée ; reçue deux fois,
    elle n'a qu'un effet (RG-HLI-05)."""

    class Kind(models.TextChoices):
        OPEN = "ouvrir"
        LINE = "ligne"
        MENU = "menu"
        SEND = "envoyer"
        SETTLE = "encaisser"

    class Status(models.TextChoices):
        APPLIED = "appliquee"
        BLOCKED = "bloquee"  # Refusée par le serveur : elle attend un responsable.
        DISCARDED = "ecartee"

    establishment = models.ForeignKey(Establishment, on_delete=models.PROTECT, related_name="+")
    terminal = models.ForeignKey(Terminal, on_delete=models.PROTECT, related_name="operations")
    operation_id = models.UUIDField()  # Donné par l'appareil.
    # Rang dans la file du terminal : la reprise suit l'ordre de saisie.
    rank = models.PositiveBigIntegerField()
    kind = models.CharField(max_length=20, choices=Kind)
    payload = models.JSONField()
    author = models.ForeignKey(
        "core.User", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    entered_at = models.DateTimeField()  # Corrigé de l'écart entre les deux horloges.
    received_at = models.DateTimeField()
    # Commande telle que l'appareil la nomme : son identifiant, ou la clé de son ouverture.
    order_ref = models.CharField(max_length=100)
    order = models.ForeignKey(
        Order, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    bill = models.ForeignKey(
        Bill, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    session = models.ForeignKey(
        CashSession, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    status = models.CharField(max_length=20, choices=Status)
    refusal_code = models.CharField(max_length=60, blank=True)
    refusal_message = models.CharField(max_length=300, blank=True)
    # Appliquée, mais à savoir : [{"kind", "detail"}].
    notices = models.JSONField(default=list, blank=True)
    resolved_at = models.DateTimeField(null=True, blank=True)
    resolved_by = models.ForeignKey(
        "core.User", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    resolution_reason = models.CharField(max_length=300, blank=True)

    class Meta:
        constraints = [
            org_id("sync_operation"),
            models.UniqueConstraint(
                fields=["organisation", "terminal", "operation_id"], name="pos_sync_once"
            ),
            models.CheckConstraint(
                condition=~models.Q(status="ecartee")
                | models.Q(resolved_at__isnull=False, resolved_by__isnull=False)
                & ~models.Q(resolution_reason=""),
                name="pos_sync_discarded",
            ),
        ]
        indexes = [models.Index(fields=["organisation", "establishment", "status"])]

    def __str__(self):
        return f"{self.kind} {self.operation_id}"
