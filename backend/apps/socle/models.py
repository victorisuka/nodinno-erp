"""Clients (spécifications du Socle, section 3)."""

from django.db import models

from apps.core.models import Establishment, TenantModel


class CustomerCounter(TenantModel):
    """Dernier numéro client attribué dans l'organisation (RG-CLI-01 : jamais réutilisé)."""

    last_number = models.PositiveBigIntegerField(default=0)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["organisation"], name="customer_counter_organisation")
        ]

    def __str__(self):
        return str(self.last_number)


class Customer(TenantModel):
    """Personne ou société qui achète, loge ou paie : une seule fiche par organisation (S1)."""

    class Kind(models.TextChoices):
        PERSON = "personne"
        COMPANY = "societe"

    class Category(models.TextChoices):
        INDIVIDUAL = "individuel"
        COMPANY = "societe"
        AGENCY = "agence"
        INSTITUTION = "institution"

    class Status(models.TextChoices):
        ACTIVE = "actif"
        ARCHIVED = "archive"
        MERGED = "fusionne"
        ANONYMISED = "anonymise"

    number = models.CharField(max_length=20)
    kind = models.CharField(max_length=20, choices=Kind)
    category = models.CharField(max_length=20, choices=Category, default=Category.INDIVIDUAL)
    first_name = models.CharField(max_length=150, blank=True)
    last_name = models.CharField(max_length=150, blank=True)
    company_name = models.CharField(max_length=200, blank=True)
    company = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    language = models.CharField(max_length=10, blank=True)
    currency = models.CharField(max_length=3, blank=True)
    tax_identifiers = models.JSONField(default=list, blank=True)
    credit_limit = models.DecimalField(max_digits=18, decimal_places=4, null=True, blank=True)
    payment_days = models.PositiveSmallIntegerField(null=True, blank=True)
    notes = models.TextField(blank=True)
    status = models.CharField(max_length=20, choices=Status, default=Status.ACTIVE)
    merged_into = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    # Fiche générique d'un établissement pour les ventes sans identité (RG-CLI-07).
    walk_in_establishment = models.ForeignKey(
        Establishment, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    origin_module = models.CharField(max_length=40, blank=True)
    # Données sensibles : lues seulement avec customer.sensitive, chaque lecture est auditée.
    birth_date = models.DateField(null=True, blank=True)
    nationality = models.CharField(max_length=2, blank=True)
    # Nom sans accents, sans majuscules ni espaces, pour la recherche.
    search_text = models.TextField(blank=True)
    version = models.PositiveIntegerField(default=1)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["organisation", "id"], name="customer_org_id"),
            models.UniqueConstraint(fields=["organisation", "number"], name="customer_number"),
            models.UniqueConstraint(
                fields=["organisation", "walk_in_establishment"],
                condition=models.Q(walk_in_establishment__isnull=False),
                name="customer_walk_in",
            ),
            models.CheckConstraint(
                condition=~models.Q(company=models.F("id")), name="customer_not_own_company"
            ),
        ]
        indexes = [models.Index(fields=["organisation", "status"], name="customer_status")]

    def __str__(self):
        return self.number

    @property
    def display_name(self) -> str:
        if self.kind == self.Kind.COMPANY:
            return self.company_name
        return " ".join(part for part in (self.first_name, self.last_name) if part)


class CustomerContact(TenantModel):
    class Channel(models.TextChoices):
        PHONE = "telephone"
        EMAIL = "email"

    customer = models.ForeignKey(Customer, on_delete=models.PROTECT, related_name="contacts")
    channel = models.CharField(max_length=20, choices=Channel)
    # Téléphone au format international (+243…), e-mail en minuscules (RG-CLI-03).
    value = models.CharField(max_length=254)
    is_primary = models.BooleanField(default=False)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["customer", "channel", "value"], name="customer_contact_unique"
            )
        ]
        indexes = [models.Index(fields=["organisation", "value"], name="customer_contact_value")]

    def __str__(self):
        return self.value


class CustomerAddress(TenantModel):
    class Kind(models.TextChoices):
        BILLING = "facturation"
        HOME = "domicile"
        DELIVERY = "livraison"

    customer = models.ForeignKey(Customer, on_delete=models.PROTECT, related_name="addresses")
    kind = models.CharField(max_length=20, choices=Kind)
    lines = models.TextField()
    city = models.CharField(max_length=120, blank=True)
    postal_code = models.CharField(max_length=20, blank=True)
    country = models.CharField(max_length=2, blank=True)

    def __str__(self):
        return f"{self.kind} {self.city}"


class CustomerIdentityDocument(TenantModel):
    """Pièce d'identité : numéro chiffré, retrouvé par son empreinte (EF-SOC-03)."""

    customer = models.ForeignKey(Customer, on_delete=models.PROTECT, related_name="documents")
    doc_type = models.CharField(max_length=30)
    number_encrypted = models.TextField()
    number_hash = models.CharField(max_length=64)
    valid_until = models.DateField(null=True, blank=True)
    country = models.CharField(max_length=2, blank=True)

    class Meta:
        indexes = [
            models.Index(fields=["organisation", "number_hash"], name="customer_document_hash")
        ]

    def __str__(self):
        return self.doc_type
