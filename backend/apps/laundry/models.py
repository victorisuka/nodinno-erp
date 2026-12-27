"""Tables de la blanchisserie : types de linge, dotations, lieux, mouvements, lots, inventaires,
et tickets du linge des clients (spécifications Maintenance, Blanchisserie et Événements, 6, 7 et
15.2).

Le linge de l'hôtel se compte par type et par lieu, jamais pièce par pièce (décision M6). L'état
du linge est celui de son lieu : le propre et le sale ne se mêlent donc jamais (RG-LIN-06).
"""

from django.conf import settings
from django.db import models
from django.db.models import Q

from apps.core.models import Establishment, Membership, StoredFile, TenantModel
from apps.socle.models import Customer, Invoice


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


class PriceBasis(models.TextChoices):
    """Ce que facture un prestataire de lavage."""

    PIECE = "piece"
    KILO = "kilo"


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
    # Article du Stock, cité sans clé étrangère : le linge neuf en sort (RG-LIN-05).
    stock_item_ref = models.UUIDField(null=True, blank=True)
    stock_item_name = models.CharField(max_length=100, blank=True)
    # Se remet à une personne contre signature (6.4).
    uniform = models.BooleanField(default=False)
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
    """Lingerie, chambres, chariot, buanderie, couture. Un lieu n'a qu'un état de linge.

    Un lieu de lavage est la buanderie de l'hôtel, ou un prestataire quand il porte un nom."""

    establishment = place()
    name = models.CharField(max_length=60)
    state = models.CharField(max_length=20, choices=State)
    # Fiche des Achats, citée sans clé étrangère, ou seulement un nom.
    provider_ref = models.UUIDField(null=True, blank=True)
    provider_name = models.CharField(max_length=150, blank=True)
    provider_contact = models.CharField(max_length=150, blank=True)
    # Prix convenu hors taxe ; vide : inconnu, le lot n'a pas de montant attendu.
    price_basis = models.CharField(max_length=10, choices=PriceBasis, blank=True)
    unit_price = cost_field()
    # Sert aux chambres après le ménage, pour cet étage ; étage vide : pour tous les autres.
    after_cleaning = models.BooleanField(default=False)
    floor = models.CharField(max_length=20, blank=True)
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
            models.CheckConstraint(
                condition=Q(provider_name="", provider_ref=None, provider_contact="")
                & Q(price_basis="")
                | Q(state="en_lavage") & ~Q(provider_name=""),
                name="laundry_place_provider",
            ),
            models.CheckConstraint(
                condition=Q(price_basis="", unit_price=None)
                | ~Q(price_basis="") & Q(unit_price__gte=0),
                name="laundry_place_price",
            ),
            models.CheckConstraint(
                condition=Q(after_cleaning=False, floor="")
                | Q(after_cleaning=True, state__in=["propre", "en_service", "sale"]),
                name="laundry_place_cleaning",
            ),
            # Un seul lieu par état et par étage : le ménage sait toujours où aller.
            models.UniqueConstraint(
                fields=["organisation", "establishment", "state", "floor"],
                condition=Q(after_cleaning=True, status="actif"),
                name="laundry_place_cleaning_once",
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
    # Linge abîmé ou perdu dans un lot de lavage.
    batch_line = models.ForeignKey(
        "BatchLine", null=True, blank=True, on_delete=models.PROTECT, related_name="discards"
    )
    # Uniforme remis à une personne, et perdu.
    uniform_issue = models.ForeignKey(
        "UniformIssue", null=True, blank=True, on_delete=models.PROTECT, related_name="discards"
    )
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


class Batch(TenantModel):
    """Lot de lavage : du linge part et revient en une fois (6.3)."""

    class Status(models.TextChoices):
        DRAFT = "a_envoyer"
        SENT = "envoye"
        RECEIVED = "recu"
        CLOSED = "clos"
        CANCELLED = "annule"

    # Du linge est chez le laveur, ou lui est réclamé.
    OUT = (Status.SENT, Status.RECEIVED)

    establishment = place()
    number = models.CharField(max_length=60)
    status = models.CharField(max_length=20, choices=Status, default=Status.DRAFT)
    from_place = models.ForeignKey(Place, on_delete=models.PROTECT, related_name="+")
    to_place = models.ForeignKey(Place, on_delete=models.PROTECT, related_name="batches")
    weight = models.DecimalField(max_digits=9, decimal_places=2, null=True, blank=True)
    note = models.CharField(max_length=200, blank=True)
    due_at = models.DateTimeField(null=True, blank=True)
    late_warned_at = models.DateTimeField(null=True, blank=True)
    # Copiés du lieu au départ ; prestataire vide : la buanderie de l'hôtel.
    provider_ref = models.UUIDField(null=True, blank=True)
    provider_name = models.CharField(max_length=150, blank=True)
    price_basis = models.CharField(max_length=10, choices=PriceBasis, blank=True)
    unit_price = cost_field()
    created_at = models.DateTimeField(auto_now_add=True)
    created_by = person()
    sent_at = models.DateTimeField(null=True, blank=True)
    sent_by = person(null=True, blank=True)
    received_at = models.DateTimeField(null=True, blank=True)
    received_by = person(null=True, blank=True)
    closed_at = models.DateTimeField(null=True, blank=True)
    closed_by = person(null=True, blank=True)
    reason = models.CharField(max_length=200, blank=True)  # De l'annulation.
    # Facture des Achats, citée sans clé étrangère, avec ce qu'elle était.
    invoice_ref = models.UUIDField(null=True, blank=True)
    invoice_label = models.CharField(max_length=200, blank=True)
    # Lavage à l'hôtel : programme suivi, avec le nom qu'il avait, et nombre de cycles (6.5).
    program = models.ForeignKey(
        "Program", null=True, blank=True, on_delete=models.PROTECT, related_name="batches"
    )
    program_name = models.CharField(max_length=60, blank=True)
    cycles = models.PositiveSmallIntegerField(null=True, blank=True)
    version = models.PositiveIntegerField(default=1)

    class Meta:
        indexes = [
            models.Index(
                fields=["organisation", "establishment", "-created_at"], name="laundry_batch_list"
            )
        ]
        constraints = [
            org_id("batch"),
            models.UniqueConstraint(
                fields=["organisation", "establishment", "number"], name="laundry_batch_number"
            ),
            models.CheckConstraint(
                condition=Q(weight=None) | Q(weight__gt=0), name="laundry_batch_weight"
            ),
            models.CheckConstraint(
                condition=Q(status="a_envoyer", sent_at=None)
                | Q(status="annule", sent_at=None) & ~Q(reason="")
                | Q(status="envoye", sent_at__isnull=False, received_at=None)
                & Q(due_at__isnull=False)
                | Q(status="recu", received_at__isnull=False, closed_at=None)
                | Q(status="clos", received_at__isnull=False, closed_at__isnull=False),
                name="laundry_batch_state",
            ),
            models.CheckConstraint(
                condition=Q(invoice_ref=None) | Q(status="clos", provider_ref__isnull=False),
                name="laundry_batch_invoice",
            ),
            models.CheckConstraint(
                condition=Q(program=None, program_name="", cycles=None)
                | Q(status="clos", program__isnull=False, provider_name="")
                & ~Q(program_name="")
                & (Q(cycles=None) | Q(cycles__gt=0)),
                name="laundry_batch_program",
            ),
        ]

    def __str__(self):
        return self.number

    @property
    def carrier(self) -> str:
        """Le prestataire, sinon le nom de la buanderie ; avant le départ, celui du lieu choisi."""
        planned = "" if self.sent_at else self.to_place.provider_name
        return self.provider_name or planned or self.to_place.name


class BatchLine(TenantModel):
    """Un type dans un lot : ce qui part, puis ce qui revient."""

    batch = models.ForeignKey(Batch, on_delete=models.CASCADE, related_name="lines")
    linen_type = models.ForeignKey(LinenType, on_delete=models.PROTECT, related_name="+")
    sent = models.PositiveIntegerField()
    # Vides : pas encore reçu.
    clean = models.PositiveIntegerField(null=True, blank=True)
    rewash = models.PositiveIntegerField(null=True, blank=True)
    damaged = models.PositiveIntegerField(null=True, blank=True)
    missing = models.PositiveIntegerField(null=True, blank=True)
    # Rendu en trop : signalé et mis de côté, il n'entre pas au total (16.3).
    extra = models.PositiveIntegerField(default=0)
    # Du manquant, ce qui est revenu depuis. Le perdu se lit dans les sorties.
    found = models.PositiveIntegerField(default=0)

    class Meta:
        constraints = [
            org_id("batchline"),
            models.UniqueConstraint(
                fields=["organisation", "batch", "linen_type"], name="laundry_batchline_once"
            ),
            models.CheckConstraint(condition=Q(sent__gt=0), name="laundry_batchline_sent"),
            # RG-LIN-03.
            models.CheckConstraint(
                condition=Q(clean=None, rewash=None, damaged=None, missing=None, extra=0, found=0)
                | Q(
                    sent=models.F("clean")
                    + models.F("rewash")
                    + models.F("damaged")
                    + models.F("missing"),
                    clean__isnull=False,
                    rewash__isnull=False,
                    damaged__isnull=False,
                    missing__isnull=False,
                    found__lte=models.F("missing"),
                )
                & (Q(extra=0) | Q(missing=0)),
                name="laundry_batchline_balanced",
            ),
        ]


class DoseBasis(models.TextChoices):
    """Ce que suit la dose d'un produit."""

    KILO = "kilo"
    CYCLE = "cycle"


class Program(TenantModel):
    """Programme de lavage de l'hôtel, et ses produits (EF-LAU-04, 6.5)."""

    establishment = place()
    name = models.CharField(max_length=60)
    basis = models.CharField(max_length=10, choices=DoseBasis)
    status = models.CharField(max_length=20, choices=ListStatus, default=ListStatus.ACTIVE)
    version = models.PositiveIntegerField(default=1)

    class Meta:
        constraints = [
            org_id("program"),
            models.UniqueConstraint(
                fields=["organisation", "establishment", "name"],
                condition=Q(status="actif"),
                name="laundry_program_name",
            ),
        ]

    def __str__(self):
        return self.name


class ProgramProduct(TenantModel):
    """Dose d'un produit, par kilo de linge ou par cycle."""

    program = models.ForeignKey(Program, on_delete=models.CASCADE, related_name="products")
    position = models.PositiveSmallIntegerField()
    # Article du Stock, cité sans clé étrangère ; vide : le produit ne se tient pas en stock.
    item_ref = models.UUIDField(null=True, blank=True)
    name = models.CharField(max_length=100)
    unit = models.CharField(max_length=10)
    dose = models.DecimalField(max_digits=12, decimal_places=4)

    class Meta:
        constraints = [
            org_id("programproduct"),
            models.CheckConstraint(
                condition=Q(dose__gt=0) & ~Q(name="") & ~Q(unit=""),
                name="laundry_programproduct_dose",
            ),
        ]


class BatchProduct(TenantModel):
    """Produit consommé par un lot : la dose prévue, et la quantité vraiment versée. Immuable."""

    batch = models.ForeignKey(Batch, on_delete=models.PROTECT, related_name="products")
    position = models.PositiveSmallIntegerField()
    item_ref = models.UUIDField(null=True, blank=True)
    name = models.CharField(max_length=100)
    unit = models.CharField(max_length=10)
    planned = models.DecimalField(max_digits=18, decimal_places=4)
    used = models.DecimalField(max_digits=18, decimal_places=4)
    warehouse_name = models.CharField(max_length=100, blank=True)
    # Au coût du stock à la sortie ; vide : inconnu.
    cost = cost_field()

    class Meta:
        constraints = [
            org_id("batchproduct"),
            models.CheckConstraint(
                condition=Q(planned__gte=0, used__gte=0), name="laundry_batchproduct_quantity"
            ),
        ]


class RoomChange(TenantModel):
    """Linge déplacé à la fin d'un ménage : une seule fois par tâche (RG-LIN-07)."""

    establishment = place()
    # Tâche et chambre de l'hébergement, citées sans clé étrangère.
    task_ref = models.UUIDField()
    room = models.CharField(max_length=20)
    on_date = models.DateField()
    wanted = models.PositiveIntegerField()
    placed = models.PositiveIntegerField()
    collected = models.PositiveIntegerField()
    # Ce qui a manqué ; vide : la chambre a toute sa dotation.
    problem = models.CharField(max_length=300, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            org_id("roomchange"),
            models.UniqueConstraint(
                fields=["organisation", "task_ref"], name="laundry_roomchange_once"
            ),
        ]


class UniformIssue(TenantModel):
    """Uniforme remis à une personne contre signature (6.4). Il reste compté en service."""

    establishment = place()
    linen_type = models.ForeignKey(LinenType, on_delete=models.PROTECT, related_name="issues")
    place = models.ForeignKey(Place, on_delete=models.PROTECT, related_name="+")
    # Vide : la personne n'a pas de compte dans Nodinno.
    member = models.ForeignKey(
        Membership, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    person_name = models.CharField(max_length=150)
    quantity = models.PositiveIntegerField()
    returned = models.PositiveIntegerField(default=0)
    # Déclaré perdu ; un refus de la sortie le rend à la charge de la personne.
    lost = models.PositiveIntegerField(default=0)
    note = models.CharField(max_length=200, blank=True)
    # Signée à l'écran ; vide : le bon signé est gardé sur papier.
    signature = models.ForeignKey(
        StoredFile, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    gesture_id = models.UUIDField()
    issued_at = models.DateTimeField(auto_now_add=True)
    issued_by = person()
    returned_at = models.DateTimeField(null=True, blank=True)
    version = models.PositiveIntegerField(default=1)

    class Meta:
        indexes = [
            models.Index(
                fields=["organisation", "establishment", "-issued_at"], name="laundry_uniform_list"
            )
        ]
        constraints = [
            org_id("uniformissue"),
            models.UniqueConstraint(
                fields=["organisation", "gesture_id"], name="laundry_uniform_gesture"
            ),
            models.CheckConstraint(
                condition=Q(quantity__gt=0, quantity__gte=models.F("returned") + models.F("lost"))
                & ~Q(person_name=""),
                name="laundry_uniform_quantity",
            ),
        ]

    @property
    def held(self) -> int:
        """Pièces encore chez la personne."""
        return self.quantity - self.returned - self.lost


class LinenPurchase(TenantModel):
    """Linge à racheter, demandé aux Achats (6.1)."""

    establishment = place()
    linen_type = models.ForeignKey(LinenType, on_delete=models.PROTECT, related_name="purchases")
    quantity = models.PositiveIntegerField()
    operation_id = models.UUIDField()
    # Demande d'achat, citée sans clé étrangère.
    request_ref = models.UUIDField()
    number = models.CharField(max_length=60)
    created_at = models.DateTimeField(auto_now_add=True)
    created_by = person()

    class Meta:
        constraints = [
            org_id("linenpurchase"),
            models.UniqueConstraint(
                fields=["organisation", "operation_id", "linen_type"],
                name="laundry_linenpurchase_once",
            ),
            models.CheckConstraint(
                condition=Q(quantity__gt=0), name="laundry_linenpurchase_quantity"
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


# Linge des clients (7). Il n'entre jamais dans les quantités du linge de l'hôtel (RG-BLA-05).


class Service(models.TextChoices):
    WASH = "lavage"
    IRON = "repassage"
    DRY_CLEAN = "nettoyage_sec"


def money_field(**options):
    return models.DecimalField(max_digits=20, decimal_places=4, **options)


class Article(TenantModel):
    """Chemise, robe, costume : ce que l'hôtel lave pour ses clients (7.1)."""

    establishment = place()
    name = models.CharField(max_length=60)
    sales_family = models.CharField(max_length=40)  # Code d'une famille de vente du Socle.
    status = models.CharField(max_length=20, choices=ListStatus, default=ListStatus.ACTIVE)
    version = models.PositiveIntegerField(default=1)

    class Meta:
        constraints = [
            org_id("article"),
            models.UniqueConstraint(
                fields=["organisation", "establishment", "name"],
                condition=Q(status="actif"),
                name="laundry_article_name",
            ),
        ]

    def __str__(self):
        return self.name


class Price(TenantModel):
    """Prix d'un article pour un service, dans la devise de l'établissement, et son délai."""

    article = models.ForeignKey(Article, on_delete=models.CASCADE, related_name="prices")
    service = models.CharField(max_length=20, choices=Service)
    price = money_field()
    delay_hours = models.PositiveSmallIntegerField()

    class Meta:
        constraints = [
            org_id("price"),
            models.UniqueConstraint(
                fields=["organisation", "article", "service"], name="laundry_price_once"
            ),
            models.CheckConstraint(
                condition=Q(price__gte=0, delay_hours__gt=0), name="laundry_price_values"
            ),
        ]


class Ticket(TenantModel):
    """Dépôt de linge par un client (7.2 et 7.3)."""

    class Status(models.TextChoices):
        DEPOSITED = "depose"
        CONFIRMED = "confirme"
        PROCESSING = "en_traitement"
        READY = "pret"
        HANDED_OVER = "remis"
        DISPUTED = "en_litige"
        CANCELLED = "annule"
        # Jamais réclamé : confié aux objets trouvés (RG-BLA-06).
        UNCLAIMED = "non_reclame"

    class Settlement(models.TextChoices):
        ROOM = "chambre"
        DIRECT = "direct"

    class Leaving(models.TextChoices):
        """Le client part avant la fin du lavage (16.3)."""

        WAIT = "attendre"
        SEND = "expedier"
        KEEP = "garder"

    OVER = (Status.HANDED_OVER, Status.CANCELLED, Status.UNCLAIMED)

    establishment = place()
    number = models.CharField(max_length=60)
    status = models.CharField(max_length=20, choices=Status, default=Status.DEPOSITED)
    customer = models.ForeignKey(Customer, on_delete=models.PROTECT, related_name="+")
    # Séjour du PMS, cité sans clé étrangère, avec ce qu'il était au dépôt.
    stay_ref = models.UUIDField(null=True, blank=True)
    reservation_ref = models.UUIDField(null=True, blank=True)
    room = models.CharField(max_length=20, blank=True)
    guest = models.CharField(max_length=300)
    departure = models.DateField(null=True, blank=True)
    express = models.BooleanField(default=False)
    express_percent = models.PositiveSmallIntegerField(default=0)
    promised_at = models.DateTimeField()
    # RG-BLA-04 : le client accepte un retour après son départ.
    late_accepted = models.BooleanField(default=False)
    instructions = models.CharField(max_length=300, blank=True)
    # Pièces annoncées par la liste du client ; différent du compte, on l'appelle avant de laver.
    announced = models.PositiveSmallIntegerField(null=True, blank=True)
    difference_answer = models.CharField(max_length=200, blank=True)
    settlement = models.CharField(max_length=20, choices=Settlement, blank=True)
    currency = models.CharField(max_length=3)
    prices_include_tax = models.BooleanField()
    total_ht = money_field()
    total = money_field()
    invoice = models.OneToOneField(
        Invoice, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    storage = models.CharField(max_length=60, blank=True)
    leaving = models.CharField(max_length=20, choices=Leaving, blank=True)
    leaving_note = models.CharField(max_length=200, blank=True)
    gesture_id = models.UUIDField()
    created_at = models.DateTimeField(auto_now_add=True)
    created_by = person()
    confirmed_at = models.DateTimeField(null=True, blank=True)
    confirmed_by = person(null=True, blank=True)
    ready_at = models.DateTimeField(null=True, blank=True)
    ready_by = person(null=True, blank=True)
    # Remise, annulation ou passage aux objets trouvés.
    closed_at = models.DateTimeField(null=True, blank=True)
    closed_by = person(null=True, blank=True)
    handed_to = models.CharField(max_length=150, blank=True)
    reason = models.CharField(max_length=200, blank=True)
    unclaimed_warned_at = models.DateTimeField(null=True, blank=True)
    version = models.PositiveIntegerField(default=1)

    class Meta:
        indexes = [
            models.Index(
                fields=["organisation", "establishment", "promised_at"], name="laundry_ticket_list"
            ),
            models.Index(
                fields=["organisation", "reservation_ref"], name="laundry_ticket_reservation"
            ),
        ]
        constraints = [
            org_id("ticket"),
            models.UniqueConstraint(
                fields=["organisation", "establishment", "number"], name="laundry_ticket_number"
            ),
            models.UniqueConstraint(
                fields=["organisation", "gesture_id"], name="laundry_ticket_gesture"
            ),
            # RG-BLA-02 : une charge sur le séjour, ou une facture ; jamais les deux.
            models.CheckConstraint(
                condition=Q(settlement="", invoice=None)
                | Q(settlement="chambre", invoice=None, stay_ref__isnull=False)
                | Q(settlement="direct"),
                name="laundry_ticket_settlement",
            ),
            models.CheckConstraint(
                condition=Q(status="depose", settlement="", confirmed_at=None)
                | Q(status__in=["confirme", "en_traitement", "pret", "en_litige"], closed_at=None)
                & ~Q(settlement="")
                | Q(status="remis", closed_at__isnull=False) & ~Q(settlement="") & ~Q(handed_to="")
                | Q(status__in=["annule", "non_reclame"], closed_at__isnull=False) & ~Q(reason=""),
                name="laundry_ticket_state",
            ),
        ]

    def __str__(self):
        return self.number


class TicketLine(TenantModel):
    """Article déposé ; nom, prix et taxes copiés au dépôt. Une ligne corrigée est retirée et une
    autre la remplace (RG-BLA-01)."""

    ticket = models.ForeignKey(Ticket, on_delete=models.CASCADE, related_name="lines")
    position = models.PositiveSmallIntegerField()
    article = models.ForeignKey(Article, on_delete=models.PROTECT, related_name="+")
    name = models.CharField(max_length=60)
    service = models.CharField(max_length=20, choices=Service)
    sales_family = models.CharField(max_length=40)
    delay_hours = models.PositiveSmallIntegerField()
    quantity = models.PositiveSmallIntegerField()
    colour = models.CharField(max_length=30, blank=True)
    brand = models.CharField(max_length=40, blank=True)
    condition = models.CharField(max_length=200, blank=True)
    # Supplément express compris.
    unit_price = money_field()
    unit_ht = money_field()
    total_ht = money_field()
    total = money_field()
    taxes = models.JSONField(default=list, blank=True)
    withdrawn = models.BooleanField(default=False)

    class Meta:
        constraints = [
            org_id("ticketline"),
            models.CheckConstraint(
                condition=Q(quantity__gt=0, unit_price__gte=0, total__gte=0),
                name="laundry_ticketline_values",
            ),
        ]

    def __str__(self):
        return self.name


class TicketPhoto(TenantModel):
    """État du linge au dépôt, ou dommage constaté ensuite (7.5)."""

    class Moment(models.TextChoices):
        DEPOSIT = "depot"
        CLAIM = "litige"

    ticket = models.ForeignKey(Ticket, on_delete=models.PROTECT, related_name="photos")
    moment = models.CharField(max_length=20, choices=Moment)
    file = models.ForeignKey(StoredFile, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    added_by = person()

    class Meta:
        constraints = [org_id("ticketphoto")]


class Claim(TenantModel):
    """Article perdu ou abîmé : la déclaration, puis la décision d'un responsable (7.5)."""

    class Kind(models.TextChoices):
        LOST = "perte"
        DAMAGED = "dommage"

    class Outcome(models.TextChoices):
        SOLVED = "resolu"
        REDUCTION = "reduction"
        REFUSED = "refuse"

    ticket = models.ForeignKey(Ticket, on_delete=models.PROTECT, related_name="claims")
    line = models.ForeignKey(TicketLine, on_delete=models.PROTECT, related_name="claims")
    kind = models.CharField(max_length=20, choices=Kind)
    quantity = models.PositiveSmallIntegerField()
    declaration = models.CharField(max_length=300)
    created_at = models.DateTimeField(auto_now_add=True)
    created_by = person()
    outcome = models.CharField(max_length=20, choices=Outcome, blank=True)
    decision = models.CharField(max_length=300, blank=True)
    # Taxes comprises, dans la devise du ticket.
    amount = money_field(null=True, blank=True)
    credit_note = models.OneToOneField(
        Invoice, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    decided_at = models.DateTimeField(null=True, blank=True)
    decided_by = person(null=True, blank=True)

    class Meta:
        constraints = [
            org_id("claim"),
            models.CheckConstraint(
                condition=Q(quantity__gt=0) & ~Q(declaration=""), name="laundry_claim_declared"
            ),
            models.CheckConstraint(
                condition=Q(outcome="", amount=None, decided_by=None, credit_note=None)
                | Q(outcome__in=["resolu", "refuse"], amount=None, decided_by__isnull=False)
                & Q(credit_note=None)
                & ~Q(decision="")
                | Q(outcome="reduction", amount__gt=0, decided_by__isnull=False)
                & ~Q(decision="")
                # L'auteur d'une déclaration ne s'accorde pas la réduction (16.5).
                & ~Q(decided_by=models.F("created_by")),
                name="laundry_claim_decided",
            ),
        ]
