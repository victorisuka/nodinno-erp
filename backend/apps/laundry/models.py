"""Tables de la blanchisserie : types de linge, dotations, lieux, mouvements et inventaires
(spécifications Maintenance, Blanchisserie et Événements, 6 et 15.2).

Le linge de l'hôtel se compte par type et par lieu, jamais pièce par pièce (décision M6). L'état
du linge est celui de son lieu : le propre et le sale ne se mêlent donc jamais (RG-LIN-06).
"""

from django.conf import settings
from django.db import models
from django.db.models import Q

from apps.core.models import Establishment, TenantModel


class ListStatus(models.TextChoices):
    ACTIVE = "actif"
    ARCHIVED = "archive"


class State(models.TextChoices):
    """Où en est le linge (6.2). « Sorti » n'est pas un état : il ne compte plus."""

    CLEAN = "propre"
    IN_SERVICE = "en_service"
    DIRTY = "sale"
    WASHING = "en_lavage"
    REPAIR = "en_reparation"


class Cause(models.TextChoices):
    """Pourquoi du linge sort."""

    WORN = "rebut"
    LOST = "perte"
    STOLEN = "vol"


def org_id(name):
    """Unicité (organisation, id) : elle porte les clés étrangères composées (A7)."""
    return models.UniqueConstraint(fields=["organisation", "id"], name=f"laundry_{name}_org_id")


def place():
    return models.ForeignKey(Establishment, on_delete=models.PROTECT, related_name="+")


def person(**options):
    return models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+", **options
    )


def cost_field():
    """Dans la devise de l'établissement ; vide : inconnu, et non gratuit."""
    return models.DecimalField(max_digits=20, decimal_places=4, null=True, blank=True)


class LinenType(TenantModel):
    """Drap double, serviette de bain, nappe… (6.1)."""

    establishment = place()
    name = models.CharField(max_length=60)
    size = models.CharField(max_length=30, blank=True)
    colour = models.CharField(max_length=30, blank=True)
    # Durée de vie prévue, en nombre de lavages.
    life_washes = models.PositiveIntegerField(null=True, blank=True)
    replacement_cost = cost_field()
    status = models.CharField(max_length=20, choices=ListStatus, default=ListStatus.ACTIVE)
    version = models.PositiveIntegerField(default=1)

    class Meta:
        constraints = [
            org_id("linentype"),
            models.UniqueConstraint(
                fields=["organisation", "establishment", "name", "size", "colour"],
                condition=Q(status="actif"),
                name="laundry_linentype_name",
            ),
            models.CheckConstraint(
                condition=(Q(life_washes=None) | Q(life_washes__gt=0))
                & (Q(replacement_cost=None) | Q(replacement_cost__gte=0)),
                name="laundry_linentype_values",
            ),
        ]

    def __str__(self):
        return " ".join(filter(None, (self.name, self.size, self.colour)))


class Allotment(TenantModel):
    """Dotation : tant de pièces par chambre, par table ou par personne, en tant de jeux (6.1)."""

    class Target(models.TextChoices):
        ROOM = "chambre"
        ROOM_TYPE = "type_chambre"
        TABLE = "table"
        PERSON = "personne"
        OTHER = "autre"

    linen_type = models.ForeignKey(LinenType, on_delete=models.CASCADE, related_name="allotments")
    position = models.PositiveSmallIntegerField()
    target = models.CharField(max_length=20, choices=Target)
    # Type de chambre du PMS, cité sans clé étrangère, avec le nom qu'il avait.
    target_ref = models.UUIDField(null=True, blank=True)
    target_name = models.CharField(max_length=100, blank=True)
    # Nombre de chambres, de tables ou de personnes ; vide : compté dans l'hébergement.
    units = models.PositiveIntegerField(null=True, blank=True)
    quantity = models.PositiveSmallIntegerField()
    # Vide : le nombre de jeux de l'établissement.
    sets = models.PositiveSmallIntegerField(null=True, blank=True)

    class Meta:
        constraints = [
            org_id("allotment"),
            models.CheckConstraint(
                condition=Q(quantity__gt=0) & (Q(sets=None) | Q(sets__gt=0)),
                name="laundry_allotment_quantity",
            ),
            models.CheckConstraint(
                condition=Q(target="type_chambre", target_ref__isnull=False, units=None)
                | Q(target="chambre", target_ref=None)
                | Q(target__in=["table", "personne", "autre"], target_ref=None)
                & Q(units__isnull=False),
                name="laundry_allotment_target",
            ),
        ]


