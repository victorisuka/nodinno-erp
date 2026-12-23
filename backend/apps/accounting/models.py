"""Tables de la comptabilité (spécifications, section 17) : dossier, plan, journaux, exercices,
services, tiers et écritures."""

from django.db import models
from django.db.models import F, Q

from apps.core.models import Establishment, LegalEntity, StoredFile, TenantModel, User


def org_id(name):
    """Unicité (organisation, id) : elle porte les clés étrangères composées (A7)."""
    return models.UniqueConstraint(fields=["organisation", "id"], name=f"accounting_{name}_org_id")


class Ledger(TenantModel):
    """Dossier comptable : un par entité juridique (décision C1)."""

    class Framework(models.TextChoices):
        OHADA = "ohada"

    class Status(models.TextChoices):
        PREPARING = "preparation"
        ACTIVE = "actif"

    legal_entity = models.ForeignKey(LegalEntity, on_delete=models.PROTECT, related_name="+")
    framework = models.CharField(max_length=20, choices=Framework, default=Framework.OHADA)
    # Monnaie légale : celle de l'entité, figée quand le dossier devient actif (RG-FIS-04).
    currency = models.CharField(max_length=3, blank=True)
    status = models.CharField(max_length=20, choices=Status, default=Status.PREPARING)
    activated_at = models.DateTimeField(null=True, blank=True)
    activated_by = models.ForeignKey(
        User, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    # Dernier numéro provisoire donné à une écriture en brouillard.
    last_draft = models.PositiveIntegerField(default=0)
    version = models.PositiveIntegerField(default=1)

    class Meta:
        constraints = [
            org_id("ledger"),
            models.UniqueConstraint(
                fields=["organisation", "legal_entity"], name="accounting_ledger_entity"
            ),
            models.CheckConstraint(
                condition=Q(status="preparation", activated_at__isnull=True)
                | (Q(status="actif", activated_at__isnull=False) & ~Q(currency="")),
                name="accounting_ledger_activation",
            ),
        ]

    def __str__(self):
        return f"{self.legal_entity_id} ({self.status})"


class Account(TenantModel):
    """Compte du plan (EF-ACC-01). Le numéro ne change jamais ; un compte s'archive."""

    class Nature(models.TextChoices):
        BALANCE = "bilan"
        EXPENSE = "charge"
        INCOME = "produit"

    class Status(models.TextChoices):
        ACTIVE = "actif"
        CLOSED = "ferme"  # Garde ses mouvements, n'en reçoit plus.
        ARCHIVED = "archive"

    class Axis(models.TextChoices):
        """Axes exigés en plus du service, toujours exigé en classes 6 et 7 (décision C11)."""

        EVENT = "evenement"
        ASSET = "immobilisation"

    ledger = models.ForeignKey(Ledger, on_delete=models.PROTECT, related_name="accounts")
    number = models.CharField(max_length=12)
    label = models.CharField(max_length=200)
    is_standard = models.BooleanField(default=False)
    # Compte le plus long dont ce numéro prolonge le numéro ; vide : à la racine de sa classe.
    parent = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.PROTECT, related_name="children"
    )
    nature = models.CharField(max_length=20, choices=Nature)
    is_control = models.BooleanField(default=False)  # Collectif : un tiers sur chaque ligne.
    is_matchable = models.BooleanField(default=False)
    is_reconcilable = models.BooleanField(default=False)
    # Mouvementé par les écritures automatiques : fermé à la saisie manuelle (RG-ECR-06).
    is_reserved = models.BooleanField(default=False)
    currency = models.CharField(max_length=3, blank=True)  # Vide : toutes.
    required_axes = models.JSONField(default=list, blank=True)
    status = models.CharField(max_length=20, choices=Status, default=Status.ACTIVE)
    version = models.PositiveIntegerField(default=1)

    class Meta:
        constraints = [
            org_id("account"),
            models.UniqueConstraint(
                fields=["organisation", "ledger", "number"], name="accounting_account_number"
            ),
            models.CheckConstraint(
                condition=Q(number__regex=r"^[1-8][0-9]{1,11}$"), name="accounting_account_digits"
            ),
        ]

    def __str__(self):
        return f"{self.number} {self.label}"


