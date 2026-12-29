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


# Devises, taux de change et taxes (spécifications du Socle, section 4, lot L2).


class Currency(TenantModel):
    """Devise utilisée par l'organisation, avec sa règle d'arrondi (RG-TAX-03, RG-FAC-05)."""

    class Rounding(models.TextChoices):
        HALF_UP = "demi_superieur"
        HALF_EVEN = "bancaire"
        DOWN = "inferieur"

    code = models.CharField(max_length=3)
    name = models.CharField(max_length=60)
    symbol = models.CharField(max_length=8, blank=True)
    decimals = models.PositiveSmallIntegerField(default=2)
    rounding = models.CharField(max_length=20, choices=Rounding, default=Rounding.HALF_UP)
    # Pas d'arrondi en caisse (par exemple 50 CDF) ; vide = la plus petite unité.
    cash_increment = models.DecimalField(max_digits=18, decimal_places=4, null=True, blank=True)
    # Figée à la première facture émise (RG-FAC-05) : posé par le lot Factures.
    locked = models.BooleanField(default=False)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["organisation", "code"], name="currency_code"),
            models.CheckConstraint(condition=models.Q(decimals__lte=4), name="currency_decimals"),
        ]

    def __str__(self):
        return self.code


class ExchangeRate(TenantModel):
    """Taux daté saisi par l'organisation : 1 source = rate cible (EF-SOC-12)."""

    source = models.CharField(max_length=3)
    target = models.CharField(max_length=3)
    rate = models.DecimalField(max_digits=20, decimal_places=8)
    valid_at = models.DateTimeField()

    class Meta:
        indexes = [
            models.Index(
                fields=["organisation", "source", "target", "-valid_at"], name="exchange_rate_pair"
            )
        ]
        constraints = [
            models.CheckConstraint(condition=models.Q(rate__gt=0), name="exchange_rate_positive"),
            models.CheckConstraint(
                condition=~models.Q(source=models.F("target")), name="exchange_rate_pair"
            ),
        ]

    def __str__(self):
        return f"{self.source}/{self.target} {self.rate}"


class SalesFamily(TenantModel):
    """Famille de vente : portée des taxes et ventilation comptable (hébergement, boissons…)."""

    code = models.CharField(max_length=40)
    name = models.CharField(max_length=120)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["organisation", "code"], name="sales_family_code")
        ]

    def __str__(self):
        return self.code


class Tax(TenantModel):
    """Taxe paramétrée : aucun pays n'est codé en dur (section 4.1)."""

    class Kind(models.TextChoices):
        PERCENT = "pourcentage"
        FIXED = "montant_fixe"

    class Mode(models.TextChoices):
        INCLUDED = "incluse"
        ADDED = "ajoutee"

    code = models.CharField(max_length=40)
    name = models.CharField(max_length=120)
    kind = models.CharField(max_length=20, choices=Kind)
    mode = models.CharField(max_length=20, choices=Mode, default=Mode.ADDED)
    # Ordre d'application ; une taxe en cascade se calcule sur la base plus les taxes d'avant.
    sequence = models.PositiveSmallIntegerField(default=10)
    compound = models.BooleanField(default=False)
    # Familles de vente concernées (codes) ; vide = toutes.
    families = models.JSONField(default=list, blank=True)
    closed_on = models.DateField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["organisation", "id"], name="tax_org_id"),
            models.UniqueConstraint(fields=["organisation", "code"], name="tax_code"),
        ]

    def __str__(self):
        return self.code


class TaxEstablishment(TenantModel):
    """Établissements où la taxe s'applique ; aucune ligne = tous les établissements."""

    tax = models.ForeignKey(Tax, on_delete=models.PROTECT, related_name="establishments")
    establishment = models.ForeignKey(Establishment, on_delete=models.PROTECT, related_name="+")

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["tax", "establishment"], name="tax_establishment")
        ]

    def __str__(self):
        return f"{self.tax_id} : {self.establishment_id}"


