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


class WorkOrder(TenantModel):
    """Travail confié à un technicien, une équipe ou un prestataire (EF-MNT-03)."""

    class Kind(models.TextChoices):
        CORRECTIVE = "correctif"
        PREVENTIVE = "preventif"
        IMPROVEMENT = "amelioration"
        INSPECTION = "controle"

    class Assignee(models.TextChoices):
        PERSON = "technicien"
        TEAM = "equipe"
        PROVIDER = "prestataire"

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
    assignee_kind = models.CharField(max_length=20, choices=Assignee, blank=True)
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
    created_by = person(null=True)
    version = models.PositiveIntegerField(default=1)

    class Meta:
        constraints = [
            org_id("workorder"),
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
