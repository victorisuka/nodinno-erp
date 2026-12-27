"""Tables des ressources humaines : salariés, services, fonctions, affectations, contrats, documents
et règles sociales (spécifications RH, sections 3 et 13.3).

Le salarié appartient à l'organisation, pas à un établissement : il y travaille par ses
affectations. Ses données privées et de paiement sont dans des tables à part, chiffrées (R8).
"""

from django.conf import settings
from django.db import models
from django.db.models import Q

from apps.core.models import Establishment, LegalEntity, Membership, StoredFile, TenantModel


class ListStatus(models.TextChoices):
    ACTIVE = "actif"
    ARCHIVED = "archive"


def org_id(name):
    """Unicité (organisation, id) : elle porte les clés étrangères composées (A7)."""
    return models.UniqueConstraint(fields=["organisation", "id"], name=f"hr_{name}_org_id")


def person(**options):
    return models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+", **options
    )


class EmployeeCounter(TenantModel):
    """Dernier matricule donné par l'ERP ; un matricule ne sert jamais deux fois (3.1)."""

    last_number = models.PositiveIntegerField(default=0)

    class Meta:
        constraints = [
            org_id("employee_counter"),
            models.UniqueConstraint(fields=["organisation"], name="hr_employee_counter_once"),
        ]

    def __str__(self):
        return str(self.last_number)