class TaxRate(TenantModel):
    """Taux daté : un changement crée une ligne, l'ancienne reste (RG-TAX-01, RG-TAX-02)."""

    tax = models.ForeignKey(Tax, on_delete=models.PROTECT, related_name="rates")
    # Pourcentage (16 = 16 %) ou montant fixe par unité, dans la devise indiquée.
    value = models.DecimalField(max_digits=18, decimal_places=4)
    currency = models.CharField(max_length=3, blank=True)
    valid_from = models.DateField()
    valid_to = models.DateField(null=True, blank=True)

    class Meta:
        constraints = [
            models.CheckConstraint(condition=models.Q(value__gte=0), name="tax_rate_positive"),
            models.CheckConstraint(
                condition=models.Q(valid_to__isnull=True)
                | models.Q(valid_to__gt=models.F("valid_from")),
                name="tax_rate_period",
            ),
        ]

    def __str__(self):
        return f"{self.tax_id} {self.value}"


class TaxExemption(TenantModel):
    """Client exonéré d'une taxe (ou de toutes), avec motif et justificatif (RG-TAX-05)."""

    customer = models.ForeignKey(Customer, on_delete=models.PROTECT, related_name="exemptions")
    tax = models.ForeignKey(
        Tax, null=True, blank=True, on_delete=models.PROTECT, related_name="exemptions"
    )
    reason = models.CharField(max_length=200)
    reference = models.CharField(max_length=100, blank=True)
    valid_from = models.DateField()
    valid_to = models.DateField(null=True, blank=True)

    def __str__(self):
        return self.reason


# Factures (spécifications du Socle, section 5, lot L3).


class BillingGroup(TenantModel):
    """Note partagée entre payeurs : chaque part est une facture distincte (section 5.5)."""

    class Mode(models.TextChoices):
        LINES = "lignes"
        PERCENT = "pourcentage"

    establishment = models.ForeignKey(Establishment, on_delete=models.PROTECT, related_name="+")
    mode = models.CharField(max_length=20, choices=Mode)
    currency = models.CharField(max_length=3)
    # Total de la note d'origine : la somme des parts lui est égale au centime (RG-FAC-11).
    original_total = models.DecimalField(max_digits=18, decimal_places=4)
    # L'origine (séjour, addition) appartient au groupe : elle ne se facture qu'une fois.
    origin_type = models.CharField(max_length=40, blank=True)
    origin_id = models.CharField(max_length=64, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["organisation", "id"], name="billing_group_org_id")
        ]

    def __str__(self):
        return f"{self.mode} {self.original_total}"


