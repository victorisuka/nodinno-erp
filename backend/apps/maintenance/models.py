"""Tables de la maintenance : lieux, équipements, demandes et ordres (spécifications, 3, 4 et 15).

Un objet d'un autre module (chambre, fournisseur, immobilisation) est cité par son identifiant,
sans clé étrangère : la maintenance fonctionne quand ses voisins sont inactifs.
"""

from django.conf import settings
from django.db import models

from apps.core.models import Establishment, StoredFile, TenantModel


class ListStatus(models.TextChoices):
    ACTIVE = "actif"
    ARCHIVED = "archive"


class Priority(models.TextChoices):
    """Du plus pressé au moins pressé (4.3)."""

    URGENT = "urgente"
    HIGH = "haute"
    NORMAL = "normale"
    LOW = "basse"


class Worker(models.TextChoices):
    """À qui un travail se confie."""

    PERSON = "technicien"
    TEAM = "equipe"
    PROVIDER = "prestataire"


def org_id(name):
    """Unicité (organisation, id) : elle porte les clés étrangères composées (A7)."""
    return models.UniqueConstraint(fields=["organisation", "id"], name=f"maintenance_{name}_org_id")


def person(**options):
    return models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+", **options
    )


class Location(TenantModel):
    """Lieu où l'on intervient, rangé en arbre : bâtiment, étage, local (3.1)."""

    class Kind(models.TextChoices):
        BUILDING = "batiment"
        FLOOR = "etage"
        ROOM = "chambre"
        PREMISES = "local"
        ZONE = "zone"

    establishment = models.ForeignKey(Establishment, on_delete=models.PROTECT, related_name="+")
    parent = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.PROTECT, related_name="children"
    )
    kind = models.CharField(max_length=20, choices=Kind)
    name = models.CharField(max_length=80)
    # Tenu par un autre module : « pms » et sa chambre, son étage ou son bâtiment.
    source_module = models.CharField(max_length=30, blank=True)
    source_ref = models.CharField(max_length=100, blank=True)
    status = models.CharField(max_length=20, choices=ListStatus, default=ListStatus.ACTIVE)
    version = models.PositiveIntegerField(default=1)

    class Meta:
        constraints = [
            org_id("location"),
            models.UniqueConstraint(
                fields=["organisation", "establishment", "parent", "kind", "name"],
                condition=models.Q(status="actif"),
                nulls_distinct=False,
                name="maintenance_location_name",
            ),
            models.UniqueConstraint(
                fields=["organisation", "establishment", "source_module", "source_ref"],
                condition=~models.Q(source_module=""),
                name="maintenance_location_source",
            ),
            models.CheckConstraint(
                condition=models.Q(parent=None) | ~models.Q(parent=models.F("id")),
                name="maintenance_location_not_own_parent",
            ),
        ]

    def __str__(self):
        return self.name


class Family(TenantModel):
    """Famille d'équipements, qui sert aussi de type de problème ; liste modifiable (3.2)."""

    establishment = models.ForeignKey(Establishment, on_delete=models.PROTECT, related_name="+")
    name = models.CharField(max_length=60)
    status = models.CharField(max_length=20, choices=ListStatus, default=ListStatus.ACTIVE)
    version = models.PositiveIntegerField(default=1)

    class Meta:
        constraints = [
            org_id("family"),
            models.UniqueConstraint(
                fields=["organisation", "establishment", "name"], name="maintenance_family_name"
            ),
        ]

    def __str__(self):
        return self.name


class Team(TenantModel):
    """Équipe à qui l'on confie un ordre (4.4)."""

    establishment = models.ForeignKey(Establishment, on_delete=models.PROTECT, related_name="+")
    name = models.CharField(max_length=60)
    status = models.CharField(max_length=20, choices=ListStatus, default=ListStatus.ACTIVE)
    version = models.PositiveIntegerField(default=1)

    class Meta:
        constraints = [
            org_id("team"),
            models.UniqueConstraint(
                fields=["organisation", "establishment", "name"], name="maintenance_team_name"
            ),
        ]

    def __str__(self):
        return self.name


class TeamMember(TenantModel):
    team = models.ForeignKey(Team, on_delete=models.CASCADE, related_name="members")
    user = person()

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["organisation", "team", "user"], name="maintenance_team_member"
            )
        ]

    def __str__(self):
        return str(self.user_id)


