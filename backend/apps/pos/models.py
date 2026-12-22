"""Points de vente, terminaux, carte et options (spécifications du POS, section 3 ; lot V-L1)."""

from django.db import models

from apps.core.models import Establishment, StoredFile, TenantModel
from apps.socle.models import CashRegister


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
