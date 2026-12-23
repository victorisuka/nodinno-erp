"""Tables des achats : fournisseurs, articles fournis et prix convenus (spécifications, 15)."""

from django.db import models

from apps.core.models import Establishment, StoredFile, TenantModel, User
from apps.inventory.models import StockItem


def org_id(name):
    """Unicité (organisation, id) : elle porte les clés étrangères composées (A7)."""
    return models.UniqueConstraint(fields=["organisation", "id"], name=f"purchasing_{name}_org_id")


class ListStatus(models.TextChoices):
    ACTIVE = "actif"
    ARCHIVED = "archive"


class SupplierCategory(TenantModel):
    """Denrées, boissons, entretien… : une liste de l'organisation, modifiable."""

    name = models.CharField(max_length=60)
    status = models.CharField(max_length=20, choices=ListStatus, default=ListStatus.ACTIVE)
    version = models.PositiveIntegerField(default=1)

    class Meta:
        constraints = [
            org_id("category"),
            models.UniqueConstraint(fields=["organisation", "name"], name="purchasing_category"),
        ]

    def __str__(self):
        return self.name


class PaymentTerm(TenantModel):
    """« 30 jours fin de mois » : donnera l'échéance d'une facture (3.1)."""

    name = models.CharField(max_length=60)
    days = models.PositiveSmallIntegerField(default=0)
    end_of_month = models.BooleanField(default=False)
    status = models.CharField(max_length=20, choices=ListStatus, default=ListStatus.ACTIVE)
    version = models.PositiveIntegerField(default=1)

    class Meta:
        constraints = [
            org_id("term"),
            models.UniqueConstraint(fields=["organisation", "name"], name="purchasing_term"),
        ]

    def __str__(self):
        return self.name


class Supplier(TenantModel):
    """Fournisseur, unique dans l'organisation (décision A1). Jamais supprimé (RG-FOU-01)."""

    class Status(models.TextChoices):
        ACTIVE = "actif"
        BLOCKED = "bloque"
        ARCHIVED = "archive"
        MERGED = "fusionne"

    code = models.CharField(max_length=20)
    name = models.CharField(max_length=120)
    search_text = models.CharField(max_length=300, blank=True)
    # [{"type": "NIF", "value": "…"}], comme sur la fiche client.
    tax_identifiers = models.JSONField(default=list, blank=True)
    category = models.ForeignKey(
        SupplierCategory, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    payment_term = models.ForeignKey(
        PaymentTerm, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    currency = models.CharField(max_length=3, blank=True)  # Vide : celle de l'établissement.
    language = models.CharField(max_length=5, default="fr")
    lead_time_days = models.PositiveSmallIntegerField(null=True, blank=True)
    # Jours de livraison, 0 pour lundi ; vide : tous.
    delivery_days = models.JSONField(default=list, blank=True)
    minimum_order = models.DecimalField(max_digits=18, decimal_places=2, null=True, blank=True)
    notes = models.TextField(blank=True)
    status = models.CharField(max_length=20, choices=Status, default=Status.ACTIVE)
    block_reason = models.CharField(max_length=200, blank=True)
    # Vrai : ses factures attendent aussi (RG-FFO-08).
    block_invoices = models.BooleanField(default=False)
    merged_into = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    version = models.PositiveIntegerField(default=1)

    class Meta:
        constraints = [
            org_id("supplier"),
            models.UniqueConstraint(
                fields=["organisation", "code"], name="purchasing_supplier_code"
            ),
            models.CheckConstraint(
                condition=models.Q(status="fusionne", merged_into__isnull=False)
                | (~models.Q(status="fusionne") & models.Q(merged_into__isnull=True)),
                name="purchasing_supplier_merged",
            ),
        ]

    def __str__(self):
        return self.name


class SupplierContact(TenantModel):
    supplier = models.ForeignKey(Supplier, on_delete=models.CASCADE, related_name="contacts")
    name = models.CharField(max_length=100, blank=True)
    role = models.CharField(max_length=60, blank=True)
    phone = models.CharField(max_length=30, blank=True)
    email = models.EmailField(blank=True)
    is_primary = models.BooleanField(default=False)  # Reçoit les commandes.
    position = models.PositiveSmallIntegerField(default=0)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["organisation", "supplier"],
                condition=models.Q(is_primary=True),
                name="purchasing_contact_primary",
            )
        ]

    def __str__(self):
        return self.name or self.email or self.phone


class SupplierAddress(TenantModel):
    class Kind(models.TextChoices):
        HEAD_OFFICE = "siege"
        PICKUP = "retrait"
        RETURNS = "retours"

    supplier = models.ForeignKey(Supplier, on_delete=models.CASCADE, related_name="addresses")
    kind = models.CharField(max_length=20, choices=Kind)
    lines = models.CharField(max_length=300)
    city = models.CharField(max_length=100, blank=True)
    country = models.CharField(max_length=2, blank=True)
    position = models.PositiveSmallIntegerField(default=0)

    def __str__(self):
        return self.lines


class SupplierEstablishment(TenantModel):
    """Établissement qui achète chez ce fournisseur : chacun choisit les siens."""

    supplier = models.ForeignKey(Supplier, on_delete=models.CASCADE, related_name="places")
    establishment = models.ForeignKey(Establishment, on_delete=models.PROTECT, related_name="+")

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["organisation", "supplier", "establishment"], name="purchasing_place"
            )
        ]

    def __str__(self):
        return str(self.establishment_id)