class Equipment(TenantModel):
    """Bien suivi, avec sa garantie et son historique (EF-MNT-01)."""

    class Criticality(models.TextChoices):
        VITAL = "vitale"
        IMPORTANT = "importante"
        ORDINARY = "ordinaire"

    class Meter(models.TextChoices):
        HOURS = "heures"
        CYCLES = "cycles"

    class Status(models.TextChoices):
        IN_SERVICE = "en_service"
        BROKEN = "en_panne"
        SPARE = "en_reserve"
        OUT = "sorti"

    establishment = models.ForeignKey(Establishment, on_delete=models.PROTECT, related_name="+")
    code = models.CharField(max_length=40)
    name = models.CharField(max_length=120)
    family = models.ForeignKey(Family, on_delete=models.PROTECT, related_name="+")
    location = models.ForeignKey(Location, on_delete=models.PROTECT, related_name="equipment")
    # Un compresseur dans une chambre froide : il suit son contenant.
    parent = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.PROTECT, related_name="parts"
    )
    brand = models.CharField(max_length=60, blank=True)
    model = models.CharField(max_length=60, blank=True)
    serial_number = models.CharField(max_length=100, blank=True)
    photo = models.ForeignKey(
        StoredFile, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    manual = models.ForeignKey(
        StoredFile, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    purchased_on = models.DateField(null=True, blank=True)
    # Dans la devise de l'établissement : à comparer à ce que coûte l'entretien (5.4).
    purchase_value = models.DecimalField(max_digits=18, decimal_places=4, null=True, blank=True)
    in_service_on = models.DateField(null=True, blank=True)
    warranty_from = models.DateField(null=True, blank=True)
    warranty_until = models.DateField(null=True, blank=True)
    warranty_scope = models.CharField(max_length=300, blank=True)
    warranty_contact = models.CharField(max_length=200, blank=True)
    criticality = models.CharField(max_length=20, choices=Criticality, default=Criticality.ORDINARY)
    meter_unit = models.CharField(max_length=10, choices=Meter, blank=True)
    # Dernier relevé ; l'historique est dans MeterReading.
    meter_value = models.DecimalField(max_digits=14, decimal_places=2, null=True, blank=True)
    # Fiche des Achats, ou seulement un nom quand ce module est inactif.
    supplier_ref = models.UUIDField(null=True, blank=True)
    supplier_name = models.CharField(max_length=150, blank=True)
    asset_ref = models.UUIDField(null=True, blank=True)
    asset_code = models.CharField(max_length=40, blank=True)
    note = models.CharField(max_length=500, blank=True)
    status = models.CharField(max_length=20, choices=Status, default=Status.IN_SERVICE)
    version = models.PositiveIntegerField(default=1)

    class Meta:
        constraints = [
            org_id("equipment"),
            models.UniqueConstraint(
                fields=["organisation", "establishment", "code"], name="maintenance_equipment_code"
            ),
            models.CheckConstraint(
                condition=models.Q(parent=None) | ~models.Q(parent=models.F("id")),
                name="maintenance_equipment_not_own_parent",
            ),
            models.CheckConstraint(
                condition=models.Q(meter_value=None) | models.Q(meter_value__gte=0),
                name="maintenance_equipment_meter",
            ),
            models.CheckConstraint(
                condition=models.Q(purchase_value=None) | models.Q(purchase_value__gte=0),
                name="maintenance_equipment_value",
            ),
        ]

    def __str__(self):
        return self.name


class EquipmentMove(TenantModel):
    """Déplacement d'un équipement : son historique de lieux."""

    equipment = models.ForeignKey(Equipment, on_delete=models.CASCADE, related_name="moves")
    from_location = models.ForeignKey(Location, on_delete=models.PROTECT, related_name="+")
    to_location = models.ForeignKey(Location, on_delete=models.PROTECT, related_name="+")
    moved_by = person(null=True)

    def __str__(self):
        return f"{self.from_location_id} -> {self.to_location_id}"


class MeterReading(TenantModel):
    """Relevé d'un compteur : il ne diminue pas, sauf remplacement déclaré (RG-EQU-03)."""

    equipment = models.ForeignKey(Equipment, on_delete=models.CASCADE, related_name="readings")
    value = models.DecimalField(max_digits=14, decimal_places=2)
    # Nouveau compteur : l'historique repart de cette valeur.
    replaced = models.BooleanField(default=False)
    note = models.CharField(max_length=200, blank=True)
    read_at = models.DateTimeField()
    read_by = person(null=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=models.Q(value__gte=0), name="maintenance_reading_positive"
            )
        ]

    def __str__(self):
        return str(self.value)


class Contract(TenantModel):
    """Contrat d'entretien avec un prestataire (EF-MNT-07)."""

    establishment = models.ForeignKey(Establishment, on_delete=models.PROTECT, related_name="+")
    name = models.CharField(max_length=120)
    reference = models.CharField(max_length=60, blank=True)
    # Fiche des Achats, ou seulement un nom quand ce module est inactif.
    supplier_ref = models.UUIDField(null=True, blank=True)
    supplier_name = models.CharField(max_length=150)
    contact = models.CharField(max_length=200, blank=True)
    starts_on = models.DateField()
    # Vide : durée indéterminée, sans échéance à surveiller.
    ends_on = models.DateField(null=True, blank=True)
    tacit_renewal = models.BooleanField(default=False)
    visits_per_year = models.PositiveSmallIntegerField(null=True, blank=True)
    response_hours = models.PositiveSmallIntegerField(null=True, blank=True)
    amount = models.DecimalField(max_digits=18, decimal_places=4, null=True, blank=True)
    currency = models.CharField(max_length=3, blank=True)
    note = models.CharField(max_length=500, blank=True)
    file = models.ForeignKey(
        StoredFile, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    status = models.CharField(max_length=20, choices=ListStatus, default=ListStatus.ACTIVE)
    version = models.PositiveIntegerField(default=1)

    class Meta:
        constraints = [
            org_id("contract"),
            models.CheckConstraint(
                condition=models.Q(ends_on=None) | models.Q(ends_on__gte=models.F("starts_on")),
                name="maintenance_contract_dates",
            ),
            models.CheckConstraint(
                condition=models.Q(amount=None, currency="")
                | (models.Q(amount__gte=0) & ~models.Q(currency="")),
                name="maintenance_contract_amount",
            ),
        ]

    def __str__(self):
        return self.name


class ContractEquipment(TenantModel):
    """Équipement couvert par un contrat."""

    contract = models.ForeignKey(Contract, on_delete=models.CASCADE, related_name="covered")
    equipment = models.ForeignKey(Equipment, on_delete=models.PROTECT, related_name="contracts")

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["organisation", "contract", "equipment"], name="maintenance_contract_covers"
            )
        ]

    def __str__(self):
        return f"{self.contract_id} {self.equipment_id}"