class Invoice(TenantModel):
    """Facture (ou avoir, lot L5) : brouillon modifiable, puis émise, numérotée et figée."""

    class Kind(models.TextChoices):
        INVOICE = "facture"
        CREDIT_NOTE = "avoir"

    class Status(models.TextChoices):
        DRAFT = "brouillon"
        ISSUED = "emise"
        PARTIALLY_PAID = "partiellement_reglee"
        PAID = "soldee"
        CANCELLED = "annulee"

    class Certification(models.TextChoices):
        NOT_REQUIRED = "non_requise"
        PENDING = "en_attente"
        CERTIFIED = "certifiee"
        FAILED = "echec"

    class PdfStatus(models.TextChoices):
        NONE = "aucun"
        PENDING = "en_cours"
        READY = "pret"
        FAILED = "echec"

    kind = models.CharField(max_length=20, choices=Kind, default=Kind.INVOICE)
    status = models.CharField(max_length=30, choices=Status, default=Status.DRAFT)
    # Vides tant que la facture est un brouillon (RG-FAC-07).
    number = models.CharField(max_length=60, blank=True)
    number_value = models.PositiveBigIntegerField(null=True, blank=True)
    series_period = models.CharField(max_length=20, blank=True)
    legal_entity = models.ForeignKey("core.LegalEntity", on_delete=models.PROTECT, related_name="+")
    establishment = models.ForeignKey(Establishment, on_delete=models.PROTECT, related_name="+")
    customer = models.ForeignKey(Customer, on_delete=models.PROTECT, related_name="+")
    currency = models.CharField(max_length=3)
    # Taux vers la devise principale de l'établissement, copié à l'émission (section 4.2).
    main_currency = models.CharField(max_length=3, blank=True)
    exchange_rate = models.DecimalField(max_digits=24, decimal_places=10, null=True, blank=True)
    language = models.CharField(max_length=10, blank=True)
    issue_date = models.DateField(null=True, blank=True)
    due_date = models.DateField(null=True, blank=True)
    backdate_reason = models.CharField(max_length=200, blank=True)
    # Facture partagée : groupe et rang de la part (1, 2…).
    billing_group = models.ForeignKey(
        BillingGroup, null=True, blank=True, on_delete=models.PROTECT, related_name="parts"
    )
    part_number = models.PositiveSmallIntegerField(null=True, blank=True)
    # Motif obligatoire d'un avoir (section 5.6).
    reason = models.CharField(max_length=300, blank=True)
    # Objet d'origine (séjour, addition, devis) : facturé une seule fois (RG-FAC-12).
    origin_type = models.CharField(max_length=40, blank=True)
    origin_id = models.CharField(max_length=64, blank=True)
    # Papier déjà remis au client avant l'émission, par exemple un reçu provisoire hors ligne.
    receipt_reference = models.CharField(max_length=60, blank=True, default="", db_default="")
    # Charges déjà comptées en produits quand le module les a postées (folio) : la facture ne
    # fait que les solder. Une facture refaite après un avoir ne l'est plus.
    charges_posted = models.BooleanField(default=False, db_default=False)
    # Point de vente, pour regrouper les ventes de passage du jour.
    sales_point = models.CharField(max_length=100, blank=True, default="", db_default="")
    # Remise de fidélité : la réservation de points qu'elle consomme, et leur nombre (CRM, 8.4).
    loyalty_ref = models.CharField(max_length=36, blank=True, default="", db_default="")
    loyalty_points = models.PositiveIntegerField(default=0, db_default=0)
    original_invoice = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    total_ht = models.DecimalField(max_digits=20, decimal_places=4, default=0)
    total_tax = models.DecimalField(max_digits=20, decimal_places=4, default=0)
    total = models.DecimalField(max_digits=20, decimal_places=4, default=0)
    # Copie figée à l'émission : identité du client, mentions légales (S5, RG-CLI-05).
    customer_snapshot = models.JSONField(default=dict, blank=True)
    legal_snapshot = models.JSONField(default=dict, blank=True)
    template_version = models.PositiveIntegerField(null=True, blank=True)
    # Langue de ce modèle : le français sert quand l'hôtel n'en a pas publié d'anglais.
    template_language = models.CharField(max_length=10, blank=True, default="", db_default="")
    certification_status = models.CharField(
        max_length=20, choices=Certification, default=Certification.NOT_REQUIRED
    )
    certification_id = models.CharField(max_length=100, blank=True)
    pdf = models.ForeignKey(
        "core.StoredFile", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    pdf_status = models.CharField(max_length=20, choices=PdfStatus, default=PdfStatus.NONE)
    # Lignes calculées par le module d'origine (folio du PMS) : taxes figées, jamais recalculées
    # à l'émission (décision B4).
    precomputed = models.BooleanField(default=False, db_default=False)
    # Zone modifiable après émission (RG-FAC-06).
    internal_notes = models.TextField(blank=True)
    version = models.PositiveIntegerField(default=1)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["organisation", "id"], name="invoice_org_id"),
            models.UniqueConstraint(
                fields=["organisation", "establishment", "kind", "series_period", "number_value"],
                condition=models.Q(number_value__isnull=False),
                name="invoice_number",
            ),
            models.UniqueConstraint(
                fields=["organisation", "origin_type", "origin_id"],
                condition=~models.Q(origin_type="") & ~models.Q(status="annulee"),
                name="invoice_origin",
            ),
        ]
        indexes = [
            models.Index(fields=["organisation", "status", "-issue_date"], name="invoice_status"),
            models.Index(fields=["organisation", "customer"], name="invoice_customer"),
        ]

    def __str__(self):
        return self.number or f"brouillon {self.pk}"


class InvoiceLine(TenantModel):
    invoice = models.ForeignKey(Invoice, on_delete=models.PROTECT, related_name="lines")
    position = models.PositiveSmallIntegerField()
    # Ligne de la facture d'origine qu'une ligne d'avoir crédite.
    original_line = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.PROTECT, related_name="credits"
    )
    label = models.CharField(max_length=200)
    quantity = models.DecimalField(max_digits=18, decimal_places=4)
    unit = models.CharField(max_length=20, blank=True)
    unit_price = models.DecimalField(max_digits=18, decimal_places=4)
    discount_percent = models.DecimalField(max_digits=7, decimal_places=4, default=0)
    discount_amount = models.DecimalField(max_digits=18, decimal_places=4, default=0)
    # Ce que la fidélité a pris sur la ligne, taxes comprises : un avoir en rend les points.
    loyalty_amount = models.DecimalField(max_digits=18, decimal_places=4, default=0, db_default=0)
    family = models.CharField(max_length=40, blank=True)
    total_ht = models.DecimalField(max_digits=20, decimal_places=4, default=0)
    total_tax = models.DecimalField(max_digits=20, decimal_places=4, default=0)
    total = models.DecimalField(max_digits=20, decimal_places=4, default=0)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["organisation", "id"], name="invoice_line_org_id")
        ]

    def __str__(self):
        return self.label


