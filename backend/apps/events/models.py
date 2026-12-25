"""Tables des événements : espaces, dossiers, créneaux (spécifications phase 6, 8, 9.1 et 15.3).

Un créneau occupe un ou plusieurs espaces simples, montage et démontage compris. La base refuse
deux occupations bloquantes d'un même espace simple qui se chevauchent (RG-ESP-01).
"""

from django.conf import settings
from django.db import models

from apps.core.models import Establishment, StoredFile, TenantModel
from apps.socle.models import Customer


class ListStatus(models.TextChoices):
    ACTIVE = "actif"
    ARCHIVED = "archive"


def org_id(name):
    """Unicité (organisation, id) : elle porte les clés étrangères composées (A7)."""
    return models.UniqueConstraint(fields=["organisation", "id"], name=f"events_{name}_org_id")


def place():
    return models.ForeignKey(Establishment, on_delete=models.PROTECT, related_name="+")


def person(**options):
    return models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+", **options
    )


class Layout(models.TextChoices):
    THEATRE = "theatre"
    CLASSROOM = "classe"
    U_SHAPE = "u"
    BANQUET = "banquet"
    COCKTAIL = "cocktail"


class Space(TenantModel):
    """Salle, terrasse, ou réunion d'espaces simples (M9)."""

    class Status(models.TextChoices):
        ACTIVE = "actif"
        UNAVAILABLE = "indisponible"
        ARCHIVED = "archive"

    establishment = place()
    code = models.CharField(max_length=20)
    name = models.CharField(max_length=80)
    is_composite = models.BooleanField(default=False)
    area = models.DecimalField(max_digits=8, decimal_places=2, null=True, blank=True)
    # Équipements fixes : écran, sonorisation. Les mobiles sont des ressources.
    features = models.CharField(max_length=500, blank=True)
    opens_at = models.TimeField(null=True, blank=True)
    # Avant l'ouverture : l'espace ferme le lendemain.
    closes_at = models.TimeField(null=True, blank=True)
    quiet_from = models.TimeField(null=True, blank=True)
    plan = models.ForeignKey(
        StoredFile, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    status = models.CharField(max_length=20, choices=Status, default=Status.ACTIVE)
    version = models.PositiveIntegerField(default=1)

    class Meta:
        constraints = [
            org_id("space"),
            models.UniqueConstraint(
                fields=["organisation", "establishment", "code"], name="events_space_code"
            ),
        ]

    def __str__(self):
        return self.name


class SpacePart(TenantModel):
    composite = models.ForeignKey(Space, on_delete=models.CASCADE, related_name="parts")
    simple = models.ForeignKey(Space, on_delete=models.PROTECT, related_name="unions")

    class Meta:
        constraints = [
            org_id("spacepart"),
            models.UniqueConstraint(fields=["composite", "simple"], name="events_part_unique"),
        ]


class SpaceLayout(TenantModel):
    """Capacité, montage et démontage de l'espace dans une disposition."""

    space = models.ForeignKey(Space, on_delete=models.CASCADE, related_name="layouts")
    layout = models.CharField(max_length=20, choices=Layout)
    capacity = models.PositiveIntegerField()
    setup_minutes = models.PositiveIntegerField(default=0)
    teardown_minutes = models.PositiveIntegerField(default=0)

    class Meta:
        constraints = [
            org_id("spacelayout"),
            models.UniqueConstraint(fields=["space", "layout"], name="events_layout_unique"),
            models.CheckConstraint(
                condition=models.Q(capacity__gt=0), name="events_layout_capacity"
            ),
        ]


class SpaceRate(TenantModel):
    """Prix saisi par l'établissement ; le devis s'en servira."""

    class Unit(models.TextChoices):
        HOUR = "heure"
        HALF_DAY = "demi_journee"
        DAY = "journee"
        EVENING = "soiree"

    space = models.ForeignKey(Space, on_delete=models.CASCADE, related_name="rates")
    unit = models.CharField(max_length=20, choices=Unit)
    # Saison : un nom et des dates. Vides : toute l'année.
    season = models.CharField(max_length=60, blank=True)
    starts_on = models.DateField(null=True, blank=True)
    ends_on = models.DateField(null=True, blank=True)
    # 1 : lundi … 7 : dimanche. Vide : tous les jours.
    weekdays = models.JSONField(default=list, blank=True)
    price = models.DecimalField(max_digits=18, decimal_places=4)
    currency = models.CharField(max_length=3)

    class Meta:
        constraints = [
            org_id("spacerate"),
            models.CheckConstraint(condition=models.Q(price__gte=0), name="events_rate_price"),
        ]


class SpacePhoto(TenantModel):
    space = models.ForeignKey(Space, on_delete=models.PROTECT, related_name="photos")
    file = models.ForeignKey(StoredFile, on_delete=models.PROTECT, related_name="+")

    class Meta:
        constraints = [org_id("spacephoto")]


class Resource(TenantModel):
    """Matériel mobile compté en quantité : projecteurs, chaises."""

    establishment = place()
    name = models.CharField(max_length=80)
    quantity = models.PositiveIntegerField()
    status = models.CharField(max_length=20, choices=ListStatus, default=ListStatus.ACTIVE)
    version = models.PositiveIntegerField(default=1)

    class Meta:
        constraints = [
            org_id("resource"),
            models.UniqueConstraint(
                fields=["organisation", "establishment", "name"],
                condition=models.Q(status="actif"),
                name="events_resource_name",
            ),
        ]


class Booking(TenantModel):
    """Dossier : l'événement d'un client, de la demande à la clôture (9.1)."""

    class Status(models.TextChoices):
        REQUEST = "demande"
        OPTION = "option"
        LOST = "perdu"

    class Type(models.TextChoices):
        WEDDING = "mariage"
        SEMINAR = "seminaire"
        CONFERENCE = "conference"
        BANQUET = "banquet"
        OTHER = "autre"

    establishment = place()
    number = models.CharField(max_length=60)
    title = models.CharField(max_length=150)
    type = models.CharField(max_length=20, choices=Type)
    customer = models.ForeignKey(Customer, on_delete=models.PROTECT, related_name="+")
    # Personne à joindre, souvent différente du client (une société, les mariés).
    contact_name = models.CharField(max_length=150, blank=True)
    contact_phone = models.CharField(max_length=30, blank=True)
    starts_on = models.DateField()
    ends_on = models.DateField()
    expected = models.PositiveIntegerField()
    owner = person(null=True, blank=True)
    source = models.CharField(max_length=80, blank=True)
    notes = models.TextField(blank=True)
    status = models.CharField(max_length=20, choices=Status, default=Status.REQUEST)
    # L'ancienneté de l'option décide de qui passe devant.
    option_taken_at = models.DateTimeField(null=True, blank=True)
    option_until = models.DateTimeField(null=True, blank=True)
    option_warned = models.BooleanField(default=False)
    lost_reason = models.CharField(max_length=300, blank=True)
    created_by = person(null=True, blank=True)
    version = models.PositiveIntegerField(default=1)

    class Meta:
        constraints = [
            org_id("booking"),
            models.UniqueConstraint(
                fields=["organisation", "establishment", "number"], name="events_booking_number"
            ),
            models.CheckConstraint(
                condition=models.Q(ends_on__gte=models.F("starts_on")), name="events_booking_dates"
            ),
            models.CheckConstraint(
                condition=models.Q(status="option", option_until__isnull=False)
                | (~models.Q(status="option") & models.Q(option_until__isnull=True)),
                name="events_option_has_deadline",
            ),
        ]
        indexes = [
            models.Index(
                fields=["organisation", "establishment", "status"], name="events_booking_status"
            )
        ]

    def __str__(self):
        return self.number


class Slot(TenantModel):
    """Un espace, un créneau. Sans dossier : usage interne ou travaux."""

    class Kind(models.TextChoices):
        EVENT = "evenement"
        INTERNAL = "interne"
        WORKS = "travaux"

    establishment = place()
    booking = models.ForeignKey(
        Booking, null=True, blank=True, on_delete=models.PROTECT, related_name="slots"
    )
    space = models.ForeignKey(Space, on_delete=models.PROTECT, related_name="slots")
    kind = models.CharField(max_length=20, choices=Kind, default=Kind.EVENT)
    label = models.CharField(max_length=150, blank=True)
    layout = models.CharField(max_length=20, choices=Layout, blank=True)
    guests = models.PositiveIntegerField(default=0)
    starts_at = models.DateTimeField()
    ends_at = models.DateTimeField()
    # Date d'exploitation du début : un créneau qui passe minuit y reste (RG-ESP-05).
    business_date = models.DateField()
    setup_minutes = models.PositiveIntegerField(default=0)
    teardown_minutes = models.PositiveIntegerField(default=0)
    # Faux pour une demande, et pour une option de second rang.
    is_blocking = models.BooleanField(default=False)
    created_by = person(null=True, blank=True)
    version = models.PositiveIntegerField(default=1)

    class Meta:
        constraints = [
            org_id("slot"),
            models.CheckConstraint(
                condition=models.Q(ends_at__gt=models.F("starts_at")), name="events_slot_dates"
            ),
            models.CheckConstraint(
                condition=models.Q(kind="evenement", booking__isnull=False)
                | (~models.Q(kind="evenement") & models.Q(booking__isnull=True)),
                name="events_slot_kind",
            ),
        ]


class Occupation(TenantModel):
    """Ligne par espace simple occupé ; porte la contrainte d'exclusion (8.3)."""

    slot = models.ForeignKey(Slot, on_delete=models.CASCADE, related_name="occupations")
    space = models.ForeignKey(Space, on_delete=models.PROTECT, related_name="+")
    # Montage et démontage compris ; la fin n'en fait pas partie.
    starts_at = models.DateTimeField()
    ends_at = models.DateTimeField()
    is_blocking = models.BooleanField(default=False)

    class Meta:
        constraints = [
            org_id("occupation"),
            models.UniqueConstraint(fields=["slot", "space"], name="events_occupation_unique"),
        ]
        indexes = [
            models.Index(fields=["organisation", "space", "starts_at"], name="events_occupation_at")
        ]


class ResourceUse(TenantModel):
    slot = models.ForeignKey(Slot, on_delete=models.CASCADE, related_name="resources")
    resource = models.ForeignKey(Resource, on_delete=models.PROTECT, related_name="uses")
    quantity = models.PositiveIntegerField()

    class Meta:
        constraints = [
            org_id("resourceuse"),
            models.UniqueConstraint(fields=["slot", "resource"], name="events_use_unique"),
            models.CheckConstraint(condition=models.Q(quantity__gt=0), name="events_use_quantity"),
        ]