class Inspection(TenantModel):
    """Contrôle obligatoire : vérification périodique d'un équipement ou d'un lieu (3.3).

    La liste, les fréquences et les organismes sont ceux que l'établissement saisit.
    """

    establishment = models.ForeignKey(Establishment, on_delete=models.PROTECT, related_name="+")
    name = models.CharField(max_length=120)
    equipment = models.ForeignKey(
        Equipment, null=True, blank=True, on_delete=models.PROTECT, related_name="inspections"
    )
    location = models.ForeignKey(
        Location, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    # Organisme qui vérifie ; peut n'être pas encore choisi.
    body_ref = models.UUIDField(null=True, blank=True)
    body_name = models.CharField(max_length=150, blank=True)
    interval_months = models.PositiveSmallIntegerField()
    next_due_on = models.DateField()
    note = models.CharField(max_length=500, blank=True)
    status = models.CharField(max_length=20, choices=ListStatus, default=ListStatus.ACTIVE)
    archive_reason = models.CharField(max_length=300, blank=True)
    version = models.PositiveIntegerField(default=1)

    class Meta:
        constraints = [
            org_id("inspection"),
            models.CheckConstraint(
                condition=models.Q(equipment__isnull=False, location=None)
                | models.Q(equipment=None, location__isnull=False),
                name="maintenance_inspection_object",
            ),
            models.CheckConstraint(
                condition=models.Q(interval_months__gte=1), name="maintenance_inspection_interval"
            ),
        ]

    def __str__(self):
        return self.name


class Plan(TenantModel):
    """Plan d'entretien : ce qu'il faut faire, où, et à quel rythme (EF-MNT-04)."""

    class Scope(models.TextChoices):
        EQUIPMENT = "equipement"
        # Tous les équipements de la famille, partout ou dans un lieu et ce qu'il contient.
        FAMILY = "famille"
        LOCATION = "lieu"

    class Unit(models.TextChoices):
        DAY = "jour"
        WEEK = "semaine"
        MONTH = "mois"

    class Anchor(models.TextChoices):
        PLANNED = "prevue"
        DONE = "realisation"

    establishment = models.ForeignKey(Establishment, on_delete=models.PROTECT, related_name="+")
    name = models.CharField(max_length=120)
    scope = models.CharField(max_length=20, choices=Scope)
    equipment = models.ForeignKey(
        Equipment, null=True, blank=True, on_delete=models.PROTECT, related_name="plans"
    )
    family = models.ForeignKey(
        Family, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    location = models.ForeignKey(
        Location, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    # Au calendrier, au compteur ou les deux : le premier atteint gagne.
    interval = models.PositiveSmallIntegerField(null=True, blank=True)
    unit = models.CharField(max_length=10, choices=Unit, blank=True)
    starts_on = models.DateField(null=True, blank=True)
    meter_step = models.DecimalField(max_digits=14, decimal_places=2, null=True, blank=True)
    anchor = models.CharField(max_length=20, choices=Anchor, default=Anchor.PLANNED)
    # Vide : l'avance réglée pour l'établissement.
    lead_days = models.PositiveSmallIntegerField(null=True, blank=True)
    # Mois à éviter, de 1 à 12.
    avoided_months = models.JSONField(default=list, blank=True)
    priority = models.CharField(max_length=10, choices=Priority, default=Priority.NORMAL)
    expected_minutes = models.PositiveIntegerField(null=True, blank=True)
    parts = models.CharField(max_length=500, blank=True)
    safety = models.TextField(blank=True)
    assignee_kind = models.CharField(max_length=20, choices=Worker, blank=True)
    assignee = person(null=True, blank=True)
    team = models.ForeignKey(
        Team, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    # Le prestataire est celui du contrat, ou celui nommé ici.
    contract = models.ForeignKey(
        Contract, null=True, blank=True, on_delete=models.PROTECT, related_name="plans"
    )
    provider_ref = models.UUIDField(null=True, blank=True)
    provider_name = models.CharField(max_length=150, blank=True)
    status = models.CharField(max_length=20, choices=ListStatus, default=ListStatus.ACTIVE)
    version = models.PositiveIntegerField(default=1)

    class Meta:
        constraints = [
            org_id("plan"),
            models.UniqueConstraint(
                fields=["organisation", "establishment", "name"], name="maintenance_plan_name"
            ),
            models.CheckConstraint(
                condition=models.Q(
                    scope="equipement", equipment__isnull=False, family=None, location=None
                )
                | models.Q(scope="famille", equipment=None, family__isnull=False)
                | models.Q(scope="lieu", equipment=None, family=None, location__isnull=False),
                name="maintenance_plan_scope",
            ),
            models.CheckConstraint(
                condition=(models.Q(interval__gte=1, starts_on__isnull=False) & ~models.Q(unit=""))
                | models.Q(interval=None, unit="", starts_on=None, meter_step__isnull=False),
                name="maintenance_plan_trigger",
            ),
            models.CheckConstraint(
                condition=models.Q(meter_step=None) | models.Q(meter_step__gt=0),
                name="maintenance_plan_meter",
            ),
        ]

    def __str__(self):
        return self.name


class PlanTask(TenantModel):
    """Consigne de la gamme, copiée sur chaque ordre."""

    plan = models.ForeignKey(Plan, on_delete=models.CASCADE, related_name="tasks")
    position = models.PositiveSmallIntegerField()
    label = models.CharField(max_length=200)
    needs_photo = models.BooleanField(default=False)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["organisation", "plan", "position"], name="maintenance_plan_task_position"
            )
        ]

    def __str__(self):
        return self.label


class PlanTarget(TenantModel):
    """Un équipement ou un lieu suivi par un plan, avec son prochain passage."""

    plan = models.ForeignKey(Plan, on_delete=models.CASCADE, related_name="targets")
    equipment = models.ForeignKey(
        Equipment, null=True, blank=True, on_delete=models.CASCADE, related_name="+"
    )
    location = models.ForeignKey(
        Location, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    # Faux : équipement sorti, déplacé ou d'une autre famille ; ses passages s'arrêtent.
    active = models.BooleanField(default=True)
    # Date d'où se comptent les passages : premier passage, ou dernière réalisation.
    counted_from = models.DateField(null=True, blank=True)
    next_due_on = models.DateField(null=True, blank=True)
    last_due_on = models.DateField(null=True, blank=True)
    # Compteur au dernier passage ; négatif possible après un remplacement de compteur.
    meter_base = models.DecimalField(max_digits=14, decimal_places=2, null=True, blank=True)
    # Passages déjà créés, sautés ou manqués : le numéro du suivant fait la clé de son ordre.
    passages = models.PositiveIntegerField(default=0)

    class Meta:
        constraints = [
            org_id("plantarget"),
            models.UniqueConstraint(
                fields=["organisation", "plan", "equipment"],
                condition=models.Q(equipment__isnull=False),
                name="maintenance_target_equipment",
            ),
            models.UniqueConstraint(
                fields=["organisation", "plan", "location"],
                condition=models.Q(location__isnull=False),
                name="maintenance_target_location",
            ),
        ]

    def __str__(self):
        return f"{self.plan_id} {self.next_due_on}"


class PlanSkip(TenantModel):
    """Passage sauté par un responsable, avec son motif (5.2)."""

    target = models.ForeignKey(PlanTarget, on_delete=models.CASCADE, related_name="skips")
    # Vide : passage dû au compteur.
    due_on = models.DateField(null=True, blank=True)
    reason = models.CharField(max_length=300)
    skipped_by = person(null=True)

    def __str__(self):
        return self.reason


class WorkOrder(TenantModel):
    """Travail confié à un technicien, une équipe ou un prestataire (EF-MNT-03)."""

    class Kind(models.TextChoices):
        CORRECTIVE = "correctif"
        PREVENTIVE = "preventif"
        IMPROVEMENT = "amelioration"
        INSPECTION = "controle"

    Assignee = Worker

    class Status(models.TextChoices):
        TO_PLAN = "a_planifier"
        PLANNED = "planifie"
        RUNNING = "en_cours"
        WAITING = "en_attente"
        DONE = "termine"
        CLOSED = "cloture"
        CANCELLED = "annule"

    class Wait(models.TextChoices):
        BREAK = "pause"
        PART = "piece"
        PROVIDER = "prestataire"
        ACCESS = "acces"
        OTHER = "autre"

    ENDED = (Status.CLOSED, Status.CANCELLED)
    # On travaille encore : l'exécutant et la date peuvent changer.
    LIVE = (Status.TO_PLAN, Status.PLANNED, Status.RUNNING, Status.WAITING)

    establishment = models.ForeignKey(Establishment, on_delete=models.PROTECT, related_name="+")
    number = models.CharField(max_length=40)
    kind = models.CharField(max_length=20, choices=Kind, default=Kind.CORRECTIVE)
    priority = models.CharField(max_length=10, choices=Priority, default=Priority.NORMAL)
    title = models.CharField(max_length=150)
    description = models.TextField(blank=True)
    # Lieu de départ, gardé si l'équipement déménage pendant l'ordre (16.3).
    location = models.ForeignKey(Location, on_delete=models.PROTECT, related_name="+")
    equipment = models.ForeignKey(
        Equipment, null=True, blank=True, on_delete=models.PROTECT, related_name="orders"
    )
    # « Lieu indisponible » ; une chambre ne sort de la vente que par l'hébergement (RoomBlock).
    is_blocking = models.BooleanField(default=False)
    safety = models.TextField(blank=True)
    assignee_kind = models.CharField(max_length=20, choices=Worker, blank=True)
    assignee = person(null=True, blank=True)
    team = models.ForeignKey(
        Team, null=True, blank=True, on_delete=models.PROTECT, related_name="orders"
    )
    provider_ref = models.UUIDField(null=True, blank=True)
    provider_name = models.CharField(max_length=150, blank=True)
    planned_on = models.DateField(null=True, blank=True)
    # Équipement sous garantie confié à un prestataire (RG-EQU-04).
    warranty_reason = models.CharField(max_length=300, blank=True)
    status = models.CharField(max_length=20, choices=Status, default=Status.TO_PLAN)
    started_at = models.DateTimeField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)
    finished_by = person(null=True, blank=True)
    wait_reason = models.CharField(max_length=20, choices=Wait, blank=True)
    wait_note = models.CharField(max_length=300, blank=True)
    resume_on = models.DateField(null=True, blank=True)
    # Temps sans travail entre le début et la fin : attentes, et contrôle avant un renvoi (5.4).
    waiting_since = models.DateTimeField(null=True, blank=True)
    waited_seconds = models.PositiveIntegerField(default=0)
    cause = models.TextField(blank=True)
    solution = models.TextField(blank=True)
    # Dernier renvoi en cours par le contrôleur.
    return_reason = models.CharField(max_length=300, blank=True)
    checked_at = models.DateTimeField(null=True, blank=True)
    checked_by = person(null=True, blank=True)
    closed_at = models.DateTimeField(null=True, blank=True)
    closed_by = person(null=True, blank=True)
    cancel_reason = models.CharField(max_length=300, blank=True)
    # Un ordre clôturé ne se rouvre pas : le suivant y renvoie (RG-ODT-07).
    previous = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.PROTECT, related_name="following"
    )
    # Ordre créé d'avance par un plan ou pour un contrôle obligatoire, une fois par passage.
    plan = models.ForeignKey(
        Plan, null=True, blank=True, on_delete=models.PROTECT, related_name="orders"
    )
    target = models.ForeignKey(
        PlanTarget, null=True, blank=True, on_delete=models.PROTECT, related_name="orders"
    )
    inspection = models.ForeignKey(
        Inspection, null=True, blank=True, on_delete=models.PROTECT, related_name="orders"
    )
    due_key = models.CharField(max_length=60, blank=True)
    due_on = models.DateField(null=True, blank=True)
    # Passages arrivés pendant que cet ordre était encore ouvert (5.2).
    missed = models.PositiveSmallIntegerField(default=0)
    expected_minutes = models.PositiveIntegerField(null=True, blank=True)
    # Coûts arrêtés à la clôture, taux horaire compris (RG-MPR-04). Un montant vide n'a pas de prix
    # connu : `cost_missing` dit lesquels manquent au total.
    cost_currency = models.CharField(max_length=3, blank=True)
    worked_minutes = models.PositiveIntegerField(null=True, blank=True)
    hourly_rate = models.DecimalField(max_digits=18, decimal_places=4, null=True, blank=True)
    labour_cost = models.DecimalField(max_digits=18, decimal_places=4, null=True, blank=True)
    parts_cost = models.DecimalField(max_digits=18, decimal_places=4, null=True, blank=True)
    provider_cost = models.DecimalField(max_digits=18, decimal_places=4, null=True, blank=True)
    total_cost = models.DecimalField(max_digits=18, decimal_places=4, null=True, blank=True)
    cost_missing = models.JSONField(default=list, blank=True)
    # « À étudier comme immobilisation » : une mention pour le comptable, sans écriture (5.3).
    to_capitalise = models.BooleanField(default=False)
    created_by = person(null=True)
    version = models.PositiveIntegerField(default=1)

    class Meta:
        constraints = [
            org_id("workorder"),
            # RG-MPR-01 : un passage prévu ne crée qu'un ordre.
            models.UniqueConstraint(
                fields=["organisation", "plan", "due_key"],
                condition=models.Q(plan__isnull=False),
                name="maintenance_order_plan_once",
            ),
            models.UniqueConstraint(
                fields=["organisation", "inspection", "due_key"],
                condition=models.Q(inspection__isnull=False),
                name="maintenance_order_check_once",
            ),
            models.CheckConstraint(
                condition=models.Q(plan=None, target=None)
                | models.Q(plan__isnull=False, target__isnull=False, inspection=None),
                name="maintenance_order_origin",
            ),
            models.UniqueConstraint(
                fields=["organisation", "establishment", "number"], name="maintenance_order_number"
            ),
            # L'exécutant est celui de sa sorte, ou personne.
            models.CheckConstraint(
                condition=models.Q(assignee_kind="", assignee=None, team=None, provider_name="")
                | models.Q(
                    assignee_kind="technicien",
                    assignee__isnull=False,
                    team=None,
                    provider_name="",
                )
                | models.Q(
                    assignee_kind="equipe", assignee=None, team__isnull=False, provider_name=""
                )
                | (
                    models.Q(assignee_kind="prestataire", assignee=None, team=None)
                    & ~models.Q(provider_name="")
                ),
                name="maintenance_order_assignee",
            ),
            # RG-ODT-01, en base aussi.
            models.CheckConstraint(
                condition=models.Q(status__in=("a_planifier", "annule"))
                | ~models.Q(assignee_kind=""),
                name="maintenance_order_needs_assignee",
            ),
        ]
        indexes = [
            models.Index(
                fields=["organisation", "establishment", "status"], name="maintenance_order_status"
            )
        ]

    def __str__(self):
        return self.number


class WorkOrderTask(TenantModel):
    """Consigne à cocher pendant le travail."""

    class State(models.TextChoices):
        TO_DO = "a_faire"
        DONE = "faite"
        SKIPPED = "sans_objet"

    order = models.ForeignKey(WorkOrder, on_delete=models.CASCADE, related_name="tasks")
    position = models.PositiveSmallIntegerField()
    label = models.CharField(max_length=200)
    state = models.CharField(max_length=20, choices=State, default=State.TO_DO)
    needs_photo = models.BooleanField(default=False)
    done_at = models.DateTimeField(null=True, blank=True)
    done_by = person(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["organisation", "order", "position"], name="maintenance_task_position"
            )
        ]

    def __str__(self):
        return self.label


