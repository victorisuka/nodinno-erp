"""Tables du stock : articles, dépôts, quantités et mouvements (cahier des charges, 7.1)."""

from django.db import models

from apps.core.models import Establishment, TenantModel


class StockStatus(models.TextChoices):
    ACTIVE = "actif"
    ARCHIVED = "archive"


class Unit(models.TextChoices):
    """Unités de stock ; `services/units.py` dit lesquelles se convertissent."""

    KILOGRAM = "kg"
    GRAM = "g"
    LITRE = "l"
    CENTILITRE = "cl"
    MILLILITRE = "ml"
    PIECE = "piece"


def org_id(name):
    """Unicité (organisation, id) : elle porte les clés étrangères composées (A7)."""
    return models.UniqueConstraint(fields=["organisation", "id"], name=f"inventory_{name}_org_id")


class Warehouse(TenantModel):
    """Dépôt d'un établissement : réserve, cuisine, bar… (EF-INV-02)."""

    establishment = models.ForeignKey(Establishment, on_delete=models.PROTECT, related_name="+")
    name = models.CharField(max_length=60)
    location = models.CharField(max_length=100, blank=True)
    # Reçoit et sert quand rien d'autre n'est précisé ; un seul par établissement.
    is_default = models.BooleanField(default=False)
    status = models.CharField(max_length=20, choices=StockStatus, default=StockStatus.ACTIVE)
    version = models.PositiveIntegerField(default=1)

    class Meta:
        constraints = [
            org_id("warehouse"),
            models.UniqueConstraint(
                fields=["organisation", "establishment", "name"],
                condition=models.Q(status="actif"),
                name="inventory_warehouse_name",
            ),
            models.UniqueConstraint(
                fields=["organisation", "establishment"],
                condition=models.Q(is_default=True),
                name="inventory_warehouse_default",
            ),
            models.CheckConstraint(
                condition=models.Q(is_default=False) | models.Q(status="actif"),
                name="inventory_warehouse_default_active",
            ),
        ]

    def __str__(self):
        return self.name


class StockItem(TenantModel):
    """Article tenu en stock (EF-INV-01), valorisé au coût moyen pondéré (EF-INV-05)."""

    establishment = models.ForeignKey(Establishment, on_delete=models.PROTECT, related_name="+")
    code = models.CharField(max_length=30)
    name = models.CharField(max_length=100)
    family = models.CharField(max_length=60, blank=True)
    unit = models.CharField(max_length=10, choices=Unit)
    # « Carton » de 24 pièces ; vide : l'achat se fait dans l'unité de stock.
    purchase_unit = models.CharField(max_length=30, blank=True)
    purchase_factor = models.DecimalField(max_digits=18, decimal_places=6, null=True, blank=True)
    alert_threshold = models.DecimalField(max_digits=18, decimal_places=6, null=True, blank=True)
    # Par unité de stock, dans la devise de l'établissement ; vide tant que rien n'est entré.
    average_cost = models.DecimalField(max_digits=18, decimal_places=6, null=True, blank=True)
    # Péremption (EF-INV-01) : chaque entrée donne une date, les sorties prennent la plus proche.
    tracks_expiry = models.BooleanField(default=False)
    # Jours d'avance de l'alerte ; vide : ceux de l'établissement.
    expiry_alert_days = models.PositiveSmallIntegerField(null=True, blank=True)
    status = models.CharField(max_length=20, choices=StockStatus, default=StockStatus.ACTIVE)
    version = models.PositiveIntegerField(default=1)

    class Meta:
        constraints = [
            org_id("stockitem"),
            models.UniqueConstraint(
                fields=["organisation", "establishment", "code"], name="inventory_item_code"
            ),
            models.CheckConstraint(
                condition=models.Q(purchase_unit="", purchase_factor__isnull=True)
                | (~models.Q(purchase_unit="") & models.Q(purchase_factor__gt=0)),
                name="inventory_item_purchase",
            ),
            models.CheckConstraint(
                condition=models.Q(average_cost__isnull=True) | models.Q(average_cost__gte=0),
                name="inventory_item_cost",
            ),
        ]

    def __str__(self):
        return self.name


class StockLevel(TenantModel):
    """Quantité présente d'un article dans un dépôt : la somme de ses mouvements."""

    item = models.ForeignKey(StockItem, on_delete=models.PROTECT, related_name="levels")
    warehouse = models.ForeignKey(Warehouse, on_delete=models.PROTECT, related_name="levels")
    quantity = models.DecimalField(max_digits=18, decimal_places=6, default=0)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["organisation", "item", "warehouse"], name="inventory_level"
            )
        ]

    def __str__(self):
        return str(self.quantity)


