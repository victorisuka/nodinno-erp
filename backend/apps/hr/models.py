"""Tables des ressources humaines : salariés, services, affectations, contrats, documents, planning
et règles sociales (spécifications RH, sections 3, 4 et 13.3).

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
        END = "fin_contrat"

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
        # Pointage : personne et jour ; `days` porte la minute du jour où commence le créneau.
        NO_SHOW = "non_pointe"
        NO_EXIT = "sans_depart"
        # Service et lundi : feuilles de la semaine passée à valider.
        SHEETS = "feuilles"
        # Période de paie qui finit dans trois jours.
        PAYROLL = "paie"
        CERTIFICATE = "certification"
        TASK = "tache"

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


# Planning (section 4).


class ShiftPattern(TenantModel):
    """Horaire courant d'un établissement : matin, nuit, coupure… L'ERP n'en fournit aucun."""

    establishment = models.ForeignKey(Establishment, on_delete=models.PROTECT, related_name="+")
    name = models.CharField(max_length=40)
    # Repère imprimé, lisible sans couleur (12.3).
    letter = models.CharField(max_length=3)
    # Un tronçon, ou deux pour une coupure : début, fin et pause en minutes.
    segments = models.JSONField()
    status = models.CharField(max_length=20, choices=ListStatus, default=ListStatus.ACTIVE)
    version = models.PositiveIntegerField(default=1)

    class Meta:
        constraints = [
            org_id("shift_pattern"),
            models.UniqueConstraint(
                "organisation",
                "establishment",
                models.functions.Lower("name"),
                condition=Q(status="actif"),
                name="hr_shift_pattern_name",
            ),
        ]

    def __str__(self):
        return self.name


class NeedSource(models.TextChoices):
    """Prévisions d'un autre module dont se déduit un besoin (4.2)."""

    ROOMS = "menage"  # Départs et recouches.
    DESK = "reception"  # Arrivées et départs.
    COVERS = "couverts"
    EVENTS = "evenements"  # Personnel demandé sur une fiche diffusée.


