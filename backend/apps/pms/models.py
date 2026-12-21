"""Parc de chambres (spécifications du PMS, section 3 ; lot P-L1)."""

from django.db import models

from apps.core.models import Establishment, TenantModel


class Amenity(TenantModel):
    """Équipement du catalogue de l'organisation (climatisation, balcon, vue…)."""

    code = models.CharField(max_length=30)
    name = models.CharField(max_length=100)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["organisation", "code"], name="amenity_code")
        ]

    def __str__(self):
        return self.code


class RoomType(TenantModel):
    """Catégorie vendue (décision P2) : une capacité, pas de numéro (section 3.1)."""

    class Status(models.TextChoices):
        ACTIVE = "actif"
        ARCHIVED = "archive"

    establishment = models.ForeignKey(Establishment, on_delete=models.PROTECT, related_name="+")
    code = models.CharField(max_length=20)
    name = models.CharField(max_length=100)
    # Noms dans d'autres langues : {"en": "Double room"}.
    translations = models.JSONField(default=dict, blank=True)
    max_adults = models.PositiveSmallIntegerField()
    max_children = models.PositiveSmallIntegerField(default=0)
    max_occupancy = models.PositiveSmallIntegerField()
    # [{"count": 1, "size": "double"}] : affichage seulement.
    beds = models.JSONField(default=list, blank=True)
    amenities = models.JSONField(default=list, blank=True)  # Codes du catalogue.
    description = models.TextField(blank=True)
    display_order = models.PositiveSmallIntegerField(default=0)
    status = models.CharField(max_length=20, choices=Status, default=Status.ACTIVE)
    version = models.PositiveIntegerField(default=1)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["organisation", "id"], name="room_type_org_id"),
            models.UniqueConstraint(
                fields=["organisation", "establishment", "code"], name="room_type_code"
            ),
            models.CheckConstraint(
                condition=models.Q(max_adults__gte=1)
                & models.Q(max_occupancy__gte=models.F("max_adults")),
                name="room_type_capacity",
            ),
        ]

    def __str__(self):
        return self.code


class Room(TenantModel):
    """Chambre numérotée ; occupation et propreté sont deux informations (décision P8)."""

    class Status(models.TextChoices):
        ACTIVE = "active"
        ARCHIVED = "archivee"

    class Cleanliness(models.TextChoices):
        DIRTY = "sale"
        CLEAN = "propre"
        INSPECTED = "inspectee"

    establishment = models.ForeignKey(Establishment, on_delete=models.PROTECT, related_name="+")
    number = models.CharField(max_length=20)
    # Type actuel ; l'historique daté est dans RoomTypePeriod (RG-PAR-02).
    room_type = models.ForeignKey(RoomType, on_delete=models.PROTECT, related_name="rooms")
    floor = models.CharField(max_length=20, blank=True)
    building = models.CharField(max_length=50, blank=True)
    # Équipements propres à la chambre, ajoutés ou retirés par rapport au type.
    amenities_added = models.JSONField(default=list, blank=True)
    amenities_removed = models.JSONField(default=list, blank=True)
    notes = models.TextField(blank=True)
    status = models.CharField(max_length=20, choices=Status, default=Status.ACTIVE)
    cleanliness = models.CharField(
        max_length=20, choices=Cleanliness, default=Cleanliness.INSPECTED
    )
    version = models.PositiveIntegerField(default=1)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["organisation", "id"], name="room_org_id"),
            models.UniqueConstraint(
                fields=["organisation", "establishment", "number"], name="room_number"
            ),
        ]

    def __str__(self):
        return self.number


class RoomTypePeriod(TenantModel):
    """Type d'une chambre sur une période : une chambre, un seul type à la fois (RG-PAR-02)."""

    room = models.ForeignKey(Room, on_delete=models.PROTECT, related_name="type_periods")
    room_type = models.ForeignKey(RoomType, on_delete=models.PROTECT, related_name="+")
    valid_from = models.DateField()
    valid_to = models.DateField(null=True, blank=True)  # Exclue ; vide = toujours en cours.
    reason = models.CharField(max_length=200, blank=True)

    def __str__(self):
        return f"{self.room_id} {self.room_type_id} {self.valid_from}"


class ConnectingRoom(TenantModel):
    """Deux chambres communicantes (EF-PMS-04) ; la paire est rangée, A avant B."""

    room_a = models.ForeignKey(Room, on_delete=models.CASCADE, related_name="+")
    room_b = models.ForeignKey(Room, on_delete=models.CASCADE, related_name="+")

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["organisation", "room_a", "room_b"], name="connecting_room_pair"
            ),
            models.CheckConstraint(
                condition=models.Q(room_a__lt=models.F("room_b")), name="connecting_room_order"
            ),
        ]

    def __str__(self):
        return f"{self.room_a_id} ↔ {self.room_b_id}"


class RoomBlock(TenantModel):
    """Mise hors service sur une période (EF-PMS-03) : la chambre quitte la vente."""

    room = models.ForeignKey(Room, on_delete=models.PROTECT, related_name="blocks")
    reason = models.CharField(max_length=200)
    start_date = models.DateField()
    end_date = models.DateField(null=True, blank=True)  # Exclue ; vide = fin ouverte.
    released_at = models.DateTimeField(null=True, blank=True)
    released_by = models.ForeignKey(
        "core.User", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=models.Q(end_date__isnull=True)
                | models.Q(end_date__gt=models.F("start_date")),
                name="room_block_dates",
            )
        ]

    def __str__(self):
        return f"{self.room_id} {self.start_date}"
