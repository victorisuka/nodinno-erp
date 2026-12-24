"""Tables de la comptabilité (spécifications, section 17) : dossier, plan, journaux, exercices,
services, tiers, écritures, règles, pièces reçues des modules, frais, règlements, postes des
états, clôtures, relevés de banque, déclarations de taxe, analytique, exports, clôture
annuelle, immobilisations, budgets, échéances de trésorerie et consolidation."""

from django.db import models
from django.db.models import F, Q

from apps.core.models import (
    DomainEvent,
    Establishment,
    LegalEntity,
    StoredFile,
    TenantModel,
    User,
)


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
    # Échéance de clôture informatique déjà rappelée (RG-PRD-04) : un seul rappel par échéance.
    seal_reminded = models.DateField(null=True, blank=True)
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
    # États provisoires relus et acceptés (12.3), et l'empreinte des écritures lues ce jour-là :
    # une écriture de plus, et la révision est à refaire.
    reviewed_at = models.DateTimeField(null=True, blank=True)
    reviewed_by = models.ForeignKey(
        User, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    review_note = models.CharField(max_length=500, blank=True)
    review_mark = models.CharField(max_length=64, blank=True)
    # Clôture annuelle qui l'a figé (12.3).
    seal = models.ForeignKey(
        "BookSeal", null=True, blank=True, on_delete=models.PROTECT, related_name="years"
    )

    class Meta:
        constraints = [
            org_id("year"),
            models.CheckConstraint(
                condition=Q(status="cloture", seal__isnull=False)
                | Q(status="ouvert", seal__isnull=True),
                name="accounting_year_closing",
            ),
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

    DONE = (Status.CLOSED, Status.SEALED)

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
    # Clôture informatique qui l'a figée (5.2).
    seal = models.ForeignKey(
        "BookSeal", null=True, blank=True, on_delete=models.PROTECT, related_name="periods"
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
            models.CheckConstraint(
                condition=Q(status="cloturee", seal__isnull=False)
                | (~Q(status="cloturee") & Q(seal__isnull=True)),
                name="accounting_period_seal",
            ),
        ]

    def __str__(self):
        return f"{self.starts_on:%Y-%m} ({self.kind})"


class Department(TenantModel):
    """Service de la société (axe analytique, 11.1), exigé en classes 6 et 7 (décision C11)."""

    class Status(models.TextChoices):
        ACTIVE = "actif"
        ARCHIVED = "archive"

    class Section(models.TextChoices):
        """Place du service dans le résultat de l'hôtel (11.2)."""

        OPERATED = "exploite"  # Ses produits, moins ses coûts directs.
        SHARED = "non_reparti"  # Charges communes, avant le résultat brut d'exploitation.
        AFTER = "apres_rbe"  # Honoraires de gestion, loyers, assurances, impôts fonciers.

    ledger = models.ForeignKey(Ledger, on_delete=models.PROTECT, related_name="departments")
    code = models.CharField(max_length=10)
    label = models.CharField(max_length=100)
    # Vide : pas encore classé ; le résultat de l'hôtel le montre à part.
    section = models.CharField(max_length=20, choices=Section, blank=True)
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
    # Fiche du module qui possède ce tiers ; vide : saisi ici (8.1).
    source_module = models.CharField(max_length=30, blank=True, default="", db_default="")
    source_id = models.UUIDField(null=True, blank=True)
    # Fiche fusionnée dans une autre (RG-TIE-06) : ses écritures restent, son solde rejoint celui
    # du tiers conservé.
    merged_into = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.PROTECT, related_name="absorbed"
    )
    status = models.CharField(max_length=20, choices=Status, default=Status.ACTIVE)
    version = models.PositiveIntegerField(default=1)

    class Meta:
        constraints = [
            org_id("third_party"),
            models.CheckConstraint(
                condition=Q(merged_into__isnull=True) | Q(status="archive"),
                name="accounting_third_party_merged",
            ),
            models.UniqueConstraint(
                fields=["organisation", "account", "source_module", "source_id"],
                name="accounting_third_party_source",
            ),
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
        AUTOMATIC = "automatique"  # Née d'une pièce reçue d'un module (décision C2).
        OPENING = "ouverture"  # Balance reprise de l'ancien système (section 4.1).
        CLOSING = "cloture"  # Solde les charges et les produits vers le résultat (12.3).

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
    # Travail d'inventaire qui l'a proposée, ou « affectation » du résultat (12.2 et 12.3).
    work = models.CharField(max_length=30, blank=True, default="", db_default="")
    # Pièce d'un mois déjà fermé, comptée au premier jour ouvert (5.4).
    is_late = models.BooleanField(default=False, db_default=False)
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
                condition=Q(
                    origin__in=["manuelle", "automatique", "ouverture", "cloture"],
                    source__isnull=True,
                )
                | (
                    ~Q(origin__in=["manuelle", "automatique", "ouverture", "cloture"])
                    & Q(source__isnull=False)
                ),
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
    # Facture ou encaissement que cette ligne suit : les lignes d'une même pièce se lettrent
    # seules (8.2). Vide pour une saisie.
    piece_id = models.UUIDField(null=True, blank=True)

    class Meta:
        ordering = ["position"]
        indexes = [
            models.Index(
                fields=["organisation", "account", "piece_id"],
                condition=Q(piece_id__isnull=False),
                name="acc_line_piece",
            ),
        ]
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


class EntryTax(TenantModel):
    """Taxe d'une ligne, par code et par taux, avec sa base (6.1) ; figée avec l'écriture."""

    line = models.ForeignKey(EntryLine, on_delete=models.CASCADE, related_name="taxes")
    code = models.CharField(max_length=60)
    # Copiés de la pièce, jamais saisis ici (RG-FIS-03). Vides : taxe d'un montant fixe.
    rate = models.DecimalField(max_digits=18, decimal_places=4, null=True, blank=True)
    base = models.DecimalField(max_digits=20, decimal_places=4, null=True, blank=True)
    # En monnaie légale, dans le sens de la ligne.
    amount = models.DecimalField(max_digits=20, decimal_places=4)

    class Meta:
        ordering = ["code", "rate", "id"]
        constraints = [org_id("entry_tax")]

    def __str__(self):
        return f"{self.code} {self.amount}"


class Matching(TenantModel):
    """Groupe de lettrage (8.2) : des parts de lignes d'un même tiers qui se compensent.

    Un groupe est toujours équilibré : un règlement partiel lettre une part de la facture, et le
    reste dû est ce qu'aucun groupe ne couvre. Il ne change pas ; il se défait, avec un motif.
    """

    class Origin(models.TextChoices):
        AUTOMATIC = "automatique"  # Même pièce, selon les affectations du Socle.
        CORRECTION = "correction"  # Une écriture et celle qui l'annule.
        MANUAL = "manuel"

    ledger = models.ForeignKey(Ledger, on_delete=models.PROTECT, related_name="matchings")
    account = models.ForeignKey(Account, on_delete=models.PROTECT, related_name="matchings")
    # Vide pour un compte lettrable qui ne se détaille pas par tiers (4191, par exemple).
    third_party = models.ForeignKey(
        ThirdParty, null=True, blank=True, on_delete=models.PROTECT, related_name="matchings"
    )
    number = models.PositiveIntegerField()  # Affiché en lettres : A, B… Z, AA.
    origin = models.CharField(max_length=20, choices=Origin)
    # Date de la dernière ligne : avant elle, les lignes étaient encore ouvertes.
    settled_on = models.DateField()
    # Écart de change ou de règlement passé avec le lettrage.
    gap_entry = models.ForeignKey(
        Entry, null=True, blank=True, on_delete=models.PROTECT, related_name="gap_matchings"
    )
    undone_at = models.DateTimeField(null=True, blank=True)
    undone_by = models.ForeignKey(
        User, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    undone_reason = models.CharField(max_length=300, blank=True)

    class Meta:
        indexes = [
            models.Index(fields=["organisation", "account", "third_party"], name="acc_match_party"),
        ]
        constraints = [
            org_id("matching"),
            models.UniqueConstraint(
                fields=["organisation", "account", "number"], name="accounting_matching_number"
            ),
            models.CheckConstraint(
                condition=Q(undone_at__isnull=True, undone_reason="")
                | (Q(undone_at__isnull=False) & ~Q(undone_reason="")),
                name="accounting_matching_undone",
            ),
        ]

    def __str__(self):
        return f"{self.account_id} {self.number}"


class MatchingLine(TenantModel):
    """Part d'une ligne dans un groupe : positive au débit, négative au crédit."""

    matching = models.ForeignKey(Matching, on_delete=models.PROTECT, related_name="parts")
    line = models.ForeignKey(EntryLine, on_delete=models.PROTECT, related_name="parts")
    amount = models.DecimalField(max_digits=20, decimal_places=4)
    # Même part dans la devise d'origine de la ligne ; vide en monnaie légale.
    original_amount = models.DecimalField(max_digits=20, decimal_places=4, null=True, blank=True)

    class Meta:
        constraints = [
            org_id("matching_line"),
            models.UniqueConstraint(
                fields=["organisation", "matching", "line"], name="accounting_matching_line"
            ),
            models.CheckConstraint(condition=~Q(amount=0), name="accounting_matching_amount"),
        ]

    def __str__(self):
        return f"{self.matching_id} {self.amount}"


class EntryFile(TenantModel):
    """Justificatif d'une écriture ; figé avec elle."""

    entry = models.ForeignKey(Entry, on_delete=models.PROTECT, related_name="files")
    name = models.CharField(max_length=100)
    file = models.ForeignKey(StoredFile, on_delete=models.PROTECT, related_name="+")

    class Meta:
        constraints = [org_id("entry_file")]

    def __str__(self):
        return self.name


class PostingRule(TenantModel):
    """Règle d'imputation : une nature de fait et ses conditions (7.1). Son contenu est dans ses
    versions ; ce qui l'identifie ne change jamais."""

    ledger = models.ForeignKey(Ledger, on_delete=models.PROTECT, related_name="rules")
    kind = models.CharField(max_length=30)  # services/kinds.py
    # Conditions ; vide : tous les cas.
    establishment = models.ForeignKey(
        Establishment, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    family = models.CharField(max_length=40, blank=True)
    tax = models.CharField(max_length=40, blank=True)
    method = models.CharField(max_length=20, blank=True)

    class Meta:
        constraints = [
            org_id("rule"),
            models.UniqueConstraint(
                fields=[
                    "organisation",
                    "ledger",
                    "kind",
                    "establishment",
                    "family",
                    "tax",
                    "method",
                ],
                nulls_distinct=False,
                name="accounting_rule_conditions",
            ),
        ]

    def __str__(self):
        return " ".join(filter(None, (self.kind, self.family, self.tax, self.method)))


class RuleVersion(TenantModel):
    """Contenu d'une règle pendant une durée. Publiée, elle ne change plus (RG-IMA-03)."""

    class Status(models.TextChoices):
        DRAFT = "brouillon"
        TESTED = "testee"
        PUBLISHED = "publiee"
        REPLACED = "remplacee"  # Vaut encore pour les pièces datées de sa durée.

    DRAFTS = (Status.DRAFT, Status.TESTED)
    LIVE = (Status.PUBLISHED, Status.REPLACED)

    rule = models.ForeignKey(PostingRule, on_delete=models.CASCADE, related_name="versions")
    number = models.PositiveSmallIntegerField(default=1)
    status = models.CharField(max_length=20, choices=Status, default=Status.DRAFT)
    valid_from = models.DateField()
    valid_to = models.DateField(null=True, blank=True)
    # Dernière personne qui a changé le contenu : une autre publie (18.5).
    edited_by = models.ForeignKey(
        User, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    published_at = models.DateTimeField(null=True, blank=True)
    published_by = models.ForeignKey(
        User, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    version = models.PositiveIntegerField(default=1)

    class Meta:
        constraints = [
            org_id("rule_version"),
            models.UniqueConstraint(
                fields=["organisation", "rule", "number"], name="accounting_rule_number"
            ),
            models.UniqueConstraint(
                fields=["organisation", "rule"],
                condition=Q(status__in=["brouillon", "testee"]),
                name="accounting_rule_one_draft",
            ),
            models.CheckConstraint(
                condition=Q(status__in=["brouillon", "testee"], published_at__isnull=True)
                | Q(status="publiee", published_at__isnull=False, valid_to__isnull=True)
                | Q(status="remplacee", published_at__isnull=False, valid_to__isnull=False),
                name="accounting_rule_publication",
            ),
        ]

    def __str__(self):
        return f"{self.rule_id} v{self.number}"


class RuleLine(TenantModel):
    """Une ligne à produire : compte, sens et montant utilisé."""

    class Side(models.TextChoices):
        DEBIT = "debit"
        CREDIT = "credit"

    class Source(models.TextChoices):
        FIXED = "fixe"
        METHOD = "moyen"  # Compte du moyen de paiement, caisse ou banque.

    class Amount(models.TextChoices):
        MAIN = "montant"
        COUNTER = "contrepartie"  # Dans la devise de l'autre pièce : facture, monnaie rendue.

    rule_version = models.ForeignKey(RuleVersion, on_delete=models.CASCADE, related_name="lines")
    position = models.PositiveSmallIntegerField()
    side = models.CharField(max_length=10, choices=Side)
    source = models.CharField(max_length=10, choices=Source, default=Source.FIXED)
    account = models.ForeignKey(
        Account, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    # Numéro proposé, absent du plan ou subdivisé : le comptable le règle avant de tester.
    wanted = models.CharField(max_length=12, blank=True)
    amount = models.CharField(max_length=20, choices=Amount, default=Amount.MAIN)
    department = models.ForeignKey(
        Department, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    # Tiers fixe d'un compte collectif ; vide : le client ou l'agence de la pièce.
    third_party = models.ForeignKey(
        ThirdParty, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )

    class Meta:
        ordering = ["position"]
        constraints = [
            org_id("rule_line"),
            models.UniqueConstraint(
                fields=["organisation", "rule_version", "position"],
                name="accounting_rule_line_position",
            ),
        ]

    def __str__(self):
        return f"{self.rule_version_id} {self.position}"


class DailyGroup(TenantModel):
    """Ventes ou encaissements de passage d'une journée, en une écriture (RG-IMA-06)."""

    class Kind(models.TextChoices):
        SALES = "ventes"
        PAYMENTS = "encaissements"
        STOCK = "stocks"  # Sorties de stock des ventes.

    ledger = models.ForeignKey(Ledger, on_delete=models.PROTECT, related_name="groups")
    establishment = models.ForeignKey(Establishment, on_delete=models.PROTECT, related_name="+")
    business_date = models.DateField()
    kind = models.CharField(max_length=20, choices=Kind)
    outlet = models.CharField(max_length=100, blank=True)  # Point de vente, ou moyen de paiement.
    currency = models.CharField(max_length=3)
    count = models.PositiveIntegerField()
    total = models.DecimalField(max_digits=20, decimal_places=4)
    entry = models.OneToOneField(Entry, on_delete=models.PROTECT, related_name="group")

    class Meta:
        constraints = [org_id("group")]

    def __str__(self):
        return f"{self.business_date} {self.outlet}"


class SourceDocument(TenantModel):
    """Pièce reçue d'un module (7.6). Le contenu reste dans l'événement, qui est immuable."""

    class Status(models.TextChoices):
        WAITING = "en_attente"  # De regroupement, jusqu'à la fin de la journée.
        BOOKED = "comptabilisee"
        ANOMALY = "en_anomalie"
        DISCARDED = "ecartee"

    ledger = models.ForeignKey(Ledger, on_delete=models.PROTECT, related_name="documents")
    # RG-IMA-01 : un événement ne donne qu'une pièce, donc qu'une écriture.
    event = models.ForeignKey(DomainEvent, on_delete=models.PROTECT, related_name="+")
    module = models.CharField(max_length=30)
    kind = models.CharField(max_length=60)
    object_id = models.UUIDField(null=True, blank=True)
    number = models.CharField(max_length=60, blank=True)
    label = models.CharField(max_length=200, blank=True)
    establishment = models.ForeignKey(Establishment, on_delete=models.PROTECT, related_name="+")
    day = models.DateField()
    amount = models.DecimalField(max_digits=20, decimal_places=4, default=0)
    currency = models.CharField(max_length=3, blank=True)
    status = models.CharField(max_length=20, choices=Status)
    code = models.CharField(max_length=40, blank=True)
    reason = models.CharField(max_length=300, blank=True)
    entry = models.ForeignKey(
        Entry, null=True, blank=True, on_delete=models.PROTECT, related_name="documents"
    )
    group = models.ForeignKey(
        DailyGroup, null=True, blank=True, on_delete=models.PROTECT, related_name="documents"
    )
    # Versions de règles appliquées (RG-IMA-02).
    rule_versions = models.JSONField(default=list, blank=True)
    # Anomalie ancienne déjà signalée (15.7).
    alerted_at = models.DateTimeField(null=True, blank=True)
    version = models.PositiveIntegerField(default=1)

    class Meta:
        indexes = [
            models.Index(fields=["organisation", "ledger", "status", "day"], name="acc_doc_status"),
            models.Index(fields=["organisation", "kind", "object_id"], name="acc_doc_object"),
        ]
        constraints = [
            org_id("document"),
            models.UniqueConstraint(
                fields=["organisation", "event"], name="accounting_document_event"
            ),
            models.CheckConstraint(
                condition=Q(status="comptabilisee", entry__isnull=False)
                | (~Q(status="comptabilisee") & Q(entry__isnull=True, group__isnull=True)),
                name="accounting_document_entry",
            ),
            models.CheckConstraint(
                condition=~Q(status__in=["en_anomalie", "ecartee"]) | ~Q(reason=""),
                name="accounting_document_reason",
            ),
        ]

    def __str__(self):
        return f"{self.kind} {self.number}"


class StockFamily(TenantModel):
    """Nature comptable d'une famille d'articles : elle choisit les comptes 31, 32 ou 33 et leurs
    achats (7.4). Une famille sans nature laisse ses pièces en anomalie."""

    class Nature(models.TextChoices):
        GOODS = "marchandises"
        MATERIALS = "matieres"
        SUPPLIES = "fournitures"

    ledger = models.ForeignKey(Ledger, on_delete=models.PROTECT, related_name="families")
    name = models.CharField(max_length=60, blank=True)  # Vide : articles sans famille.
    nature = models.CharField(max_length=20, choices=Nature)

    class Meta:
        constraints = [
            org_id("family"),
            models.UniqueConstraint(
                fields=["organisation", "ledger", "name"], name="accounting_family_name"
            ),
        ]

    def __str__(self):
        return f"{self.name} : {self.nature}"


class ExpenseInvoice(TenantModel):
    """Facture de frais, sans commande : eau, loyer, honoraires (8.3)."""

    class Status(models.TextChoices):
        DRAFT = "brouillon"
        TO_APPROVE = "a_approuver"
        PAYABLE = "a_payer"
        PAID = "payee"
        CANCELLED = "annulee"  # Par la personne qui a saisi, ou refusée par le responsable.

    BOOKED = (Status.TO_APPROVE, Status.PAYABLE, Status.PAID)

    ledger = models.ForeignKey(Ledger, on_delete=models.PROTECT, related_name="expenses")
    establishment = models.ForeignKey(Establishment, on_delete=models.PROTECT, related_name="+")
    third_party = models.ForeignKey(ThirdParty, on_delete=models.PROTECT, related_name="expenses")
    supplier_number = models.CharField(max_length=60)
    label = models.CharField(max_length=200)
    invoiced_on = models.DateField()
    due_on = models.DateField()
    currency = models.CharField(max_length=3)
    total = models.DecimalField(max_digits=20, decimal_places=4)
    status = models.CharField(max_length=20, choices=Status, default=Status.DRAFT)
    file = models.ForeignKey(
        StoredFile, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    entry = models.ForeignKey(
        Entry, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    cancel_entry = models.ForeignKey(
        Entry, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    # Qui a touché à la saisie : ces personnes ne donnent pas l'accord.
    authors = models.JSONField(default=list, blank=True)
    decided_by = models.ForeignKey(
        User, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    decided_at = models.DateTimeField(null=True, blank=True)
    reason = models.CharField(max_length=300, blank=True)
    paid_amount = models.DecimalField(max_digits=20, decimal_places=4, default=0)
    version = models.PositiveIntegerField(default=1)

    class Meta:
        indexes = [
            models.Index(fields=["organisation", "ledger", "status", "due_on"], name="acc_exp_due"),
        ]
        constraints = [
            org_id("expense"),
            models.UniqueConstraint(
                fields=["organisation", "third_party", "supplier_number"],
                condition=~Q(status="annulee"),
                name="accounting_expense_number",
            ),
            models.CheckConstraint(
                condition=Q(total__gt=0, paid_amount__gte=0, paid_amount__lte=F("total")),
                name="accounting_expense_amounts",
            ),
            models.CheckConstraint(
                condition=Q(due_on__gte=F("invoiced_on")), name="accounting_expense_dates"
            ),
            models.CheckConstraint(
                condition=~Q(status__in=["a_approuver", "a_payer", "payee"])
                | Q(entry__isnull=False),
                name="accounting_expense_entry",
            ),
        ]

    def __str__(self):
        return self.supplier_number


class ExpenseLine(TenantModel):
    """Une charge de la facture, avec sa taxe telle qu'elle est écrite sur le document."""

    invoice = models.ForeignKey(ExpenseInvoice, on_delete=models.CASCADE, related_name="lines")
    position = models.PositiveSmallIntegerField()
    account = models.ForeignKey(Account, on_delete=models.PROTECT, related_name="+")
    department = models.ForeignKey(
        Department, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    label = models.CharField(max_length=200, blank=True)
    net = models.DecimalField(max_digits=20, decimal_places=4)
    tax = models.CharField(max_length=40, blank=True)  # Code d'une taxe du Socle.
    tax_amount = models.DecimalField(max_digits=20, decimal_places=4, default=0)
    # Perdue, une taxe fait partie de la charge.
    recoverable = models.BooleanField(default=False)

    class Meta:
        ordering = ["position"]
        constraints = [
            org_id("expense_line"),
            models.UniqueConstraint(
                fields=["organisation", "invoice", "position"],
                name="accounting_expense_line_position",
            ),
            models.CheckConstraint(
                condition=Q(net__gt=0, tax_amount__gte=0)
                & (~Q(tax="") | Q(tax_amount=0, recoverable=False)),
                name="accounting_expense_line_amounts",
            ),
        ]

    def __str__(self):
        return f"{self.invoice_id} {self.position}"


class PaymentOrder(TenantModel):
    """Ordre de règlement de fournisseurs, pour une banque, une caisse ou un opérateur (8.4)."""

    class Method(models.TextChoices):
        CASH = "especes"
        TRANSFER = "virement"
        MOBILE = "mobile_money"
        CHEQUE = "cheque"

    class Status(models.TextChoices):
        DRAFT = "brouillon"
        TO_APPROVE = "a_approuver"
        APPROVED = "approuve"
        EXECUTED = "execute"
        CONFIRMED = "confirme"
        CANCELLED = "annule"  # Avant la banque ; ou contrepassé, avec son écriture.

    # Il retient ses factures : aucun autre ordre ne les prend (RG-TIE-04).
    ACTIVE = (Status.DRAFT, Status.TO_APPROVE, Status.APPROVED, Status.EXECUTED)

    ledger = models.ForeignKey(Ledger, on_delete=models.PROTECT, related_name="payment_orders")
    establishment = models.ForeignKey(Establishment, on_delete=models.PROTECT, related_name="+")
    number = models.CharField(max_length=60)
    # Le journal de trésorerie donne le compte qui paie.
    journal = models.ForeignKey(Journal, on_delete=models.PROTECT, related_name="+")
    method = models.CharField(max_length=20, choices=Method)
    currency = models.CharField(max_length=3)
    planned_on = models.DateField()
    status = models.CharField(max_length=20, choices=Status, default=Status.DRAFT)
    note = models.CharField(max_length=300, blank=True)
    # Qui a touché à l'ordre : ces personnes ne l'approuvent pas (RG-TIE-03).
    authors = models.JSONField(default=list, blank=True)
    executed_at = models.DateTimeField(null=True, blank=True)
    executed_by = models.ForeignKey(
        User, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    # Fichier de virements : jamais gardé, seulement son empreinte.
    file_hash = models.CharField(max_length=64, blank=True)
    file_taken_at = models.DateTimeField(null=True, blank=True)
    reference = models.CharField(max_length=100, blank=True)
    paid_on = models.DateField(null=True, blank=True)
    confirmed_by = models.ForeignKey(
        User, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    entry = models.ForeignKey(
        Entry, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    cancel_entry = models.ForeignKey(
        Entry, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    reason = models.CharField(max_length=300, blank=True)
    version = models.PositiveIntegerField(default=1)

    class Meta:
        indexes = [
            models.Index(
                fields=["organisation", "establishment", "status"], name="acc_order_status"
            ),
        ]
        constraints = [
            org_id("payment_order"),
            models.UniqueConstraint(
                fields=["organisation", "ledger", "number"], name="accounting_order_number"
            ),
            models.CheckConstraint(
                condition=~Q(status="confirme")
                | (Q(entry__isnull=False, paid_on__isnull=False) & ~Q(reference="")),
                name="accounting_order_confirmed",
            ),
        ]

    def __str__(self):
        return self.number


class PaymentLine(TenantModel):
    """Ce qu'un ordre règle, ou déduit, pour un fournisseur."""

    class Kind(models.TextChoices):
        INVOICE = "facture"  # Des Achats.
        EXPENSE = "frais"
        ADVANCE = "avance"  # Versée avant la facture, au compte 4091.
        DEDUCTION = "deduction"  # Avance reprise sur ce règlement.
        CREDIT = "avoir"  # Avoir reçu sur une facture déjà payée.

    TAKEN = (Kind.DEDUCTION, Kind.CREDIT)

    order = models.ForeignKey(PaymentOrder, on_delete=models.CASCADE, related_name="lines")
    position = models.PositiveSmallIntegerField()
    kind = models.CharField(max_length=20, choices=Kind)
    third_party = models.ForeignKey(ThirdParty, on_delete=models.PROTECT, related_name="+")
    # Facture des Achats, facture de frais, ou ligne de l'avance reprise ; vide pour une avance.
    object_id = models.UUIDField(null=True, blank=True)
    number = models.CharField(max_length=60, blank=True)
    amount = models.DecimalField(max_digits=20, decimal_places=4)
    # Retenue à la source : due à l'État, elle n'est pas versée au fournisseur (447).
    withheld = models.DecimalField(max_digits=20, decimal_places=4, default=0)
    # Refusée par la banque : la facture redevient libre.
    rejected = models.BooleanField(default=False)
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ["position"]
        constraints = [
            org_id("payment_line"),
            models.UniqueConstraint(
                fields=["organisation", "order", "position"], name="accounting_payment_position"
            ),
            # RG-TIE-04, même pour du SQL direct.
            models.UniqueConstraint(
                fields=["organisation", "object_id"],
                condition=Q(active=True, object_id__isnull=False),
                name="accounting_payment_once",
            ),
            models.CheckConstraint(
                condition=Q(amount__gt=0, withheld__gte=0, withheld__lt=F("amount"))
                & (~Q(kind__in=["deduction", "avoir"]) | Q(withheld=0))
                & (Q(kind="avance", object_id__isnull=True) | ~Q(kind="avance")),
                name="accounting_payment_amounts",
            ),
        ]

    def __str__(self):
        return f"{self.order_id} {self.position}"


class StatementTable(TenantModel):
    """Table de correspondance des comptes et des postes du bilan et du résultat (décision C12).

    Une version publiée ne change plus. `items` : [{statement, code, label, kind, accounts,
    depreciation, sum}], dans l'ordre d'affichage.
    """

    class Status(models.TextChoices):
        DRAFT = "brouillon"
        PUBLISHED = "publiee"
        REPLACED = "remplacee"

    class Source(models.TextChoices):
        PROPOSED = "proposition"
        FILE = "fichier"

    ledger = models.ForeignKey(Ledger, on_delete=models.PROTECT, related_name="statement_tables")
    number = models.PositiveIntegerField()
    status = models.CharField(max_length=20, choices=Status, default=Status.DRAFT)
    source = models.CharField(max_length=20, choices=Source)
    items = models.JSONField()
    prepared_by = models.ForeignKey(User, on_delete=models.PROTECT, related_name="+")
    published_at = models.DateTimeField(null=True, blank=True)
    published_by = models.ForeignKey(
        User, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    version = models.PositiveIntegerField(default=1)

    class Meta:
        constraints = [
            org_id("statement_table"),
            models.UniqueConstraint(
                fields=["organisation", "ledger", "number"], name="accounting_table_number"
            ),
            models.UniqueConstraint(
                fields=["organisation", "ledger", "status"],
                condition=Q(status__in=["brouillon", "publiee"]),
                name="accounting_table_current",
            ),
            # Une personne prépare, une autre publie.
            models.CheckConstraint(
                condition=Q(status="brouillon", published_by__isnull=True)
                | (
                    Q(status__in=["publiee", "remplacee"], published_by__isnull=False)
                    & ~Q(published_by=F("prepared_by"))
                ),
                name="accounting_table_two_people",
            ),
        ]

    def __str__(self):
        return f"{self.number} ({self.status})"


class BookSeal(TenantModel):
    """Clôture informatique d'un ou plusieurs mois fermés : définitive (5.2, article 22)."""

    class Status(models.TextChoices):
        REQUESTED = "demandee"
        SEALED = "scellee"
        CANCELLED = "abandonnee"

    ledger = models.ForeignKey(Ledger, on_delete=models.PROTECT, related_name="seals")
    # Dernier mois figé ; les mois fermés d'avant le sont avec lui.
    through = models.ForeignKey(Period, on_delete=models.PROTECT, related_name="+")
    status = models.CharField(max_length=20, choices=Status, default=Status.REQUESTED)
    requested_at = models.DateTimeField()
    requested_by = models.ForeignKey(User, on_delete=models.PROTECT, related_name="+")
    sealed_at = models.DateTimeField(null=True, blank=True)
    sealed_by = models.ForeignKey(
        User, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    table = models.ForeignKey(
        StatementTable, null=True, blank=True, on_delete=models.PROTECT, related_name="seals"
    )
    # Ce que couvre l'empreinte : écritures, livres, clôture précédente, personnes et dates.
    content = models.JSONField(default=dict, blank=True)
    hash = models.CharField(max_length=64, blank=True)
    # Bilan et résultat tels qu'arrêtés : ils se relisent à l'identique (RG-ETA-03).
    statements = models.JSONField(default=dict, blank=True)
    version = models.PositiveIntegerField(default=1)

    class Meta:
        constraints = [
            org_id("book_seal"),
            models.UniqueConstraint(
                fields=["organisation", "ledger"],
                condition=Q(status="demandee"),
                name="accounting_seal_pending",
            ),
            models.CheckConstraint(
                condition=(~Q(status="scellee") & Q(sealed_by__isnull=True, hash=""))
                | (
                    Q(
                        status="scellee",
                        sealed_at__isnull=False,
                        sealed_by__isnull=False,
                        table__isnull=False,
                    )
                    & ~Q(hash="")
                    & ~Q(sealed_by=F("requested_by"))
                ),
                name="accounting_seal_two_people",
            ),
        ]

    def __str__(self):
        return f"{self.through_id} ({self.status})"


class SealedBook(TenantModel):
    """Livre ou état conservé en PDF à la clôture (article 67)."""

    class Kind(models.TextChoices):
        JOURNAL = "journal"
        LEDGER = "grand-livre"
        BALANCE = "balance"
        STATEMENTS = "etats"
        # Gardés par la clôture annuelle seulement (12.3).
        ANNEXES = "flux-et-notes"
        INVENTORY = "livre-inventaire"
        OPENING = "a-nouveaux"
        CERTIFICATE = "attestation"

    seal = models.ForeignKey(BookSeal, on_delete=models.PROTECT, related_name="books")
    kind = models.CharField(max_length=20, choices=Kind)
    file = models.ForeignKey(StoredFile, on_delete=models.PROTECT, related_name="+")

    class Meta:
        constraints = [
            org_id("sealed_book"),
            models.UniqueConstraint(
                fields=["organisation", "seal", "kind"], name="accounting_sealed_book_kind"
            ),
        ]

    def __str__(self):
        return self.kind


class BankAccount(TenantModel):
    """Compte d'une banque ou d'un opérateur : ses coordonnées et le modèle de ses relevés (9.1)."""

    ledger = models.ForeignKey(Ledger, on_delete=models.PROTECT, related_name="bank_accounts")
    journal = models.ForeignKey(Journal, on_delete=models.PROTECT, related_name="bank_accounts")
    bank = models.CharField(max_length=100, blank=True)
    number_encrypted = models.TextField(blank=True)
    hint = models.CharField(max_length=4, blank=True)  # Derniers caractères, seuls affichés.
    # {"columns": {champ: titre}, "header_row": rang, "month_first": faux}
    template = models.JSONField(default=dict, blank=True)
    version = models.PositiveIntegerField(default=1)

    class Meta:
        constraints = [
            org_id("bank_account"),
            models.UniqueConstraint(
                fields=["organisation", "journal"], name="accounting_bank_account_journal"
            ),
        ]

    def __str__(self):
        return self.bank or str(self.journal_id)


class TreasuryStatement(TenantModel):
    """Relevé d'une banque ou d'un opérateur, dans la devise de son compte (9.2)."""

    class Status(models.TextChoices):
        OPEN = "a_rapprocher"
        CLOSED = "arrete"

    ledger = models.ForeignKey(Ledger, on_delete=models.PROTECT, related_name="statements")
    journal = models.ForeignKey(Journal, on_delete=models.PROTECT, related_name="statements")
    name = models.CharField(max_length=200)
    currency = models.CharField(max_length=3)
    starts_on = models.DateField()
    ends_on = models.DateField()
    opening_balance = models.DecimalField(max_digits=20, decimal_places=4)
    closing_balance = models.DecimalField(max_digits=20, decimal_places=4)
    file_hash = models.CharField(max_length=64)
    status = models.CharField(max_length=20, choices=Status, default=Status.OPEN)
    # État de rapprochement, figé à l'arrêt : soldes et opérations en suspens.
    state = models.JSONField(null=True, blank=True)
    closed_at = models.DateTimeField(null=True, blank=True)
    closed_by = models.ForeignKey(
        User, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    version = models.PositiveIntegerField(default=1)

    class Meta:
        constraints = [
            org_id("treasury_statement"),
            # RG-TRE-01.
            models.UniqueConstraint(
                fields=["organisation", "journal", "file_hash"], name="accounting_statement_file"
            ),
            models.UniqueConstraint(
                fields=["organisation", "journal", "starts_on"], name="accounting_statement_start"
            ),
            models.CheckConstraint(
                condition=Q(ends_on__gte=F("starts_on")), name="accounting_statement_dates"
            ),
            models.CheckConstraint(
                condition=Q(
                    status="a_rapprocher",
                    closed_at__isnull=True,
                    closed_by__isnull=True,
                    state__isnull=True,
                )
                | Q(
                    status="arrete",
                    closed_at__isnull=False,
                    closed_by__isnull=False,
                    state__isnull=False,
                ),
                name="accounting_statement_closing",
            ),
        ]

    def __str__(self):
        return self.name


class TreasuryLine(TenantModel):
    """Une opération du relevé : positive, elle entre sur le compte ; négative, elle en sort.

    Au rang zéro, le premier relevé d'un compte porte son solde de départ : il se pointe avec les
    écritures d'avant.
    """

    statement = models.ForeignKey(TreasuryStatement, on_delete=models.CASCADE, related_name="lines")
    position = models.PositiveIntegerField()
    date = models.DateField()
    amount = models.DecimalField(max_digits=20, decimal_places=4)
    reference = models.CharField(max_length=200, blank=True)
    label = models.CharField(max_length=300, blank=True)
    # Pourquoi elle reste en suspens ; exigé pour arrêter l'état.
    note = models.CharField(max_length=300, blank=True)

    class Meta:
        ordering = ["position"]
        constraints = [
            org_id("treasury_line"),
            models.UniqueConstraint(
                fields=["organisation", "statement", "position"],
                name="accounting_treasury_line_position",
            ),
            models.CheckConstraint(condition=~Q(amount=0), name="accounting_treasury_line_amount"),
        ]

    def __str__(self):
        return f"{self.date} {self.amount}"


class Pointing(TenantModel):
    """Pointage : des lignes du relevé et des lignes du compte qui font le même montant."""

    class Origin(models.TextChoices):
        AUTOMATIC = "automatique"  # Exact et unique.
        MANUAL = "manuel"
        ENTRY = "ecriture"  # Avec l'écriture créée depuis le relevé.

    ledger = models.ForeignKey(Ledger, on_delete=models.PROTECT, related_name="pointings")
    journal = models.ForeignKey(Journal, on_delete=models.PROTECT, related_name="pointings")
    origin = models.CharField(max_length=20, choices=Origin)
    entry = models.ForeignKey(
        Entry, null=True, blank=True, on_delete=models.PROTECT, related_name="pointings"
    )
    # Lignes d'un compte de passage (513, 515, 585) que l'écriture soldera à sa validation.
    settles = models.JSONField(default=list, blank=True)
    # Relevé dont l'état l'a retenu : il ne se défait plus.
    closed_with = models.ForeignKey(
        TreasuryStatement, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )

    class Meta:
        constraints = [org_id("pointing")]

    def __str__(self):
        return f"{self.journal_id} {self.origin}"


class PointedStatementLine(TenantModel):
    """RG-TRE-02 : défaire un pointage supprime ses lignes, et le journal d'audit en garde trace."""

    pointing = models.ForeignKey(Pointing, on_delete=models.CASCADE, related_name="bank_lines")
    line = models.ForeignKey(TreasuryLine, on_delete=models.PROTECT, related_name="pointed")

    class Meta:
        constraints = [
            org_id("pointed_statement_line"),
            models.UniqueConstraint(
                fields=["organisation", "line"], name="accounting_statement_line_once"
            ),
        ]

    def __str__(self):
        return str(self.line_id)


class PointedEntryLine(TenantModel):
    pointing = models.ForeignKey(Pointing, on_delete=models.CASCADE, related_name="book_lines")
    line = models.ForeignKey(EntryLine, on_delete=models.PROTECT, related_name="pointed")

    class Meta:
        constraints = [
            org_id("pointed_entry_line"),
            models.UniqueConstraint(
                fields=["organisation", "line"], name="accounting_entry_line_once"
            ),
        ]

    def __str__(self):
        return str(self.line_id)


class TaxReturn(TenantModel):
    """Déclaration préparatoire (10.1) : elle se dépose hors de Nodinno."""

    class Status(models.TextChoices):
        PREPARED = "preparee"  # Recalculée à chaque lecture.
        CLOSED = "arretee"

    ledger = models.ForeignKey(Ledger, on_delete=models.PROTECT, related_name="tax_returns")
    starts_on = models.DateField()
    ends_on = models.DateField()
    status = models.CharField(max_length=20, choices=Status, default=Status.PREPARED)
    # Montants arrêtés, tels qu'ils ont été vus.
    figures = models.JSONField(null=True, blank=True)
    # Positif : à payer ; négatif : crédit à reporter.
    due = models.DecimalField(max_digits=20, decimal_places=4, null=True, blank=True)
    # Centralisation ; vide quand il n'y avait rien à déclarer.
    entry = models.ForeignKey(
        Entry, null=True, blank=True, on_delete=models.PROTECT, related_name="tax_returns"
    )
    note = models.CharField(max_length=500, blank=True)
    closed_at = models.DateTimeField(null=True, blank=True)
    closed_by = models.ForeignKey(
        User, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    version = models.PositiveIntegerField(default=1)

    class Meta:
        constraints = [
            org_id("tax_return"),
            models.UniqueConstraint(
                fields=["organisation", "ledger", "starts_on"], name="accounting_return_start"
            ),
            models.UniqueConstraint(
                fields=["organisation", "ledger"],
                condition=Q(status="preparee"),
                name="accounting_return_one_prepared",
            ),
            models.CheckConstraint(
                condition=Q(ends_on__gt=F("starts_on")), name="accounting_return_dates"
            ),
            models.CheckConstraint(
                condition=Q(status="preparee", closed_at__isnull=True)
                | Q(
                    status="arretee",
                    closed_at__isnull=False,
                    closed_by__isnull=False,
                    figures__isnull=False,
                    due__isnull=False,
                ),
                name="accounting_return_closing",
            ),
        ]

    def __str__(self):
        return f"{self.starts_on} – {self.ends_on}"


class TaxReturnLine(TenantModel):
    """RG-FIS-02 : une ligne de taxe ne figure que dans une déclaration arrêtée."""

    class Block(models.TextChoices):
        COLLECTED = "facturee"
        DEDUCTIBLE = "recuperable"
        OTHER = "autre"

    tax_return = models.ForeignKey(TaxReturn, on_delete=models.PROTECT, related_name="lines")
    line = models.ForeignKey(EntryLine, on_delete=models.PROTECT, related_name="tax_return_lines")
    block = models.CharField(max_length=20, choices=Block)

    class Meta:
        constraints = [
            org_id("tax_return_line"),
            models.UniqueConstraint(
                fields=["organisation", "line"], name="accounting_return_line_once"
            ),
        ]

    def __str__(self):
        return str(self.line_id)


class AllocationKey(TenantModel):
    """Clé de répartition d'une charge commune (11.1). Ses parts se lisent dans `shares`."""

    class Basis(models.TextChoices):
        PERCENT = "pourcentage"
        ROOMS = "chambres_occupees"  # Lues dans les journées clôturées de l'hôtel.
        REVENUE = "chiffre_affaires"  # Lu dans les écritures validées du mois.
        AREA = "surface"
        STAFF = "effectif"

    class Status(models.TextChoices):
        ACTIVE = "actif"
        ARCHIVED = "archive"

    ledger = models.ForeignKey(Ledger, on_delete=models.PROTECT, related_name="allocation_keys")
    label = models.CharField(max_length=100)
    basis = models.CharField(max_length=20, choices=Basis)
    status = models.CharField(max_length=20, choices=Status, default=Status.ACTIVE)
    version = models.PositiveIntegerField(default=1)

    class Meta:
        constraints = [
            org_id("allocation_key"),
            models.UniqueConstraint(
                fields=["organisation", "ledger", "label"], name="accounting_allocation_key_label"
            ),
        ]

    def __str__(self):
        return self.label


class KeyShare(TenantModel):
    key = models.ForeignKey(AllocationKey, on_delete=models.CASCADE, related_name="shares")
    position = models.PositiveSmallIntegerField()
    establishment = models.ForeignKey(Establishment, on_delete=models.PROTECT, related_name="+")
    # Vide : la charge garde son service.
    department = models.ForeignKey(
        Department, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    # Pourcentage, surface ou effectif ; vide quand le poids se calcule chaque mois.
    value = models.DecimalField(max_digits=14, decimal_places=4, null=True, blank=True)

    class Meta:
        ordering = ["position"]
        constraints = [
            org_id("key_share"),
            models.UniqueConstraint(
                fields=["organisation", "key", "establishment", "department"],
                name="accounting_key_share_once",
                nulls_distinct=False,
            ),
            models.CheckConstraint(
                condition=Q(value__isnull=True) | Q(value__gt=0), name="accounting_key_share_value"
            ),
        ]

    def __str__(self):
        return f"{self.key_id} {self.position}"


class Allocation(TenantModel):
    """Charge commune à répartir chaque mois : d'où elle vient, et selon quelle clé."""

    ledger = models.ForeignKey(Ledger, on_delete=models.PROTECT, related_name="allocations")
    label = models.CharField(max_length=100)
    establishment = models.ForeignKey(Establishment, on_delete=models.PROTECT, related_name="+")
    department = models.ForeignKey(Department, on_delete=models.PROTECT, related_name="+")
    # Débuts de numéro ; vide : toutes les charges de ce service.
    accounts = models.JSONField(default=list, blank=True)
    key = models.ForeignKey(AllocationKey, on_delete=models.PROTECT, related_name="allocations")
    status = models.CharField(
        max_length=20, choices=AllocationKey.Status, default=AllocationKey.Status.ACTIVE
    )
    version = models.PositiveIntegerField(default=1)

    class Meta:
        constraints = [
            org_id("allocation"),
            models.UniqueConstraint(
                fields=["organisation", "ledger", "label"], name="accounting_allocation_label"
            ),
        ]

    def __str__(self):
        return self.label


class AnalyticEntry(TenantModel):
    """Écriture analytique : change le service ou l'établissement d'un montant, jamais la
    comptabilité générale (RG-ANA-01 et 03). Figée ; elle s'annule avec un motif."""

    class Kind(models.TextChoices):
        ALLOCATION = "repartition"
        RECLASS = "reclassement"

    ledger = models.ForeignKey(Ledger, on_delete=models.PROTECT, related_name="analytic_entries")
    period = models.ForeignKey(Period, on_delete=models.PROTECT, related_name="analytic_entries")
    kind = models.CharField(max_length=20, choices=Kind)
    day = models.DateField()
    label = models.CharField(max_length=200)
    reason = models.CharField(max_length=300, blank=True)
    allocation = models.ForeignKey(
        Allocation, null=True, blank=True, on_delete=models.PROTECT, related_name="entries"
    )
    # La clé telle qu'elle a servi : [{establishment, department, weight}].
    weights = models.JSONField(default=list, blank=True)
    undone_at = models.DateTimeField(null=True, blank=True)
    undone_by = models.ForeignKey(
        User, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    undone_reason = models.CharField(max_length=300, blank=True)

    class Meta:
        indexes = [models.Index(fields=["organisation", "ledger", "day"], name="acc_analytic_day")]
        constraints = [
            org_id("analytic_entry"),
            # Une charge ne se répartit qu'une fois par mois.
            models.UniqueConstraint(
                fields=["organisation", "allocation", "period"],
                condition=Q(allocation__isnull=False, undone_at__isnull=True),
                name="accounting_allocation_once",
            ),
            models.CheckConstraint(
                condition=Q(kind="repartition", allocation__isnull=False)
                | (Q(kind="reclassement", allocation__isnull=True) & ~Q(reason="")),
                name="accounting_analytic_origin",
            ),
            models.CheckConstraint(
                condition=Q(undone_at__isnull=True, undone_reason="")
                | (Q(undone_at__isnull=False) & ~Q(undone_reason="")),
                name="accounting_analytic_undone",
            ),
        ]

    def __str__(self):
        return self.label


class AnalyticLine(TenantModel):
    """Montant positif au débit. Total nul par compte, vérifié en fin de transaction."""

    entry = models.ForeignKey(AnalyticEntry, on_delete=models.PROTECT, related_name="lines")
    position = models.PositiveSmallIntegerField()
    account = models.ForeignKey(Account, on_delete=models.PROTECT, related_name="+")
    establishment = models.ForeignKey(Establishment, on_delete=models.PROTECT, related_name="+")
    department = models.ForeignKey(Department, on_delete=models.PROTECT, related_name="+")
    amount = models.DecimalField(max_digits=20, decimal_places=4)
    # Ligne reclassée.
    source = models.ForeignKey(
        EntryLine, null=True, blank=True, on_delete=models.PROTECT, related_name="analytic_lines"
    )

    class Meta:
        ordering = ["position"]
        constraints = [
            org_id("analytic_line"),
            models.CheckConstraint(condition=~Q(amount=0), name="accounting_analytic_amount"),
        ]

    def __str__(self):
        return f"{self.entry_id} {self.position}"


class ExportTemplate(TenantModel):
    """Colonnes d'un export d'écritures pour un autre logiciel (13.5)."""

    class Delimiter(models.TextChoices):
        SEMICOLON = "point_virgule"
        COMMA = "virgule"
        TAB = "tabulation"
        PIPE = "barre"

    class DateFormat(models.TextChoices):
        SLASHED = "JJ/MM/AAAA"
        COMPACT = "AAAAMMJJ"
        SHORT = "JJMMAA"
        ISO = "AAAA-MM-JJ"

    ledger = models.ForeignKey(Ledger, on_delete=models.CASCADE, related_name="export_templates")
    name = models.CharField(max_length=100)
    columns = models.JSONField()  # [{title, field}] ; `field` : voir services/exports.py.
    delimiter = models.CharField(max_length=20, choices=Delimiter, default=Delimiter.SEMICOLON)
    decimal_comma = models.BooleanField(default=True)
    date_format = models.CharField(max_length=20, choices=DateFormat, default=DateFormat.SLASHED)
    with_titles = models.BooleanField(default=True)
    version = models.PositiveIntegerField(default=1)

    class Meta:
        constraints = [
            org_id("export_template"),
            models.UniqueConstraint(
                fields=["organisation", "ledger", "name"], name="accounting_export_template_name"
            ),
        ]

    def __str__(self):
        return self.name


class AccountingExport(TenantModel):
    """Trace d'un fichier remis : période, empreinte et dernier numéro de chaque journal, pour
    dire plus tard ce qui a changé (13.5). Le fichier lui-même n'est pas gardé."""

    ledger = models.ForeignKey(Ledger, on_delete=models.PROTECT, related_name="exports")
    kind = models.CharField(max_length=40)
    format = models.CharField(max_length=10)
    template = models.CharField(max_length=100, blank=True)  # Son nom, tel qu'il était.
    starts_on = models.DateField()
    ends_on = models.DateField()
    # Vide : toute la société.
    establishment = models.ForeignKey(
        Establishment, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    sha256 = models.CharField(max_length=64)
    size = models.PositiveIntegerField()
    # Dernier numéro validé par journal et exercice au moment de l'export.
    marks = models.JSONField(default=dict, blank=True)
    note = models.CharField(max_length=1000, blank=True)

    class Meta:
        indexes = [
            models.Index(fields=["organisation", "ledger", "-created_at"], name="acc_export_recent")
        ]
        constraints = [org_id("export")]

    def __str__(self):
        return f"{self.kind} {self.starts_on} {self.ends_on}"


class InventoryWork(TenantModel):
    """Réponse donnée à un travail d'inventaire (12.2) : fait, ou sans objet avec un motif."""

    class State(models.TextChoices):
        DONE = "fait"
        NONE = "sans_objet"

    year = models.ForeignKey(FiscalYear, on_delete=models.PROTECT, related_name="works")
    code = models.CharField(max_length=30)
    state = models.CharField(max_length=20, choices=State)
    reason = models.CharField(max_length=300, blank=True)

    class Meta:
        constraints = [
            org_id("inventory_work"),
            models.UniqueConstraint(
                fields=["organisation", "year", "code"], name="accounting_work_once"
            ),
            models.CheckConstraint(
                condition=Q(state="fait") | ~Q(reason=""), name="accounting_work_reason"
            ),
        ]

    def __str__(self):
        return f"{self.code} ({self.state})"


class YearNote(TenantModel):
    """Texte d'une note annexe : les montants, eux, se calculent (RG-ETA-05)."""

    year = models.ForeignKey(FiscalYear, on_delete=models.PROTECT, related_name="notes")
    code = models.CharField(max_length=30)
    text = models.TextField()

    class Meta:
        constraints = [
            org_id("year_note"),
            models.UniqueConstraint(
                fields=["organisation", "year", "code"], name="accounting_note_once"
            ),
        ]

    def __str__(self):
        return self.code


class OpeningLine(TenantModel):
    """À-nouveau définitif : un solde du bilan de clôture, repris au premier jour suivant (12.3).

    Les soldes se cumulent d'un exercice à l'autre : ces lignes prouvent la reprise, elles ne
    s'ajoutent à aucun compte (décision 0078)."""

    # Exercice clôturé ; ses soldes ouvrent le suivant.
    year = models.ForeignKey(FiscalYear, on_delete=models.PROTECT, related_name="openings")
    position = models.PositiveIntegerField()
    account = models.ForeignKey(Account, on_delete=models.PROTECT, related_name="+")
    third_party = models.ForeignKey(
        ThirdParty, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    establishment = models.ForeignKey(Establishment, on_delete=models.PROTECT, related_name="+")
    # Ligne encore ouverte d'un tiers ; vide pour le solde d'un compte.
    source = models.ForeignKey(
        EntryLine, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    debit = models.DecimalField(max_digits=20, decimal_places=4, default=0)
    credit = models.DecimalField(max_digits=20, decimal_places=4, default=0)
    currency = models.CharField(max_length=3, blank=True)
    # Positif au débit, négatif au crédit.
    original_amount = models.DecimalField(max_digits=20, decimal_places=4, null=True, blank=True)

    class Meta:
        ordering = ["position"]
        constraints = [
            org_id("opening_line"),
            models.UniqueConstraint(
                fields=["organisation", "year", "position"], name="accounting_opening_position"
            ),
        ]

    def __str__(self):
        return f"{self.account_id} {self.debit or -self.credit}"


class AssetFamily(TenantModel):
    """Famille d'immobilisations : comptes et plan proposés à chaque nouvelle fiche (18.2)."""

    class Status(models.TextChoices):
        ACTIVE = "actif"
        ARCHIVED = "archive"

    class Method(models.TextChoices):
        LINEAR = "lineaire"
        NONE = "non_amortissable"  # Un terrain, par exemple.

    ledger = models.ForeignKey(Ledger, on_delete=models.PROTECT, related_name="asset_families")
    label = models.CharField(max_length=100)
    method = models.CharField(max_length=20, choices=Method, default=Method.LINEAR)
    # En mois ; choisie par l'entreprise, jamais proposée par Nodinno.
    months = models.PositiveSmallIntegerField(null=True, blank=True)
    asset_account = models.ForeignKey(Account, on_delete=models.PROTECT, related_name="+")
    depreciation_account = models.ForeignKey(
        Account, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    charge_account = models.ForeignKey(
        Account, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    status = models.CharField(max_length=20, choices=Status, default=Status.ACTIVE)
    version = models.PositiveIntegerField(default=1)

    class Meta:
        constraints = [
            org_id("asset_family"),
            models.UniqueConstraint(
                fields=["organisation", "ledger", "label"], name="accounting_asset_family_label"
            ),
            models.CheckConstraint(
                condition=Q(method="non_amortissable", months__isnull=True)
                | Q(
                    method="lineaire",
                    months__gt=0,
                    depreciation_account__isnull=False,
                    charge_account__isnull=False,
                ),
                name="accounting_asset_family_plan",
            ),
        ]

    def __str__(self):
        return self.label


class Asset(TenantModel):
    """Immobilisation (12.1). Sa valeur est la somme de ses coûts ; son plan est dans ses
    composants."""

    class Status(models.TextChoices):
        PENDING = "en_cours"
        IN_SERVICE = "en_service"
        DISPOSED = "sortie"

    class Exit(models.TextChoices):
        SALE = "cession"
        SCRAP = "rebut"

    ledger = models.ForeignKey(Ledger, on_delete=models.PROTECT, related_name="assets")
    family = models.ForeignKey(AssetFamily, on_delete=models.PROTECT, related_name="assets")
    code = models.CharField(max_length=40)
    label = models.CharField(max_length=200)
    establishment = models.ForeignKey(Establishment, on_delete=models.PROTECT, related_name="+")
    # Service qui porte la dotation.
    department = models.ForeignKey(Department, on_delete=models.PROTECT, related_name="+")
    location = models.CharField(max_length=100, blank=True)
    serial_number = models.CharField(max_length=100, blank=True)
    note = models.CharField(max_length=500, blank=True)
    photo = models.ForeignKey(
        StoredFile, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    # Compte qui porte sa valeur : un compte d'immobilisations en cours, puis le définitif.
    account = models.ForeignKey(Account, on_delete=models.PROTECT, related_name="+")
    acquired_on = models.DateField()
    in_service_on = models.DateField(null=True, blank=True)
    # Virement du compte d'en cours au compte définitif.
    service_entry = models.ForeignKey(
        Entry, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    cost = models.DecimalField(max_digits=20, decimal_places=4)
    status = models.CharField(max_length=20, choices=Status, default=Status.PENDING)
    exit_kind = models.CharField(max_length=20, choices=Exit, blank=True)
    exit_on = models.DateField(null=True, blank=True)
    # Hors taxe : la taxe se compte avec la facture de vente.
    exit_price = models.DecimalField(max_digits=20, decimal_places=4, null=True, blank=True)
    exit_reason = models.CharField(max_length=300, blank=True)
    exit_entry = models.ForeignKey(
        Entry, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    version = models.PositiveIntegerField(default=1)

    class Meta:
        constraints = [
            org_id("asset"),
            models.UniqueConstraint(
                fields=["organisation", "ledger", "code"], name="accounting_asset_code"
            ),
            models.CheckConstraint(condition=Q(cost__gt=0), name="accounting_asset_cost"),
            models.CheckConstraint(
                condition=Q(status="en_cours", in_service_on__isnull=True)
                | (~Q(status="en_cours") & Q(in_service_on__gte=F("acquired_on"))),
                name="accounting_asset_service",
            ),
            models.CheckConstraint(
                condition=(
                    Q(status="sortie", exit_on__isnull=False, exit_entry__isnull=False)
                    & ~Q(exit_kind="")
                )
                | (~Q(status="sortie") & Q(exit_on__isnull=True, exit_kind="")),
                name="accounting_asset_exit",
            ),
        ]

    def __str__(self):
        return f"{self.code} {self.label}"


class AssetCost(TenantModel):
    """Ce qui fait la valeur d'entrée : le prix d'achat et ses frais accessoires (12.1)."""

    class Kind(models.TextChoices):
        PRICE = "achat"
        FEES = "frais"

    asset = models.ForeignKey(Asset, on_delete=models.CASCADE, related_name="costs")
    position = models.PositiveSmallIntegerField()
    kind = models.CharField(max_length=20, choices=Kind, default=Kind.PRICE)
    label = models.CharField(max_length=200, blank=True)
    amount = models.DecimalField(max_digits=20, decimal_places=4)
    # Ligne d'écriture qui l'a compté ; vide pour un bien repris de l'ancien système.
    line = models.ForeignKey(
        EntryLine, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )

    class Meta:
        ordering = ["position"]
        constraints = [
            org_id("asset_cost"),
            models.UniqueConstraint(
                fields=["organisation", "asset", "position"], name="accounting_asset_cost_position"
            ),
            models.CheckConstraint(condition=Q(amount__gt=0), name="accounting_asset_cost_amount"),
        ]

    def __str__(self):
        return f"{self.asset_id} {self.amount}"


class AssetComponent(TenantModel):
    """Élément à durée propre, comme l'ascenseur d'un bâtiment. Un bien simple n'en a qu'un.

    Le plan court depuis `plan_from`, sur `plan_months`, à partir de `carried` déjà amorti : une
    reprise ou un changement de durée ne change donc que l'avenir (RG-IMM-02)."""

    asset = models.ForeignKey(Asset, on_delete=models.CASCADE, related_name="components")
    position = models.PositiveSmallIntegerField()
    label = models.CharField(max_length=200)
    cost = models.DecimalField(max_digits=20, decimal_places=4)
    residual = models.DecimalField(max_digits=20, decimal_places=4, default=0)
    method = models.CharField(max_length=20, choices=AssetFamily.Method)
    months = models.PositiveSmallIntegerField(null=True, blank=True)
    # Amorti avant le premier mois tenu dans Nodinno.
    opening = models.DecimalField(max_digits=20, decimal_places=4, default=0)
    plan_from = models.DateField(null=True, blank=True)
    plan_months = models.PositiveSmallIntegerField(null=True, blank=True)
    carried = models.DecimalField(max_digits=20, decimal_places=4, default=0)
    depreciation_account = models.ForeignKey(
        Account, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    charge_account = models.ForeignKey(
        Account, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )

    class Meta:
        ordering = ["position"]
        constraints = [
            org_id("asset_component"),
            models.UniqueConstraint(
                fields=["organisation", "asset", "position"],
                name="accounting_asset_component_position",
            ),
            models.CheckConstraint(
                condition=Q(cost__gt=0, residual__gte=0, opening__gte=0, carried__gte=0)
                & Q(residual__lte=F("cost"))
                & Q(opening__lte=F("cost") - F("residual"))
                & Q(carried__lte=F("cost") - F("residual")),
                name="accounting_asset_component_amounts",
            ),
            models.CheckConstraint(
                condition=Q(method="non_amortissable", months__isnull=True, opening=0)
                | Q(
                    method="lineaire",
                    months__gt=0,
                    depreciation_account__isnull=False,
                    charge_account__isnull=False,
                ),
                name="accounting_asset_component_plan",
            ),
        ]

    def __str__(self):
        return self.label


class Depreciation(TenantModel):
    """Dotation d'un composant, passée dans une période par une écriture."""

    component = models.ForeignKey(
        AssetComponent, on_delete=models.PROTECT, related_name="depreciations"
    )
    period = models.ForeignKey(Period, on_delete=models.PROTECT, related_name="depreciations")
    amount = models.DecimalField(max_digits=20, decimal_places=4)
    entry = models.ForeignKey(Entry, on_delete=models.PROTECT, related_name="depreciations")
    # Faux : son écriture a été corrigée ; la dotation est à refaire.
    active = models.BooleanField(default=True)

    class Meta:
        constraints = [
            org_id("depreciation"),
            models.UniqueConstraint(
                fields=["organisation", "component", "entry"],
                name="accounting_depreciation_once",
            ),
            models.CheckConstraint(
                condition=Q(amount__gt=0), name="accounting_depreciation_amount"
            ),
        ]

    def __str__(self):
        return f"{self.component_id} {self.amount}"


class AssetCount(TenantModel):
    """Inventaire physique des immobilisations d'un établissement, au téléphone (12.1)."""

    ledger = models.ForeignKey(Ledger, on_delete=models.PROTECT, related_name="asset_counts")
    establishment = models.ForeignKey(Establishment, on_delete=models.PROTECT, related_name="+")
    started_on = models.DateField()
    closed_at = models.DateTimeField(null=True, blank=True)
    closed_by = models.ForeignKey(
        User, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )

    class Meta:
        constraints = [
            org_id("asset_count"),
            models.UniqueConstraint(
                fields=["organisation", "establishment"],
                condition=Q(closed_at__isnull=True),
                name="accounting_asset_count_open",
            ),
        ]

    def __str__(self):
        return f"{self.establishment_id} {self.started_on}"


class AssetSighting(TenantModel):
    """Un bien vu pendant un inventaire physique."""

    class State(models.TextChoices):
        GOOD = "bon"
        DAMAGED = "abime"
        MISSING = "absent"  # Cherché, et pas trouvé.

    count = models.ForeignKey(AssetCount, on_delete=models.CASCADE, related_name="sightings")
    asset = models.ForeignKey(Asset, on_delete=models.PROTECT, related_name="sightings")
    state = models.CharField(max_length=20, choices=State)
    location = models.CharField(max_length=100, blank=True)
    note = models.CharField(max_length=300, blank=True)

    class Meta:
        constraints = [
            org_id("asset_sighting"),
            models.UniqueConstraint(
                fields=["organisation", "count", "asset"], name="accounting_asset_sighting_once"
            ),
        ]

    def __str__(self):
        return f"{self.asset_id} {self.state}"


class Budget(TenantModel):
    """Version du budget d'un établissement pour un exercice (11.5). Approuvée, elle est figée."""

    class Status(models.TextChoices):
        DRAFT = "brouillon"
        APPROVED = "approuve"
        REPLACED = "remplace"

    ledger = models.ForeignKey(Ledger, on_delete=models.PROTECT, related_name="budgets")
    year = models.ForeignKey(FiscalYear, on_delete=models.PROTECT, related_name="budgets")
    establishment = models.ForeignKey(Establishment, on_delete=models.PROTECT, related_name="+")
    number = models.PositiveSmallIntegerField()
    status = models.CharField(max_length=20, choices=Status, default=Status.DRAFT)
    note = models.CharField(max_length=300, blank=True)
    # Qui a touché à la version : une autre personne l'approuve.
    authors = models.JSONField(default=list, blank=True)
    approved_at = models.DateTimeField(null=True, blank=True)
    approved_by = models.ForeignKey(
        User, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    version = models.PositiveIntegerField(default=1)

    class Meta:
        constraints = [
            org_id("budget"),
            models.UniqueConstraint(
                fields=["organisation", "year", "establishment", "number"],
                name="accounting_budget_number",
            ),
            models.UniqueConstraint(
                fields=["organisation", "year", "establishment"],
                condition=Q(status="approuve"),
                name="accounting_budget_approved",
            ),
            models.UniqueConstraint(
                fields=["organisation", "year", "establishment"],
                condition=Q(status="brouillon"),
                name="accounting_budget_draft",
            ),
            models.CheckConstraint(
                condition=Q(status="brouillon", approved_at__isnull=True)
                | (~Q(status="brouillon") & Q(approved_at__isnull=False)),
                name="accounting_budget_approval",
            ),
        ]

    def __str__(self):
        return f"{self.year_id} v{self.number}"


class BudgetLine(TenantModel):
    """Montant prévu d'un mois, pour un service et un compte ou groupe de comptes. Positif : une
    charge ou un produit ; un négatif reste possible (une reprise)."""

    budget = models.ForeignKey(Budget, on_delete=models.CASCADE, related_name="lines")
    # Vide : comptes 8, qui ne suivent pas toujours un service.
    department = models.ForeignKey(
        Department, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    prefix = models.CharField(max_length=12)  # Début des numéros de compte : « 605 ».
    month = models.DateField()  # Premier jour du mois.
    amount = models.DecimalField(max_digits=20, decimal_places=4)

    class Meta:
        constraints = [
            org_id("budget_line"),
            models.UniqueConstraint(
                fields=["organisation", "budget", "department", "prefix", "month"],
                nulls_distinct=False,
                name="accounting_budget_line_once",
            ),
            models.CheckConstraint(
                condition=Q(prefix__regex=r"^[678][0-9]{1,11}$"), name="accounting_budget_prefix"
            ),
        ]

    def __str__(self):
        return f"{self.prefix} {self.month}"


class BudgetAlert(TenantModel):
    """Dépassement déjà signalé : une seule alerte par ligne et par mois (11.5)."""

    line = models.OneToOneField(BudgetLine, on_delete=models.CASCADE, related_name="alert")
    actual = models.DecimalField(max_digits=20, decimal_places=4)

    class Meta:
        constraints = [org_id("budget_alert")]

    def __str__(self):
        return f"{self.line_id} {self.actual}"


class CashSchedule(TenantModel):
    """Échéance répétée de la prévision de trésorerie : paie, taxe, loyer, emprunt (9.4)."""

    class Kind(models.TextChoices):
        PAYROLL = "paie"
        TAX = "taxe"
        RENT = "loyer"
        LOAN = "emprunt"
        OTHER = "autre"

    class Frequency(models.TextChoices):
        ONCE = "une_fois"
        WEEKLY = "semaine"
        MONTHLY = "mois"
        QUARTERLY = "trimestre"
        YEARLY = "annee"

    ledger = models.ForeignKey(Ledger, on_delete=models.PROTECT, related_name="cash_schedules")
    kind = models.CharField(max_length=20, choices=Kind)
    label = models.CharField(max_length=200)
    incoming = models.BooleanField(default=False)
    amount = models.DecimalField(max_digits=20, decimal_places=4)
    currency = models.CharField(max_length=3)
    frequency = models.CharField(max_length=20, choices=Frequency)
    first_on = models.DateField()
    last_on = models.DateField(null=True, blank=True)
    version = models.PositiveIntegerField(default=1)

    class Meta:
        constraints = [
            org_id("cash_schedule"),
            models.CheckConstraint(
                condition=Q(amount__gt=0)
                & (Q(last_on__isnull=True) | Q(last_on__gte=F("first_on"))),
                name="accounting_cash_schedule_figures",
            ),
        ]

    def __str__(self):
        return self.label


class Consolidation(TenantModel):
    """Consolidation de gestion, sans valeur légale (13.4) : sociétés, période et devise."""

    # Société qui la tient : sa table de correspondance sert à toutes.
    ledger = models.ForeignKey(Ledger, on_delete=models.PROTECT, related_name="consolidations")
    label = models.CharField(max_length=100)
    starts_on = models.DateField()
    ends_on = models.DateField()
    currency = models.CharField(max_length=3)
    version = models.PositiveIntegerField(default=1)

    class Meta:
        constraints = [
            org_id("consolidation"),
            models.UniqueConstraint(
                fields=["organisation", "ledger", "label"], name="accounting_consolidation_label"
            ),
            models.CheckConstraint(
                condition=Q(ends_on__gt=F("starts_on")), name="accounting_consolidation_dates"
            ),
        ]

    def __str__(self):
        return self.label


class ConsolidationMember(TenantModel):
    consolidation = models.ForeignKey(
        Consolidation, on_delete=models.CASCADE, related_name="members"
    )
    ledger = models.ForeignKey(Ledger, on_delete=models.PROTECT, related_name="+")

    class Meta:
        constraints = [
            org_id("consolidation_member"),
            models.UniqueConstraint(
                fields=["organisation", "consolidation", "ledger"],
                name="accounting_consolidation_member_once",
            ),
        ]

    def __str__(self):
        return f"{self.consolidation_id} {self.ledger_id}"


class GroupParty(TenantModel):
    """Tiers qui est une autre société de l'organisation : ses opérations sont réciproques."""

    third_party = models.OneToOneField(
        ThirdParty, on_delete=models.CASCADE, related_name="group_company"
    )
    ledger = models.ForeignKey(Ledger, on_delete=models.PROTECT, related_name="known_as")

    class Meta:
        constraints = [org_id("group_party")]

    def __str__(self):
        return f"{self.third_party_id} = {self.ledger_id}"


class Elimination(TenantModel):
    """Opération réciproque retirée, confirmée par le comptable (13.4)."""

    class Kind(models.TextChoices):
        BALANCES = "creances_dettes"
        RESULT = "produits_charges"

    consolidation = models.ForeignKey(
        Consolidation, on_delete=models.CASCADE, related_name="eliminations"
    )
    kind = models.CharField(max_length=20, choices=Kind)
    # La société qui a la créance ou le produit, puis celle qui a la dette ou la charge.
    creditor = models.ForeignKey(Ledger, on_delete=models.PROTECT, related_name="+")
    debtor = models.ForeignKey(Ledger, on_delete=models.PROTECT, related_name="+")
    # Dans la devise de la consolidation : le plus petit des deux côtés.
    amount = models.DecimalField(max_digits=20, decimal_places=4)
    # Ce que chaque compte perd : [{ledger_id, number, label, amount}], débits positifs.
    parts = models.JSONField()
    gap = models.DecimalField(max_digits=20, decimal_places=4, default=0)
    reason = models.CharField(max_length=300, blank=True)

    class Meta:
        constraints = [
            org_id("elimination"),
            models.UniqueConstraint(
                fields=["organisation", "consolidation", "kind", "creditor", "debtor"],
                name="accounting_elimination_once",
            ),
            models.CheckConstraint(
                condition=Q(amount__gt=0) & ~Q(creditor=F("debtor")),
                name="accounting_elimination_amount",
            ),
            # Un écart entre les deux sociétés s'explique.
            models.CheckConstraint(
                condition=Q(gap=0) | ~Q(reason=""), name="accounting_elimination_reason"
            ),
        ]

    def __str__(self):
        return f"{self.kind} {self.amount}"