class InvoiceLineTax(TenantModel):
    """Taxe d'une ligne, avec le taux copié : un changement de taux ne la touche pas."""

    line = models.ForeignKey(InvoiceLine, on_delete=models.PROTECT, related_name="taxes")
    tax_code = models.CharField(max_length=40)
    tax_name = models.CharField(max_length=120)
    kind = models.CharField(max_length=20)
    mode = models.CharField(max_length=20)
    rate = models.DecimalField(max_digits=18, decimal_places=4)
    amount = models.DecimalField(max_digits=20, decimal_places=4)

    def __str__(self):
        return self.tax_code


class DocumentTemplate(TenantModel):
    """Mise en page d'une pièce, par entité juridique, type et langue ; chaque version reste."""

    legal_entity = models.ForeignKey("core.LegalEntity", on_delete=models.PROTECT, related_name="+")
    doc_type = models.CharField(max_length=30, default="facture")
    language = models.CharField(max_length=10, default="fr")
    version = models.PositiveIntegerField()
    # En-tête, pied de page, coordonnées bancaires, remerciements, conditions, couleur.
    content = models.JSONField(default=dict)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["organisation", "legal_entity", "doc_type", "language", "version"],
                name="document_template_version",
            )
        ]

    def __str__(self):
        return f"{self.doc_type} v{self.version}"


class ApprovalRequest(TenantModel):
    """Accord d'un responsable : qui demande n'approuve jamais (décision A4)."""

    class Status(models.TextChoices):
        PENDING = "en_attente"
        APPROVED = "approuvee"
        REFUSED = "refusee"

    kind = models.CharField(max_length=40)
    object_id = models.UUIDField()
    requested_by = models.ForeignKey("core.User", on_delete=models.PROTECT, related_name="+")
    # Remise la plus élevée demandée, en pourcentage du montant de ligne.
    value = models.DecimalField(max_digits=18, decimal_places=4)
    reason = models.CharField(max_length=300, blank=True)
    status = models.CharField(max_length=20, choices=Status, default=Status.PENDING)
    decided_by = models.ForeignKey(
        "core.User", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    decided_at = models.DateTimeField(null=True, blank=True)
    note = models.CharField(max_length=300, blank=True)
    # Ce qu'il faut pour exécuter l'action une fois accordée (remboursement : clé, référence).
    details = models.JSONField(default=dict, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["organisation", "id"], name="approval_request_org_id")
        ]

    def __str__(self):
        return f"{self.kind} {self.status}"


class PaymentMethod(TenantModel):
    """Moyen de paiement d'un établissement, dans une devise (spécifications du Socle, 6.1)."""

    class Kind(models.TextChoices):
        CASH = "especes"
        CARD = "carte"
        TRANSFER = "virement"
        CHEQUE = "cheque"
        MOBILE_MONEY = "mobile_money"
        GIFT_CARD = "bon_cadeau"

    establishment = models.ForeignKey(Establishment, on_delete=models.PROTECT, related_name="+")
    code = models.CharField(max_length=30)
    name = models.CharField(max_length=100)
    kind = models.CharField(max_length=20, choices=Kind)
    currency = models.CharField(max_length=3)
    accounting_account = models.CharField(max_length=30, blank=True)
    # Saisi puis validé après vérification (chèque, virement), sinon validé d'emblée.
    needs_validation = models.BooleanField(default=False)
    comment_required = models.BooleanField(default=False)
    max_amount = models.DecimalField(max_digits=18, decimal_places=4, null=True, blank=True)
    active = models.BooleanField(default=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["organisation", "id"], name="payment_method_org_id"),
            models.UniqueConstraint(
                fields=["organisation", "establishment", "code"], name="payment_method_code"
            ),
        ]

    def __str__(self):
        return self.code