class WorkTime(TenantModel):
    """Temps passé par une personne : chronométré, ou saisi après coup."""

    order = models.ForeignKey(WorkOrder, on_delete=models.PROTECT, related_name="times")
    user = person()
    started_at = models.DateTimeField()
    # Vide : la personne y travaille en ce moment.
    ended_at = models.DateTimeField(null=True, blank=True)
    entered_later = models.BooleanField(default=False)
    # Début ou fin donnés par l'heure de l'appareil, sans réseau (16.3).
    offline = models.BooleanField(default=False)
    note = models.CharField(max_length=200, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["organisation", "user"],
                condition=models.Q(ended_at=None),
                name="maintenance_time_one_open",
            ),
            models.CheckConstraint(
                condition=models.Q(ended_at=None) | models.Q(ended_at__gte=models.F("started_at")),
                name="maintenance_time_order",
            ),
        ]

    def __str__(self):
        return f"{self.started_at:%d/%m/%Y %H:%M}"


class OrderPart(TenantModel):
    """Pièce d'un ordre, sortie du stock ou saisie à la main (RG-ODT-06)."""

    order = models.ForeignKey(WorkOrder, on_delete=models.PROTECT, related_name="parts")
    operation_id = models.UUIDField()  # Donné par l'appareil : renvoyée, elle ne sort qu'une fois.
    # Article et dépôt du module Stock ; vides pour une pièce hors stock.
    item_ref = models.UUIDField(null=True, blank=True)
    warehouse_ref = models.UUIDField(null=True, blank=True)
    warehouse_name = models.CharField(max_length=100, blank=True)
    label = models.CharField(max_length=150)
    unit = models.CharField(max_length=10, blank=True)
    quantity = models.DecimalField(max_digits=18, decimal_places=6)
    # Non utilisée, revenue au dépôt.
    returned = models.DecimalField(max_digits=18, decimal_places=6, default=0)
    # Coût de sortie ; vide : inconnu.
    unit_cost = models.DecimalField(max_digits=18, decimal_places=6, null=True, blank=True)
    added_by = person(null=True)

    class Meta:
        constraints = [
            org_id("orderpart"),
            models.UniqueConstraint(
                fields=["organisation", "operation_id"], name="maintenance_part_once"
            ),
            models.CheckConstraint(
                condition=models.Q(quantity__gt=0, returned__gte=0)
                & models.Q(returned__lte=models.F("quantity"))
                & (models.Q(unit_cost=None) | models.Q(unit_cost__gte=0)),
                name="maintenance_part_figures",
            ),
            models.CheckConstraint(
                condition=models.Q(item_ref=None, warehouse_ref=None)
                | models.Q(item_ref__isnull=False, warehouse_ref__isnull=False),
                name="maintenance_part_source",
            ),
        ]

    def __str__(self):
        return self.label

    @property
    def used(self):
        return self.quantity - self.returned


