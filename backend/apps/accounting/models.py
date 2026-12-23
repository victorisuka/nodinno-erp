"""Tables de la comptabilité : dossier, plan, journaux, exercices (spécifications, section 17)."""

from django.db import models
from django.db.models import F, Q

from apps.core.models import LegalEntity, TenantModel, User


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