class Payment(TenantModel):
    """Entrée d'argent ; ne se supprime ni ne se modifie, seules des lignes s'ajoutent."""

    class Status(models.TextChoices):
        RECORDED = "saisi"
        VALIDATED = "valide"
        PARTIALLY_ALLOCATED = "partiellement_affecte"
        ALLOCATED = "affecte"
        REVERSED = "contrepasse"
        REFUNDED = "rembourse"

    number = models.CharField(max_length=40)
    establishment = models.ForeignKey(Establishment, on_delete=models.PROTECT, related_name="+")
    customer = models.ForeignKey(Customer, on_delete=models.PROTECT, related_name="payments")
    method = models.ForeignKey(PaymentMethod, on_delete=models.PROTECT, related_name="+")
    amount = models.DecimalField(max_digits=18, decimal_places=4)
    # Pourboire reçu en plus, dans la même devise : ni vente, ni taxe, ni crédit du client.
    tip = models.DecimalField(max_digits=18, decimal_places=4, default=0)
    currency = models.CharField(max_length=3)
    # Contre-valeur en devise principale de l'établissement au moment de l'encaissement.
    main_currency = models.CharField(max_length=3)
    exchange_rate = models.DecimalField(max_digits=20, decimal_places=10)
    status = models.CharField(max_length=30, choices=Status)
    received_at = models.DateTimeField()
    value_date = models.DateField(null=True, blank=True)
    # Numéro de chèque, référence de virement, transaction mobile, référence du terminal.
    reference = models.CharField(max_length=100, blank=True)
    details = models.JSONField(default=dict, blank=True)  # Banque, opérateur, 4 derniers chiffres.
    comment = models.CharField(max_length=300, blank=True)
    # Acompte : réservation, devis… qui l'a motivé (section 6.3).
    origin_type = models.CharField(max_length=40, blank=True)
    origin_id = models.CharField(max_length=64, blank=True)
    idempotency_key = models.CharField(max_length=100)
    validated_at = models.DateTimeField(null=True, blank=True)
    validated_by = models.ForeignKey(
        "core.User", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    # Session de caisse du caissier au moment de l'encaissement (section 7).
    cash_session = models.ForeignKey(
        "CashSession", null=True, blank=True, on_delete=models.PROTECT, related_name="payments"
    )
    receipt = models.ForeignKey(
        "core.StoredFile", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )

    @property
    def collected(self):
        """Ce qui est vraiment entré : le tiroir et la banque voient aussi le pourboire."""
        return self.amount + self.tip

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["organisation", "id"], name="payment_org_id"),
            models.UniqueConstraint(
                fields=["organisation", "idempotency_key"], name="payment_idempotency"
            ),
            models.CheckConstraint(
                condition=models.Q(amount__gt=0), name="payment_amount_positive"
            ),
            models.CheckConstraint(condition=models.Q(tip__gte=0), name="payment_tip_positive"),
        ]
        indexes = [models.Index(fields=["organisation", "customer"], name="payment_customer")]

    def __str__(self):
        return self.number


class PaymentOperation(TenantModel):
    """Contrepassation ou remboursement : une ligne qui s'ajoute, jamais modifiée (12.2)."""

    class Kind(models.TextChoices):
        REVERSAL = "contrepassation"
        REFUND = "remboursement"

    payment = models.ForeignKey(Payment, on_delete=models.PROTECT, related_name="operations")
    kind = models.CharField(max_length=20, choices=Kind)
    amount = models.DecimalField(max_digits=18, decimal_places=4)
    reason = models.CharField(max_length=300)
    reference = models.CharField(max_length=100, blank=True)
    approval = models.ForeignKey(
        ApprovalRequest, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    idempotency_key = models.CharField(max_length=100)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["organisation", "id"], name="payment_operation_org_id"),
            models.UniqueConstraint(
                fields=["organisation", "idempotency_key"], name="payment_operation_idempotency"
            ),
            models.CheckConstraint(
                condition=models.Q(amount__gt=0), name="payment_operation_positive"
            ),
        ]

    def __str__(self):
        return f"{self.kind} {self.amount}"