class OrderExpense(TenantModel):
    """Ce que coûte le prestataire : un montant saisi, ou une part de facture des Achats."""

    order = models.ForeignKey(WorkOrder, on_delete=models.PROTECT, related_name="expenses")
    label = models.CharField(max_length=200)
    amount = models.DecimalField(max_digits=18, decimal_places=4)
    invoice_ref = models.UUIDField(null=True, blank=True)
    added_by = person(null=True)

    class Meta:
        constraints = [
            org_id("orderexpense"),
            models.UniqueConstraint(
                fields=["organisation", "order", "invoice_ref"],
                condition=models.Q(invoice_ref__isnull=False),
                name="maintenance_expense_invoice",
            ),
            models.CheckConstraint(
                condition=models.Q(amount__gte=0), name="maintenance_expense_amount"
            ),
        ]

    def __str__(self):
        return self.label


class OrderPurchase(TenantModel):
    """Demande d'achat née d'un ordre : la pièce manque. Son état se lit dans les Achats."""

    order = models.ForeignKey(WorkOrder, on_delete=models.PROTECT, related_name="purchases")
    operation_id = models.UUIDField()
    request_ref = models.UUIDField()
    number = models.CharField(max_length=40)
    label = models.CharField(max_length=200)
    asked_by = person(null=True)
    # Dernière livraison qui l'a servie, même en partie.
    arrived_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            org_id("orderpurchase"),
            models.UniqueConstraint(
                fields=["organisation", "operation_id"], name="maintenance_purchase_once"
            ),
        ]
        indexes = [
            models.Index(fields=["organisation", "request_ref"], name="maintenance_purchase_ref")
        ]

    def __str__(self):
        return self.number