class Employee(TenantModel):
    """Dossier d'un salarié : ce que l'annuaire montre. Un seul par organisation (RG-SAL-01)."""

    number = models.CharField(max_length=30)  # Matricule : ne change plus, ne resert jamais.
    first_name = models.CharField(max_length=150)
    last_name = models.CharField(max_length=150)
    phone = models.CharField(max_length=30, blank=True)
    photo = models.ForeignKey(
        StoredFile, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    # Compte de la personne, si elle en a un : l'un et l'autre ne servent qu'une fois (RG-SAL-02).
    membership = models.ForeignKey(
        Membership, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    status = models.CharField(max_length=20, choices=ListStatus, default=ListStatus.ACTIVE)
    search_text = models.CharField(max_length=300)
    version = models.PositiveIntegerField(default=1)

    class Meta:
        constraints = [
            org_id("employee"),
            models.UniqueConstraint(fields=["organisation", "number"], name="hr_employee_number"),
            models.UniqueConstraint(
                fields=["organisation", "membership"], name="hr_employee_membership"
            ),
        ]
        indexes = [models.Index(fields=["organisation", "search_text"], name="hr_employee_search")]

    def __str__(self):
        return f"{self.first_name} {self.last_name}".strip()


class EmployeePrivate(TenantModel):
    """Naissance, adresse, pièce d'identité, famille : un seul bloc chiffré, jamais dans une
    liste ; chaque lecture est journalisée (10.3)."""

    employee = models.ForeignKey(Employee, on_delete=models.PROTECT, related_name="+")
    payload_encrypted = models.TextField()
    version = models.PositiveIntegerField(default=1)

    class Meta:
        constraints = [
            org_id("employee_private"),
            models.UniqueConstraint(
                fields=["organisation", "employee"], name="hr_employee_private_once"
            ),
        ]

    def __str__(self):
        return str(self.employee_id)


class EmployeeBank(TenantModel):
    """Compte bancaire ou de paiement mobile, chiffré ; sans effet avant l'accord d'une autre
    personne (15.3). L'ancien reste, remplacé."""

    class Kind(models.TextChoices):
        BANK = "banque"
        MOBILE = "mobile"

    class Status(models.TextChoices):
        PENDING = "en_attente"
        ACTIVE = "en_vigueur"
        REPLACED = "remplace"
        REJECTED = "refuse"

    employee = models.ForeignKey(Employee, on_delete=models.PROTECT, related_name="bank_accounts")
    kind = models.CharField(max_length=20, choices=Kind)
    details_encrypted = models.TextField()
    hint = models.CharField(max_length=4)  # Les derniers caractères, seuls affichés.
    status = models.CharField(max_length=20, choices=Status, default=Status.PENDING)
    proposed_by = person()
    decided_by = person(null=True, blank=True)
    decided_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            org_id("employee_bank"),
            models.UniqueConstraint(
                fields=["organisation", "employee"],
                condition=Q(status="en_attente"),
                name="hr_bank_pending",
            ),
            models.UniqueConstraint(
                fields=["organisation", "employee"],
                condition=Q(status="en_vigueur"),
                name="hr_bank_active",
            ),
        ]

    def __str__(self):
        return f"…{self.hint}"


class Department(TenantModel):
    """Service d'un établissement : étages, salle, cuisine… Son chef n'y voit que son équipe."""

    establishment = models.ForeignKey(Establishment, on_delete=models.PROTECT, related_name="+")
    name = models.CharField(max_length=80)
    manager = models.ForeignKey(
        Employee, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    status = models.CharField(max_length=20, choices=ListStatus, default=ListStatus.ACTIVE)
    version = models.PositiveIntegerField(default=1)

    class Meta:
        constraints = [
            org_id("department"),
            models.UniqueConstraint(
                "organisation",
                "establishment",
                models.functions.Lower("name"),
                condition=Q(status="actif"),
                name="hr_department_name",
            ),
        ]

    def __str__(self):
        return self.name


class Position(TenantModel):
    """Fonction occupée, commune à l'organisation : réceptionniste, commis de cuisine…"""

    name = models.CharField(max_length=80)
    # Catégorie professionnelle de la convention applicable : du texte, aucune n'est fournie.
    category = models.CharField(max_length=60, blank=True)
    status = models.CharField(max_length=20, choices=ListStatus, default=ListStatus.ACTIVE)
    version = models.PositiveIntegerField(default=1)

    class Meta:
        constraints = [
            org_id("position"),
            models.UniqueConstraint(
                "organisation",
                models.functions.Lower("name"),
                condition=Q(status="actif"),
                name="hr_position_name",
            ),
        ]

    def __str__(self):
        return self.name


class Assignment(TenantModel):
    """Où travaille un salarié, et à quoi, pendant une période. La base refuse deux affectations
    principales le même jour, et deux fois le même poste au même service."""

    employee = models.ForeignKey(Employee, on_delete=models.PROTECT, related_name="assignments")
    # Celui du service : répété ici pour filtrer sans détour ; la base vérifie l'accord des deux.
    establishment = models.ForeignKey(Establishment, on_delete=models.PROTECT, related_name="+")
    department = models.ForeignKey(Department, on_delete=models.PROTECT, related_name="+")
    position = models.ForeignKey(Position, on_delete=models.PROTECT, related_name="+")
    starts_on = models.DateField()
    ends_on = models.DateField(null=True, blank=True)  # Dernier jour compris ; vide : sans fin.
    is_main = models.BooleanField(default=True)
    # Contrat sous lequel la personne travaille ici ; vide tant qu'aucun n'est signé.
    contract = models.ForeignKey(
        "Contract", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    # L'établissement relève d'une autre société que l'employeur (RG-CTR-06).
    seconded = models.BooleanField(default=False)
    version = models.PositiveIntegerField(default=1)

    class Meta:
        constraints = [
            org_id("assignment"),
            models.CheckConstraint(
                condition=Q(ends_on__isnull=True) | Q(ends_on__gte=models.F("starts_on")),
                name="hr_assignment_period",
            ),
        ]
        indexes = [
            models.Index(fields=["organisation", "establishment"], name="hr_assignment_place")
        ]

    def __str__(self):
        return f"{self.employee_id} {self.starts_on}"


class ContractKind(models.TextChoices):
    PERMANENT = "duree_indeterminee"
    FIXED = "duree_determinee"
    DAILY = "journalier"
    TRAINEE = "stage"
    APPRENTICE = "apprentissage"


class Contract(TenantModel):
    """Accord entre un salarié et une société (H2). Signé, il est figé par la base : un changement
    crée un avenant, un nouveau terme crée un nouveau contrat (H3, RG-CTR-02)."""

    class Status(models.TextChoices):
        DRAFT = "preparation"  # Signé mais pas commencé, il y reste : « à venir » (3.4).
        ACTIVE = "actif"
        SUSPENDED = "suspendu"
        ENDED = "termine"
        ABANDONED = "abandonne"

    class TrialUnit(models.TextChoices):
        DAYS = "jours"
        MONTHS = "mois"

    class EndReason(models.TextChoices):
        TERM = "terme"
        RESIGNATION = "demission"
        DISMISSAL = "licenciement"
        AGREEMENT = "commun_accord"
        TRIAL = "fin_essai"
        RETIREMENT = "retraite"
        DEATH = "deces"
        OTHER = "autre"

    employee = models.ForeignKey(Employee, on_delete=models.PROTECT, related_name="contracts")
    legal_entity = models.ForeignKey(LegalEntity, on_delete=models.PROTECT, related_name="+")
    country = models.CharField(max_length=2)  # Celui dont les règles sociales s'appliquent.
    kind = models.CharField(max_length=20, choices=ContractKind)
    reason = models.CharField(max_length=300, blank=True)
    starts_on = models.DateField()
    ends_on = models.DateField(null=True, blank=True)  # Terme prévu, dernier jour compris.
    trial_length = models.PositiveSmallIntegerField(null=True, blank=True)
    trial_unit = models.CharField(max_length=10, choices=TrialUnit, default=TrialUnit.MONTHS)
    trial_ends_on = models.DateField(null=True, blank=True)
    family_separated = models.BooleanField(default=False)
    needs_permit = models.BooleanField(default=False)
    renews = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    status = models.CharField(max_length=20, choices=Status, default=Status.DRAFT)
    signed_on = models.DateField(null=True, blank=True)
    signed_by = person(null=True, blank=True)
    # Second contrat accepté dans la même société, avec un motif (RG-CTR-01).
    parallel = models.BooleanField(default=False)
    override_codes = models.JSONField(default=list, blank=True)
    override_reason = models.CharField(max_length=300, blank=True)
    # Dernier jour réel ; à venir tant que le contrat reste actif.
    ended_on = models.DateField(null=True, blank=True)
    end_reason = models.CharField(max_length=20, choices=EndReason, blank=True)
    version = models.PositiveIntegerField(default=1)

    class Meta:
        constraints = [
            org_id("contract"),
            models.CheckConstraint(
                condition=(Q(ends_on__isnull=True) | Q(ends_on__gte=models.F("starts_on")))
                & (Q(ended_on__isnull=True) | Q(ended_on__gte=models.F("starts_on"))),
                name="hr_contract_period",
            ),
        ]

    def __str__(self):
        return f"{self.kind} {self.starts_on}"


class ContractVersion(TenantModel):
    """Conditions du contrat à partir d'une date : la première, puis une par avenant."""

    contract = models.ForeignKey(Contract, on_delete=models.PROTECT, related_name="versions")
    number = models.PositiveSmallIntegerField(default=1)
    effective_on = models.DateField()
    position = models.ForeignKey(Position, on_delete=models.PROTECT, related_name="+")
    category = models.CharField(max_length=60, blank=True)
    weekly_hours = models.DecimalField(max_digits=5, decimal_places=2, null=True, blank=True)
    weekly_days = models.DecimalField(max_digits=3, decimal_places=1, null=True, blank=True)
    # Montant, devise et fréquence, chiffrés ; vide : non renseigné.
    salary_encrypted = models.TextField(blank=True)
    reason = models.CharField(max_length=300, blank=True)
    signed_on = models.DateField(null=True, blank=True)
    signed_by = person(null=True, blank=True)
    file = models.ForeignKey(
        StoredFile, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    version = models.PositiveIntegerField(default=1)

    class Meta:
        constraints = [
            org_id("contract_version"),
            models.UniqueConstraint(
                fields=["organisation", "contract", "number"], name="hr_contract_version_number"
            ),
            models.UniqueConstraint(
                fields=["organisation", "contract"],
                condition=Q(signed_on__isnull=True),
                name="hr_contract_version_draft",
            ),
        ]

    def __str__(self):
        return f"{self.contract_id} {self.number}"


class ContractSuspension(TenantModel):
    """Longue absence. Le motif n'est pas demandé : il peut être médical (H11)."""

    contract = models.ForeignKey(Contract, on_delete=models.PROTECT, related_name="suspensions")
    starts_on = models.DateField()
    resumed_on = models.DateField(null=True, blank=True)

    class Meta:
        constraints = [
            org_id("contract_suspension"),
            models.UniqueConstraint(
                fields=["organisation", "contract"],
                condition=Q(resumed_on__isnull=True),
                name="hr_contract_suspension_open",
            ),
        ]

    def __str__(self):
        return f"{self.contract_id} {self.starts_on}"


class EmployeeDocument(TenantModel):
    """Pièce classée au dossier ; qui la lit dépend de sa catégorie (3.1). Aucune n'est médicale."""

    class Category(models.TextChoices):
        DIPLOMA = "diplome"
        CERTIFICATE = "attestation"
        IDENTITY = "identite"
        PERMIT = "permis_travail"
        SOCIAL = "affiliation"
        DISCIPLINE = "discipline"
        OTHER = "autre"

    employee = models.ForeignKey(Employee, on_delete=models.PROTECT, related_name="documents")
    category = models.CharField(max_length=20, choices=Category)
    name = models.CharField(max_length=120)
    issued_on = models.DateField(null=True, blank=True)
    expires_on = models.DateField(null=True, blank=True)
    file = models.ForeignKey(StoredFile, on_delete=models.PROTECT, related_name="+")
    added_by = person()

    class Meta:
        constraints = [org_id("employee_document")]

    def __str__(self):
        return self.name


class SocialRule(TenantModel):
    """Règle de travail d'un pays, ou d'une seule société, validée par une personne à partir d'une
    date (H7). Aucune n'existe au départ ; une règle validée ne change plus, une autre la suit."""

    country = models.CharField(max_length=2)
    legal_entity = models.ForeignKey(
        LegalEntity, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    code = models.CharField(max_length=40)
    value = models.PositiveIntegerField()
    valid_from = models.DateField()
    valid_to = models.DateField(null=True, blank=True)  # Dernier jour compris.
    source = models.CharField(max_length=300)
    validated_by = person()
    withdrawn = models.BooleanField(default=False)

    class Meta:
        constraints = [org_id("social_rule")]

    def __str__(self):
        return f"{self.country} {self.code}"


class DocumentTemplate(TenantModel):
    """Texte d'un contrat, d'un avenant ou d'une attestation, par pays. L'ERP n'en fournit aucun :
    le client et son conseil en gardent la responsabilité (14.2)."""

    class Target(models.TextChoices):
        PERMANENT = "duree_indeterminee"
        FIXED = "duree_determinee"
        DAILY = "journalier"
        TRAINEE = "stage"
        APPRENTICE = "apprentissage"
        AMENDMENT = "avenant"
        EMPLOYMENT = "attestation_emploi"

    country = models.CharField(max_length=2)
    target = models.CharField(max_length=20, choices=Target)
    title = models.CharField(max_length=120)
    body = models.TextField()
    version = models.PositiveIntegerField(default=1)

    class Meta:
        constraints = [
            org_id("document_template"),
            models.UniqueConstraint(
                fields=["organisation", "country", "target"], name="hr_document_template_once"
            ),
        ]

    def __str__(self):
        return self.title


class DeadlineNotice(TenantModel):
    """Alerte déjà envoyée pour une échéance : chaque palier ne se signale qu'une fois."""

    class Kind(models.TextChoices):
        TRIAL = "essai"
        TERM = "terme"
        DOCUMENT = "document"

    kind = models.CharField(max_length=20, choices=Kind)
    object_id = models.UUIDField()
    due_on = models.DateField()
    days = models.PositiveSmallIntegerField()

    class Meta:
        constraints = [
            org_id("deadline_notice"),
            models.UniqueConstraint(
                fields=["organisation", "kind", "object_id", "due_on", "days"],
                name="hr_deadline_notice_once",
            ),
        ]

    def __str__(self):
        return f"{self.kind} {self.due_on}"