class PaymentAllocation(TenantModel):
    """Part d'un encaissement imputée à une facture (décision S6) ; jamais modifiée.

    Une ligne négative libère tout ou partie d'une affectation (`release_of`) : avoir sur une
    facture déjà payée, ou contrepassation de l'encaissement. On ajoute, on ne corrige pas.
    """

    payment = models.ForeignKey(Payment, on_delete=models.PROTECT, related_name="allocations")
    invoice = models.ForeignKey(Invoice, on_delete=models.PROTECT, related_name="allocations")
    # Dans la devise de l'encaissement, puis dans celle de la facture, au taux appliqué.
    amount = models.DecimalField(max_digits=18, decimal_places=4)
    invoice_amount = models.DecimalField(max_digits=18, decimal_places=4)
    rate = models.DecimalField(max_digits=20, decimal_places=10)
    release_of = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.PROTECT, related_name="releases"
    )
    credit_note = models.ForeignKey(
        Invoice, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    operation = models.ForeignKey(
        PaymentOperation, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["organisation", "id"], name="payment_allocation_org_id"
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(amount__gt=0, invoice_amount__gt=0, release_of__isnull=True)
                    | models.Q(amount__lt=0, invoice_amount__lt=0, release_of__isnull=False)
                ),
                name="payment_allocation_sign",
            ),
        ]

    def __str__(self):
        return f"{self.payment_id} → {self.invoice_id}"


class CashRegister(TenantModel):
    """Caisse : poste ou tiroir d'un établissement, avec ses devises (section 7.1)."""

    establishment = models.ForeignKey(Establishment, on_delete=models.PROTECT, related_name="+")
    code = models.CharField(max_length=30)
    name = models.CharField(max_length=100)
    currency = models.CharField(max_length=3)  # Devise principale du tiroir.
    currencies = models.JSONField(default=list)  # Devises acceptées, la principale comprise.
    active = models.BooleanField(default=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["organisation", "id"], name="cash_register_org_id"),
            models.UniqueConstraint(
                fields=["organisation", "establishment", "code"], name="cash_register_code"
            ),
        ]

    def __str__(self):
        return self.code


class CashSession(TenantModel):
    """Période de travail d'un caissier sur une caisse, du fonds au comptage (section 7.2)."""

    class Status(models.TextChoices):
        OPEN = "ouverte"
        CLOSING = "en_cloture"
        CLOSED = "fermee"
        VALIDATED = "validee"

    establishment = models.ForeignKey(Establishment, on_delete=models.PROTECT, related_name="+")
    register = models.ForeignKey(CashRegister, on_delete=models.PROTECT, related_name="sessions")
    opened_by = models.ForeignKey("core.User", on_delete=models.PROTECT, related_name="+")
    status = models.CharField(max_length=20, choices=Status, default=Status.OPEN)
    opened_at = models.DateTimeField()
    closing_at = models.DateTimeField(null=True, blank=True)
    closed_at = models.DateTimeField(null=True, blank=True)
    # Passation : la session précédente dont le comptage sert de fonds de départ.
    previous = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    discrepancy_reason = models.CharField(max_length=300, blank=True)
    forced_by = models.ForeignKey(
        "core.User", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    validated_by = models.ForeignKey(
        "core.User", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    validated_at = models.DateTimeField(null=True, blank=True)
    validation_note = models.CharField(max_length=300, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["organisation", "id"], name="cash_session_org_id"),
            # RG-CAI-01 : une seule session en cours par caisse.
            models.UniqueConstraint(
                fields=["organisation", "register"],
                condition=models.Q(status__in=["ouverte", "en_cloture"]),
                name="cash_session_one_per_register",
            ),
            # RG-CAI-02 : un caissier, une session ouverte par établissement.
            models.UniqueConstraint(
                fields=["organisation", "establishment", "opened_by"],
                condition=models.Q(status="ouverte"),
                name="cash_session_one_per_cashier",
            ),
        ]

    def __str__(self):
        return f"{self.register_id} {self.status}"


class CashCount(TenantModel):
    """Par devise : fonds de départ, attendu, compté et écart (section 7.3)."""

    session = models.ForeignKey(CashSession, on_delete=models.PROTECT, related_name="counts")
    currency = models.CharField(max_length=3)
    opening_float = models.DecimalField(max_digits=18, decimal_places=4)
    expected = models.DecimalField(max_digits=18, decimal_places=4, null=True, blank=True)
    counted = models.DecimalField(max_digits=18, decimal_places=4, null=True, blank=True)
    difference = models.DecimalField(max_digits=18, decimal_places=4, null=True, blank=True)
    # Détail facultatif du compté : [{"face": "50", "quantity": 3}], plus grande coupure d'abord.
    denominations = models.JSONField(default=list, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["organisation", "session", "currency"], name="cash_count_currency"
            ),
            models.CheckConstraint(
                condition=models.Q(opening_float__gte=0)
                & (models.Q(counted__isnull=True) | models.Q(counted__gte=0)),
                name="cash_count_not_negative",
            ),
        ]

    def __str__(self):
        return f"{self.session_id} {self.currency}"