class StaffingRule(TenantModel):
    """Comment un service déduit son besoin d'une prévision. Points et capacité se mesurent dans
    l'hôtel : aucune valeur n'est proposée."""

    department = models.ForeignKey(Department, on_delete=models.PROTECT, related_name="+")
    source = models.CharField(max_length=20, choices=NeedSource)
    # Point de vente, cité sans clé étrangère ; vide : tous ceux de l'établissement.
    outlet_ref = models.UUIDField(null=True, blank=True)
    outlet_name = models.CharField(max_length=100, blank=True)
    team = models.CharField(max_length=20, blank=True)  # Équipe de la fiche d'événement.
    position = models.ForeignKey(
        Position, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    # Par personne et par jour : points de ménage, arrivées et départs, ou couverts.
    capacity = models.DecimalField(max_digits=8, decimal_places=2, null=True, blank=True)
    departure_points = models.DecimalField(max_digits=6, decimal_places=2, null=True, blank=True)
    stayover_points = models.DecimalField(max_digits=6, decimal_places=2, null=True, blank=True)
    # Heures du besoin proposé ; celles d'un événement viennent de sa fiche.
    starts_at = models.TimeField(null=True, blank=True)
    ends_at = models.TimeField(null=True, blank=True)
    version = models.PositiveIntegerField(default=1)

    class Meta:
        constraints = [
            org_id("staffing_rule"),
            models.UniqueConstraint(
                fields=["organisation", "department", "source", "outlet_ref", "team", "position"],
                name="hr_staffing_rule_once",
                nulls_distinct=False,
            ),
            models.CheckConstraint(
                condition=(
                    Q(source="evenements", capacity__isnull=True, starts_at__isnull=True)
                    & ~Q(team="")
                )
                | (
                    ~Q(source="evenements")
                    & Q(capacity__isnull=False, capacity__gt=0, team="")
                    & Q(starts_at__isnull=False, ends_at__isnull=False)
                ),
                name="hr_staffing_rule_content",
            ),
            models.CheckConstraint(
                condition=~Q(source="menage") | Q(departure_points__gte=0, stayover_points__gte=0),
                name="hr_staffing_rule_points",
            ),
        ]

    def __str__(self):
        return f"{self.department_id} {self.source}"


class StaffingNeed(TenantModel):
    """Nombre de personnes attendues dans un service, un jour, entre deux heures (4.2)."""

    department = models.ForeignKey(Department, on_delete=models.PROTECT, related_name="+")
    work_date = models.DateField()
    starts_at = models.TimeField()
    ends_at = models.TimeField()  # Avant le début : le lendemain.
    position = models.ForeignKey(
        Position, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    required = models.PositiveSmallIntegerField()
    # Proposition acceptée : d'où elle vient, et ce qu'elle disait. Vide : saisi à la main.
    source = models.CharField(max_length=20, choices=NeedSource, blank=True)
    suggested = models.PositiveSmallIntegerField(null=True, blank=True)

    class Meta:
        constraints = [
            org_id("staffing_need"),
            models.CheckConstraint(condition=Q(required__gt=0), name="hr_staffing_need_required"),
        ]
        indexes = [
            models.Index(fields=["organisation", "department", "work_date"], name="hr_need_day")
        ]

    def __str__(self):
        return f"{self.work_date} {self.required}"


class Schedule(TenantModel):
    """Planning d'un service pour une semaine. Publié, il est figé : un changement prépare une
    nouvelle version, et l'ancienne reste lisible (RG-PLN-03)."""

    class Status(models.TextChoices):
        DRAFT = "brouillon"
        PUBLISHED = "publie"
        REPLACED = "remplace"

    department = models.ForeignKey(Department, on_delete=models.PROTECT, related_name="+")
    week = models.DateField()  # Le lundi.
    number = models.PositiveSmallIntegerField(default=1)
    status = models.CharField(max_length=20, choices=Status, default=Status.DRAFT)
    published_at = models.DateTimeField(null=True, blank=True)
    published_by = person(null=True, blank=True)
    # Alertes passées outre à la publication, avec leur motif (RG-PLN-06).
    override_codes = models.JSONField(default=list, blank=True)
    override_reason = models.CharField(max_length=300, blank=True)
    version = models.PositiveIntegerField(default=1)

    class Meta:
        constraints = [
            org_id("schedule"),
            models.CheckConstraint(condition=Q(week__iso_week_day=1), name="hr_schedule_monday"),
            models.UniqueConstraint(
                fields=["organisation", "department", "week", "number"], name="hr_schedule_number"
            ),
            models.UniqueConstraint(
                fields=["organisation", "department", "week"],
                condition=Q(status="brouillon"),
                name="hr_schedule_draft",
            ),
            models.UniqueConstraint(
                fields=["organisation", "department", "week"],
                condition=Q(status="publie"),
                name="hr_schedule_published",
            ),
        ]

    def __str__(self):
        return f"{self.week} v{self.number}"


class Shift(TenantModel):
    """Créneau : une personne, un jour, un début et une fin. Sans personne, il est à pourvoir.

    Il appartient au jour où il commence, même s'il finit le lendemain (RG-PLN-02). La base refuse
    deux créneaux en vigueur au même moment pour une personne (RG-PLN-01)."""

    schedule = models.ForeignKey(Schedule, on_delete=models.PROTECT, related_name="shifts")
    employee = models.ForeignKey(
        Employee, null=True, blank=True, on_delete=models.PROTECT, related_name="shifts"
    )
    position = models.ForeignKey(Position, on_delete=models.PROTECT, related_name="+")
    work_date = models.DateField()
    starts_at = models.DateTimeField()
    ends_at = models.DateTimeField()
    break_minutes = models.PositiveSmallIntegerField(default=0)
    letter = models.CharField(max_length=3, blank=True)
    # Vrai tant que sa version est celle qui est publiée.
    in_force = models.BooleanField(default=False)
    # Renfort d'un autre service : l'accord de son chef est exigé pour publier (RG-PLN-05).
    borrowed = models.BooleanField(default=False)
    agreed_by = person(null=True, blank=True)

    class Meta:
        constraints = [
            org_id("shift"),
            models.CheckConstraint(
                condition=Q(ends_at__gt=models.F("starts_at")), name="hr_shift_period"
            ),
        ]
        indexes = [
            models.Index(fields=["organisation", "employee", "work_date"], name="hr_shift_person")
        ]

    def __str__(self):
        return f"{self.work_date} {self.letter}"


class ScheduleNotice(TenantModel):
    """Personne touchée par une publication ; tardive, elle confirme qu'elle l'a vue (4.4)."""

    schedule = models.ForeignKey(Schedule, on_delete=models.PROTECT, related_name="notices")
    employee = models.ForeignKey(Employee, on_delete=models.PROTECT, related_name="+")
    late = models.BooleanField(default=False)
    seen_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            org_id("schedule_notice"),
            models.UniqueConstraint(
                fields=["organisation", "schedule", "employee"], name="hr_schedule_notice_once"
            ),
        ]

    def __str__(self):
        return f"{self.schedule_id} {self.employee_id}"


class ShiftSwap(TenantModel):
    """Créneau publié qu'une personne propose à un collègue ou à son service (4.5).

    Il reste à elle jusqu'à la validation du chef. `return_shift` : le créneau qu'elle demande en
    échange."""

    class Status(models.TextChoices):
        PROPOSED = "proposee"
        ACCEPTED = "acceptee"
        APPROVED = "validee"
        REFUSED = "refusee"
        WITHDRAWN = "retiree"
        EXPIRED = "expiree"

    shift = models.ForeignKey(Shift, on_delete=models.PROTECT, related_name="+")
    giver = models.ForeignKey(Employee, on_delete=models.PROTECT, related_name="+")
    # Vide : proposé à tout le service, personne n'a encore répondu.
    taker = models.ForeignKey(
        Employee, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    return_shift = models.ForeignKey(
        Shift, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    status = models.CharField(max_length=20, choices=Status, default=Status.PROPOSED)
    note = models.CharField(max_length=300, blank=True)
    accepted_at = models.DateTimeField(null=True, blank=True)
    decided_by = person(null=True, blank=True)
    decided_at = models.DateTimeField(null=True, blank=True)
    # Motif du refus, ou de l'alerte passée outre.
    reason = models.CharField(max_length=300, blank=True)
    version = models.PositiveIntegerField(default=1)

    class Meta:
        constraints = [
            org_id("shift_swap"),
            models.UniqueConstraint(
                fields=["organisation", "shift"],
                condition=Q(status__in=("proposee", "acceptee")),
                name="hr_shift_swap_one_open",
            ),
            models.CheckConstraint(
                condition=Q(taker__isnull=True) | ~Q(taker=models.F("giver")),
                name="hr_shift_swap_two",
            ),
            models.CheckConstraint(
                condition=~Q(status__in=("acceptee", "validee")) | Q(taker__isnull=False),
                name="hr_shift_swap_taker",
            ),
        ]
        indexes = [
            models.Index(fields=["organisation", "giver", "status"], name="hr_swap_giver"),
            models.Index(fields=["organisation", "taker", "status"], name="hr_swap_taker"),
        ]

    def __str__(self):
        return f"{self.shift_id} {self.status}"


# Congés et absences (section 6).


class Counter(models.TextChoices):
    """Droit compté en jours ; son solde est la somme de ses mouvements (RG-CGE-01)."""

    ANNUAL = "conge_annuel"
    RECOVERY = "recuperation"


class AbsenceType(TenantModel):
    """Type d'absence. Ceux qui portent un code viennent de l'ERP et gardent leur sens."""

    class Proof(models.TextChoices):
        NONE = "aucun"
        PAPER = "justificatif"
        MEDICAL = "certificat"
        AGREEMENT = "accord_ecrit"
        FINDING = "constat"  # Constaté par le chef : personne ne le demande.

    class Pay(models.TextChoices):
        UNKNOWN = "a_preciser"
        FULL = "totalite"
        PARTIAL = "partie"
        NONE = "non_paye"

    code = models.CharField(max_length=20, blank=True)
    name = models.CharField(max_length=60)
    counter = models.CharField(max_length=20, choices=Counter, blank=True)
    proof = models.CharField(max_length=20, choices=Proof, default=Proof.NONE)
    # Le chef lit seulement « absent » et la durée (6.1).
    discreet = models.BooleanField(default=False)
    # Soumis aux périodes fermées et au second accord ; jamais une maladie ni un événement familial.
    limited = models.BooleanField(default=True)
    max_days = models.PositiveSmallIntegerField(null=True, blank=True)  # Par événement.
    pay = models.CharField(max_length=20, choices=Pay, default=Pay.UNKNOWN)
    status = models.CharField(max_length=20, choices=ListStatus, default=ListStatus.ACTIVE)
    version = models.PositiveIntegerField(default=1)

    class Meta:
        constraints = [
            org_id("absence_type"),
            models.UniqueConstraint(
                fields=["organisation", "code"], condition=~Q(code=""), name="hr_absence_type_code"
            ),
            models.UniqueConstraint(
                "organisation",
                models.functions.Lower("name"),
                condition=Q(status="actif"),
                name="hr_absence_type_name",
            ),
        ]

    def __str__(self):
        return self.name


class Holiday(TenantModel):
    """Jour férié saisi par le client, pour tous ses établissements ou un seul."""

    establishment = models.ForeignKey(
        Establishment, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    day = models.DateField()
    name = models.CharField(max_length=80)

    class Meta:
        constraints = [
            org_id("holiday"),
            models.UniqueConstraint(
                fields=["organisation", "establishment", "day"],
                nulls_distinct=False,
                name="hr_holiday_once",
            ),
        ]

    def __str__(self):
        return f"{self.day} {self.name}"


class ClosedPeriod(TenantModel):
    """Forte saison : pas de congé, ou un nombre maximal d'absents par service (6.4)."""

    establishment = models.ForeignKey(Establishment, on_delete=models.PROTECT, related_name="+")
    department = models.ForeignKey(
        Department, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    starts_on = models.DateField()
    ends_on = models.DateField(null=True, blank=True)  # Vide : sans fin.
    max_absent = models.PositiveSmallIntegerField(default=0)  # 0 : aucun congé.
    reason = models.CharField(max_length=120)

    class Meta:
        constraints = [
            org_id("closed_period"),
            models.CheckConstraint(
                condition=Q(ends_on__isnull=True) | Q(ends_on__gte=models.F("starts_on")),
                name="hr_closed_period_dates",
            ),
        ]

    def __str__(self):
        return self.reason


class LeaveRequest(TenantModel):
    """Absence demandée ou constatée. Aucun texte libre du salarié : il pourrait être médical.

    La base refuse deux absences approuvées le même jour pour une personne (RG-CGE-05)."""

    class Status(models.TextChoices):
        ASKED = "soumise"
        OFFERED = "a_revoir"  # Le chef propose d'autres dates.
        APPROVED = "approuvee"
        REFUSED = "refusee"
        CANCELLED = "annulee"

    employee = models.ForeignKey(Employee, on_delete=models.PROTECT, related_name="leaves")
    type = models.ForeignKey(AbsenceType, on_delete=models.PROTECT, related_name="+")
    # Service au premier jour : son chef répond.
    department = models.ForeignKey(Department, on_delete=models.PROTECT, related_name="+")
    starts_on = models.DateField()
    ends_on = models.DateField()  # Dernier jour compris.
    days = models.DecimalField(max_digits=5, decimal_places=1)
    status = models.CharField(max_length=20, choices=Status, default=Status.ASKED)
    requested_by = person()
    needs_second = models.BooleanField(default=False)
    first_by = person(null=True, blank=True)
    first_at = models.DateTimeField(null=True, blank=True)
    closed_by = person(null=True, blank=True)
    closed_at = models.DateTimeField(null=True, blank=True)
    answer = models.CharField(max_length=300, blank=True)
    offered_starts_on = models.DateField(null=True, blank=True)
    offered_ends_on = models.DateField(null=True, blank=True)
    # Certificat ou accord : seulement « reçu », et quand (R6).
    proof_on = models.DateField(null=True, blank=True)
    cancel_asked = models.BooleanField(default=False)
    version = models.PositiveIntegerField(default=1)

    class Meta:
        constraints = [
            org_id("leave_request"),
            models.CheckConstraint(
                condition=Q(ends_on__gte=models.F("starts_on")), name="hr_leave_request_dates"
            ),
        ]
        indexes = [
            models.Index(fields=["organisation", "employee", "starts_on"], name="hr_leave_person")
        ]

    def __str__(self):
        return f"{self.starts_on} {self.ends_on}"


class LeaveMovement(TenantModel):
    """Ligne d'un compteur de congé ; elle ne se modifie ni ne s'efface (6.3)."""

    class Kind(models.TextChoices):
        OPENING = "reprise"
        ACCRUAL = "acquisition"
        TAKEN = "pris"
        RETURNED = "rendu"
        ADJUSTMENT = "ajustement"
        REST_WORKED = "repos_travaille"  # Repos à récupérer (RG-PTG-07) ; négatif : repris.
        SETTLED = "solde_depart"  # Transmis à la paie au départ (RG-CGE-10).

    employee = models.ForeignKey(Employee, on_delete=models.PROTECT, related_name="movements")
    counter = models.CharField(max_length=20, choices=Counter)
    kind = models.CharField(max_length=20, choices=Kind)
    days = models.DecimalField(max_digits=7, decimal_places=2)
    effective_on = models.DateField()
    contract = models.ForeignKey(
        Contract, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    month = models.DateField(null=True, blank=True)  # Premier jour du mois acquis.
    request = models.ForeignKey(
        LeaveRequest, null=True, blank=True, on_delete=models.PROTECT, related_name="movements"
    )
    timesheet = models.ForeignKey(
        "TimesheetDay", null=True, blank=True, on_delete=models.PROTECT, related_name="movements"
    )
    reason = models.CharField(max_length=300, blank=True)
    created_by = person(null=True, blank=True)  # Vide : l'ERP.

    class Meta:
        constraints = [
            org_id("leave_movement"),
            # L'acquisition d'un mois ne se crée qu'une fois par contrat (RG-CGE-02).
            models.UniqueConstraint(
                fields=["organisation", "contract", "counter", "month"],
                condition=Q(kind="acquisition"),
                name="hr_leave_accrual_once",
            ),
            models.UniqueConstraint(
                fields=["organisation", "employee", "counter"],
                condition=Q(kind="reprise"),
                name="hr_leave_opening_once",
            ),
            models.UniqueConstraint(
                fields=["organisation", "request"],
                condition=Q(kind="pris"),
                name="hr_leave_taken_once",
            ),
        ]
        indexes = [
            models.Index(
                fields=["organisation", "employee", "counter", "effective_on"],
                name="hr_leave_movement_line",
            )
        ]

    def __str__(self):
        return f"{self.effective_on} {self.days}"


# Pointage et feuilles de temps (section 5).


class ClockTerminal(TenantModel):
    """Tablette de l'entrée du personnel. Aucune session n'y est ouverte : sa clé l'identifie, et
    n'ouvre que le pointage (5.1). La base ne garde que des empreintes."""

    class Status(models.TextChoices):
        PENDING = "a_associer"
        ACTIVE = "actif"
        REVOKED = "revoque"

    establishment = models.ForeignKey(Establishment, on_delete=models.PROTECT, related_name="+")
    name = models.CharField(max_length=60)
    status = models.CharField(max_length=20, choices=Status, default=Status.PENDING)
    pairing_hash = models.CharField(max_length=64, blank=True)
    pairing_expires_at = models.DateTimeField(null=True, blank=True)
    key_hash = models.CharField(max_length=64, blank=True)
    # Ouvre ce que la tablette a chiffré sans réseau ; elle-même ne peut pas le relire (15.1).
    private_key_encrypted = models.TextField(blank=True)
    last_seen_at = models.DateTimeField(null=True, blank=True)
    pending_entries = models.PositiveIntegerField(default=0)  # Annoncés, pas encore reçus.
    version = models.PositiveIntegerField(default=1)

    class Meta:
        constraints = [
            org_id("clock_terminal"),
            models.UniqueConstraint(
                "organisation",
                "establishment",
                models.functions.Lower("name"),
                condition=~Q(status="revoque"),
                name="hr_clock_terminal_name",
            ),
            models.UniqueConstraint(
                fields=["key_hash"], condition=Q(key_hash__gt=""), name="hr_clock_terminal_key"
            ),
        ]

    def __str__(self):
        return self.name


class ClockCode(TenantModel):
    """Code personnel : il ne sert qu'à pointer. Provisoire, il se change au premier usage."""

    employee = models.ForeignKey(Employee, on_delete=models.PROTECT, related_name="+")
    code_hash = models.CharField(max_length=200)
    provisional_until = models.DateTimeField(null=True, blank=True)
    set_at = models.DateTimeField()

    class Meta:
        constraints = [
            org_id("clock_code"),
            models.UniqueConstraint(
                fields=["organisation", "employee"], name="hr_clock_code_person"
            ),
        ]

    def __str__(self):
        return str(self.employee_id)


class ClockAttempt(TenantModel):
    """Codes faux d'une personne sur une tablette : cinq la bloquent là cinq minutes (15.3)."""

    employee = models.ForeignKey(Employee, on_delete=models.PROTECT, related_name="+")
    terminal = models.ForeignKey(ClockTerminal, on_delete=models.PROTECT, related_name="+")
    failed_count = models.PositiveSmallIntegerField(default=0)
    locked_until = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            org_id("clock_attempt"),
            models.UniqueConstraint(
                fields=["organisation", "employee", "terminal"], name="hr_clock_attempt_once"
            ),
        ]

    def __str__(self):
        return f"{self.employee_id} {self.failed_count}"


class TimeEntry(TenantModel):
    """Pointage. Il ne se modifie ni ne s'efface : une correction est une ligne de plus, qui peut
    en remplacer une autre et porte son auteur et son motif (RG-PTG-01 et 04)."""

    class Kind(models.TextChoices):
        ARRIVAL = "arrivee"
        PAUSE = "pause"
        RESUME = "reprise"
        DEPARTURE = "depart"
        CANCEL = "annulation"  # Écarte la ligne remplacée, sans rien mettre à sa place.

    class Method(models.TextChoices):
        TERMINAL = "terminal"
        MANUAL = "manuel"

    employee = models.ForeignKey(Employee, on_delete=models.PROTECT, related_name="time_entries")
    establishment = models.ForeignKey(Establishment, on_delete=models.PROTECT, related_name="+")
    kind = models.CharField(max_length=20, choices=Kind)
    method = models.CharField(max_length=20, choices=Method)
    at = models.DateTimeField()  # Heure retenue ; hors ligne, celle de l'appareil corrigée.
    received_at = models.DateTimeField()  # Heure du serveur.
    device_at = models.DateTimeField(null=True, blank=True)
    # Écart entre les deux horloges, mesuré à l'envoi.
    drift_seconds = models.IntegerField(default=0)
    offline = models.BooleanField(default=False)
    terminal = models.ForeignKey(
        ClockTerminal, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    replaces = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.PROTECT, related_name="corrections"
    )
    reason = models.CharField(max_length=300, blank=True)
    created_by = person(null=True, blank=True)  # Vide : pointé par la personne.
    # Donnée par l'appareil : un envoi répété ne crée qu'un pointage.
    idempotency_key = models.UUIDField()

    class Meta:
        constraints = [
            org_id("time_entry"),
            models.UniqueConstraint(
                fields=["organisation", "idempotency_key"], name="hr_time_entry_once"
            ),
            models.UniqueConstraint(
                fields=["organisation", "replaces"],
                condition=Q(replaces__isnull=False),
                name="hr_time_entry_replaced_once",
            ),
            models.CheckConstraint(
                condition=~Q(method="manuel") | (Q(created_by__isnull=False) & ~Q(reason="")),
                name="hr_time_entry_signed",
            ),
        ]
        indexes = [
            models.Index(fields=["organisation", "employee", "at"], name="hr_time_entry_line")
        ]

    def __str__(self):
        return f"{self.kind} {self.at}"


class TimesheetDay(TenantModel):
    """Journée d'une personne dans un service : décisions du chef, puis heures retenues.

    Tant qu'elle n'est pas validée, les heures se calculent depuis les pointages et le planning ;
    validée, elle garde ce qui a été accordé (5.2)."""

    class Status(models.TextChoices):
        OPEN = "ouverte"
        VALIDATED = "validee"
        DISPUTED = "contestee"

    employee = models.ForeignKey(Employee, on_delete=models.PROTECT, related_name="+")
    department = models.ForeignKey(Department, on_delete=models.PROTECT, related_name="+")
    contract = models.ForeignKey(
        Contract, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    work_date = models.DateField()  # Jour où commence le créneau (H9).
    status = models.CharField(max_length=20, choices=Status, default=Status.OPEN)
    # Décisions ; vide : rien n'est encore décidé.
    early_ok = models.BooleanField(null=True, blank=True)
    extra_ok = models.BooleanField(null=True, blank=True)
    break_minutes = models.PositiveSmallIntegerField(null=True, blank=True)
    note = models.CharField(max_length=300, blank=True)
    # Heures retenues à la validation.
    figures = models.JSONField(default=dict, blank=True)
    validated_by = person(null=True, blank=True)
    validated_at = models.DateTimeField(null=True, blank=True)
    # Jour de repos travaillé ; vide : l'ERP le déduit de la semaine (5.3).
    rest_day = models.BooleanField(null=True, blank=True)
    rest_note = models.CharField(max_length=300, blank=True)
    # Contestation (11.3) : la seconde va au responsable RH.
    dispute_round = models.PositiveSmallIntegerField(default=0)
    dispute_note = models.CharField(max_length=300, blank=True)
    answer = models.CharField(max_length=300, blank=True)
    answered_by = person(null=True, blank=True)
    version = models.PositiveIntegerField(default=1)

    class Meta:
        constraints = [
            org_id("timesheet_day"),
            models.UniqueConstraint(
                fields=["organisation", "employee", "department", "work_date"],
                name="hr_timesheet_day_once",
            ),
        ]
        indexes = [
            models.Index(
                fields=["organisation", "department", "work_date"], name="hr_timesheet_week"
            )
        ]

    def __str__(self):
        return f"{self.work_date} {self.status}"


# Éléments variables de paie (section 7). L'ERP transmet des durées, des jours et des montants
# saisis ; il ne calcule aucun salaire (H8).


class PayrollPeriod(TenantModel):
    """Période de paie d'une société. Elles se suivent sans trou, une seule est en cours, et une
    période clôturée ne se rouvre pas (RG-EVP-03 et 04)."""

    class Status(models.TextChoices):
        OPEN = "ouverte"
        REVIEW = "en_controle"  # La saisie des chefs est fermée.
        CLOSED = "cloturee"
        EXPORTED = "exportee"

    legal_entity = models.ForeignKey(LegalEntity, on_delete=models.PROTECT, related_name="+")
    number = models.PositiveIntegerField()
    starts_on = models.DateField()
    ends_on = models.DateField()  # Dernier jour compris.
    status = models.CharField(max_length=20, choices=Status, default=Status.OPEN)
    closed_by = person(null=True, blank=True)
    closed_at = models.DateTimeField(null=True, blank=True)
    version = models.PositiveIntegerField(default=1)

    class Meta:
        constraints = [
            org_id("payroll_period"),
            models.CheckConstraint(
                condition=Q(ends_on__gte=models.F("starts_on")), name="hr_payroll_period_dates"
            ),
            models.UniqueConstraint(
                fields=["organisation", "legal_entity", "number"], name="hr_payroll_period_number"
            ),
            models.UniqueConstraint(
                fields=["organisation", "legal_entity"],
                condition=Q(status__in=["ouverte", "en_controle"]),
                name="hr_payroll_period_live",
            ),
        ]

    def __str__(self):
        return f"{self.starts_on} {self.ends_on}"


class PayrollWaiver(TenantModel):
    """Clôturer malgré ce qui manque pour une personne, avec un motif (RG-EVP-01)."""

    period = models.ForeignKey(PayrollPeriod, on_delete=models.PROTECT, related_name="waivers")
    employee = models.ForeignKey(Employee, on_delete=models.PROTECT, related_name="+")
    reason = models.CharField(max_length=300)
    created_by = person()

    class Meta:
        constraints = [
            org_id("payroll_waiver"),
            models.UniqueConstraint(
                fields=["organisation", "period", "employee"], name="hr_payroll_waiver_once"
            ),
        ]

    def __str__(self):
        return self.reason


class PayrollRubric(TenantModel):
    """Prime, indemnité, acompte, avance ou retenue que l'organisation utilise."""

    class Kind(models.TextChoices):
        BONUS = "prime"
        ALLOWANCE = "indemnite"
        ADVANCE = "acompte"
        LOAN = "avance"
        DEDUCTION = "retenue"  # Demande une pièce ; sa légalité dépend du pays (7.1).

    name = models.CharField(max_length=80)
    kind = models.CharField(max_length=20, choices=Kind)
    status = models.CharField(max_length=20, choices=ListStatus, default=ListStatus.ACTIVE)
    version = models.PositiveIntegerField(default=1)

    class Meta:
        constraints = [
            org_id("payroll_rubric"),
            models.UniqueConstraint(
                "organisation",
                models.functions.Lower("name"),
                condition=Q(status="actif"),
                name="hr_payroll_rubric_name",
            ),
        ]

    def __str__(self):
        return self.name


class PayrollEntry(TenantModel):
    """Montant saisi pour un salarié, accordé par une autre personne (RG-EVP-05)."""

    class Status(models.TextChoices):
        PROPOSED = "proposee"
        APPROVED = "approuvee"
        REFUSED = "refusee"
        CANCELLED = "annulee"

    employee = models.ForeignKey(Employee, on_delete=models.PROTECT, related_name="+")
    legal_entity = models.ForeignKey(LegalEntity, on_delete=models.PROTECT, related_name="+")
    contract = models.ForeignKey(
        Contract, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    rubric = models.ForeignKey(PayrollRubric, on_delete=models.PROTECT, related_name="+")
    amount = models.DecimalField(max_digits=16, decimal_places=2)
    currency = models.CharField(max_length=3)
    # Une fois, dans la période de ce jour ; répété, dans chaque période entre les deux dates.
    starts_on = models.DateField()
    repeats = models.BooleanField(default=False)
    ends_on = models.DateField(null=True, blank=True)
    note = models.CharField(max_length=300)
    file = models.ForeignKey(
        StoredFile, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    status = models.CharField(max_length=20, choices=Status, default=Status.PROPOSED)
    created_by = person()
    decided_by = person(null=True, blank=True)
    decided_at = models.DateTimeField(null=True, blank=True)
    answer = models.CharField(max_length=300, blank=True)
    version = models.PositiveIntegerField(default=1)

    class Meta:
        constraints = [
            org_id("payroll_entry"),
            models.CheckConstraint(condition=Q(amount__gt=0), name="hr_payroll_entry_amount"),
            models.CheckConstraint(
                condition=Q(ends_on__isnull=True) | Q(ends_on__gte=models.F("starts_on")),
                name="hr_payroll_entry_dates",
            ),
        ]
        indexes = [
            models.Index(
                fields=["organisation", "legal_entity", "status"], name="hr_payroll_entry_state"
            )
        ]

    def __str__(self):
        return f"{self.rubric_id} {self.starts_on}"


class PayrollItem(TenantModel):
    """Ligne d'une période clôturée ; elle ne change plus. Une correction est une autre ligne, dans
    la période suivante, qui dit quelle période elle régularise."""

    class Unit(models.TextChoices):
        MINUTES = "minutes"
        DAYS = "jours"
        AMOUNT = "montant"
        FACT = "information"  # 1 : a eu lieu ; -1 : ce fait transmis n'a plus lieu.

    class Source(models.TextChoices):
        SHEET = "feuille"
        LEAVE = "absence"
        ENTRY = "saisie"
        CONTRACT = "contrat"
        TIPS = "repartition"

    period = models.ForeignKey(PayrollPeriod, on_delete=models.PROTECT, related_name="items")
    # Période du fait ; différente de `period` : une régularisation.
    fact_period = models.ForeignKey(PayrollPeriod, on_delete=models.PROTECT, related_name="+")
    employee = models.ForeignKey(Employee, on_delete=models.PROTECT, related_name="+")
    contract = models.ForeignKey(
        Contract, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    element = models.CharField(max_length=60)
    label = models.CharField(max_length=160)
    unit = models.CharField(max_length=20, choices=Unit)
    value = models.DecimalField(max_digits=16, decimal_places=2)
    currency = models.CharField(max_length=3, blank=True)
    pay = models.CharField(max_length=20, choices=AbsenceType.Pay, blank=True)
    # Journée, absence, saisie ou contrat d'origine (RG-EVP-02).
    source = models.CharField(max_length=20, choices=Source)
    source_ref = models.UUIDField()
    day = models.DateField()

    class Meta:
        constraints = [org_id("payroll_item")]
        indexes = [
            models.Index(fields=["organisation", "source_ref"], name="hr_payroll_item_source"),
            models.Index(fields=["organisation", "period", "employee"], name="hr_payroll_item_who"),
        ]

    def __str__(self):
        return f"{self.element} {self.value}"


class PayrollCode(TenantModel):
    """Code d'un élément dans le logiciel de paie d'une société (7.3)."""

    legal_entity = models.ForeignKey(LegalEntity, on_delete=models.PROTECT, related_name="+")
    element = models.CharField(max_length=60)
    code = models.CharField(max_length=40)

    class Meta:
        constraints = [
            org_id("payroll_code"),
            models.UniqueConstraint(
                fields=["organisation", "legal_entity", "element"], name="hr_payroll_code_once"
            ),
        ]

    def __str__(self):
        return self.code


class PayrollExport(TenantModel):
    """Fichier remis à la paie : son empreinte reste, même quand le fichier expire (7.3, 10.3)."""

    class Layout(models.TextChoices):
        LINES = "lignes"
        COLUMNS = "colonnes"

    period = models.ForeignKey(PayrollPeriod, on_delete=models.PROTECT, related_name="exports")
    number = models.PositiveIntegerField()
    format = models.CharField(max_length=10)
    layout = models.CharField(max_length=20, choices=Layout)
    reason = models.CharField(max_length=300)
    with_salary = models.BooleanField(default=False)
    with_bank = models.BooleanField(default=False)
    file = models.ForeignKey(
        StoredFile, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    name = models.CharField(max_length=120)
    sha256 = models.CharField(max_length=64)
    created_by = person()

    class Meta:
        constraints = [
            org_id("payroll_export"),
            models.UniqueConstraint(
                fields=["organisation", "period", "number"], name="hr_payroll_export_number"
            ),
        ]

    def __str__(self):
        return self.name


# Formations, matériel, arrivées et départs (section 8).


class Training(TenantModel):
    """Formation ou certification suivie par l'organisation ; l'ERP n'en fournit aucune."""

    name = models.CharField(max_length=120)
    valid_months = models.PositiveSmallIntegerField(null=True, blank=True)  # Vide : sans limite.
    status = models.CharField(max_length=20, choices=ListStatus, default=ListStatus.ACTIVE)
    version = models.PositiveIntegerField(default=1)

    class Meta:
        constraints = [
            org_id("training"),
            models.UniqueConstraint(
                "organisation",
                models.functions.Lower("name"),
                condition=Q(status="actif"),
                name="hr_training_name",
            ),
        ]

    def __str__(self):
        return self.name


class TrainingRequirement(TenantModel):
    """Fonction ou service qui exige une certification, et son effet sur le planning."""

    class Effect(models.TextChoices):
        ALERT = "alerte"
        BLOCK = "blocage"

    training = models.ForeignKey(Training, on_delete=models.CASCADE, related_name="requirements")
    position = models.ForeignKey(
        Position, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    department = models.ForeignKey(
        Department, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    effect = models.CharField(max_length=10, choices=Effect)

    class Meta:
        constraints = [
            org_id("training_requirement"),
            models.CheckConstraint(
                condition=Q(position__isnull=True) ^ Q(department__isnull=True),
                name="hr_training_requirement_target",
            ),
            models.UniqueConstraint(
                fields=["organisation", "training", "position", "department"],
                nulls_distinct=False,
                name="hr_training_requirement_once",
            ),
        ]

    def __str__(self):
        return f"{self.training_id} {self.effect}"


class TrainingSession(TenantModel):
    """Séance d'une formation : date, formateur, lieu, coût saisi et participants."""

    class Status(models.TextChoices):
        PLANNED = "prevue"
        HELD = "tenue"
        CANCELLED = "annulee"

    training = models.ForeignKey(Training, on_delete=models.PROTECT, related_name="sessions")
    establishment = models.ForeignKey(Establishment, on_delete=models.PROTECT, related_name="+")
    held_on = models.DateField()
    trainer = models.CharField(max_length=150)
    place = models.CharField(max_length=150, blank=True)
    # Pour mémoire : HR ne crée aucune écriture.
    cost = models.DecimalField(max_digits=16, decimal_places=2, null=True, blank=True)
    currency = models.CharField(max_length=3, blank=True)
    status = models.CharField(max_length=20, choices=Status, default=Status.PLANNED)
    version = models.PositiveIntegerField(default=1)

    class Meta:
        constraints = [
            org_id("training_session"),
            models.CheckConstraint(
                condition=Q(cost__isnull=True, currency="") | (Q(cost__gte=0) & ~Q(currency="")),
                name="hr_training_session_cost",
            ),
        ]

    def __str__(self):
        return f"{self.training_id} {self.held_on}"


class TrainingAttendee(TenantModel):
    session = models.ForeignKey(TrainingSession, on_delete=models.CASCADE, related_name="people")
    employee = models.ForeignKey(Employee, on_delete=models.PROTECT, related_name="+")
    present = models.BooleanField(null=True, blank=True)  # Vide : la séance n'a pas eu lieu.

    class Meta:
        constraints = [
            org_id("training_attendee"),
            models.UniqueConstraint(
                fields=["organisation", "session", "employee"], name="hr_training_attendee_once"
            ),
        ]

    def __str__(self):
        return f"{self.session_id} {self.employee_id}"


class Certificate(TenantModel):
    """Certification obtenue. Un renouvellement est une nouvelle ligne (RG-FOR-02) ; une erreur se
    retire avec un motif."""

    employee = models.ForeignKey(Employee, on_delete=models.PROTECT, related_name="certificates")
    training = models.ForeignKey(Training, on_delete=models.PROTECT, related_name="+")
    session = models.ForeignKey(
        TrainingSession, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    issued_on = models.DateField()
    expires_on = models.DateField(null=True, blank=True)  # Dernier jour compris.
    issuer = models.CharField(max_length=150)
    file = models.ForeignKey(
        StoredFile, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    withdrawn_reason = models.CharField(max_length=300, blank=True)
    added_by = person()

    class Meta:
        constraints = [
            org_id("certificate"),
            models.CheckConstraint(
                condition=Q(expires_on__isnull=True) | Q(expires_on__gte=models.F("issued_on")),
                name="hr_certificate_dates",
            ),
        ]

    def __str__(self):
        return f"{self.employee_id} {self.issued_on}"


class IssuedItem(TenantModel):
    """Badge, clés, téléphone, outil remis à une personne. Un objet non rendu ne crée aucune
    retenue (RG-SAL-06)."""

    class Status(models.TextChoices):
        HELD = "remis"
        RETURNED = "rendu"
        MISSING = "non_rendu"

    employee = models.ForeignKey(Employee, on_delete=models.PROTECT, related_name="items")
    label = models.CharField(max_length=120)
    reference = models.CharField(max_length=80, blank=True)
    issued_on = models.DateField()
    issued_by = person()
    status = models.CharField(max_length=20, choices=Status, default=Status.HELD)
    closed_on = models.DateField(null=True, blank=True)
    closed_by = person(null=True, blank=True)
    note = models.CharField(max_length=300, blank=True)
    version = models.PositiveIntegerField(default=1)

    class Meta:
        constraints = [
            org_id("issued_item"),
            models.CheckConstraint(
                condition=Q(status="remis", closed_on__isnull=True)
                | (~Q(status="remis") & Q(closed_on__gte=models.F("issued_on"))),
                name="hr_issued_item_closed",
            ),
        ]

    def __str__(self):
        return self.label


class JourneyKind(models.TextChoices):
    ARRIVAL = "arrivee"
    DEPARTURE = "depart"


class TaskOwner(models.TextChoices):
    HR = "rh"
    CHIEF = "chef"  # Celui du service de la personne, lu le jour même.
    PERSON = "personne"


class JourneyStep(TenantModel):
    """Tâche type d'une arrivée ou d'un départ, pour toutes les fonctions ou une seule (8.3)."""

    kind = models.CharField(max_length=10, choices=JourneyKind)
    position = models.ForeignKey(
        Position, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    label = models.CharField(max_length=200)
    owner = models.CharField(max_length=10, choices=TaskOwner)
    assignee = models.ForeignKey(
        Employee, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    # Jours avant (négatif) ou après le premier ou le dernier jour de travail.
    offset_days = models.SmallIntegerField(default=0)
    status = models.CharField(max_length=20, choices=ListStatus, default=ListStatus.ACTIVE)
    version = models.PositiveIntegerField(default=1)

    class Meta:
        constraints = [
            org_id("journey_step"),
            models.CheckConstraint(
                condition=Q(owner="personne", assignee__isnull=False)
                | (~Q(owner="personne") & Q(assignee__isnull=True)),
                name="hr_journey_step_owner",
            ),
        ]

    def __str__(self):
        return self.label


class Journey(TenantModel):
    """Arrivée ou départ d'une personne, avec ses tâches (11.2). Un départ vaut pour toute
    l'organisation : quitter une seule société se fait depuis le contrat."""

    class Status(models.TextChoices):
        ANNOUNCED = "annonce"  # Départ dont le dernier jour n'est pas passé.
        RUNNING = "en_cours"
        DONE = "termine"
        CANCELLED = "annule"

    class Access(models.TextChoices):
        LAST_DAY = "fin_journee"
        NOW = "immediat"

    kind = models.CharField(max_length=10, choices=JourneyKind)
    employee = models.ForeignKey(Employee, on_delete=models.PROTECT, related_name="journeys")
    contract = models.ForeignKey(
        Contract, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    day = models.DateField()  # Premier ou dernier jour de travail.
    status = models.CharField(max_length=20, choices=Status)
    reason = models.CharField(max_length=20, choices=Contract.EndReason, blank=True)
    announced_on = models.DateField(null=True, blank=True)
    access = models.CharField(max_length=20, choices=Access, blank=True)
    # Ce qu'une annulation remet : fins de contrat et d'affectation, fin d'accès, arrivée.
    restore = models.JSONField(default=dict, blank=True)
    closed_at = models.DateTimeField(null=True, blank=True)
    closed_by = person(null=True, blank=True)
    version = models.PositiveIntegerField(default=1)

    class Meta:
        constraints = [
            org_id("journey"),
            models.UniqueConstraint(
                fields=["organisation", "employee", "kind"],
                condition=Q(status__in=("annonce", "en_cours")),
                name="hr_journey_one_open",
            ),
        ]

    def __str__(self):
        return f"{self.kind} {self.day}"


class JourneyTask(TenantModel):
    journey = models.ForeignKey(Journey, on_delete=models.PROTECT, related_name="tasks")
    label = models.CharField(max_length=200)
    owner = models.CharField(max_length=10, choices=TaskOwner)
    assignee = models.ForeignKey(
        Employee, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    due_on = models.DateField()
    offset_days = models.SmallIntegerField(null=True, blank=True)  # Vide : date fixée à la main.
    closed_at = models.DateTimeField(null=True, blank=True)
    closed_by = person(null=True, blank=True)
    # Rempli : la tâche n'est pas faite, et voici pourquoi (RG-SAL-05).
    waived_reason = models.CharField(max_length=300, blank=True)
    version = models.PositiveIntegerField(default=1)

    class Meta:
        constraints = [
            org_id("journey_task"),
            models.CheckConstraint(
                condition=Q(owner="personne", assignee__isnull=False)
                | (~Q(owner="personne") & Q(assignee__isnull=True)),
                name="hr_journey_task_owner",
            ),
        ]

    def __str__(self):
        return self.label


# Pourboires (7.4). L'argent reste en compte de tiers : ici, seulement la part de chacun.


class TipMethod(models.TextChoices):
    OWN = "individuelle"  # Chaque serveur garde les siens ; vaut sans aucune règle.
    HOURS = "heures"
    WEIGHTED = "heures_ponderees"


class TipRule(TenantModel):
    """Règle de partage d'un point de vente à partir d'un jour ; elle ne change plus, la suivante
    la remplace (RG-POU-03)."""

    establishment = models.ForeignKey(Establishment, on_delete=models.PROTECT, related_name="+")
    outlet_ref = models.UUIDField(null=True, blank=True)  # Vide : pourboires saisis à la main.
    outlet_name = models.CharField(max_length=100, blank=True)
    method = models.CharField(max_length=20, choices=TipMethod)
    valid_from = models.DateField()
    created_by = person()

    class Meta:
        constraints = [
            org_id("tip_rule"),
            models.UniqueConstraint(
                fields=["organisation", "establishment", "outlet_ref", "valid_from"],
                name="hr_tip_rule_once",
                nulls_distinct=False,
            ),
        ]

    def __str__(self):
        return f"{self.method} {self.valid_from}"


class TipRuleDepartment(TenantModel):
    """Service dont les heures validées comptent dans le partage."""

    rule = models.ForeignKey(TipRule, on_delete=models.CASCADE, related_name="departments")
    department = models.ForeignKey(Department, on_delete=models.PROTECT, related_name="+")

    class Meta:
        constraints = [
            org_id("tip_rule_department"),
            models.UniqueConstraint(
                fields=["organisation", "rule", "department"], name="hr_tip_rule_department_once"
            ),
        ]

    def __str__(self):
        return str(self.department_id)


class TipRuleWeight(TenantModel):
    rule = models.ForeignKey(TipRule, on_delete=models.CASCADE, related_name="weights")
    position = models.ForeignKey(Position, on_delete=models.PROTECT, related_name="+")
    weight = models.DecimalField(max_digits=5, decimal_places=2)  # 0 : ne participe pas.

    class Meta:
        constraints = [
            org_id("tip_rule_weight"),
            models.UniqueConstraint(
                fields=["organisation", "rule", "position"], name="hr_tip_rule_weight_once"
            ),
            models.CheckConstraint(condition=Q(weight__gte=0), name="hr_tip_rule_weight_sign"),
        ]

    def __str__(self):
        return f"{self.position_id} {self.weight}"


class TipPool(TenantModel):
    """Pourboires d'un point de vente à répartir pour une période. Réparti, il est figé."""

    class Status(models.TextChoices):
        COMPUTED = "calculee"
        DISTRIBUTED = "repartie"

    establishment = models.ForeignKey(Establishment, on_delete=models.PROTECT, related_name="+")
    outlet_ref = models.UUIDField(null=True, blank=True)
    outlet_name = models.CharField(max_length=100)
    starts_on = models.DateField()
    ends_on = models.DateField()
    amount = models.DecimalField(max_digits=16, decimal_places=2)
    currency = models.CharField(max_length=3)
    status = models.CharField(max_length=20, choices=Status, default=Status.COMPUTED)
    created_by = person()
    distributed_by = person(null=True, blank=True)
    distributed_at = models.DateTimeField(null=True, blank=True)
    version = models.PositiveIntegerField(default=1)

    class Meta:
        constraints = [
            org_id("tip_pool"),
            models.CheckConstraint(condition=Q(amount__gt=0), name="hr_tip_pool_amount"),
            models.CheckConstraint(
                condition=Q(ends_on__gte=models.F("starts_on")), name="hr_tip_pool_dates"
            ),
        ]
        indexes = [
            models.Index(fields=["organisation", "establishment", "ends_on"], name="hr_tip_pool_at")
        ]

    def __str__(self):
        return f"{self.outlet_name} {self.starts_on}"


class TipLine(TenantModel):
    """Pourboire encaissé, ou repris au client (négatif). La base refuse de répartir deux fois le
    même encaissement (RG-POU-02)."""

    pool = models.ForeignKey(TipPool, on_delete=models.CASCADE, related_name="lines")
    payment_ref = models.UUIDField(null=True, blank=True)  # Vide : saisi à la main.
    day = models.DateField()
    employee = models.ForeignKey(
        Employee, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    server_name = models.CharField(max_length=300, blank=True)
    amount = models.DecimalField(max_digits=16, decimal_places=2)

    class Meta:
        constraints = [
            org_id("tip_line"),
            models.UniqueConstraint(
                fields=["organisation", "payment_ref"],
                condition=Q(amount__gt=0),
                name="hr_tip_line_once",
            ),
            models.UniqueConstraint(
                fields=["organisation", "payment_ref"],
                condition=Q(amount__lt=0),
                name="hr_tip_line_back_once",
            ),
            models.CheckConstraint(condition=~Q(amount=0), name="hr_tip_line_amount"),
        ]

    def __str__(self):
        return f"{self.day} {self.amount}"


class TipShare(TenantModel):
    """Part d'une personne."""

    pool = models.ForeignKey(TipPool, on_delete=models.CASCADE, related_name="shares")
    employee = models.ForeignKey(Employee, on_delete=models.PROTECT, related_name="+")
    # Société et contrat dont la paie reprend la part.
    legal_entity = models.ForeignKey(LegalEntity, on_delete=models.PROTECT, related_name="+")
    contract = models.ForeignKey(
        Contract, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    minutes = models.PositiveIntegerField(default=0)
    parts = models.DecimalField(max_digits=14, decimal_places=4, default=0)  # Heures × coefficient.
    amount = models.DecimalField(max_digits=16, decimal_places=2)

    class Meta:
        constraints = [
            org_id("tip_share"),
            models.UniqueConstraint(
                fields=["organisation", "pool", "employee"], name="hr_tip_share_once"
            ),
            models.CheckConstraint(condition=Q(amount__gte=0), name="hr_tip_share_amount"),
        ]

    def __str__(self):
        return f"{self.employee_id} {self.amount}"