class Gesture(TenantModel):
    """Geste du technicien reçu de son appareil : renvoyé, il ne compte qu'une fois."""

    class Kind(models.TextChoices):
        START = "commencer"
        PAUSE = "suspendre"
        TASK = "point"
        FINISH = "terminer"
        PHOTO = "photo"

    order = models.ForeignKey(WorkOrder, on_delete=models.PROTECT, related_name="+")
    user = person()
    gesture_id = models.UUIDField()  # Donné par l'appareil.
    kind = models.CharField(max_length=20, choices=Kind)
    entered_at = models.DateTimeField()  # Corrigé de l'écart entre les deux horloges.
    received_at = models.DateTimeField()

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["organisation", "user", "gesture_id"], name="maintenance_gesture_once"
            )
        ]

    def __str__(self):
        return f"{self.kind} {self.entered_at:%d/%m/%Y %H:%M}"


class Request(TenantModel):
    """Problème signalé par un employé (EF-MNT-02)."""

    class Status(models.TextChoices):
        NEW = "nouvelle"
        TAKEN = "prise_en_charge"
        SOLVED = "resolue"
        REJECTED = "refusee"

    OPEN = (Status.NEW, Status.TAKEN)

    establishment = models.ForeignKey(Establishment, on_delete=models.PROTECT, related_name="+")
    number = models.CharField(max_length=40)
    location = models.ForeignKey(Location, on_delete=models.PROTECT, related_name="+")
    equipment = models.ForeignKey(
        Equipment, null=True, blank=True, on_delete=models.PROTECT, related_name="requests"
    )
    family = models.ForeignKey(Family, on_delete=models.PROTECT, related_name="+")
    description = models.CharField(max_length=500)
    priority = models.CharField(max_length=10, choices=Priority)
    is_blocking = models.BooleanField(default=False)
    status = models.CharField(max_length=20, choices=Status, default=Status.NEW)
    # Prise en charge attendue avant ; vide pour une priorité basse.
    due_at = models.DateTimeField(null=True, blank=True)
    late_warned_at = models.DateTimeField(null=True, blank=True)
    requested_by = person(null=True)
    source_module = models.CharField(max_length=30, blank=True)
    source_ref = models.CharField(max_length=100, blank=True)
    # Ordre qui la traite, ou l'a traitée ; rouverte, elle garde l'ancien dans `previous_order`.
    work_order = models.ForeignKey(
        WorkOrder, null=True, blank=True, on_delete=models.PROTECT, related_name="requests"
    )
    previous_order = models.ForeignKey(
        WorkOrder, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    rejection_reason = models.CharField(max_length=300, blank=True)
    solved_at = models.DateTimeField(null=True, blank=True)
    reopen_reason = models.CharField(max_length=300, blank=True)
    version = models.PositiveIntegerField(default=1)

    class Meta:
        constraints = [
            org_id("request"),
            models.UniqueConstraint(
                fields=["organisation", "establishment", "number"],
                name="maintenance_request_number",
            ),
            models.UniqueConstraint(
                fields=["organisation", "source_module", "source_ref"],
                condition=~models.Q(source_module=""),
                name="maintenance_request_source",
            ),
            models.CheckConstraint(
                condition=models.Q(status="prise_en_charge", work_order__isnull=False)
                | ~models.Q(status="prise_en_charge"),
                name="maintenance_request_taken",
            ),
            models.CheckConstraint(
                condition=~models.Q(status="refusee") | ~models.Q(rejection_reason=""),
                name="maintenance_request_rejected",
            ),
        ]
        indexes = [
            models.Index(
                fields=["organisation", "establishment", "status"],
                name="maintenance_request_status",
            )
        ]

    def __str__(self):
        return self.number


class RequestFollower(TenantModel):
    """Personne qui a le même problème : prévenue elle aussi de la suite."""

    request = models.ForeignKey(Request, on_delete=models.CASCADE, related_name="followers")
    user = person()
    note = models.CharField(max_length=300, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["organisation", "request", "user"], name="maintenance_follower"
            )
        ]

    def __str__(self):
        return str(self.user_id)