class Place(TenantModel):
    """Lingerie, chambres, chariot, buanderie, couture. Un lieu n'a qu'un état de linge."""

    establishment = place()
    name = models.CharField(max_length=60)
    state = models.CharField(max_length=20, choices=State)
    status = models.CharField(max_length=20, choices=ListStatus, default=ListStatus.ACTIVE)
    version = models.PositiveIntegerField(default=1)

    class Meta:
        constraints = [
            org_id("place"),
            models.UniqueConstraint(
                fields=["organisation", "establishment", "name"],
                condition=Q(status="actif"),
                name="laundry_place_name",
            ),
        ]

    def __str__(self):
        return self.name


class Balance(TenantModel):
    """Quantité d'un type dans un lieu ; elle ne change que par un mouvement."""

    linen_type = models.ForeignKey(LinenType, on_delete=models.PROTECT, related_name="balances")
    place = models.ForeignKey(Place, on_delete=models.PROTECT, related_name="balances")
    quantity = models.PositiveIntegerField(default=0)

    class Meta:
        constraints = [
            org_id("balance"),
            models.UniqueConstraint(
                fields=["organisation", "linen_type", "place"], name="laundry_balance_once"
            ),
            # RG-LIN-01.
            models.CheckConstraint(condition=Q(quantity__gte=0), name="laundry_balance_positive"),
        ]


