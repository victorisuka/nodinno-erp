"""Tables des achats : fournisseurs, prix convenus et commandes (spécifications, section 15)."""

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
    is_cold = models.BooleanField(default=False)  # Température relevée à la livraison (7.2).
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


# Commandes (spécifications, section 5 ; lot A-L3).


class PurchaseTax(TenantModel):
    """Taxe facturée par un fournisseur ; aucune n'est fournie d'avance (adaptation D5)."""

    name = models.CharField(max_length=60)
    rate = models.DecimalField(max_digits=7, decimal_places=4)
    # Faux : elle entrera dans le coût de l'article reçu.
    recoverable = models.BooleanField()
    status = models.CharField(max_length=20, choices=ListStatus, default=ListStatus.ACTIVE)
    version = models.PositiveIntegerField(default=1)

    class Meta:
        constraints = [
            org_id("tax"),
            models.UniqueConstraint(fields=["organisation", "name"], name="purchasing_tax"),
            models.CheckConstraint(
                condition=models.Q(rate__gte=0, rate__lte=100), name="purchasing_tax_rate"
            ),
        ]

    def __str__(self):
        return self.name


class Department(TenantModel):
    """Service de l'établissement pour qui l'on achète : cuisine, bar, étages… (adaptation D6)."""

    establishment = models.ForeignKey(Establishment, on_delete=models.PROTECT, related_name="+")
    name = models.CharField(max_length=60)
    # Dépôt proposé pour ses demandes d'achat (4.1).
    warehouse = models.ForeignKey(
        "inventory.Warehouse", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    status = models.CharField(max_length=20, choices=ListStatus, default=ListStatus.ACTIVE)
    version = models.PositiveIntegerField(default=1)

    class Meta:
        constraints = [
            org_id("department"),
            models.UniqueConstraint(
                fields=["organisation", "establishment", "name"], name="purchasing_department_name"
            ),
        ]

    def __str__(self):
        return self.name


class PurchaseOrder(TenantModel):
    """Commande à un fournisseur ; ce qui engage de l'argent est dans ses versions (5.1, 5.2)."""

    class Status(models.TextChoices):
        DRAFT = "brouillon"
        PENDING = "en_approbation"
        APPROVED = "approuvee"
        SENT = "envoyee"
        CLOSED = "soldee"
        CANCELLED = "annulee"

    LIVE = (Status.APPROVED, Status.SENT)
    ONGOING = (Status.PENDING, *LIVE)

    establishment = models.ForeignKey(Establishment, on_delete=models.PROTECT, related_name="+")
    # Donné à la première soumission (RG-BCO-02).
    number = models.CharField(max_length=40, blank=True)
    supplier = models.ForeignKey(Supplier, on_delete=models.PROTECT, related_name="orders")
    currency = models.CharField(max_length=3)
    status = models.CharField(max_length=20, choices=Status, default=Status.DRAFT)
    buyer = models.ForeignKey(User, on_delete=models.PROTECT, related_name="+")
    # Se changent sans nouvelle version : ils n'engagent aucun montant (5.4).
    contact_name = models.CharField(max_length=100, blank=True)
    contact_email = models.EmailField(blank=True)
    contact_phone = models.CharField(max_length=30, blank=True)
    internal_note = models.CharField(max_length=1000, blank=True)
    promised_on = models.DateField(null=True, blank=True)
    first_promised_on = models.DateField(null=True, blank=True)
    supplier_reference = models.CharField(max_length=60, blank=True)
    closing_reason = models.CharField(max_length=300, blank=True)
    # Achat au marché : déjà payé et en stock quand l'accord se demande (5.6).
    direct = models.BooleanField(default=False)
    # Date attendue dont le retard a déjà été signalé à l'acheteur (10.1).
    late_notified_for = models.DateField(null=True, blank=True)
    version = models.PositiveIntegerField(default=1)

    class Meta:
        constraints = [
            org_id("order"),
            models.UniqueConstraint(
                fields=["organisation", "establishment", "number"],
                condition=~models.Q(number=""),
                name="purchasing_order_number",
            ),
            models.CheckConstraint(
                condition=models.Q(status="brouillon") | ~models.Q(number=""),
                name="purchasing_order_numbered",
            ),
        ]
        indexes = [
            models.Index(
                fields=["organisation", "establishment", "status", "-created_at"],
                name="purchasing_order_status",
            )
        ]

    def __str__(self):
        return self.number or f"Brouillon {self.pk}"


class PurchaseOrderVersion(TenantModel):
    """Contenu d'une commande. Il ne se modifie qu'en brouillon, dans la base aussi (15.2)."""

    class Status(models.TextChoices):
        DRAFT = "brouillon"
        PENDING = "en_approbation"
        CURRENT = "en_vigueur"
        REPLACED = "remplacee"
        DROPPED = "abandonnee"

    OPEN = (Status.DRAFT, Status.PENDING)

    order = models.ForeignKey(PurchaseOrder, on_delete=models.PROTECT, related_name="versions")
    number = models.PositiveIntegerField(default=1)
    status = models.CharField(max_length=20, choices=Status, default=Status.DRAFT)
    # Qui l'a créée ou modifiée : aucune de ces personnes ne l'approuve (RG-PUR-01).
    authors = models.JSONField(default=list)
    warehouse = models.ForeignKey(
        "inventory.Warehouse", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    payment_term = models.ForeignKey(
        PaymentTerm, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    expected_on = models.DateField(null=True, blank=True)
    note = models.CharField(max_length=1000, blank=True)  # Imprimée pour le fournisseur.
    total_ht = models.DecimalField(max_digits=18, decimal_places=4, default=0)
    total_tax = models.DecimalField(max_digits=18, decimal_places=4, default=0)
    total = models.DecimalField(max_digits=18, decimal_places=4, default=0)
    # Copiés à la soumission (RG-BCO-06).
    exchange_rate = models.DecimalField(max_digits=24, decimal_places=10, null=True, blank=True)
    base_currency = models.CharField(max_length=3, blank=True)
    base_total = models.DecimalField(max_digits=18, decimal_places=4, null=True, blank=True)
    submitted_at = models.DateTimeField(null=True, blank=True)
    approved_at = models.DateTimeField(null=True, blank=True)
    # Bon de commande, produit une fois à l'accord et conservé (RG-BCO-07).
    document = models.ForeignKey(
        StoredFile, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )

    class Meta:
        constraints = [
            org_id("orderversion"),
            models.UniqueConstraint(
                fields=["organisation", "order", "number"], name="purchasing_version_number"
            ),
            models.UniqueConstraint(
                fields=["organisation", "order"],
                condition=models.Q(status="en_vigueur"),
                name="purchasing_version_one_current",
            ),
            models.UniqueConstraint(
                fields=["organisation", "order"],
                condition=models.Q(status__in=["brouillon", "en_approbation"]),
                name="purchasing_version_one_open",
            ),
        ]

    def __str__(self):
        return f"{self.order_id} v{self.number}"


class TaxedAmount(TenantModel):
    """Ce qu'une ligne et des frais ont en commun : une taxe copiée et des montants."""

    tax = models.ForeignKey(
        PurchaseTax, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    tax_name = models.CharField(max_length=60, blank=True)
    tax_rate = models.DecimalField(max_digits=7, decimal_places=4, default=0)
    tax_recoverable = models.BooleanField(default=False)
    total_ht = models.DecimalField(max_digits=18, decimal_places=4, default=0)
    total_tax = models.DecimalField(max_digits=18, decimal_places=4, default=0)

    class Meta:
        abstract = True


class PurchaseOrderLine(TaxedAmount):
    """Article du stock, ou ligne libre pour une prestation (5.1)."""

    version = models.ForeignKey(
        PurchaseOrderVersion, on_delete=models.PROTECT, related_name="lines"
    )
    # Le même d'une version à l'autre : une réception restera reliée à sa ligne (15.2).
    line_key = models.UUIDField()
    position = models.PositiveSmallIntegerField()
    stock_item = models.ForeignKey(
        StockItem, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    department = models.ForeignKey(
        Department, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    label = models.CharField(max_length=200)
    reference = models.CharField(max_length=60, blank=True)
    quantity = models.DecimalField(max_digits=18, decimal_places=6)
    unit = models.CharField(max_length=30, blank=True)
    # Unités de stock dans une unité d'achat, copiées de l'article fourni (RG-FOU-06).
    factor = models.DecimalField(max_digits=18, decimal_places=6, default=1)
    unit_price = models.DecimalField(max_digits=18, decimal_places=6, null=True, blank=True)
    # Prix convenu ce jour-là, pour montrer l'écart (3.4).
    agreed_price = models.DecimalField(max_digits=18, decimal_places=6, null=True, blank=True)
    discount_percent = models.DecimalField(max_digits=5, decimal_places=2, default=0)
    expected_on = models.DateField(null=True, blank=True)

    class Meta:
        constraints = [
            org_id("orderline"),
            models.UniqueConstraint(
                fields=["organisation", "version", "line_key"], name="purchasing_line_key"
            ),
            models.CheckConstraint(
                condition=models.Q(quantity__gt=0, factor__gt=0)
                & (models.Q(unit_price__isnull=True) | models.Q(unit_price__gte=0))
                & models.Q(discount_percent__gte=0, discount_percent__lte=100),
                name="purchasing_line_figures",
            ),
        ]

    def __str__(self):
        return self.label


class PurchaseOrderFee(TaxedAmount):
    """Transport, manutention, douane : répartis plus tard sur le coût d'entrée (5.1)."""

    class Kind(models.TextChoices):
        TRANSPORT = "transport"
        HANDLING = "manutention"
        CUSTOMS = "douane"
        OTHER = "autre"

    version = models.ForeignKey(PurchaseOrderVersion, on_delete=models.PROTECT, related_name="fees")
    position = models.PositiveSmallIntegerField()
    kind = models.CharField(max_length=20, choices=Kind)
    amount = models.DecimalField(max_digits=18, decimal_places=4)

    class Meta:
        constraints = [
            org_id("orderfee"),
            models.CheckConstraint(condition=models.Q(amount__gt=0), name="purchasing_fee_amount"),
        ]

    def __str__(self):
        return self.kind


class PurchaseOrderSending(TenantModel):
    """Transmission au fournisseur : e-mail suivi, ou autre moyen déclaré par l'acheteur (5.3)."""

    class Kind(models.TextChoices):
        ORDER = "commande"
        CANCELLATION = "annulation"
        REMINDER = "relance"  # La livraison est en retard (10.1).

    class Channel(models.TextChoices):
        EMAIL = "email"
        PHONE = "telephone"
        MESSAGING = "messagerie"
        HAND = "main_propre"
        # Commandée au téléphone : la livraison vaut transmission (5.2).
        DELIVERED = "livree_sans_envoi"

    CHOSEN = Channel.choices[:-1]  # Ceux qu'une personne choisit.

    class Status(models.TextChoices):
        PENDING = "en_attente"
        SENT = "envoye"
        FAILED = "echec"

    order_version = models.ForeignKey(
        PurchaseOrderVersion, on_delete=models.PROTECT, related_name="sendings"
    )
    kind = models.CharField(max_length=20, choices=Kind, default=Kind.ORDER)
    channel = models.CharField(max_length=20, choices=Channel)
    sent_by = models.ForeignKey(User, on_delete=models.PROTECT, related_name="+")
    email = models.EmailField(blank=True)
    message = models.CharField(max_length=1000, blank=True)
    status = models.CharField(max_length=20, choices=Status)
    attempts = models.PositiveSmallIntegerField(default=0)
    next_attempt_at = models.DateTimeField(null=True, blank=True)
    sent_at = models.DateTimeField(null=True, blank=True)
    # Jour déclaré par l'acheteur pour un autre moyen que l'e-mail.
    sent_on = models.DateField(null=True, blank=True)

    class Meta:
        constraints = [
            org_id("ordersending"),
            models.CheckConstraint(
                condition=~models.Q(channel="email") | ~models.Q(email=""),
                name="purchasing_sending_email",
            ),
        ]
        indexes = [
            models.Index(
                fields=["organisation", "status", "next_attempt_at"], name="purchasing_sending_due"
            )
        ]

    def __str__(self):
        return f"{self.order_version_id} {self.channel}"


class PurchaseReceipt(TenantModel):
    """Constat d'une livraison, pour une seule commande (section 7). Figé une fois validé."""

    class Status(models.TextChoices):
        CHECKING = "en_controle"
        VALIDATED = "validee"
        REVERSED = "contrepassee"

    establishment = models.ForeignKey(Establishment, on_delete=models.PROTECT, related_name="+")
    # Donné à la validation.
    number = models.CharField(max_length=40, blank=True)
    order = models.ForeignKey(PurchaseOrder, on_delete=models.PROTECT, related_name="receipts")
    # Version en vigueur à la validation.
    order_version = models.ForeignKey(
        PurchaseOrderVersion, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    # Choisi par l'appareil : la même livraison envoyée deux fois n'en ouvre qu'une.
    operation_id = models.UUIDField()
    received_on = models.DateField()
    delivery_note = models.CharField(max_length=60, blank=True)
    photo = models.ForeignKey(
        StoredFile, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    status = models.CharField(max_length=20, choices=Status, default=Status.CHECKING)
    # Un responsable a été prévenu d'un surplus ; puis pourquoi il l'a accepté.
    excess_asked = models.BooleanField(default=False)
    excess_reason = models.CharField(max_length=300, blank=True)
    # L'acheteur a reçu sa propre commande (RG-REC-07).
    by_buyer = models.BooleanField(default=False)
    exchange_rate = models.DecimalField(max_digits=24, decimal_places=10, null=True, blank=True)
    base_currency = models.CharField(max_length=3, blank=True)
    validated_at = models.DateTimeField(null=True, blank=True)
    validated_by = models.ForeignKey(
        User, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    reversed_at = models.DateTimeField(null=True, blank=True)
    reversed_by = models.ForeignKey(
        User, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    reversal_reason = models.CharField(max_length=300, blank=True)
    version = models.PositiveIntegerField(default=1)

    class Meta:
        constraints = [
            org_id("receipt"),
            models.UniqueConstraint(
                fields=["organisation", "operation_id"], name="purchasing_receipt_once"
            ),
            models.UniqueConstraint(
                fields=["organisation", "establishment", "number"],
                condition=~models.Q(number=""),
                name="purchasing_receipt_number",
            ),
            models.CheckConstraint(
                condition=models.Q(status="en_controle") | ~models.Q(number=""),
                name="purchasing_receipt_numbered",
            ),
        ]
        indexes = [
            models.Index(
                fields=["organisation", "establishment", "status", "-received_on"],
                name="purchasing_receipt_status",
            )
        ]

    def __str__(self):
        return self.number or f"Contrôle {self.pk}"


class PurchaseReceiptLine(TenantModel):
    """Livré, refusé, accepté ; une ligne de commande peut arriver en plusieurs lots."""

    class Reason(models.TextChoices):
        BROKEN = "casse"
        EXPIRED = "perime"
        TEMPERATURE = "temperature"
        QUALITY = "qualite"
        WRONG_ITEM = "erreur_article"
        EXCESS = "surplus"

    receipt = models.ForeignKey(PurchaseReceipt, on_delete=models.PROTECT, related_name="lines")
    line_key = models.UUIDField()  # Celle de la ligne de commande.
    position = models.PositiveSmallIntegerField()
    stock_item = models.ForeignKey(
        StockItem, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    warehouse = models.ForeignKey(
        "inventory.Warehouse", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    label = models.CharField(max_length=200)
    unit = models.CharField(max_length=30, blank=True)
    factor = models.DecimalField(max_digits=18, decimal_places=6, default=1)
    # Compté dans l'unité de stock : poids réel, ou carton entamé.
    by_stock_unit = models.BooleanField(default=False)
    # Vide : pas encore compté.
    delivered = models.DecimalField(max_digits=18, decimal_places=6, null=True, blank=True)
    refused = models.DecimalField(max_digits=18, decimal_places=6, default=0)
    accepted = models.DecimalField(max_digits=18, decimal_places=6, default=0)
    refusal_reason = models.CharField(max_length=20, choices=Reason, blank=True)
    lot = models.CharField(max_length=40, blank=True)
    expires_on = models.DateField(null=True, blank=True)
    temperature = models.DecimalField(max_digits=5, decimal_places=1, null=True, blank=True)
    # Écrits à la validation (7.4). Prix net et frais : devise de la commande ; coût et valeur :
    # devise de l'établissement, taxes non récupérables et frais compris.
    net_price = models.DecimalField(max_digits=18, decimal_places=6, null=True, blank=True)
    fees = models.DecimalField(max_digits=18, decimal_places=4, default=0)
    unit_cost = models.DecimalField(max_digits=18, decimal_places=6, null=True, blank=True)
    value = models.DecimalField(max_digits=18, decimal_places=4, null=True, blank=True)
    stock_movement = models.ForeignKey(
        "inventory.StockMovement",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="+",
    )

    class Meta:
        constraints = [
            org_id("receiptline"),
            models.CheckConstraint(
                condition=models.Q(refused__gte=0, accepted__gte=0, factor__gt=0)
                & (
                    models.Q(delivered=models.F("accepted") + models.F("refused"))
                    | models.Q(delivered__isnull=True, accepted=0, refused=0)
                ),
                name="purchasing_receipt_figures",
            ),
        ]

    def __str__(self):
        return self.label


class PurchaseRequest(TenantModel):
    """Besoin d'un service, sans fournisseur ni prix obligatoires (spécifications, section 4)."""

    class Status(models.TextChoices):
        DRAFT = "brouillon"
        SUBMITTED = "soumise"
        APPROVED = "validee"
        ORDERED = "en_commande"
        SATISFIED = "satisfaite"
        REFUSED = "refusee"
        CANCELLED = "annulee"

    # Validée : son avancement suit celui des commandes.
    FOLLOWED = (Status.APPROVED, Status.ORDERED, Status.SATISFIED)

    establishment = models.ForeignKey(Establishment, on_delete=models.PROTECT, related_name="+")
    # Donné à la première soumission.
    number = models.CharField(max_length=40, blank=True)
    department = models.ForeignKey(Department, on_delete=models.PROTECT, related_name="+")
    warehouse = models.ForeignKey(
        "inventory.Warehouse", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    needed_on = models.DateField(null=True, blank=True)
    urgent = models.BooleanField(default=False)
    urgency_reason = models.CharField(max_length=300, blank=True)
    note = models.CharField(max_length=1000, blank=True)
    status = models.CharField(max_length=20, choices=Status, default=Status.DRAFT)
    # Devise des prix estimés : la principale de l'établissement, copiée à la création.
    currency = models.CharField(max_length=3)
    requested_by = models.ForeignKey(User, on_delete=models.PROTECT, related_name="+")
    submitted_at = models.DateTimeField(null=True, blank=True)
    decided_by = models.ForeignKey(
        User, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    decided_at = models.DateTimeField(null=True, blank=True)
    # Motif du refus, du renvoi ou de l'annulation (RG-DAC-06).
    reason = models.CharField(max_length=300, blank=True)
    version = models.PositiveIntegerField(default=1)

    class Meta:
        constraints = [
            org_id("request"),
            models.UniqueConstraint(
                fields=["organisation", "establishment", "number"],
                condition=~models.Q(number=""),
                name="purchasing_request_number",
            ),
            models.CheckConstraint(
                condition=models.Q(status="brouillon")
                | ~models.Q(number="") & models.Q(needed_on__isnull=False),
                name="purchasing_request_complete",
            ),
            # RG-DAC-01, tenue aussi par la base.
            models.CheckConstraint(
                condition=models.Q(decided_by=None)
                | ~models.Q(decided_by=models.F("requested_by")),
                name="purchasing_request_other_person",
            ),
        ]
        indexes = [
            models.Index(
                fields=["organisation", "establishment", "status", "-created_at"],
                name="purchasing_request_status",
            )
        ]

    def __str__(self):
        return self.number or f"Brouillon {self.pk}"


class PurchaseRequestLine(TenantModel):
    """Article du stock, ou description libre pour un service ou un achat non stocké (4.1)."""

    request = models.ForeignKey(PurchaseRequest, on_delete=models.PROTECT, related_name="lines")
    position = models.PositiveSmallIntegerField()
    stock_item = models.ForeignKey(
        StockItem, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    label = models.CharField(max_length=200)
    quantity = models.DecimalField(max_digits=18, decimal_places=6)
    unit = models.CharField(max_length=30, blank=True)
    # Unités de stock dans l'unité demandée, copiées de l'article.
    factor = models.DecimalField(max_digits=18, decimal_places=6, default=1)
    # Quantité accordée ; zéro : ligne retirée par le responsable (RG-DAC-02).
    approved_quantity = models.DecimalField(max_digits=18, decimal_places=6, null=True, blank=True)
    # Ce qui ne sera plus commandé, en unité de stock : l'annulation du reste.
    dropped = models.DecimalField(max_digits=18, decimal_places=6, default=0)
    # Prix estimé d'une unité demandée, dans la devise de la demande.
    estimated_price = models.DecimalField(max_digits=18, decimal_places=6, null=True, blank=True)

    class Meta:
        constraints = [
            org_id("requestline"),
            models.CheckConstraint(
                condition=models.Q(quantity__gt=0, factor__gt=0, dropped__gte=0)
                & (
                    models.Q(approved_quantity=None)
                    | models.Q(
                        approved_quantity__gte=0, approved_quantity__lte=models.F("quantity")
                    )
                )
                & (models.Q(estimated_price=None) | models.Q(estimated_price__gte=0)),
                name="purchasing_request_line_figures",
            ),
        ]

    def __str__(self):
        return self.label


class PurchaseRequestLink(TenantModel):
    """Part d'une ligne de demande reprise dans une ligne de commande.

    La ligne de commande se désigne par sa clé, qui reste la même d'une version à l'autre.
    """

    request_line = models.ForeignKey(
        PurchaseRequestLine, on_delete=models.PROTECT, related_name="links"
    )
    order = models.ForeignKey(PurchaseOrder, on_delete=models.PROTECT, related_name="request_links")
    line_key = models.UUIDField()
    # En unité de stock.
    quantity = models.DecimalField(max_digits=18, decimal_places=6)

    class Meta:
        constraints = [
            org_id("requestlink"),
            models.UniqueConstraint(
                fields=["organisation", "request_line", "order", "line_key"],
                name="purchasing_request_link_once",
            ),
            models.CheckConstraint(
                condition=models.Q(quantity__gt=0), name="purchasing_request_link_quantity"
            ),
        ]

    def __str__(self):
        return f"{self.request_line_id} → {self.order_id}"


class PurchaseRequestFile(TenantModel):
    """Photo ou devis joint à une demande."""

    request = models.ForeignKey(PurchaseRequest, on_delete=models.PROTECT, related_name="files")
    name = models.CharField(max_length=120)
    file = models.ForeignKey(StoredFile, on_delete=models.PROTECT, related_name="+")

    class Meta:
        constraints = [org_id("requestfile")]

    def __str__(self):
        return self.name


# Factures fournisseurs (spécifications, section 8 ; lot A-L7).


class PurchaseInvoice(TenantModel):
    """Facture reçue d'un fournisseur ; figée une fois bonne à payer (RG-FFO-04)."""

    class Status(models.TextChoices):
        ENTERED = "saisie"
        GAP = "en_ecart"
        PAYABLE = "bonne_a_payer"
        PAID = "payee"
        REJECTED = "rejetee"

    OPEN = (Status.ENTERED, Status.GAP)
    SETTLED = (Status.PAYABLE, Status.PAID)

    class Method(models.TextChoices):
        CASH = "especes"
        TRANSFER = "virement"
        MOBILE = "mobile_money"
        CHEQUE = "cheque"
        OTHER = "autre"

    establishment = models.ForeignKey(Establishment, on_delete=models.PROTECT, related_name="+")
    supplier = models.ForeignKey(Supplier, on_delete=models.PROTECT, related_name="invoices")
    # Écrit par le fournisseur : en majuscules, pour reconnaître un doublon (RG-FFO-01).
    supplier_number = models.CharField(max_length=60)
    invoiced_on = models.DateField()
    due_on = models.DateField()
    currency = models.CharField(max_length=3)
    # Totaux du document, comparés à ceux des lignes (RG-FFO-05).
    total_tax = models.DecimalField(max_digits=18, decimal_places=4)
    total = models.DecimalField(max_digits=18, decimal_places=4)
    file = models.ForeignKey(
        StoredFile, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    note = models.CharField(max_length=1000, blank=True)
    status = models.CharField(max_length=20, choices=Status, default=Status.ENTERED)
    # Qui l'a saisie ou modifiée : aucune de ces personnes n'accepte ses écarts (RG-FFO-03).
    authors = models.JSONField(default=list)
    # Vide : le rapprochement reste à faire.
    matched_at = models.DateTimeField(null=True, blank=True)
    asked_at = models.DateTimeField(null=True, blank=True)
    # Écrits quand elle devient bonne à payer. `disputed` : l'avoir attendu, taxes comprises.
    disputed = models.DecimalField(max_digits=18, decimal_places=4, default=0)
    exchange_rate = models.DecimalField(max_digits=24, decimal_places=10, null=True, blank=True)
    base_currency = models.CharField(max_length=3, blank=True)
    approved_at = models.DateTimeField(null=True, blank=True)
    # Vide sur une facture approuvée : validée sans intervention.
    approved_by = models.ForeignKey(
        User, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    variance_by = models.ForeignKey(
        User, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    variance_reason = models.CharField(max_length=300, blank=True)
    rejected_by = models.ForeignKey(
        User, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    rejection_reason = models.CharField(max_length=300, blank=True)
    # Règlement noté à la main, pour information (8.5).
    paid_on = models.DateField(null=True, blank=True)
    payment_method = models.CharField(max_length=20, choices=Method, blank=True)
    payment_reference = models.CharField(max_length=100, blank=True)
    # Ce qui était à payer ce jour-là : un avoir reçu ensuite devient un crédit (9.2).
    paid_amount = models.DecimalField(max_digits=18, decimal_places=4, null=True, blank=True)
    paid_by = models.ForeignKey(
        User, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    version = models.PositiveIntegerField(default=1)

    class Meta:
        constraints = [
            org_id("invoice"),
            models.UniqueConstraint(
                fields=["organisation", "supplier", "supplier_number"],
                condition=~models.Q(status="rejetee"),
                name="purchasing_invoice_number",
            ),
            models.CheckConstraint(
                condition=models.Q(total__gt=0, total_tax__gte=0, disputed__gte=0)
                & models.Q(total_tax__lte=models.F("total"), disputed__lte=models.F("total"))
                & models.Q(due_on__gte=models.F("invoiced_on")),
                name="purchasing_invoice_figures",
            ),
            models.CheckConstraint(
                condition=models.Q(status="payee", paid_on__isnull=False)
                | (~models.Q(status="payee") & models.Q(paid_on__isnull=True)),
                name="purchasing_invoice_paid",
            ),
        ]
        indexes = [
            models.Index(
                fields=["organisation", "establishment", "status", "due_on"],
                name="purchasing_invoice_status",
            )
        ]

    def __str__(self):
        return self.supplier_number


class PurchaseInvoiceLine(TaxedAmount):
    """Ligne facturée et sa comparaison avec la commande et ce qui est reçu (8.2).

    Reliée à une ligne de commande (`line_key`), à ses frais (`fee_kind`), ou à rien.
    """

    class Gap(models.TextChoices):
        QUANTITY = "quantite"
        PRICE = "prix"
        TAX = "taxe"
        FEE = "frais"
        ALONE = "sans_commande"

    invoice = models.ForeignKey(PurchaseInvoice, on_delete=models.PROTECT, related_name="lines")
    position = models.PositiveSmallIntegerField()
    order = models.ForeignKey(
        PurchaseOrder, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    line_key = models.UUIDField(null=True, blank=True)
    fee_kind = models.CharField(max_length=20, choices=PurchaseOrderFee.Kind, blank=True)
    label = models.CharField(max_length=200)
    unit = models.CharField(max_length=30, blank=True)
    factor = models.DecimalField(max_digits=18, decimal_places=6, default=1)
    quantity = models.DecimalField(max_digits=18, decimal_places=6)
    unit_price = models.DecimalField(max_digits=18, decimal_places=6)  # Remise déduite.
    # Résultat du dernier rapprochement. Quantité attendue : unité de la ligne ; écarts : hors
    # taxe, sauf celui de la taxe.
    expected_quantity = models.DecimalField(max_digits=18, decimal_places=6, null=True, blank=True)
    expected_price = models.DecimalField(max_digits=18, decimal_places=6, null=True, blank=True)
    expected_tax_rate = models.DecimalField(max_digits=7, decimal_places=4, null=True, blank=True)
    # Part justifiée : unité de stock, ou montant pour des frais. Elle ne se facture plus.
    matched = models.DecimalField(max_digits=18, decimal_places=6, default=0)
    # {nature: {"net": …, "gross": …, "over": hors tolérance}}, montants en texte.
    gaps = models.JSONField(default=dict)
    # Natures d'écart pour lesquelles un avoir est attendu.
    credit = models.JSONField(default=list)

    class Meta:
        constraints = [
            org_id("invoiceline"),
            models.CheckConstraint(
                condition=models.Q(quantity__gt=0, factor__gt=0, unit_price__gte=0, matched__gte=0),
                name="purchasing_invoice_line_figures",
            ),
            models.CheckConstraint(
                condition=models.Q(order__isnull=True, line_key__isnull=True, fee_kind="")
                | models.Q(order__isnull=False, line_key__isnull=False, fee_kind="")
                | (models.Q(order__isnull=False, line_key__isnull=True) & ~models.Q(fee_kind="")),
                name="purchasing_invoice_line_source",
            ),
        ]
        indexes = [
            models.Index(
                fields=["organisation", "order", "line_key"], name="purchasing_invoice_line_order"
            )
        ]

    def __str__(self):
        return self.label


class PurchaseReturn(TenantModel):
    """Marchandise acceptée puis rendue, depuis une seule réception (section 9). Figé une fois
    validé (RG-RET-05)."""

    class Status(models.TextChoices):
        DRAFT = "brouillon"
        VALIDATED = "valide"
        REVERSED = "contrepasse"

    class Outcome(models.TextChoices):
        CREDIT = "avoir"
        REPLACEMENT = "remplacement"

    establishment = models.ForeignKey(Establishment, on_delete=models.PROTECT, related_name="+")
    # Donné à la validation.
    number = models.CharField(max_length=40, blank=True)
    receipt = models.ForeignKey(PurchaseReceipt, on_delete=models.PROTECT, related_name="returns")
    # Choisi par l'appareil : le même envoi n'ouvre qu'un retour.
    operation_id = models.UUIDField()
    outcome = models.CharField(max_length=20, choices=Outcome, default=Outcome.CREDIT)
    returned_on = models.DateField()
    note = models.CharField(max_length=300, blank=True)
    status = models.CharField(max_length=20, choices=Status, default=Status.DRAFT)
    base_currency = models.CharField(max_length=3, blank=True)
    validated_at = models.DateTimeField(null=True, blank=True)
    validated_by = models.ForeignKey(
        User, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    reversed_at = models.DateTimeField(null=True, blank=True)
    reversed_by = models.ForeignKey(
        User, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    reversal_reason = models.CharField(max_length=300, blank=True)
    version = models.PositiveIntegerField(default=1)

    class Meta:
        constraints = [
            org_id("return"),
            models.UniqueConstraint(
                fields=["organisation", "operation_id"], name="purchasing_return_once"
            ),
            models.UniqueConstraint(
                fields=["organisation", "establishment", "number"],
                condition=~models.Q(number=""),
                name="purchasing_return_number",
            ),
            models.CheckConstraint(
                condition=models.Q(status="brouillon") | ~models.Q(number=""),
                name="purchasing_return_numbered",
            ),
        ]
        indexes = [
            models.Index(
                fields=["organisation", "establishment", "status", "-returned_on"],
                name="purchasing_return_status",
            )
        ]

    def __str__(self):
        return self.number or f"Retour {self.pk}"


class PurchaseReturnLine(TenantModel):
    """Quantité rendue d'une ligne de réception, donc d'un lot."""

    purchase_return = models.ForeignKey(
        PurchaseReturn, on_delete=models.PROTECT, related_name="lines"
    )
    position = models.PositiveSmallIntegerField()
    receipt_line = models.ForeignKey(
        PurchaseReceiptLine, on_delete=models.PROTECT, related_name="returns"
    )
    warehouse = models.ForeignKey("inventory.Warehouse", on_delete=models.PROTECT, related_name="+")
    unit = models.CharField(max_length=30, blank=True)
    factor = models.DecimalField(max_digits=18, decimal_places=6, default=1)
    # Compté dans l'unité de stock : trois bouteilles d'un carton.
    by_stock_unit = models.BooleanField(default=False)
    quantity = models.DecimalField(max_digits=18, decimal_places=6)
    reason = models.CharField(max_length=20, choices=PurchaseReceiptLine.Reason, blank=True)
    # Écrits à la validation : le coût de l'entrée, dans la devise de l'établissement (9.1).
    unit_cost = models.DecimalField(max_digits=18, decimal_places=6, null=True, blank=True)
    value = models.DecimalField(max_digits=18, decimal_places=4, null=True, blank=True)
    stock_movement = models.ForeignKey(
        "inventory.StockMovement",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="+",
    )

    class Meta:
        constraints = [
            org_id("returnline"),
            models.UniqueConstraint(
                fields=["organisation", "purchase_return", "receipt_line"],
                name="purchasing_return_line_once",
            ),
            models.CheckConstraint(
                condition=models.Q(quantity__gt=0, factor__gt=0),
                name="purchasing_return_line_figures",
            ),
        ]

    def __str__(self):
        return f"{self.receipt_line_id} {self.quantity}"


class PurchaseReturnCredit(TenantModel):
    """Part d'un retour qui était déjà facturée : un avoir est attendu sur cette facture."""

    return_line = models.ForeignKey(
        PurchaseReturnLine, on_delete=models.PROTECT, related_name="credits"
    )
    invoice_line = models.ForeignKey(
        PurchaseInvoiceLine, on_delete=models.PROTECT, related_name="returned"
    )
    quantity = models.DecimalField(max_digits=18, decimal_places=6)  # Unité de stock.
    # Taxes comprises, au prix payé, dans la devise de la facture.
    amount = models.DecimalField(max_digits=18, decimal_places=4)

    class Meta:
        constraints = [
            org_id("returncredit"),
            models.UniqueConstraint(
                fields=["organisation", "return_line", "invoice_line"],
                name="purchasing_return_credit_once",
            ),
            models.CheckConstraint(
                condition=models.Q(quantity__gt=0, amount__gte=0),
                name="purchasing_return_credit_figures",
            ),
        ]

    def __str__(self):
        return f"{self.invoice_line_id} {self.quantity}"


class PurchaseCreditNote(TenantModel):
    """Avoir reçu d'un fournisseur, sur une facture contrôlée (9.2) ; figé une fois contrôlé."""

    class Status(models.TextChoices):
        ENTERED = "saisi"
        APPROVED = "controle"

    class Kind(models.TextChoices):
        RETURN = "retour"
        GAP = "ecart"
        OTHER = "autre"

    establishment = models.ForeignKey(Establishment, on_delete=models.PROTECT, related_name="+")
    supplier = models.ForeignKey(Supplier, on_delete=models.PROTECT, related_name="credit_notes")
    supplier_number = models.CharField(max_length=60)
    credited_on = models.DateField()
    invoice = models.ForeignKey(
        PurchaseInvoice, on_delete=models.PROTECT, related_name="credit_notes"
    )
    kind = models.CharField(max_length=20, choices=Kind)
    purchase_return = models.ForeignKey(
        PurchaseReturn,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="credit_notes",
    )
    # Dans la devise de la facture ; `total` : taxes comprises.
    total_tax = models.DecimalField(max_digits=18, decimal_places=4)
    total = models.DecimalField(max_digits=18, decimal_places=4)
    file = models.ForeignKey(
        StoredFile, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    note = models.CharField(max_length=1000, blank=True)
    status = models.CharField(max_length=20, choices=Status, default=Status.ENTERED)
    exchange_rate = models.DecimalField(max_digits=24, decimal_places=10, null=True, blank=True)
    base_currency = models.CharField(max_length=3, blank=True)
    approved_at = models.DateTimeField(null=True, blank=True)
    approved_by = models.ForeignKey(
        User, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    version = models.PositiveIntegerField(default=1)

    class Meta:
        constraints = [
            org_id("creditnote"),
            models.UniqueConstraint(
                fields=["organisation", "supplier", "supplier_number"],
                name="purchasing_credit_note_number",
            ),
            models.CheckConstraint(
                condition=models.Q(total__gt=0, total_tax__gte=0)
                & models.Q(total_tax__lte=models.F("total")),
                name="purchasing_credit_note_figures",
            ),
            models.CheckConstraint(
                condition=models.Q(kind="retour", purchase_return__isnull=False)
                | (~models.Q(kind="retour") & models.Q(purchase_return__isnull=True)),
                name="purchasing_credit_note_source",
            ),
        ]
        indexes = [
            models.Index(
                fields=["organisation", "establishment", "status", "-credited_on"],
                name="purchasing_credit_note_status",
            )
        ]

    def __str__(self):
        return self.supplier_number