class Journal(TenantModel):
    """Suite d'écritures de même nature (EF-ACC-02)."""

    class Type(models.TextChoices):
        SALES = "ventes"
        PURCHASES = "achats"
        BANK = "banque"
        CASH = "caisse"
        MOBILE = "monnaie_electronique"
        STOCK = "stocks"
        PAYROLL = "paie"
        ASSETS = "immobilisations"
        GENERAL = "operations_diverses"
        OPENING = "a_nouveaux"

    class Status(models.TextChoices):
        ACTIVE = "actif"
        ARCHIVED = "archive"

    TREASURY = (Type.BANK, Type.CASH, Type.MOBILE)

    ledger = models.ForeignKey(Ledger, on_delete=models.PROTECT, related_name="journals")
    code = models.CharField(max_length=6)
    label = models.CharField(max_length=100)
    type = models.CharField(max_length=30, choices=Type)
    # Banque, caisse ou opérateur : le compte de trésorerie du journal.
    account = models.ForeignKey(
        Account, null=True, blank=True, on_delete=models.PROTECT, related_name="journals"
    )
    # Une écriture reçue d'un module est validée sans relecture (18.2 : non par défaut).
    auto_validate = models.BooleanField(default=False)
    status = models.CharField(max_length=20, choices=Status, default=Status.ACTIVE)
    version = models.PositiveIntegerField(default=1)

    class Meta:
        constraints = [
            org_id("journal"),
            models.UniqueConstraint(
                fields=["organisation", "ledger", "code"], name="accounting_journal_code"
            ),
            models.UniqueConstraint(
                fields=["organisation", "account"],
                condition=Q(status="actif", account__isnull=False),
                name="accounting_journal_account",
            ),
            models.CheckConstraint(
                condition=Q(
                    type__in=["banque", "caisse", "monnaie_electronique"], account__isnull=False
                )
                | (
                    ~Q(type__in=["banque", "caisse", "monnaie_electronique"])
                    & Q(account__isnull=True)
                ),
                name="accounting_journal_treasury",
            ),
        ]

    def __str__(self):
        return self.code


class FiscalYear(TenantModel):
    """Exercice : du 1er janvier au 31 décembre, sauf le premier d'une société (section 5.1)."""

    class Status(models.TextChoices):
        OPEN = "ouvert"
        CLOSED = "cloture"

    ledger = models.ForeignKey(Ledger, on_delete=models.PROTECT, related_name="years")
    starts_on = models.DateField()
    ends_on = models.DateField()
    # Premier jour tenu dans Nodinno : les mois d'avant restent dans l'ancienne comptabilité.
    kept_from = models.DateField()
    status = models.CharField(max_length=20, choices=Status, default=Status.OPEN)

    class Meta:
        constraints = [
            org_id("year"),
            models.UniqueConstraint(
                fields=["organisation", "ledger", "starts_on"], name="accounting_year_start"
            ),
            models.CheckConstraint(
                condition=Q(kept_from__gte=F("starts_on")) & Q(ends_on__gt=F("kept_from")),
                name="accounting_year_dates",
            ),
        ]

    def __str__(self):
        return f"{self.starts_on} – {self.ends_on}"