class StockMovement(TenantModel):
    """Entrée ou sortie d'un article (EF-INV-03). Immuable, en base aussi : elle se corrige par un
    mouvement inverse (RG-INV-02)."""

    class Kind(models.TextChoices):
        ENTRY = "entree"
        EXIT = "sortie"
        LOSS = "perte"
        TRANSFER = "transfert"
        # Demandés par un autre module, sans geste du magasinier (EF-INV-08).
        SALE = "vente"
        RETURN = "retour"
        # Écart constaté par un inventaire physique (EF-INV-06).
        COUNT = "inventaire"

    establishment = models.ForeignKey(Establishment, on_delete=models.PROTECT, related_name="+")
    item = models.ForeignKey(StockItem, on_delete=models.PROTECT, related_name="movements")
    warehouse = models.ForeignKey(Warehouse, on_delete=models.PROTECT, related_name="movements")
    kind = models.CharField(max_length=20, choices=Kind)
    quantity = models.DecimalField(max_digits=18, decimal_places=6)  # Négative : une sortie.
    # Demandé par une vente mais absent du stock, quand il ne peut pas passer sous zéro.
    shortage = models.DecimalField(max_digits=18, decimal_places=6, default=0)
    # Coût à ce moment, par unité de stock ; vide : l'article n'a encore aucun coût.
    unit_cost = models.DecimalField(max_digits=18, decimal_places=6, null=True, blank=True)
    balance = models.DecimalField(max_digits=18, decimal_places=6)  # Du dépôt, après.
    # Coût moyen de l'article, après : il date la valeur du stock (EF-INV-11).
    average_cost = models.DecimalField(max_digits=18, decimal_places=6, null=True, blank=True)
    reason = models.CharField(max_length=300, blank=True)
    reference = models.CharField(max_length=60, blank=True)  # Bon de livraison…
    business_date = models.DateField()
    # Saisie d'un appareil : renvoyée, elle ne compte qu'une fois.
    operation_id = models.UUIDField(null=True, blank=True)
    position = models.PositiveSmallIntegerField(default=0)
    # Ce qui a demandé la sortie : « order_line » et l'identifiant de la ligne vendue.
    source_type = models.CharField(max_length=30, blank=True)
    source_id = models.UUIDField(null=True, blank=True)
    reverses = models.OneToOneField(
        "self", null=True, blank=True, on_delete=models.PROTECT, related_name="reversal"
    )
    # Vide : sortie automatique.
    created_by = models.ForeignKey(
        "core.User", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            org_id("stockmovement"),
            models.UniqueConstraint(
                fields=["organisation", "operation_id", "position", "warehouse"],
                name="inventory_movement_once",
            ),
            models.CheckConstraint(
                condition=~models.Q(quantity=0, shortage=0), name="inventory_movement_quantity"
            ),
        ]
        indexes = [
            models.Index(fields=["organisation", "establishment", "-created_at"]),
            models.Index(fields=["organisation", "source_type", "source_id"]),
            models.Index(fields=["organisation", "establishment", "business_date"]),
        ]

    def __str__(self):
        return f"{self.kind} {self.quantity}"


class StockBatch(TenantModel):
    """Lot daté d'un article dans un dépôt. La somme des lots ne dépasse pas la quantité du dépôt ;
    la différence est du stock sans date connue."""

    item = models.ForeignKey(StockItem, on_delete=models.PROTECT, related_name="batches")
    warehouse = models.ForeignKey(Warehouse, on_delete=models.PROTECT, related_name="batches")
    lot = models.CharField(max_length=40, blank=True)  # Numéro du fabricant, facultatif.
    expires_on = models.DateField()
    quantity = models.DecimalField(max_digits=18, decimal_places=6, default=0)
    # Dernière alerte envoyée : « proche », puis « perime ».
    warned = models.CharField(max_length=10, blank=True)
    version = models.PositiveIntegerField(default=1)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            org_id("stockbatch"),
            models.UniqueConstraint(
                fields=["organisation", "item", "warehouse", "lot", "expires_on"],
                name="inventory_batch",
            ),
            models.CheckConstraint(
                condition=models.Q(quantity__gte=0), name="inventory_batch_quantity"
            ),
        ]

    def __str__(self):
        return f"{self.lot} {self.expires_on}".strip()