class CashMovement(TenantModel):
    """Entrée (positive) ou sortie (négative) du tiroir ; jamais modifié (RG-CAI-05)."""

    class Kind(models.TextChoices):
        PAYMENT = "encaissement"
        CHANGE = "rendu"
        REFUND = "remboursement"
        REVERSAL = "contrepassation"
        DEPOSIT = "depot"
        WITHDRAWAL = "retrait"
        EXPENSE = "depense"

    session = models.ForeignKey(CashSession, on_delete=models.PROTECT, related_name="movements")
    kind = models.CharField(max_length=20, choices=Kind)
    amount = models.DecimalField(max_digits=18, decimal_places=4)
    currency = models.CharField(max_length=3)
    reason = models.CharField(max_length=300, blank=True)
    # Justificatif d'un retrait ou d'une dépense (RG-CAI-08).
    reference = models.CharField(max_length=100, blank=True)
    payment = models.ForeignKey(
        Payment, null=True, blank=True, on_delete=models.PROTECT, related_name="cash_movements"
    )
    idempotency_key = models.CharField(max_length=100, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["organisation", "idempotency_key"],
                condition=~models.Q(idempotency_key=""),
                name="cash_movement_idempotency",
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(kind__in=["encaissement", "depot"], amount__gt=0)
                    | models.Q(
                        kind__in=["rendu", "remboursement", "retrait", "depense"], amount__lt=0
                    )
                    | (models.Q(kind="contrepassation") & ~models.Q(amount=0))
                ),
                name="cash_movement_sign",
            ),
        ]

    def __str__(self):
        return f"{self.kind} {self.amount} {self.currency}"


class GiftCard(TenantModel):
    """Bon cadeau : sa vente crée un passif, son usage est un moyen de paiement (6.6)."""

    code = models.CharField(max_length=20)
    establishment = models.ForeignKey(Establishment, on_delete=models.PROTECT, related_name="+")
    customer = models.ForeignKey(
        Customer, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    amount = models.DecimalField(max_digits=18, decimal_places=4)
    currency = models.CharField(max_length=3)
    valid_until = models.DateField()
    sale_payment = models.ForeignKey(Payment, on_delete=models.PROTECT, related_name="+")
    cancelled_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["organisation", "id"], name="gift_card_org_id"),
            models.UniqueConstraint(fields=["organisation", "code"], name="gift_card_code"),
            models.CheckConstraint(condition=models.Q(amount__gt=0), name="gift_card_positive"),
        ]

    def __str__(self):
        return self.code


class GiftCardUse(TenantModel):
    """Part d'un bon utilisée par un encaissement ; le solde se recalcule, rien ne s'efface."""

    card = models.ForeignKey(GiftCard, on_delete=models.PROTECT, related_name="uses")
    payment = models.ForeignKey(Payment, on_delete=models.PROTECT, related_name="gift_uses")
    amount = models.DecimalField(max_digits=18, decimal_places=4)

    class Meta:
        constraints = [
            models.CheckConstraint(condition=models.Q(amount__gt=0), name="gift_card_use_positive")
        ]

    def __str__(self):
        return f"{self.card_id} {self.amount}"


class BankStatement(TenantModel):
    """Relevé importé (banque, opérateur mobile money) pour un moyen de paiement (6.5)."""

    establishment = models.ForeignKey(Establishment, on_delete=models.PROTECT, related_name="+")
    method = models.ForeignKey(PaymentMethod, on_delete=models.PROTECT, related_name="+")
    name = models.CharField(max_length=200)  # Nom du fichier ou référence du relevé.
    currency = models.CharField(max_length=3)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["organisation", "id"], name="bank_statement_org_id")
        ]

    def __str__(self):
        return self.name


