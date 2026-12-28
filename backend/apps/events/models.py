"""Tables des événements : espaces, dossiers, créneaux (spécifications phase 6, 8, 9.1 et 15.3).

Un créneau occupe un ou plusieurs espaces simples, montage et démontage compris. La base refuse
deux occupations bloquantes d'un même espace simple qui se chevauchent (RG-ESP-01).
"""

from django.conf import settings
from django.db import models

from apps.core.models import Establishment, StoredFile, TenantModel
from apps.socle.models import Customer, Invoice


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
        CONFIRMED = "confirme"
        RUNNING = "en_cours"
        FINISHED = "termine"
        CLOSED = "clos"
        LOST = "perdu"
        CANCELLED = "annule"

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
    confirmed_at = models.DateTimeField(null=True, blank=True)
    confirmed_by = person(null=True, blank=True)
    # Un responsable a confirmé sans l'acompte demandé : son motif (9.3).
    unpaid_reason = models.CharField(max_length=300, blank=True)
    # Minimum facturé, annoncé par le client (10.2) ; puis les personnes venues.
    guaranteed = models.PositiveIntegerField(null=True, blank=True)
    present = models.PositiveIntegerField(null=True, blank=True)
    started_at = models.DateTimeField(null=True, blank=True)
    # Matériel compté au retour ; ce qui manque se note (10.6).
    returned_at = models.DateTimeField(null=True, blank=True)
    return_note = models.CharField(max_length=500, blank=True)
    cancelled_at = models.DateTimeField(null=True, blank=True)
    cancel_reason = models.CharField(max_length=300, blank=True)
    # Pénalité facturée, taxes comprises ; zéro si elle a été levée.
    penalty = models.DecimalField(max_digits=18, decimal_places=4, null=True, blank=True)
    penalty_invoice = models.ForeignKey(
        Invoice, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    invoice = models.ForeignKey(
        Invoice, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    # Prévu, réel et coûts arrêtés avec la facture finale (10.6) ; montants en texte.
    review = models.JSONField(default=dict, blank=True)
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
            models.CheckConstraint(
                condition=~models.Q(status__in=["confirme", "en_cours", "termine", "clos"])
                | models.Q(confirmed_at__isnull=False, guaranteed__isnull=False),
                name="events_confirmed_has_guests",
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


# Devis (9.2) : prestations, forfaits, conditions, versions.


class LineFamily(models.TextChoices):
    ROOM = "salle"
    CATERING = "restauration"
    EQUIPMENT = "materiel"
    # Information seulement : le PMS facture les chambres.
    LODGING = "hebergement"
    PROVIDER = "prestataire"


def money_field(**options):
    return models.DecimalField(max_digits=20, decimal_places=4, **options)


class Service(TenantModel):
    """Prestation proposée dans les devis, avec son prix et son coût habituels (E210)."""

    establishment = place()
    family = models.CharField(max_length=20, choices=LineFamily)
    label = models.CharField(max_length=200)
    per_person = models.BooleanField(default=False)
    unit_price = money_field()
    # Famille de vente du Socle : elle décide des taxes.
    sales_family = models.CharField(max_length=40)
    cost = money_field(null=True, blank=True)
    status = models.CharField(max_length=20, choices=ListStatus, default=ListStatus.ACTIVE)
    version = models.PositiveIntegerField(default=1)

    class Meta:
        constraints = [
            org_id("service"),
            models.UniqueConstraint(
                fields=["organisation", "establishment", "label"],
                condition=models.Q(status="actif"),
                name="events_service_label",
            ),
            models.CheckConstraint(
                condition=models.Q(unit_price__gte=0)
                & (models.Q(cost__isnull=True) | models.Q(cost__gte=0)),
                name="events_service_amounts",
            ),
        ]


class Package(TenantModel):
    """Forfait : des prestations ajoutées ensemble, chacune avec sa taxe."""

    establishment = place()
    name = models.CharField(max_length=120)
    status = models.CharField(max_length=20, choices=ListStatus, default=ListStatus.ACTIVE)
    version = models.PositiveIntegerField(default=1)

    class Meta:
        constraints = [
            org_id("package"),
            models.UniqueConstraint(
                fields=["organisation", "establishment", "name"],
                condition=models.Q(status="actif"),
                name="events_package_name",
            ),
        ]


class PackageLine(TenantModel):
    package = models.ForeignKey(Package, on_delete=models.CASCADE, related_name="lines")
    service = models.ForeignKey(Service, on_delete=models.PROTECT, related_name="+")
    position = models.PositiveSmallIntegerField()
    quantity = models.DecimalField(max_digits=12, decimal_places=3)
    # Vide : le prix de la prestation.
    unit_price = money_field(null=True, blank=True)

    class Meta:
        constraints = [
            org_id("packageline"),
            models.CheckConstraint(
                condition=models.Q(quantity__gt=0)
                & (models.Q(unit_price__isnull=True) | models.Q(unit_price__gte=0)),
                name="events_packageline_amounts",
            ),
        ]


class Terms(TenantModel):
    """Conditions d'un contrat : échéancier, barème d'annulation, règles de la salle.

    Tout est saisi par l'établissement ; le devis envoyé en garde une copie (RG-DVS-06).
    """

    establishment = place()
    name = models.CharField(max_length=120)
    is_default = models.BooleanField(default=False)
    # [{percent, moment: signature | avant, days}] ; le reste se règle après l'événement.
    schedule = models.JSONField(default=list)
    # [{from_days, kind: acompte | pourcentage, percent}], du plus loin au plus près.
    cancellation = models.JSONField(default=list)
    rules = models.TextField(blank=True)
    conditions = models.TextField(blank=True)
    status = models.CharField(max_length=20, choices=ListStatus, default=ListStatus.ACTIVE)
    version = models.PositiveIntegerField(default=1)

    class Meta:
        constraints = [
            org_id("terms"),
            models.UniqueConstraint(
                fields=["organisation", "establishment", "name"],
                condition=models.Q(status="actif"),
                name="events_terms_name",
            ),
            models.UniqueConstraint(
                fields=["organisation", "establishment"],
                condition=models.Q(is_default=True),
                name="events_terms_default",
            ),
        ]


class Quote(TenantModel):
    """Une version du devis. Envoyée, elle ne change plus ; la base le garantit (RG-DVS-01)."""

    class Status(models.TextChoices):
        DRAFT = "brouillon"
        # Remise au-dessus du plafond : un responsable doit répondre.
        PENDING = "en_accord"
        SENT = "envoye"
        ACCEPTED = "accepte"
        REFUSED = "refuse"
        EXPIRED = "expire"
        REPLACED = "remplace"

    class Agreement(models.TextChoices):
        SIGNATURE = "signature"
        ATTACHED = "accord_joint"

    booking = models.ForeignKey(Booking, on_delete=models.PROTECT, related_name="quotes")
    number = models.PositiveIntegerField()
    status = models.CharField(max_length=20, choices=Status, default=Status.DRAFT)
    currency = models.CharField(max_length=3)
    # Nombre de personnes des lignes « par personne ».
    guests = models.PositiveIntegerField()
    # Vide jusqu'à l'envoi : la durée réglée s'applique.
    valid_until = models.DateField(null=True, blank=True)
    note = models.TextField(blank=True)
    terms = models.ForeignKey(
        Terms, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    # Copies prises à l'envoi : conditions, créneaux, client (effacé à l'anonymisation).
    terms_copy = models.JSONField(default=dict, blank=True)
    facts = models.JSONField(default=dict, blank=True)
    client = models.JSONField(default=dict, blank=True)
    # Sans l'hébergement, facturé à part par l'hôtel.
    total_ht = money_field(default=0)
    total_tax = money_field(default=0)
    total = money_field(default=0)
    total_discount = money_field(default=0)
    total_lodging = money_field(default=0)
    taxes = models.JSONField(default=list, blank=True)
    # Remise accordée par un responsable, pour ce contenu exact.
    discount_approved = money_field(null=True, blank=True)
    authors = models.JSONField(default=list, blank=True)
    created_by = person(null=True, blank=True)
    sent_at = models.DateTimeField(null=True, blank=True)
    document = models.ForeignKey(
        StoredFile, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    closed_reason = models.CharField(max_length=300, blank=True)
    # Accord du client : qui, quand, comment, sur quel document (16.5).
    accepted_at = models.DateTimeField(null=True, blank=True)
    accepted_name = models.CharField(max_length=150, blank=True)
    accepted_by = person(null=True, blank=True)
    agreement_kind = models.CharField(max_length=20, choices=Agreement, blank=True)
    agreement = models.ForeignKey(
        StoredFile, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    agreement_device = models.CharField(max_length=300, blank=True)
    document_sha256 = models.CharField(max_length=64, blank=True)
    contract = models.ForeignKey(
        StoredFile, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    version = models.PositiveIntegerField(default=1)

    class Meta:
        constraints = [
            org_id("quote"),
            models.UniqueConstraint(
                fields=["organisation", "booking", "number"], name="events_quote_number"
            ),
            models.UniqueConstraint(
                fields=["organisation", "booking"],
                condition=models.Q(status="accepte"),
                name="events_quote_one_accepted",
            ),
            models.UniqueConstraint(
                fields=["organisation", "booking"],
                condition=models.Q(status__in=["brouillon", "en_accord"]),
                name="events_quote_one_draft",
            ),
        ]
        indexes = [
            models.Index(fields=["organisation", "status"], name="events_quote_status"),
        ]

    def __str__(self):
        return f"{self.booking.number} v{self.number}"


class QuoteLine(TenantModel):
    quote = models.ForeignKey(Quote, on_delete=models.CASCADE, related_name="lines")
    position = models.PositiveSmallIntegerField()
    # La même d'une version à l'autre : elle dit ce qui a été ajouté, retiré ou changé.
    key = models.UUIDField()
    service = models.ForeignKey(
        Service, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    package = models.CharField(max_length=120, blank=True)
    family = models.CharField(max_length=20, choices=LineFamily)
    label = models.CharField(max_length=200)
    on_date = models.DateField(null=True, blank=True)
    per_person = models.BooleanField(default=False)
    quantity = models.DecimalField(max_digits=12, decimal_places=3)
    unit_price = money_field()
    discount_percent = models.DecimalField(max_digits=7, decimal_places=4, default=0)
    sales_family = models.CharField(max_length=40)
    cost = money_field(null=True, blank=True)
    total_ht = money_field(default=0)
    total = money_field(default=0)

    class Meta:
        constraints = [
            org_id("quoteline"),
            models.UniqueConstraint(
                fields=["organisation", "quote", "key"], name="events_quoteline_key"
            ),
            models.CheckConstraint(
                condition=models.Q(quantity__gt=0)
                & models.Q(unit_price__gte=0)
                & models.Q(discount_percent__gte=0)
                & models.Q(discount_percent__lte=100)
                & (models.Q(cost__isnull=True) | models.Q(cost__gte=0)),
                name="events_quoteline_amounts",
            ),
        ]

    @property
    def count(self):
        """Quantité vendue : une ligne par personne suit le nombre de personnes du devis."""
        return self.quantity * self.quote.guests if self.per_person else self.quantity


class QuoteSending(TenantModel):
    """Remise d'un devis au client ; un e-mail se rejoue seul (services/outgoing du CORE)."""

    class Channel(models.TextChoices):
        EMAIL = "email"
        HAND = "main_propre"
        MESSAGE = "messagerie"

    class Status(models.TextChoices):
        PENDING = "en_attente"
        SENT = "envoye"
        FAILED = "echec"

    quote = models.ForeignKey(Quote, on_delete=models.PROTECT, related_name="sendings")
    channel = models.CharField(max_length=20, choices=Channel)
    email = models.EmailField(blank=True)
    message = models.TextField(blank=True)
    status = models.CharField(max_length=20, choices=Status, default=Status.PENDING)
    attempts = models.PositiveSmallIntegerField(default=0)
    next_attempt_at = models.DateTimeField(null=True, blank=True)
    sent_at = models.DateTimeField(null=True, blank=True)
    sent_by = person(null=True, blank=True)

    class Meta:
        constraints = [org_id("quotesending")]


class Instalment(TenantModel):
    """Une échéance du contrat signé (9.4). Ce qui est reçu se lit sur les encaissements du Socle,
    dans l'ordre des échéances : un chèque impayé la rouvre sans autre écriture."""

    class Kind(models.TextChoices):
        SIGNATURE = "signature"
        BEFORE = "avant"
        BALANCE = "apres"

    booking = models.ForeignKey(Booking, on_delete=models.CASCADE, related_name="instalments")
    position = models.PositiveSmallIntegerField()
    kind = models.CharField(max_length=20, choices=Kind)
    percent = models.DecimalField(max_digits=7, decimal_places=4, null=True, blank=True)
    # Vide pour le solde : il se règle sur la facture.
    due_on = models.DateField(null=True, blank=True)
    amount = money_field()
    currency = models.CharField(max_length=3)
    # Le commercial est prévenu une seule fois du retard.
    warned = models.BooleanField(default=False)

    class Meta:
        constraints = [
            org_id("instalment"),
            models.UniqueConstraint(
                fields=["organisation", "booking", "position"], name="events_instalment_position"
            ),
        ]
        indexes = [models.Index(fields=["organisation", "due_on"], name="events_instalment_due")]


class DepositReminder(TenantModel):
    """Relance d'un acompte par e-mail ; elle se rejoue seule (services/outgoing du CORE)."""

    class Status(models.TextChoices):
        PENDING = "en_attente"
        SENT = "envoye"
        FAILED = "echec"

    booking = models.ForeignKey(Booking, on_delete=models.PROTECT, related_name="reminders")
    # Copie : l'échéancier peut changer avec une nouvelle version acceptée.
    due_on = models.DateField()
    amount = money_field()
    currency = models.CharField(max_length=3)
    email = models.EmailField(blank=True)
    message = models.TextField(blank=True)
    status = models.CharField(max_length=20, choices=Status, default=Status.PENDING)
    attempts = models.PositiveSmallIntegerField(default=0)
    next_attempt_at = models.DateTimeField(null=True, blank=True)
    sent_at = models.DateTimeField(null=True, blank=True)
    sent_by = person(null=True, blank=True)

    class Meta:
        constraints = [org_id("depositreminder")]


class Supplement(TenantModel):
    """Prestation ajoutée au compte pendant l'événement, hors du devis (10.5)."""

    booking = models.ForeignKey(Booking, on_delete=models.PROTECT, related_name="supplements")
    label = models.CharField(max_length=200)
    on_date = models.DateField(null=True, blank=True)
    quantity = models.DecimalField(max_digits=12, decimal_places=3)
    unit_price = money_field()
    sales_family = models.CharField(max_length=40)
    # Coût unitaire de la prestation du catalogue ; vide : inconnu.
    cost = money_field(null=True, blank=True)
    created_by = person(null=True, blank=True)

    class Meta:
        constraints = [
            org_id("supplement"),
            models.CheckConstraint(
                condition=models.Q(quantity__gt=0)
                & models.Q(unit_price__gte=0)
                & (models.Q(cost__isnull=True) | models.Q(cost__gte=0)),
                name="events_supplement_amounts",
            ),
        ]


# Fiche d'exécution (10.1) : consignes par équipe, versions, lectures.


class Team(models.TextChoices):
    ROOM = "salle"
    KITCHEN = "cuisine"
    TECHNICAL = "technique"
    LODGING = "hebergement"


class TeamMember(TenantModel):
    """Personne prévenue quand la partie de son équipe change, et qui en confirme la lecture."""

    establishment = place()
    team = models.CharField(max_length=20, choices=Team)
    user = person()

    class Meta:
        constraints = [
            org_id("teammember"),
            models.UniqueConstraint(
                fields=["organisation", "establishment", "team", "user"],
                name="events_teammember_unique",
            ),
        ]


class Sheet(TenantModel):
    """Version de la fiche d'un événement ; figée par la base une fois diffusée."""

    class Status(models.TextChoices):
        DRAFT = "brouillon"
        PUBLISHED = "diffusee"
        REPLACED = "remplacee"

    booking = models.ForeignKey(Booking, on_delete=models.PROTECT, related_name="sheets")
    number = models.PositiveIntegerField()
    status = models.CharField(max_length=20, choices=Status, default=Status.DRAFT)
    # Copie, à la diffusion, de ce qui vient du dossier : personnes, espaces, matériel,
    # prestations. Ni prix, ni identité.
    facts = models.JSONField(default=dict, blank=True)
    # Équipes dont la partie change avec cette version : elles seules confirment à nouveau.
    teams = models.JSONField(default=list, blank=True)
    published_at = models.DateTimeField(null=True, blank=True)
    published_by = person(null=True, blank=True)
    # L'auteur est prévenu une seule fois que le dossier a changé depuis.
    stale_told = models.BooleanField(default=False)
    created_by = person(null=True, blank=True)
    version = models.PositiveIntegerField(default=1)

    class Meta:
        constraints = [
            org_id("sheet"),
            models.UniqueConstraint(
                fields=["organisation", "booking", "number"], name="events_sheet_number"
            ),
            models.UniqueConstraint(
                fields=["organisation", "booking"],
                condition=models.Q(status="brouillon"),
                name="events_sheet_one_draft",
            ),
            models.UniqueConstraint(
                fields=["organisation", "booking"],
                condition=models.Q(status="diffusee"),
                name="events_sheet_one_published",
            ),
        ]


class SheetItem(TenantModel):
    """Étape du déroulé, consigne, allergie ou personnel demandé.

    Le reste de la fiche vient du dossier."""

    class Kind(models.TextChoices):
        STEP = "etape"
        NOTE = "consigne"
        ALLERGY = "allergie"
        STAFF = "personnel"  # Personnes demandées, entre deux heures.

    sheet = models.ForeignKey(Sheet, on_delete=models.CASCADE, related_name="items")
    position = models.PositiveSmallIntegerField()
    # La même d'une version à l'autre : elle dit ce qui a changé, et garde les étapes faites.
    key = models.UUIDField()
    kind = models.CharField(max_length=20, choices=Kind)
    # Vide : toutes les équipes.
    team = models.CharField(max_length=20, choices=Team, blank=True)
    starts_at = models.DateTimeField(null=True, blank=True)
    ends_at = models.DateTimeField(null=True, blank=True)
    # Vide une fois effacé : délai des données de santé, ou client anonymisé.
    label = models.CharField(max_length=500, blank=True)
    # Personnes concernées par une allergie, jamais leur nom (16.5) ; ou personnel demandé.
    guests = models.PositiveIntegerField(null=True, blank=True)

    class Meta:
        constraints = [
            org_id("sheetitem"),
            models.UniqueConstraint(
                fields=["organisation", "sheet", "key"], name="events_sheetitem_key"
            ),
            models.CheckConstraint(
                condition=models.Q(
                    kind="etape",
                    starts_at__isnull=False,
                    ends_at__isnull=True,
                    guests__isnull=True,
                )
                | models.Q(
                    kind="consigne",
                    starts_at__isnull=True,
                    ends_at__isnull=True,
                    guests__isnull=True,
                )
                | models.Q(
                    kind="allergie", starts_at__isnull=True, ends_at__isnull=True, guests__gt=0
                )
                | (
                    models.Q(
                        kind="personnel",
                        starts_at__isnull=False,
                        ends_at__isnull=False,
                        ends_at__gt=models.F("starts_at"),
                        guests__gt=0,
                    )
                    & ~models.Q(team="")
                ),
                name="events_sheetitem_kind",
            ),
        ]


class SheetAck(TenantModel):
    """Lecture confirmée d'une version, au nom d'une équipe."""

    sheet = models.ForeignKey(Sheet, on_delete=models.PROTECT, related_name="acks")
    team = models.CharField(max_length=20, choices=Team)
    read_by = person()

    class Meta:
        constraints = [
            org_id("sheetack"),
            models.UniqueConstraint(
                fields=["organisation", "sheet", "team", "read_by"], name="events_sheetack_unique"
            ),
        ]


class StepDone(TenantModel):
    """Étape faite le jour J ; elle le reste quand une nouvelle version sort."""

    booking = models.ForeignKey(Booking, on_delete=models.CASCADE, related_name="steps_done")
    key = models.UUIDField()
    done_by = person(null=True, blank=True)

    class Meta:
        constraints = [
            org_id("stepdone"),
            models.UniqueConstraint(
                fields=["organisation", "booking", "key"], name="events_stepdone_unique"
            ),
        ]


# Hébergement (10.3).


class Lodging(TenantModel):
    """Contingent de chambres demandé à l'hôtel. Les réservations restent chez l'hôtel : ici, la
    demande et sa réponse ; les chambres prises et restantes se relisent là-bas."""

    class Status(models.TextChoices):
        PLANNED = "prevu"
        GRANTED = "accorde"
        PARTIAL = "partiel"
        REFUSED = "refuse"

    class Billing(models.TextChoices):
        LEADER = "responsable"
        OCCUPANT = "occupant"
        MIXED = "mixte"  # Nuitées au client de l'événement, le reste à l'occupant.

    booking = models.OneToOneField(Booking, on_delete=models.CASCADE, related_name="lodging")
    status = models.CharField(max_length=20, choices=Status, default=Status.PLANNED)
    billing = models.CharField(max_length=20, choices=Billing, default=Billing.LEADER)
    release_on = models.DateField()
    # Motif d'un refus qui touche toute la demande : plafond de crédit, module arrêté.
    answer = models.CharField(max_length=500, blank=True)
    asked_at = models.DateTimeField(null=True, blank=True)
    version = models.PositiveIntegerField(default=1)

    class Meta:
        constraints = [org_id("lodging")]

    def __str__(self):
        return f"{self.booking_id} {self.status}"


class LodgingLine(TenantModel):
    """Tant de chambres d'un type, des mêmes dates, à un prix négocié par nuit."""

    lodging = models.ForeignKey(Lodging, on_delete=models.CASCADE, related_name="lines")
    position = models.PositiveSmallIntegerField()
    # Type et plan de l'hôtel, cités sans clé étrangère, avec le nom qu'ils avaient.
    room_type_ref = models.UUIDField()
    room_type_name = models.CharField(max_length=100)
    plan_ref = models.UUIDField()
    plan_name = models.CharField(max_length=100)
    arrival = models.DateField()
    departure = models.DateField()
    rooms = models.PositiveSmallIntegerField()
    adults = models.PositiveSmallIntegerField()
    price = models.DecimalField(max_digits=18, decimal_places=4)
    currency = models.CharField(max_length=3)
    granted = models.PositiveSmallIntegerField(default=0)
    # Rendues à la vente depuis : la fiche de l'hébergement ne les annonce plus.
    released = models.PositiveSmallIntegerField(default=0)
    reason = models.CharField(max_length=300, blank=True)

    class Meta:
        constraints = [
            org_id("lodgingline"),
            models.UniqueConstraint(
                fields=["organisation", "lodging", "room_type_ref", "arrival", "departure"],
                name="events_lodgingline_unique",
            ),
            models.CheckConstraint(
                condition=models.Q(departure__gt=models.F("arrival")),
                name="events_lodgingline_dates",
            ),
            models.CheckConstraint(
                condition=models.Q(rooms__gte=1, adults__gte=1, price__gte=0),
                name="events_lodgingline_values",
            ),
            models.CheckConstraint(
                condition=models.Q(
                    granted__lte=models.F("rooms"), released__lte=models.F("granted")
                ),
                name="events_lodgingline_counts",
            ),
        ]

    def __str__(self):
        return f"{self.rooms} {self.room_type_name}"


# Consommations au point de vente (10.4).


class TabPlan(TenantModel):
    """Ce que le point de vente peut servir pour l'événement : à son compte, dans une limite, ou
    compris dans le forfait."""

    booking = models.OneToOneField(Booking, on_delete=models.CASCADE, related_name="tab")
    # Vide : rien ne va au compte de l'organisateur. Dans la devise du contrat, taxes comprises.
    limit = money_field(null=True, blank=True)
    version = models.PositiveIntegerField(default=1)

    class Meta:
        constraints = [
            org_id("tabplan"),
            models.CheckConstraint(
                condition=models.Q(limit__isnull=True) | models.Q(limit__gt=0),
                name="events_tabplan_limit",
            ),
        ]


class TabItem(TenantModel):
    """Article de la carte compris dans le forfait, et ce qui en est déjà servi."""

    plan = models.ForeignKey(TabPlan, on_delete=models.CASCADE, related_name="items")
    position = models.PositiveSmallIntegerField()
    # Article du point de vente, cité sans clé étrangère, avec le nom qu'il avait.
    item_ref = models.UUIDField()
    item_name = models.CharField(max_length=200)
    quantity = models.PositiveIntegerField()
    per_person = models.BooleanField(default=False)
    used = models.PositiveIntegerField(default=0)

    class Meta:
        constraints = [
            org_id("tabitem"),
            models.UniqueConstraint(
                fields=["organisation", "plan", "item_ref"], name="events_tabitem_unique"
            ),
            models.CheckConstraint(
                condition=models.Q(quantity__gt=0), name="events_tabitem_quantity"
            ),
        ]


class TabCharge(TenantModel):
    """Addition portée au compte de l'événement, dans la devise du contrat. Figée ; elle s'annule
    avant la facture finale (RG-EXE-02)."""

    booking = models.ForeignKey(Booking, on_delete=models.PROTECT, related_name="tab_charges")
    bill_ref = models.UUIDField()
    order_number = models.PositiveIntegerField()
    outlet = models.CharField(max_length=100)
    on_date = models.DateField()
    currency = models.CharField(max_length=3)
    total_ht = money_field()
    total = money_field()
    # [{label, family, quantity, unit_ht, total_ht, total, discount_ht, taxes, cost}].
    lines = models.JSONField(default=list)
    # Part au-delà de la limite, et qui l'a acceptée : un responsable ou l'organisateur.
    over = money_field(default=0)
    approved_by = person(null=True, blank=True)
    agreed_name = models.CharField(max_length=150, blank=True)
    created_by = person(null=True, blank=True)
    cancelled_at = models.DateTimeField(null=True, blank=True)
    cancelled_by = person(null=True, blank=True)
    cancel_reason = models.CharField(max_length=200, blank=True)

    class Meta:
        constraints = [
            org_id("tabcharge"),
            models.UniqueConstraint(
                fields=["organisation", "bill_ref"], name="events_tabcharge_once"
            ),
            models.CheckConstraint(
                condition=models.Q(over=0)
                | models.Q(over__gt=0, approved_by__isnull=False)
                | models.Q(over__gt=0) & ~models.Q(agreed_name=""),
                name="events_tabcharge_over",
            ),
            models.CheckConstraint(
                condition=models.Q(cancelled_at__isnull=True)
                | models.Q(cancelled_by__isnull=False) & ~models.Q(cancel_reason=""),
                name="events_tabcharge_cancelled",
            ),
        ]