class Period(TenantModel):
    """Mois d'un exercice, ou sa période d'inventaire (section 5.2)."""

    class Kind(models.TextChoices):
        MONTH = "mois"
        INVENTORY = "inventaire"

    class Status(models.TextChoices):
        COMING = "a_venir"
        OPEN = "ouverte"
        CLOSED = "fermee"
        SEALED = "cloturee"

    year = models.ForeignKey(FiscalYear, on_delete=models.PROTECT, related_name="periods")
    number = models.PositiveSmallIntegerField()  # Rang dans l'exercice ; l'inventaire est dernier.
    kind = models.CharField(max_length=20, choices=Kind, default=Kind.MONTH)
    starts_on = models.DateField()
    ends_on = models.DateField()
    status = models.CharField(max_length=20, choices=Status, default=Status.COMING)
    closed_at = models.DateTimeField(null=True, blank=True)
    closed_by = models.ForeignKey(
        User, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    # {code du contrôle: motif} : chaque avertissement accepté à la fermeture (14.3).
    justifications = models.JSONField(default=dict, blank=True)
    # Un mois précédent a été rouvert depuis : à contrôler de nouveau (RG-PRD-03).
    needs_review = models.BooleanField(default=False)
    # Réouverture demandée par une personne, accordée par une autre (18.5, double regard).
    reopen_reason = models.CharField(max_length=300, blank=True)
    reopen_requested_at = models.DateTimeField(null=True, blank=True)
    reopen_requested_by = models.ForeignKey(
        User, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    version = models.PositiveIntegerField(default=1)

    class Meta:
        ordering = ["starts_on", "number"]
        constraints = [
            org_id("period"),
            models.UniqueConstraint(
                fields=["organisation", "year", "number"], name="accounting_period_number"
            ),
            models.CheckConstraint(
                condition=Q(status__in=["a_venir", "ouverte"], closed_at__isnull=True)
                | Q(status__in=["fermee", "cloturee"], closed_at__isnull=False),
                name="accounting_period_closing",
            ),
            models.CheckConstraint(
                condition=Q(reopen_requested_at__isnull=True)
                | (Q(status="fermee") & Q(reopen_requested_by__isnull=False)),
                name="accounting_period_reopening",
            ),
        ]

    def __str__(self):
        return f"{self.starts_on:%Y-%m} ({self.kind})"


class Department(TenantModel):
    """Service de la société (axe analytique, 11.1), exigé en classes 6 et 7 (décision C11)."""

    class Status(models.TextChoices):
        ACTIVE = "actif"
        ARCHIVED = "archive"

    ledger = models.ForeignKey(Ledger, on_delete=models.PROTECT, related_name="departments")
    code = models.CharField(max_length=10)
    label = models.CharField(max_length=100)
    status = models.CharField(max_length=20, choices=Status, default=Status.ACTIVE)
    version = models.PositiveIntegerField(default=1)

    class Meta:
        constraints = [
            org_id("department"),
            models.UniqueConstraint(
                fields=["organisation", "ledger", "code"], name="accounting_department_code"
            ),
        ]

    def __str__(self):
        return f"{self.code} {self.label}"


class ThirdParty(TenantModel):
    """Auxiliaire : un tiers rattaché à un compte collectif (décision C10, section 8.1)."""

    class Kind(models.TextChoices):
        CUSTOMER = "client"
        SUPPLIER = "fournisseur"
        EMPLOYEE = "salarie"
        PUBLIC = "etat"
        OTHER = "autre"

    class Status(models.TextChoices):
        ACTIVE = "actif"
        ARCHIVED = "archive"

    ledger = models.ForeignKey(Ledger, on_delete=models.PROTECT, related_name="third_parties")
    kind = models.CharField(max_length=20, choices=Kind)
    account = models.ForeignKey(Account, on_delete=models.PROTECT, related_name="third_parties")
    code = models.CharField(max_length=20)
    name = models.CharField(max_length=200)
    status = models.CharField(max_length=20, choices=Status, default=Status.ACTIVE)
    version = models.PositiveIntegerField(default=1)

    class Meta:
        constraints = [
            org_id("third_party"),
            models.UniqueConstraint(
                fields=["organisation", "ledger", "account", "code"],
                name="accounting_third_party_code",
            ),
        ]

    def __str__(self):
        return f"{self.code} {self.name}"


class Entry(TenantModel):
    """Écriture (section 6). Équilibrée dès le brouillard, immuable une fois validée : la base
    le garantit aussi (migration 0004)."""

    class Status(models.TextChoices):
        DRAFT = "brouillard"
        SUBMITTED = "a_approuver"
        VALIDATED = "validee"
        CORRECTED = "corrigee"  # Validée, puis neutralisée par une écriture en négatif.

    class Origin(models.TextChoices):
        MANUAL = "manuelle"
        NEGATIVE = "negatif"  # L'originale, montants négatifs (décision C6).
        EXACT = "exacte"  # Remplace l'originale corrigée.
        REVERSAL = "extourne"  # Renverse l'originale au premier jour de la période suivante.

    BOOKED = (Status.VALIDATED, Status.CORRECTED)
    DRAFTS = (Status.DRAFT, Status.SUBMITTED)

    ledger = models.ForeignKey(Ledger, on_delete=models.PROTECT, related_name="entries")
    journal = models.ForeignKey(Journal, on_delete=models.PROTECT, related_name="entries")
    year = models.ForeignKey(FiscalYear, on_delete=models.PROTECT, related_name="entries")
    period = models.ForeignKey(Period, on_delete=models.PROTECT, related_name="entries")
    provisional_number = models.PositiveIntegerField()
    # Continu par journal et par exercice, donné à la validation (RG-ECR-04).
    number = models.PositiveIntegerField(null=True, blank=True)
    entry_date = models.DateField()
    document_date = models.DateField()
    document_number = models.CharField(max_length=60, blank=True)
    label = models.CharField(max_length=200)
    origin = models.CharField(max_length=20, choices=Origin, default=Origin.MANUAL)
    status = models.CharField(max_length=20, choices=Status, default=Status.DRAFT)
    # Écriture corrigée ou renversée par celle-ci.
    source = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.PROTECT, related_name="linked"
    )
    # Total des débits, en monnaie légale.
    total = models.DecimalField(max_digits=20, decimal_places=4)
    reverses_on = models.DateField(null=True, blank=True)
    # Motif d'une correction ; puis, à part, celui d'un renvoi au brouillard.
    reason = models.CharField(max_length=300, blank=True)
    reason_back = models.CharField(max_length=300, blank=True)
    # Dernière personne qui a changé le contenu : comme l'auteur, elle ne valide pas au-dessus
    # du seuil (RG-ECR-07).
    edited_by = models.ForeignKey(
        User, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    validated_at = models.DateTimeField(null=True, blank=True)
    validated_by = models.ForeignKey(
        User, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    previous_hash = models.CharField(max_length=64, blank=True)
    hash = models.CharField(max_length=64, blank=True)
    version = models.PositiveIntegerField(default=1)

    class Meta:
        verbose_name_plural = "entries"
        indexes = [
            models.Index(fields=["organisation", "ledger", "entry_date"], name="acc_entry_date"),
            models.Index(fields=["organisation", "period", "status"], name="acc_entry_period"),
        ]
        constraints = [
            org_id("entry"),
            models.UniqueConstraint(
                fields=["organisation", "ledger", "provisional_number"],
                name="accounting_entry_provisional",
            ),
            models.UniqueConstraint(
                fields=["organisation", "journal", "year", "number"],
                name="accounting_entry_number",
            ),
            # RG-ECR-08 : une seule correction, un seul renversement par écriture.
            models.UniqueConstraint(
                fields=["organisation", "source", "origin"], name="accounting_entry_once"
            ),
            models.CheckConstraint(
                condition=Q(
                    status__in=["brouillard", "a_approuver"],
                    number__isnull=True,
                    validated_at__isnull=True,
                    hash="",
                )
                | (
                    Q(
                        status__in=["validee", "corrigee"],
                        number__isnull=False,
                        validated_at__isnull=False,
                    )
                    & ~Q(hash="")
                ),
                name="accounting_entry_validation",
            ),
            models.CheckConstraint(
                condition=Q(origin="manuelle", source__isnull=True)
                | (~Q(origin="manuelle") & Q(source__isnull=False)),
                name="accounting_entry_source",
            ),
        ]

    def __str__(self):
        return f"{self.journal_id} {self.number or self.provisional_number}"


class EntryLine(TenantModel):
    entry = models.ForeignKey(Entry, on_delete=models.CASCADE, related_name="lines")
    position = models.PositiveSmallIntegerField()
    account = models.ForeignKey(Account, on_delete=models.PROTECT, related_name="lines")
    third_party = models.ForeignKey(
        ThirdParty, null=True, blank=True, on_delete=models.PROTECT, related_name="lines"
    )
    establishment = models.ForeignKey(Establishment, on_delete=models.PROTECT, related_name="+")
    department = models.ForeignKey(
        Department, null=True, blank=True, on_delete=models.PROTECT, related_name="lines"
    )
    label = models.CharField(max_length=200, blank=True)
    # En monnaie légale ; l'un des deux est nul.
    debit = models.DecimalField(max_digits=20, decimal_places=4, default=0)
    credit = models.DecimalField(max_digits=20, decimal_places=4, default=0)
    # Pièce dans une autre devise (RG-ACC-05) : montant d'origine, taux et date du taux.
    currency = models.CharField(max_length=3, blank=True)
    original_amount = models.DecimalField(max_digits=20, decimal_places=4, null=True, blank=True)
    rate = models.DecimalField(max_digits=20, decimal_places=10, null=True, blank=True)
    rate_date = models.DateField(null=True, blank=True)
    due_on = models.DateField(null=True, blank=True)

    class Meta:
        ordering = ["position"]
        constraints = [
            org_id("line"),
            models.UniqueConstraint(
                fields=["organisation", "entry", "position"], name="accounting_line_position"
            ),
            # RG-ECR-02 : un débit ou un crédit, jamais les deux, jamais zéro.
            models.CheckConstraint(
                condition=(Q(debit=0) & ~Q(credit=0)) | (~Q(debit=0) & Q(credit=0)),
                name="accounting_line_side",
            ),
            models.CheckConstraint(
                condition=Q(
                    currency="",
                    original_amount__isnull=True,
                    rate__isnull=True,
                    rate_date__isnull=True,
                )
                | (
                    ~Q(currency="")
                    & Q(original_amount__isnull=False, rate__isnull=False, rate_date__isnull=False)
                ),
                name="accounting_line_currency",
            ),
        ]

    def __str__(self):
        return f"{self.entry_id} {self.position}"


class EntryFile(TenantModel):
    """Justificatif d'une écriture ; figé avec elle."""

    entry = models.ForeignKey(Entry, on_delete=models.PROTECT, related_name="files")
    name = models.CharField(max_length=100)
    file = models.ForeignKey(StoredFile, on_delete=models.PROTECT, related_name="+")

    class Meta:
        constraints = [org_id("entry_file")]

    def __str__(self):
        return self.name