class StatementLine(TenantModel):
    """Ligne de relevé ; pointée contre un encaissement, avec l'écart éventuel (EF-SOC-11)."""

    class Status(models.TextChoices):
        OPEN = "non_pointe"
        MATCHED = "pointe"
        GAP = "ecart"

    statement = models.ForeignKey(BankStatement, on_delete=models.PROTECT, related_name="lines")
    position = models.PositiveIntegerField()
    date = models.DateField()
    amount = models.DecimalField(max_digits=18, decimal_places=4)
    reference = models.CharField(max_length=200, blank=True)
    label = models.CharField(max_length=300, blank=True)
    status = models.CharField(max_length=20, choices=Status, default=Status.OPEN)
    payment = models.ForeignKey(
        Payment, null=True, blank=True, on_delete=models.PROTECT, related_name="statement_lines"
    )
    # Relevé moins encaissement, quand ils diffèrent.
    difference = models.DecimalField(max_digits=18, decimal_places=4, null=True, blank=True)
    matched_by = models.ForeignKey(
        "core.User", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    matched_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            # Un encaissement n'est pointé qu'une fois.
            models.UniqueConstraint(
                fields=["organisation", "payment"],
                condition=models.Q(payment__isnull=False),
                name="statement_line_payment_once",
            )
        ]

    def __str__(self):
        return f"{self.date} {self.amount}"


# Relances (compte client, EF-SOC-14 ; PMS 9.2).


class Reminder(TenantModel):
    """Relance d'un client pour ses factures échues : préparée par le logiciel, envoyée par une
    personne. La lettre et la liste des factures sont figées."""

    class Status(models.TextChoices):
        PENDING = "en_attente"
        SENT = "envoye"
        FAILED = "echec"
        HANDED = "remise"  # Remise autrement : courrier, téléphone, en main propre.

    establishment = models.ForeignKey(Establishment, on_delete=models.PROTECT, related_name="+")
    customer = models.ForeignKey(Customer, on_delete=models.PROTECT, related_name="+")
    level = models.PositiveSmallIntegerField()
    day = models.DateField()
    content = models.JSONField()
    document = models.ForeignKey("core.StoredFile", on_delete=models.PROTECT, related_name="+")
    email = models.EmailField(blank=True)
    note = models.CharField(max_length=200, blank=True)
    status = models.CharField(max_length=20, choices=Status)
    attempts = models.PositiveSmallIntegerField(default=0)
    next_attempt_at = models.DateTimeField(null=True, blank=True)
    sent_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["organisation", "id"], name="reminder_org_id")
        ]
        indexes = [
            models.Index(fields=["organisation", "customer", "-day"], name="reminder_customer")
        ]

    def __str__(self):
        return f"{self.customer_id} {self.day}"


class StatementSending(TenantModel):
    """Relevé de compte envoyé par e-mail : le document reçu et le suivi de l'envoi."""

    class Status(models.TextChoices):
        PENDING = "en_attente"
        SENT = "envoye"
        FAILED = "echec"

    establishment = models.ForeignKey(Establishment, on_delete=models.PROTECT, related_name="+")
    customer = models.ForeignKey(Customer, on_delete=models.PROTECT, related_name="+")
    day = models.DateField()
    start = models.DateField(null=True, blank=True)
    end = models.DateField()
    language = models.CharField(max_length=5)
    message = models.CharField(max_length=1000, blank=True)
    content = models.JSONField()
    document = models.ForeignKey("core.StoredFile", on_delete=models.PROTECT, related_name="+")
    email = models.EmailField()
    status = models.CharField(max_length=20, choices=Status)
    attempts = models.PositiveSmallIntegerField(default=0)
    next_attempt_at = models.DateTimeField(null=True, blank=True)
    sent_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["organisation", "id"], name="statement_sending_org_id")
        ]
        indexes = [
            models.Index(
                fields=["organisation", "customer", "-day"], name="statement_sending_customer"
            )
        ]

    def __str__(self):
        return f"{self.customer_id} {self.day}"


class ReminderLine(TenantModel):
    """Facture citée dans une relance, avec ce qui restait dû ce jour-là."""

    reminder = models.ForeignKey(Reminder, on_delete=models.PROTECT, related_name="lines")
    invoice = models.ForeignKey(Invoice, on_delete=models.PROTECT, related_name="reminders")
    balance = models.DecimalField(max_digits=20, decimal_places=4)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["organisation", "reminder", "invoice"], name="reminder_line_once"
            )
        ]

    def __str__(self):
        return f"{self.reminder_id} {self.invoice_id}"


class ReminderPause(TenantModel):
    """Facture contestée ou en discussion : elle n'est plus relancée jusqu'à la reprise."""

    invoice = models.ForeignKey(Invoice, on_delete=models.PROTECT, related_name="pauses")
    reason = models.CharField(max_length=200)
    active = models.BooleanField(default=True)
    ended_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["organisation", "invoice"],
                condition=models.Q(active=True),
                name="reminder_pause_active",
            )
        ]

    def __str__(self):
        return self.reason[:40]
