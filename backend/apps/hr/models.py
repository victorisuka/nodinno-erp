"""Tables des ressources humaines : salariés, services, fonctions, affectations (spécifications RH,
sections 3 et 13.3).

Le salarié appartient à l'organisation, pas à un établissement : il y travaille par ses
affectations. Ses données privées et de paiement sont dans des tables à part, chiffrées (R8).
"""

from django.conf import settings
from django.db import models
from django.db.models import Q

from apps.core.models import Establishment, Membership, StoredFile, TenantModel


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