class Movement(TenantModel):
    """Du linge change de lieu, entre en circulation ou sort. Immuable : il s'annule par un
    mouvement inverse (RG-LIN-02)."""

    class Kind(models.TextChoices):
        ENTRY = "entree"
        MOVE = "deplacement"
        EXIT = "sortie"
        COUNT = "inventaire"
        REVERSAL = "annulation"

    establishment = place()
    kind = models.CharField(max_length=20, choices=Kind)
    linen_type = models.ForeignKey(LinenType, on_delete=models.PROTECT, related_name="movements")
    # Vide au départ : du linge entre. Vide à l'arrivée : il sort.
    from_place = models.ForeignKey(
        Place, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    from_state = models.CharField(max_length=20, choices=State, blank=True)
    to_place = models.ForeignKey(
        Place, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    to_state = models.CharField(max_length=20, choices=State, blank=True)
    quantity = models.PositiveIntegerField()
    cause = models.CharField(max_length=20, choices=Cause, blank=True)
    note = models.CharField(max_length=200, blank=True)
    # Coût de remplacement au moment d'une sortie ou d'un écart.
    unit_cost = cost_field()
    # Geste de l'écran : renvoyé deux fois, il ne compte qu'une fois.
    gesture_id = models.UUIDField(null=True, blank=True)
    source_type = models.CharField(max_length=30, blank=True)
    source_id = models.UUIDField(null=True, blank=True)
    reverses = models.OneToOneField(
        "self", null=True, blank=True, on_delete=models.PROTECT, related_name="reversal"
    )
    on_date = models.DateField()
    created_at = models.DateTimeField(auto_now_add=True)
    created_by = person(null=True, blank=True)

    class Meta:
        indexes = [
            models.Index(
                fields=["organisation", "establishment", "-created_at"],
                name="laundry_movement_list",
            )
        ]
        constraints = [
            org_id("movement"),
            models.UniqueConstraint(
                fields=["organisation", "gesture_id", "linen_type"],
                condition=Q(gesture_id__isnull=False),
                name="laundry_movement_gesture",
            ),
            models.CheckConstraint(condition=Q(quantity__gt=0), name="laundry_movement_quantity"),
            models.CheckConstraint(
                condition=Q(kind="entree", from_place=None, to_place__isnull=False)
                | Q(kind="deplacement", from_place__isnull=False, to_place__isnull=False)
                & ~Q(from_place=models.F("to_place"))
                | Q(kind="sortie", from_place__isnull=False, to_place=None) & ~Q(cause="")
                | Q(kind="inventaire", from_place=None, to_place__isnull=False)
                | Q(kind="inventaire", from_place__isnull=False, to_place=None)
                | Q(kind="annulation", reverses__isnull=False)
                & (Q(from_place__isnull=False) | Q(to_place__isnull=False)),
                name="laundry_movement_shape",
            ),
        ]


class Discard(TenantModel):
    """Sortie demandée ; au-dessus du seuil, un autre l'approuve (RG-LIN-04, 16.5). Le linge reste
    compté à sa place jusque-là."""

    class Status(models.TextChoices):
        WAITING = "a_approuver"
        DONE = "sortie"
        REFUSED = "refusee"

    establishment = place()
    linen_type = models.ForeignKey(LinenType, on_delete=models.PROTECT, related_name="discards")
    place = models.ForeignKey(Place, on_delete=models.PROTECT, related_name="+")
    quantity = models.PositiveIntegerField()
    cause = models.CharField(max_length=20, choices=Cause)
    reason = models.CharField(max_length=200)
    status = models.CharField(max_length=20, choices=Status, default=Status.WAITING)
    gesture_id = models.UUIDField()
    requested_at = models.DateTimeField(auto_now_add=True)
    requested_by = person()
    # Vides : sortie sous le seuil, sans accord.
    decided_at = models.DateTimeField(null=True, blank=True)
    decided_by = person(null=True, blank=True)
    refusal = models.CharField(max_length=200, blank=True)
    movement = models.OneToOneField(
        Movement, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )

    class Meta:
        constraints = [
            org_id("discard"),
            models.UniqueConstraint(
                fields=["organisation", "gesture_id"], name="laundry_discard_gesture"
            ),
            models.CheckConstraint(
                condition=Q(quantity__gt=0) & ~Q(reason=""), name="laundry_discard_reason"
            ),
            models.CheckConstraint(
                condition=Q(status="a_approuver", movement=None, decided_by=None)
                | Q(status="sortie", movement__isnull=False)
                | Q(status="refusee", movement=None, decided_by__isnull=False) & ~Q(refusal=""),
                name="laundry_discard_state",
            ),
            models.CheckConstraint(
                condition=Q(decided_by=None) | ~Q(decided_by=models.F("requested_by")),
                name="laundry_discard_two_people",
            ),
        ]


class Count(TenantModel):
    """Inventaire du linge d'un lieu (6.4). Les mouvements continuent pendant le comptage."""

    class Status(models.TextChoices):
        OPEN = "ouvert"
        SUBMITTED = "a_valider"
        APPROVED = "valide"
        CANCELLED = "annule"

    ONGOING = (Status.OPEN, Status.SUBMITTED)

    establishment = place()
    place = models.ForeignKey(Place, on_delete=models.PROTECT, related_name="counts")
    number = models.PositiveIntegerField()
    status = models.CharField(max_length=20, choices=Status, default=Status.OPEN)
    opened_at = models.DateTimeField(auto_now_add=True)
    opened_by = person()
    submitted_at = models.DateTimeField(null=True, blank=True)
    submitted_by = person(null=True, blank=True)
    closed_at = models.DateTimeField(null=True, blank=True)
    closed_by = person(null=True, blank=True)
    reason = models.CharField(max_length=200, blank=True)  # De l'annulation.
    version = models.PositiveIntegerField(default=1)

    class Meta:
        constraints = [
            org_id("count"),
            models.UniqueConstraint(
                fields=["organisation", "establishment", "number"], name="laundry_count_number"
            ),
            models.UniqueConstraint(
                fields=["organisation", "place"],
                condition=Q(status__in=["ouvert", "a_valider"]),
                name="laundry_count_ongoing",
            ),
        ]

    def __str__(self):
        return f"Inventaire du linge n° {self.number}"


class CountLine(TenantModel):
    """Ce qui a été compté, et ce que le lieu annonçait à cet instant."""

    count = models.ForeignKey(Count, on_delete=models.PROTECT, related_name="lines")
    linen_type = models.ForeignKey(LinenType, on_delete=models.PROTECT, related_name="+")
    # Vides : pas compté, sa quantité ne changera pas. Zéro : compté, il n'y en a plus.
    counted = models.PositiveIntegerField(null=True, blank=True)
    expected = models.PositiveIntegerField(null=True, blank=True)
    note = models.CharField(max_length=200, blank=True)
    counted_by = person(null=True, blank=True)
    counted_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            org_id("countline"),
            models.UniqueConstraint(
                fields=["organisation", "count", "linen_type"], name="laundry_countline_once"
            ),
            models.CheckConstraint(
                condition=Q(counted=None, expected=None, counted_by=None)
                | Q(counted__isnull=False, expected__isnull=False, counted_by__isnull=False),
                name="laundry_countline_counted",
            ),
        ]