class StockMovementBatch(TenantModel):
    """Lots pris ou rangés par un mouvement ; immuable comme lui."""

    movement = models.ForeignKey(StockMovement, on_delete=models.PROTECT, related_name="batches")
    batch = models.ForeignKey(StockBatch, on_delete=models.PROTECT, related_name="movements")
    quantity = models.DecimalField(max_digits=18, decimal_places=6)  # Négative : une sortie.

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["organisation", "movement", "batch"], name="inventory_movement_batch"
            )
        ]

    def __str__(self):
        return f"{self.batch_id} {self.quantity}"


class StockCount(TenantModel):
    """Inventaire physique d'un dépôt (EF-INV-06). Tant qu'il est ouvert, les mouvements du dépôt
    attendent (RG-INV-04) ; validé ou annulé, il ne change plus, en base aussi."""

    class Status(models.TextChoices):
        OPEN = "ouvert"
        SUBMITTED = "a_valider"
        VALIDATED = "valide"
        CANCELLED = "annule"

    ONGOING = (Status.OPEN, Status.SUBMITTED)

    establishment = models.ForeignKey(Establishment, on_delete=models.PROTECT, related_name="+")
    warehouse = models.ForeignKey(Warehouse, on_delete=models.PROTECT, related_name="counts")
    number = models.PositiveIntegerField()
    status = models.CharField(max_length=20, choices=Status, default=Status.OPEN)
    opened_at = models.DateTimeField(auto_now_add=True)
    opened_by = models.ForeignKey("core.User", on_delete=models.PROTECT, related_name="+")
    submitted_at = models.DateTimeField(null=True, blank=True)
    submitted_by = models.ForeignKey(
        "core.User", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    closed_at = models.DateTimeField(null=True, blank=True)
    closed_by = models.ForeignKey(
        "core.User", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    reason = models.CharField(max_length=300, blank=True)  # De l'annulation.
    version = models.PositiveIntegerField(default=1)

    class Meta:
        constraints = [
            org_id("stockcount"),
            models.UniqueConstraint(
                fields=["organisation", "establishment", "number"], name="inventory_count_number"
            ),
            models.UniqueConstraint(
                fields=["organisation", "warehouse"],
                condition=models.Q(status__in=["ouvert", "a_valider"]),
                name="inventory_count_ongoing",
            ),
        ]

    def __str__(self):
        return f"Inventaire n° {self.number}"


class StockCountLine(TenantModel):
    """Article d'un inventaire : ce que le stock annonçait, ce qui a été trouvé."""

    count = models.ForeignKey(StockCount, on_delete=models.PROTECT, related_name="lines")
    item = models.ForeignKey(StockItem, on_delete=models.PROTECT, related_name="+")
    expected = models.DecimalField(max_digits=18, decimal_places=6)
    # Vide : pas compté, sa quantité ne changera pas. Zéro : compté, il n'y en a plus.
    counted = models.DecimalField(max_digits=18, decimal_places=6, null=True, blank=True)
    note = models.CharField(max_length=200, blank=True)
    counted_by = models.ForeignKey(
        "core.User", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    counted_at = models.DateTimeField(null=True, blank=True)
    # Coût moyen à la validation : la valeur de l'écart ne bouge plus ensuite.
    unit_cost = models.DecimalField(max_digits=18, decimal_places=6, null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["organisation", "count", "item"], name="inventory_count_line"
            ),
            models.CheckConstraint(
                condition=models.Q(counted__isnull=True) | models.Q(counted__gte=0),
                name="inventory_count_counted",
            ),
        ]

    def __str__(self):
        return f"{self.item_id} : {self.counted}"


class PendingSettlement(TenantModel):
    """Vente arrivée pendant l'inventaire de son dépôt : elle sort du stock à la clôture de
    l'inventaire. Une ligne par source, avec sa dernière demande."""

    establishment = models.ForeignKey(Establishment, on_delete=models.PROTECT, related_name="+")
    source_type = models.CharField(max_length=30)
    source_id = models.UUIDField()
    kind = models.CharField(max_length=20, choices=StockMovement.Kind)
    reason = models.CharField(max_length=300, blank=True)
    occurred_at = models.DateTimeField(null=True, blank=True)
    # {article: [dépôt ou null, quantité en texte]}
    wanted = models.JSONField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["organisation", "source_type", "source_id"], name="inventory_pending_once"
            )
        ]

    def __str__(self):
        return f"{self.source_type} {self.source_id}"