class Photo(TenantModel):
    """Photo d'une demande, ou d'un ordre avant et après le travail."""

    class Moment(models.TextChoices):
        REPORT = "signalement"
        BEFORE = "avant"
        AFTER = "apres"

    request = models.ForeignKey(
        Request, null=True, blank=True, on_delete=models.PROTECT, related_name="photos"
    )
    order = models.ForeignKey(
        WorkOrder, null=True, blank=True, on_delete=models.PROTECT, related_name="photos"
    )
    moment = models.CharField(max_length=20, choices=Moment)
    file = models.ForeignKey(StoredFile, on_delete=models.PROTECT, related_name="+")
    added_by = person(null=True)

    class Meta:
        constraints = [
            org_id("photo"),
            models.CheckConstraint(
                condition=models.Q(request__isnull=False, order=None, moment="signalement")
                | models.Q(request=None, order__isnull=False, moment__in=("avant", "apres")),
                name="maintenance_photo_owner",
            ),
        ]

    def __str__(self):
        return self.moment


class RoomBlock(TenantModel):
    """Blocage d'une chambre demandé à l'hébergement par un ordre, et sa réponse (4.6). Une ligne
    par ordre : la même demande envoyée deux fois ne bloque qu'une fois."""

    class Status(models.TextChoices):
        ASKED = "demande"
        BLOCKED = "bloquee"
        CONFLICT = "conflit"
        OCCUPIED = "occupee"
        # La fin prévue est passée : la chambre est revenue à la vente, l'ordre est encore ouvert.
        EXPIRED = "echue"
        LIFTED = "levee"

    # Rejouées d'elles-mêmes jusqu'à l'accord de l'hébergement.
    WAITING = (Status.ASKED, Status.CONFLICT, Status.OCCUPIED)

    order = models.OneToOneField(WorkOrder, on_delete=models.PROTECT, related_name="room_block")
    # Identifiant de la chambre dans l'hébergement.
    room_ref = models.CharField(max_length=100)
    start_date = models.DateField()
    # Exclue ; vide : fin inconnue.
    end_date = models.DateField(null=True, blank=True)
    status = models.CharField(max_length=20, choices=Status, default=Status.ASKED)
    # Ce qu'il faut régler avant : numéros de réservation et dates, jamais un nom.
    answer = models.TextField(blank=True)
    asked_by = person(null=True)
    asked_at = models.DateTimeField()
    lifted_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            org_id("roomblock"),
            models.CheckConstraint(
                condition=models.Q(end_date=None) | models.Q(end_date__gt=models.F("start_date")),
                name="maintenance_room_block_dates",
            ),
        ]

    def __str__(self):
        return f"{self.order_id} : {self.status}"