class SupplierDocument(TenantModel):
    """Contrat, attestation… chiffré au repos, avec un rappel avant son expiration."""

    supplier = models.ForeignKey(Supplier, on_delete=models.PROTECT, related_name="documents")
    name = models.CharField(max_length=100)
    file = models.ForeignKey(StoredFile, on_delete=models.PROTECT, related_name="+")
    expires_on = models.DateField(null=True, blank=True)
    reminded_on = models.DateField(null=True, blank=True)

    class Meta:
        constraints = [org_id("document")]

    def __str__(self):
        return self.name


class SupplierBankAccount(TenantModel):
    """Coordonnées bancaires chiffrées ; sans effet avant l'accord d'une autre personne
    (RG-FOU-03). L'ancienne valeur reste, remplacée."""

    class Status(models.TextChoices):
        PENDING = "en_attente"
        ACTIVE = "en_vigueur"
        REPLACED = "remplace"
        REJECTED = "refuse"

    supplier = models.ForeignKey(Supplier, on_delete=models.PROTECT, related_name="bank_accounts")
    details_encrypted = models.TextField()
    hint = models.CharField(max_length=4)  # Les derniers caractères, seuls affichés.
    status = models.CharField(max_length=20, choices=Status, default=Status.PENDING)
    proposed_by = models.ForeignKey(User, on_delete=models.PROTECT, related_name="+")
    decided_by = models.ForeignKey(
        User, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    decided_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            org_id("bank"),
            models.UniqueConstraint(
                fields=["organisation", "supplier"],
                condition=models.Q(status="en_attente"),
                name="purchasing_bank_pending",
            ),
            models.UniqueConstraint(
                fields=["organisation", "supplier"],
                condition=models.Q(status="en_vigueur"),
                name="purchasing_bank_active",
            ),
            models.CheckConstraint(
                condition=~models.Q(status="en_vigueur")
                | (
                    models.Q(decided_by__isnull=False)
                    & ~models.Q(decided_by=models.F("proposed_by"))
                ),
                name="purchasing_bank_two_people",
            ),
        ]

    def __str__(self):
        return f"…{self.hint}"


class SupplierItem(TenantModel):
    """Article du stock vendu par un fournisseur, avec son conditionnement (3.3).

    L'article appartient à un établissement : cette ligne aussi.
    """

    supplier = models.ForeignKey(Supplier, on_delete=models.PROTECT, related_name="supplies")
    stock_item = models.ForeignKey(StockItem, on_delete=models.PROTECT, related_name="+")
    reference = models.CharField(max_length=60, blank=True)
    # « Carton » de 20 litres ; vide : il se vend dans l'unité de stock.
    purchase_unit = models.CharField(max_length=30, blank=True)
    factor = models.DecimalField(max_digits=18, decimal_places=6, default=1)
    minimum = models.DecimalField(max_digits=18, decimal_places=6, null=True, blank=True)
    multiple = models.DecimalField(max_digits=18, decimal_places=6, null=True, blank=True)
    lead_time_days = models.PositiveSmallIntegerField(null=True, blank=True)
    is_weighed = models.BooleanField(default=False)
    is_preferred = models.BooleanField(default=False)
    status = models.CharField(max_length=20, choices=ListStatus, default=ListStatus.ACTIVE)
    version = models.PositiveIntegerField(default=1)

    class Meta:
        constraints = [
            org_id("supply"),
            models.UniqueConstraint(
                fields=["organisation", "supplier", "stock_item"], name="purchasing_supply"
            ),
            models.UniqueConstraint(
                fields=["organisation", "stock_item"],
                condition=models.Q(is_preferred=True),
                name="purchasing_supply_preferred",
            ),
            models.CheckConstraint(
                condition=models.Q(factor__gt=0)
                & (~models.Q(purchase_unit="") | models.Q(factor=1)),
                name="purchasing_supply_factor",
            ),
            models.CheckConstraint(
                condition=models.Q(is_preferred=False) | models.Q(status="actif"),
                name="purchasing_supply_preferred_active",
            ),
        ]

    def __str__(self):
        return f"{self.supplier_id} · {self.stock_item_id}"


class SupplierPrice(TenantModel):
    """Prix convenu par unité d'achat, daté, à partir d'une quantité (3.4)."""

    supply = models.ForeignKey(SupplierItem, on_delete=models.PROTECT, related_name="prices")
    price = models.DecimalField(max_digits=18, decimal_places=6)
    currency = models.CharField(max_length=3)
    from_quantity = models.DecimalField(max_digits=18, decimal_places=6, default=0)
    starts_on = models.DateField()
    ends_on = models.DateField(null=True, blank=True)  # Dernier jour compris.
    # Vaut aussi pour l'article de même code des autres établissements.
    everywhere = models.BooleanField(default=False)

    class Meta:
        constraints = [
            org_id("price"),
            models.CheckConstraint(
                condition=models.Q(price__gt=0) & models.Q(from_quantity__gte=0),
                name="purchasing_price_positive",
            ),
            models.CheckConstraint(
                condition=models.Q(ends_on__isnull=True)
                | models.Q(ends_on__gte=models.F("starts_on")),
                name="purchasing_price_period",
            ),
        ]

    def __str__(self):
        return f"{self.price} {self.currency}"