class BlockedPeriod(TenantModel):
    """Période où l'hébergement a vraiment gardé la chambre hors service : ses nuits perdues."""

    block = models.ForeignKey(RoomBlock, on_delete=models.PROTECT, related_name="periods")
    start_date = models.DateField()
    # Exclue ; vide : encore bloquée.
    end_date = models.DateField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["organisation", "block"],
                condition=models.Q(end_date=None),
                name="maintenance_period_one_open",
            ),
            models.CheckConstraint(
                condition=models.Q(end_date=None) | models.Q(end_date__gte=models.F("start_date")),
                name="maintenance_period_dates",
            ),
        ]

    def __str__(self):
        return f"{self.start_date} -> {self.end_date}"


class InspectionReport(TenantModel):
    """Rapport d'un contrôle obligatoire : lui seul fait avancer l'échéance."""

    class Outcome(models.TextChoices):
        PASSED = "conforme"
        RESERVATIONS = "avec_reserves"
        FAILED = "non_conforme"

    inspection = models.ForeignKey(Inspection, on_delete=models.PROTECT, related_name="reports")
    order = models.ForeignKey(
        WorkOrder, null=True, blank=True, on_delete=models.PROTECT, related_name="reports"
    )
    # Échéance à laquelle il répond.
    due_on = models.DateField()
    done_on = models.DateField()
    next_due_on = models.DateField()
    body_name = models.CharField(max_length=150)
    outcome = models.CharField(max_length=20, choices=Outcome)
    remarks = models.TextField(blank=True)
    file = models.ForeignKey(StoredFile, on_delete=models.PROTECT, related_name="+")
    added_by = person(null=True)

    class Meta:
        constraints = [
            org_id("inspectionreport"),
            models.CheckConstraint(
                condition=models.Q(next_due_on__gt=models.F("done_on")),
                name="maintenance_report_dates",
            ),
        ]

    def __str__(self):
        return f"{self.inspection_id} {self.done_on}"


class DeadlineWarning(TenantModel):
    """Alerte déjà envoyée pour une échéance : contrat, contrôle ou garantie."""

    class Kind(models.TextChoices):
        CONTRACT = "contrat"
        INSPECTION = "controle"
        WARRANTY = "garantie"

    kind = models.CharField(max_length=20, choices=Kind)
    object_id = models.UUIDField()
    due_on = models.DateField()
    # Jours d'avance de l'alerte ; -1 : échéance dépassée.
    days = models.SmallIntegerField()

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["organisation", "kind", "object_id", "due_on", "days"],
                name="maintenance_warning_once",
            )
        ]

    def __str__(self):
        return f"{self.kind} {self.due_on}"
