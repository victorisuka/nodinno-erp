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
    # Adultes compris dans le prix de base ; au-delà, le supplément adulte (section 4.2).
    base_occupancy = models.PositiveSmallIntegerField(default=2)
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
            models.UniqueConstraint(fields=["organisation", "id"], name="room_block_org_id"),
            models.CheckConstraint(
                condition=models.Q(end_date__isnull=True)
                | models.Q(end_date__gt=models.F("start_date")),
                name="room_block_dates",
            ),
        ]

    def __str__(self):
        return f"{self.room_id} {self.start_date}"


class RoomHold(TenantModel):
    """Qui retient une chambre hors service, et jusqu'à quand. La mise hors service couvre toutes
    ses retenues ; la chambre revient à la vente avec la dernière (Maintenance, 4.6)."""

    block = models.ForeignKey(RoomBlock, on_delete=models.CASCADE, related_name="holds")
    # Vide : posée à la main. Sinon « issue:<id> », ou la clé donnée par un autre module.
    holder = models.CharField(max_length=100, blank=True)
    module = models.CharField(max_length=30, blank=True)
    reason = models.CharField(max_length=200)
    start_date = models.DateField()
    end_date = models.DateField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["organisation", "id"], name="room_hold_org_id"),
            models.UniqueConstraint(
                fields=["organisation", "holder"],
                condition=~models.Q(holder=""),
                name="room_hold_holder",
            ),
            models.CheckConstraint(
                condition=models.Q(end_date__isnull=True)
                | models.Q(end_date__gt=models.F("start_date")),
                name="room_hold_dates",
            ),
        ]

    def __str__(self):
        return self.reason


# Tarifs (spécifications du PMS, section 4 ; lot P-L2).


class BookingSource(TenantModel):
    """Origine d'une réservation, obligatoire (EF-PMS-50, décision P9)."""

    class Category(models.TextChoices):
        DIRECT = "direct"
        AGENCY = "agence"
        COMPANY = "societe"
        PLATFORM = "plateforme"

    code = models.CharField(max_length=30)
    name = models.CharField(max_length=100)
    category = models.CharField(max_length=20, choices=Category)
    active = models.BooleanField(default=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["organisation", "id"], name="booking_source_org_id"),
            models.UniqueConstraint(fields=["organisation", "code"], name="booking_source_code"),
        ]

    def __str__(self):
        return self.code


class RatePlan(TenantModel):
    """Formule vendue et ses règles d'annulation et de garantie (EF-PMS-10, EF-PMS-13)."""

    class Status(models.TextChoices):
        ACTIVE = "actif"
        ARCHIVED = "archive"

    class Audience(models.TextChoices):
        ALL = "tous"
        CATEGORY = "categorie"
        COMPANY = "societe"

    class Penalty(models.TextChoices):
        NONE = "aucune"
        PERCENT = "pourcentage"
        NIGHTS = "nuits"

    class Meal(models.TextChoices):
        BREAKFAST = "petit_dejeuner", "petit-déjeuner"
        LUNCH = "dejeuner", "déjeuner"
        DINNER = "diner", "dîner"

    class Deposit(models.TextChoices):
        NONE = "aucun"
        AMOUNT = "montant"
        PERCENT = "pourcentage"

    establishment = models.ForeignKey(Establishment, on_delete=models.PROTECT, related_name="+")
    code = models.CharField(max_length=20)
    name = models.CharField(max_length=100)
    # Repas servis au restaurant sans rien payer (POS, 7.5) : codes de `Meal`.
    meals = models.JSONField(default=list, blank=True)
    # Services inclus, en texte libre : ils s'impriment sur la confirmation.
    inclusions = models.JSONField(default=list, blank=True)
    # Formule entière dans une autre langue, services compris : {"en": "Bed and breakfast"}.
    translations = models.JSONField(default=dict, blank=True)
    audience = models.CharField(max_length=20, choices=Audience, default=Audience.ALL)
    customer_category = models.CharField(max_length=20, blank=True)
    company = models.ForeignKey(
        "socle.Customer", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    discount_percent = models.DecimalField(max_digits=7, decimal_places=4, default=0)
    # Annulation : sans frais jusqu'à N heures avant l'arrivée, puis pénalité.
    cancellation_hours = models.PositiveIntegerField(default=24)
    penalty_kind = models.CharField(max_length=20, choices=Penalty, default=Penalty.NIGHTS)
    penalty_value = models.DecimalField(max_digits=9, decimal_places=4, default=1)
    deposit_kind = models.CharField(max_length=20, choices=Deposit, default=Deposit.NONE)
    deposit_value = models.DecimalField(max_digits=18, decimal_places=4, default=0)
    deposit_due_days = models.PositiveSmallIntegerField(default=0)  # Jours avant l'arrivée.
    status = models.CharField(max_length=20, choices=Status, default=Status.ACTIVE)
    version = models.PositiveIntegerField(default=1)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["organisation", "id"], name="rate_plan_org_id"),
            models.UniqueConstraint(
                fields=["organisation", "establishment", "code"], name="rate_plan_code"
            ),
        ]

    def __str__(self):
        return self.code


class Season(TenantModel):
    """Saison d'un établissement (haute, basse, fêtes) ; ses plages ne se chevauchent pas."""

    establishment = models.ForeignKey(Establishment, on_delete=models.PROTECT, related_name="+")
    name = models.CharField(max_length=100)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["organisation", "id"], name="season_org_id"),
            models.UniqueConstraint(
                fields=["organisation", "establishment", "name"], name="season_name"
            ),
        ]

    def __str__(self):
        return self.name


class SeasonPeriod(TenantModel):
    """Plage de dates d'une saison, fin incluse ; aucune nuit dans deux saisons."""

    season = models.ForeignKey(Season, on_delete=models.CASCADE, related_name="periods")
    establishment = models.ForeignKey(Establishment, on_delete=models.PROTECT, related_name="+")
    start_date = models.DateField()
    end_date = models.DateField()

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=models.Q(end_date__gte=models.F("start_date")), name="season_period_dates"
            )
        ]

    def __str__(self):
        return f"{self.start_date} {self.end_date}"


class Rate(TenantModel):
    """Prix d'une nuit pour un plan, un type, une saison et un jour (section 4.2).

    Saison et jour vides : tarif de base, tous les jours. Un nouveau prix clôt l'ancien
    (`valid_to`, exclu) ; rien n'est réécrit (RG-TAR-01).
    """

    establishment = models.ForeignKey(Establishment, on_delete=models.PROTECT, related_name="+")
    plan = models.ForeignKey(RatePlan, on_delete=models.PROTECT, related_name="rates")
    room_type = models.ForeignKey(RoomType, on_delete=models.PROTECT, related_name="rates")
    season = models.ForeignKey(
        Season, null=True, blank=True, on_delete=models.PROTECT, related_name="rates"
    )
    weekday = models.PositiveSmallIntegerField(null=True, blank=True)  # 0 lundi … 6 dimanche.
    price = models.DecimalField(max_digits=18, decimal_places=4)
    valid_from = models.DateField()
    valid_to = models.DateField(null=True, blank=True)

    class Meta:
        constraints = [
            models.CheckConstraint(condition=models.Q(price__gte=0), name="rate_price_positive"),
            models.CheckConstraint(
                condition=models.Q(weekday__isnull=True) | models.Q(weekday__lte=6),
                name="rate_weekday",
            ),
            models.CheckConstraint(
                condition=models.Q(valid_to__isnull=True)
                | models.Q(valid_to__gt=models.F("valid_from")),
                name="rate_validity",
            ),
        ]

    def __str__(self):
        return f"{self.plan_id} {self.room_type_id} {self.price}"


class Supplement(TenantModel):
    """Supplément par nuit : adulte en plus, enfant (règle d'âge), lit (section 4.3)."""

    class Kind(models.TextChoices):
        ADULT = "adulte"
        CHILD = "enfant"
        BED = "lit"

    establishment = models.ForeignKey(Establishment, on_delete=models.PROTECT, related_name="+")
    kind = models.CharField(max_length=20, choices=Kind)
    # Vide : tous les types ; sinon, propre à un type.
    room_type = models.ForeignKey(
        RoomType, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    price = models.DecimalField(max_digits=18, decimal_places=4)
    # Enfant : [{"up_to_age": 2, "percent": 0}, {"up_to_age": 11, "percent": 50}] ; au-delà,
    # prix plein du supplément enfant.
    age_bands = models.JSONField(default=list, blank=True)

    class Meta:
        constraints = [
            models.CheckConstraint(condition=models.Q(price__gte=0), name="supplement_price"),
        ]

    def __str__(self):
        return f"{self.kind} {self.price}"


class StayRestriction(TenantModel):
    """Restriction sur une période, un plan et un type (EF-PMS-14)."""

    establishment = models.ForeignKey(Establishment, on_delete=models.PROTECT, related_name="+")
    plan = models.ForeignKey(
        RatePlan, null=True, blank=True, on_delete=models.CASCADE, related_name="+"
    )
    room_type = models.ForeignKey(
        RoomType, null=True, blank=True, on_delete=models.CASCADE, related_name="+"
    )
    start_date = models.DateField()
    end_date = models.DateField()  # Incluse.
    min_stay = models.PositiveSmallIntegerField(null=True, blank=True)
    closed_to_arrival = models.BooleanField(default=False)
    closed_to_departure = models.BooleanField(default=False)
    note = models.CharField(max_length=200, blank=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=models.Q(end_date__gte=models.F("start_date")),
                name="stay_restriction_dates",
            )
        ]

    def __str__(self):
        return f"{self.start_date} {self.end_date}"


# Réservations (spécifications du PMS, sections 5 et 6 ; lot P-L3).


class Reservation(TenantModel):
    """Engagement de vendre un type pour des dates (décisions P1, P2) ; devient un séjour."""

    class Status(models.TextChoices):
        OPTION = "option"
        CONFIRMED = "confirmee"
        CHECKED_IN = "arrivee"
        CHECKED_OUT = "depart"
        CANCELLED = "annulee"
        NO_SHOW = "non_presentee"

    number = models.CharField(max_length=40)
    establishment = models.ForeignKey(Establishment, on_delete=models.PROTECT, related_name="+")
    customer = models.ForeignKey("socle.Customer", on_delete=models.PROTECT, related_name="+")
    room_type = models.ForeignKey(RoomType, on_delete=models.PROTECT, related_name="+")
    room = models.ForeignKey(
        Room, null=True, blank=True, on_delete=models.PROTECT, related_name="reservations"
    )
    # Date depuis laquelle `room` est la chambre (vide = l'arrivée) : après un changement de
    # chambre, les nuits passées restent dans l'historique du séjour (RG-SEJ-04).
    room_from = models.DateField(null=True, blank=True)
    plan = models.ForeignKey(RatePlan, on_delete=models.PROTECT, related_name="+")
    source = models.ForeignKey(BookingSource, on_delete=models.PROTECT, related_name="+")
    # Agence ou société apporteuse, selon la source (décision P9).
    agent = models.ForeignKey(
        "socle.Customer", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    # Réservation de groupe (6.8) : le responsable est sur le groupe, l'occupant ici.
    group = models.ForeignKey(
        "ReservationGroup",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="reservations",
    )
    # Chambre d'un contingent dont l'occupant n'est pas encore connu : elle est au nom du
    # responsable et revient à la vente à la date de libération du groupe.
    awaiting_name = models.BooleanField(default=False)
    # Prix négocié d'une nuit pour cette chambre ; vide = le tarif du plan.
    agreed_price = models.DecimalField(max_digits=18, decimal_places=4, null=True, blank=True)
    external_reference = models.CharField(max_length=100, blank=True)
    # Code d'une campagne, cité par le client (CRM, 7.6).
    campaign_code = models.CharField(max_length=20, blank=True)
    arrival = models.DateField()
    departure = models.DateField()
    adults = models.PositiveSmallIntegerField()
    children_ages = models.JSONField(default=list, blank=True)
    extra_beds = models.PositiveSmallIntegerField(default=0)
    status = models.CharField(max_length=20, choices=Status)
    option_expires_at = models.DateTimeField(null=True, blank=True)
    # Prix copié à la création (décision P6), détail par nuit dans ReservationNight.
    currency = models.CharField(max_length=3)
    total_ht = models.DecimalField(max_digits=18, decimal_places=4)
    total = models.DecimalField(max_digits=18, decimal_places=4)
    # Règles du plan copiées à la confirmation (RG-RES-05) et garantie demandée.
    policy = models.JSONField(default=dict, blank=True)
    deposit_due = models.DecimalField(max_digits=18, decimal_places=4, default=0)
    deposit_due_date = models.DateField(null=True, blank=True)
    overbooked = models.BooleanField(default=False)
    override_reason = models.CharField(max_length=200, blank=True)
    expected_arrival_time = models.TimeField(null=True, blank=True)
    notes = models.TextField(blank=True)
    guest_requests = models.TextField(blank=True)  # Consignes du client (EF-PMS-37).
    cancel_reason = models.CharField(max_length=200, blank=True)
    penalty = models.DecimalField(max_digits=18, decimal_places=4, default=0)
    penalty_invoice = models.ForeignKey(
        "socle.Invoice", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    cancelled_at = models.DateTimeField(null=True, blank=True)
    idempotency_key = models.CharField(max_length=100)
    version = models.PositiveIntegerField(default=1)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["organisation", "id"], name="reservation_org_id"),
            models.UniqueConstraint(
                fields=["organisation", "idempotency_key"], name="reservation_idempotency"
            ),
            models.UniqueConstraint(
                fields=["organisation", "establishment", "number"], name="reservation_number"
            ),
            models.CheckConstraint(
                condition=models.Q(departure__gt=models.F("arrival")), name="reservation_dates"
            ),
        ]
        indexes = [
            models.Index(
                fields=["organisation", "establishment", "room_type", "arrival", "departure"],
                name="reservation_period",
            )
        ]

    def __str__(self):
        return self.number


class ReservationNight(TenantModel):
    """Prix d'une nuit copié sur la réservation, avec ses taxes (RG-TAR-03)."""

    reservation = models.ForeignKey(Reservation, on_delete=models.CASCADE, related_name="nights")
    date = models.DateField()
    base = models.DecimalField(max_digits=18, decimal_places=4)
    supplements = models.DecimalField(max_digits=18, decimal_places=4, default=0)
    discount = models.DecimalField(max_digits=18, decimal_places=4, default=0)
    price = models.DecimalField(max_digits=18, decimal_places=4)
    total_ht = models.DecimalField(max_digits=18, decimal_places=4)
    total = models.DecimalField(max_digits=18, decimal_places=4)
    taxes = models.JSONField(default=list, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["organisation", "reservation", "date"], name="reservation_night_once"
            )
        ]

    def __str__(self):
        return f"{self.reservation_id} {self.date}"


class Stay(TenantModel):
    """Séjour : naît à l'arrivée, vit jusqu'au départ (section 7)."""

    establishment = models.ForeignKey(Establishment, on_delete=models.PROTECT, related_name="+")
    reservation = models.OneToOneField(Reservation, on_delete=models.PROTECT, related_name="stay")
    checked_in_at = models.DateTimeField()
    checked_in_by = models.ForeignKey(
        "core.User", null=True, on_delete=models.PROTECT, related_name="+"
    )
    checked_out_at = models.DateTimeField(null=True, blank=True)
    checked_out_by = models.ForeignKey(
        "core.User", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )

    class Service(models.TextChoices):
        """Souhait du client pour le ménage de sa chambre occupée (10.2)."""

        CLEAN = "a_nettoyer"
        DO_NOT_DISTURB = "ne_pas_deranger"

    service_request = models.CharField(max_length=20, choices=Service, default=Service.CLEAN)

    class RoomCharges(models.TextChoices):
        """Additions du restaurant portées sur la chambre (POS, 7.2)."""

        ALLOWED = "permise"
        BLOCKED = "bloquee"
        OVER_LIMIT = "au_dela_du_plafond"

    room_charges = models.CharField(max_length=20, choices=RoomCharges, default=RoomCharges.ALLOWED)
    room_charges_reason = models.CharField(max_length=200, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["organisation", "id"], name="stay_org_id")]

    def __str__(self):
        return str(self.reservation_id)


class StayRoom(TenantModel):
    """Chambre d'un séjour sur une période (fin exclue) : on sait où le client a dormi."""

    stay = models.ForeignKey(Stay, on_delete=models.PROTECT, related_name="rooms")
    room = models.ForeignKey(Room, on_delete=models.PROTECT, related_name="stays")
    start = models.DateField()
    end = models.DateField()
    reason = models.CharField(max_length=200, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["organisation", "id"], name="stay_room_org_id"),
            models.CheckConstraint(
                condition=models.Q(end__gt=models.F("start")), name="stay_room_dates"
            ),
        ]

    def __str__(self):
        return f"{self.room_id} {self.start}–{self.end}"


class Occupant(TenantModel):
    """Personne logée ; son identité reste chiffrée dans le Socle (décision B6)."""

    stay = models.ForeignKey(Stay, on_delete=models.PROTECT, related_name="occupants")
    customer = models.ForeignKey("socle.Customer", on_delete=models.PROTECT, related_name="+")
    primary = models.BooleanField(default=False)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["organisation", "id"], name="occupant_org_id"),
            models.UniqueConstraint(
                fields=["organisation", "stay", "customer"], name="occupant_once"
            ),
        ]

    def __str__(self):
        return str(self.customer_id)


class Folio(TenantModel):
    """Registre des charges d'un séjour pour un payeur (section 8) ; facturé, il est fermé."""

    class Status(models.TextChoices):
        OPEN = "ouvert"
        INVOICED = "facture"

    stay = models.ForeignKey(Stay, on_delete=models.PROTECT, related_name="folios")
    sequence = models.PositiveSmallIntegerField()
    payer = models.ForeignKey("socle.Customer", on_delete=models.PROTECT, related_name="+")
    status = models.CharField(max_length=20, choices=Status, default=Status.OPEN)
    # Routage (8.2) : sortes de charges envoyées d'office vers ce folio.
    routes = models.JSONField(default=list, blank=True)
    invoice = models.ForeignKey(
        "socle.Invoice", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    invoiced_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["organisation", "id"], name="folio_org_id"),
            models.UniqueConstraint(
                fields=["organisation", "stay", "sequence"], name="folio_sequence"
            ),
        ]

    def __str__(self):
        return f"{self.stay_id} F{self.sequence}"


class Charge(TenantModel):
    """Ligne d'un folio, immuable (RG-FOL-02) : on la corrige par une charge inverse.

    Montants déjà calculés, taxes comprises : la facture du Socle les copie (décision B4).
    """

    class Kind(models.TextChoices):
        NIGHT = "nuitee"
        SUPPLEMENT = "supplement"
        SERVICE = "service"
        ADJUSTMENT = "ajustement"

    class Origin(models.TextChoices):
        NIGHT = "nuit"
        MANUAL = "saisie"
        TRANSFER = "transfert"
        CORRECTION = "correction"
        POS = "pos"
        LAUNDRY = "blanchisserie"
        LOYALTY = "fidelite"

    stay = models.ForeignKey(Stay, on_delete=models.PROTECT, related_name="charges")
    folio = models.ForeignKey(Folio, on_delete=models.PROTECT, related_name="charges")
    operating_date = models.DateField()
    kind = models.CharField(max_length=20, choices=Kind)
    origin = models.CharField(max_length=20, choices=Origin)
    reference = models.CharField(max_length=64, blank=True)
    label = models.CharField(max_length=200)
    family = models.CharField(max_length=40)
    quantity = models.DecimalField(max_digits=18, decimal_places=4)
    unit_price = models.DecimalField(max_digits=18, decimal_places=4)
    total_ht = models.DecimalField(max_digits=18, decimal_places=4)
    total = models.DecimalField(max_digits=18, decimal_places=4)
    taxes = models.JSONField(default=list, blank=True)
    night_date = models.DateField(null=True, blank=True)
    reverses = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.PROTECT, related_name="reversals"
    )
    reason = models.CharField(max_length=200, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["organisation", "id"], name="charge_org_id"),
            # Une nuitée par séjour et par nuit (RG-CLO-02).
            models.UniqueConstraint(
                fields=["organisation", "stay", "night_date"],
                condition=models.Q(origin="nuit"),
                name="charge_night_once",
            ),
            # Une consommation, une correction, un transfert ne se postent qu'une fois (RG-FOL-05).
            models.UniqueConstraint(
                fields=["organisation", "folio", "origin", "reference"],
                condition=~models.Q(reference=""),
                name="charge_reference_once",
            ),
        ]
        indexes = [models.Index(fields=["organisation", "folio"], name="charge_folio")]

    def __str__(self):
        return self.label


class MealUse(TenantModel):
    """Repas compris pris par une personne : une fois par jour (POS, RG-IMP-07)."""

    stay = models.ForeignKey(Stay, on_delete=models.PROTECT, related_name="meal_uses")
    day = models.DateField()
    meal = models.CharField(max_length=20, choices=RatePlan.Meal)
    person = models.PositiveSmallIntegerField()  # Rang parmi les personnes du séjour.
    released_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["organisation", "id"], name="meal_use_org_id"),
            models.UniqueConstraint(
                fields=["organisation", "stay", "day", "meal", "person"],
                condition=models.Q(released_at__isnull=True),
                name="meal_use_once",
            ),
        ]

    def __str__(self):
        return f"{self.stay_id} {self.day} {self.meal}"


class CleanlinessEvent(TenantModel):
    """Trace d'un changement de propreté : qui, quand, avant, après (RG-HSK-03)."""

    room = models.ForeignKey(Room, on_delete=models.PROTECT, related_name="cleanliness_events")
    before = models.CharField(max_length=20)
    after = models.CharField(max_length=20)
    reason = models.CharField(max_length=200, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["organisation", "id"], name="cleanliness_event_org_id")
        ]
        indexes = [
            models.Index(fields=["organisation", "room", "-created_at"], name="cleanliness_room")
        ]

    def __str__(self):
        return f"{self.room_id} {self.before}→{self.after}"


class HousekeepingTask(TenantModel):
    """Chambre à faire un jour donné, attribuée à une personne du ménage (10.2)."""

    class Status(models.TextChoices):
        TODO = "a_faire"
        STARTED = "en_cours"
        DONE = "terminee"

    class Reason(models.TextChoices):
        DEPARTURE = "depart"
        OCCUPIED = "recouche"
        ARRIVAL = "arrivee"
        VACANT = "libre_sale"

    establishment = models.ForeignKey(Establishment, on_delete=models.PROTECT, related_name="+")
    room = models.ForeignKey(Room, on_delete=models.PROTECT, related_name="tasks")
    day = models.DateField()
    reason = models.CharField(max_length=20, choices=Reason)
    priority = models.PositiveSmallIntegerField(default=0)
    assignee = models.ForeignKey(
        "core.Membership", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    status = models.CharField(max_length=20, choices=Status, default=Status.TODO)
    started_at = models.DateTimeField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["organisation", "id"], name="housekeeping_task_org_id"),
            models.UniqueConstraint(
                fields=["organisation", "room", "day"], name="housekeeping_task_once"
            ),
        ]

    def __str__(self):
        return f"{self.room_id} {self.day}"


class RoomIssue(TenantModel):
    """Panne signalée (10.3) : reste dans le PMS, même sans le module Maintenance."""

    class Status(models.TextChoices):
        OPEN = "ouvert"
        RESOLVED = "resolu"

    room = models.ForeignKey(Room, on_delete=models.PROTECT, related_name="issues")
    description = models.CharField(max_length=500)
    blocking = models.BooleanField(default=False)
    # Une mise hors service levée avant d'avoir commencé disparaît : le lien se vide.
    block = models.ForeignKey(
        RoomBlock, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    status = models.CharField(max_length=20, choices=Status, default=Status.OPEN)
    reported_by = models.ForeignKey(
        "core.User", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    # Référence d'une demande du module Maintenance, quand il est actif (décision B8).
    maintenance_reference = models.CharField(max_length=64, blank=True)
    resolved_at = models.DateTimeField(null=True, blank=True)
    resolution = models.CharField(max_length=200, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["organisation", "id"], name="room_issue_org_id")
        ]

    def __str__(self):
        return self.description[:40]


class Closure(TenantModel):
    """Journée d'exploitation clôturée (11.2) : rapport figé, jamais rouvert (RG-CLO-04)."""

    establishment = models.ForeignKey(Establishment, on_delete=models.PROTECT, related_name="+")
    day = models.DateField()
    report = models.JSONField(default=dict)
    warnings = models.JSONField(default=list, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["organisation", "id"], name="closure_org_id"),
            models.UniqueConstraint(
                fields=["organisation", "establishment", "day"], name="closure_once"
            ),
        ]

    def __str__(self):
        return f"{self.establishment_id} {self.day}"


# Agences, groupes et liste d'attente (sections 6.8, 6.9 et 9 ; lot P-L9).


class ReservationGroup(TenantModel):
    """Réservations liées, avec un responsable et une règle de facturation (6.8)."""

    class Billing(models.TextChoices):
        LEADER = "responsable"
        OCCUPANT = "occupant"
        MIXED = "mixte"  # Nuitées au responsable, le reste à l'occupant.

    establishment = models.ForeignKey(Establishment, on_delete=models.PROTECT, related_name="+")
    number = models.CharField(max_length=40)
    name = models.CharField(max_length=150)
    leader = models.ForeignKey("socle.Customer", on_delete=models.PROTECT, related_name="+")
    billing = models.CharField(max_length=20, choices=Billing, default=Billing.LEADER)
    notes = models.TextField(blank=True)
    # Contingent : ce jour-là, les chambres sans nom reviennent à la vente.
    release_on = models.DateField(null=True, blank=True)
    # Qui l'a demandé, par la clé qu'un autre module a donnée ; vide pour un groupe de l'hôtel.
    holder = models.CharField(max_length=100, blank=True)
    idempotency_key = models.CharField(max_length=100)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["organisation", "id"], name="reservation_group_org_id"),
            models.UniqueConstraint(
                fields=["organisation", "idempotency_key"], name="reservation_group_idempotency"
            ),
        ]
        indexes = [models.Index(fields=["organisation", "holder"], name="reservation_group_holder")]

    def __str__(self):
        return f"{self.number} {self.name}"


class Agency(TenantModel):
    """Conditions d'une agence, client du Socle de catégorie agence (9.1)."""

    customer = models.ForeignKey("socle.Customer", on_delete=models.PROTECT, related_name="+")
    commission_percent = models.DecimalField(max_digits=7, decimal_places=4)
    # RG-AGE-02 : une pénalité d'annulation donne-t-elle droit à commission ?
    on_penalty = models.BooleanField(default=False)
    conditions = models.TextField(blank=True)
    active = models.BooleanField(default=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["organisation", "id"], name="agency_org_id"),
            models.UniqueConstraint(fields=["organisation", "customer"], name="agency_customer"),
            models.CheckConstraint(
                condition=models.Q(commission_percent__gte=0, commission_percent__lte=100),
                name="agency_percent",
            ),
        ]

    def __str__(self):
        return str(self.customer_id)


class AgencyRate(TenantModel):
    """Taux particulier d'une agence pour un plan, un type, ou les deux (9.1)."""

    agency = models.ForeignKey(Agency, on_delete=models.CASCADE, related_name="rates")
    plan = models.ForeignKey(
        RatePlan, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    room_type = models.ForeignKey(
        RoomType, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    percent = models.DecimalField(max_digits=7, decimal_places=4)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["organisation", "agency", "plan", "room_type"],
                name="agency_rate_once",
                nulls_distinct=False,
            ),
            models.CheckConstraint(
                condition=models.Q(plan__isnull=False) | models.Q(room_type__isnull=False),
                name="agency_rate_target",
            ),
            models.CheckConstraint(
                condition=models.Q(percent__gte=0, percent__lte=100), name="agency_rate_percent"
            ),
        ]

    def __str__(self):
        return f"{self.agency_id} {self.percent}"


class Commission(TenantModel):
    """Montant dû à une agence pour une réservation ; payé, il est figé (RG-AGE-03)."""

    class Kind(models.TextChoices):
        COMMISSION = "commission"
        ADJUSTMENT = "ajustement"

    class Status(models.TextChoices):
        DUE = "a_payer"
        PAID = "payee"
        CANCELLED = "annulee"

    class Settlement(models.TextChoices):
        PAYMENT = "versement"
        DEDUCTION = "deduction"  # Retenue par l'agence sur ce qu'elle nous verse.

    agency = models.ForeignKey(Agency, on_delete=models.PROTECT, related_name="commissions")
    reservation = models.ForeignKey(
        Reservation, on_delete=models.PROTECT, related_name="commissions"
    )
    kind = models.CharField(max_length=20, choices=Kind)
    base = models.DecimalField(max_digits=18, decimal_places=4)
    percent = models.DecimalField(max_digits=7, decimal_places=4)
    amount = models.DecimalField(max_digits=18, decimal_places=4)
    currency = models.CharField(max_length=3)
    status = models.CharField(max_length=20, choices=Status, default=Status.DUE)
    settlement = models.CharField(max_length=20, choices=Settlement, blank=True)
    settlement_reference = models.CharField(max_length=100, blank=True)
    paid_at = models.DateTimeField(null=True, blank=True)
    reason = models.CharField(max_length=200, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["organisation", "id"], name="commission_org_id"),
            models.UniqueConstraint(
                fields=["organisation", "reservation"],
                condition=models.Q(kind="commission"),
                name="commission_once",
            ),
        ]
        indexes = [
            models.Index(fields=["organisation", "agency", "status"], name="commission_status")
        ]

    def __str__(self):
        return f"{self.reservation_id} {self.amount}"


class WaitlistEntry(TenantModel):
    """Client en attente d'une chambre d'un type complet (6.9)."""

    class Status(models.TextChoices):
        WAITING = "en_attente"
        CONVERTED = "convertie"
        CANCELLED = "annulee"

    establishment = models.ForeignKey(Establishment, on_delete=models.PROTECT, related_name="+")
    customer = models.ForeignKey("socle.Customer", on_delete=models.PROTECT, related_name="+")
    room_type = models.ForeignKey(RoomType, on_delete=models.PROTECT, related_name="+")
    arrival = models.DateField()
    departure = models.DateField()
    adults = models.PositiveSmallIntegerField()
    children_ages = models.JSONField(default=list, blank=True)
    notes = models.CharField(max_length=300, blank=True)
    status = models.CharField(max_length=20, choices=Status, default=Status.WAITING)
    # Dernière alerte ; vidée quand le type redevient complet, pour alerter à nouveau.
    alerted_at = models.DateTimeField(null=True, blank=True)
    reservation = models.ForeignKey(
        Reservation, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["organisation", "id"], name="waitlist_org_id"),
            models.CheckConstraint(
                condition=models.Q(departure__gt=models.F("arrival")), name="waitlist_dates"
            ),
        ]

    def __str__(self):
        return f"{self.customer_id} {self.arrival}"


# Vigilance, objets trouvés, pré-enregistrement (sections 6.9, 6.10 et 7.8 ; lot P-L10).


class WatchEntry(TenantModel):
    """Client signalé, dans toute l'organisation ; le motif n'est montré qu'avec permission."""

    class Kind(models.TextChoices):
        BANNED = "interdit"
        UNPAID = "impaye"
        OTHER = "autre"

    customer = models.ForeignKey("socle.Customer", on_delete=models.PROTECT, related_name="+")
    kind = models.CharField(max_length=20, choices=Kind)
    reason = models.CharField(max_length=500)
    active = models.BooleanField(default=True)
    lifted_at = models.DateTimeField(null=True, blank=True)
    lift_reason = models.CharField(max_length=200, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["organisation", "id"], name="watch_entry_org_id")
        ]
        indexes = [
            models.Index(fields=["organisation", "customer", "active"], name="watch_customer")
        ]

    def __str__(self):
        return str(self.customer_id)


class WatchDecision(TenantModel):
    """Décision d'un responsable sur une réservation d'un client signalé (RG-RES-08)."""

    reservation = models.ForeignKey(
        Reservation, on_delete=models.PROTECT, related_name="watch_decisions"
    )
    accepted = models.BooleanField()
    comment = models.CharField(max_length=300)
    # Signalements connus au moment de la décision : un nouveau en demande une autre.
    entries = models.JSONField(default=list)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["organisation", "id"], name="watch_decision_org_id")
        ]

    def __str__(self):
        return f"{self.reservation_id} {self.accepted}"


class LostItem(TenantModel):
    """Objet trouvé : gardé, puis restitué ou jeté, une seule fois (7.8)."""

    class Status(models.TextChoices):
        KEPT = "garde"
        RETURNED = "restitue"
        DISCARDED = "jete"

    establishment = models.ForeignKey(Establishment, on_delete=models.PROTECT, related_name="+")
    found_on = models.DateField()
    place = models.CharField(max_length=150)
    room = models.ForeignKey(
        Room, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    # Dernier séjour dans la chambre à cette date : un propriétaire probable, pas une preuve.
    reservation = models.ForeignKey(
        Reservation, null=True, blank=True, on_delete=models.PROTECT, related_name="lost_items"
    )
    description = models.CharField(max_length=500)
    storage = models.CharField(max_length=150, blank=True)
    status = models.CharField(max_length=20, choices=Status, default=Status.KEPT)
    closed_at = models.DateTimeField(null=True, blank=True)
    returned_to = models.CharField(max_length=200, blank=True)
    document_type = models.CharField(max_length=30, blank=True)
    # Les derniers caractères seulement : assez pour vérifier, pas une copie de la pièce.
    document_ending = models.CharField(max_length=4, blank=True)
    closing_note = models.CharField(max_length=200, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["organisation", "id"], name="lost_item_org_id")
        ]

    def __str__(self):
        return self.description[:40]


class PreRegistration(TenantModel):
    """Lien envoyé au client avant l'arrivée (6.10) ; seule l'empreinte du jeton est gardée."""

    class Status(models.TextChoices):
        # En attente et échec : seulement pour l'envoi automatique, suivi et rejoué.
        PENDING = "en_attente"
        FAILED = "echec"
        SENT = "envoye"
        SUBMITTED = "recu"
        APPROVED = "valide"
        REJECTED = "refuse"
        CLOSED = "clos"  # Remplacé par un nouveau lien, ou jamais traité puis effacé.

    reservation = models.ForeignKey(
        Reservation, on_delete=models.PROTECT, related_name="pre_registrations"
    )
    token_hash = models.CharField(max_length=64, unique=True)
    expires_at = models.DateTimeField()
    email = models.EmailField(blank=True)
    automatic = models.BooleanField(default=False)
    status = models.CharField(max_length=20, choices=Status, default=Status.SENT)
    attempts = models.PositiveSmallIntegerField(default=0)
    next_attempt_at = models.DateTimeField(null=True, blank=True)
    sent_at = models.DateTimeField(null=True, blank=True)
    submitted_at = models.DateTimeField(null=True, blank=True)
    # Saisie du client chiffrée, effacée dès qu'elle est traitée.
    payload_encrypted = models.TextField(blank=True)
    review_note = models.CharField(max_length=200, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["organisation", "id"], name="pre_registration_org_id"),
            models.UniqueConstraint(
                fields=["organisation", "reservation"],
                condition=models.Q(status__in=["en_attente", "envoye", "recu"]),
                name="pre_registration_open",
            ),
        ]
        indexes = [
            models.Index(
                fields=["organisation", "next_attempt_at"],
                condition=models.Q(status="en_attente"),
                name="pre_registration_due",
            )
        ]

    def __str__(self):
        return f"{self.reservation_id} {self.status}"


class Confirmation(TenantModel):
    """Confirmation d'une réservation (6.2) ou d'un groupe entier (6.8) : le document produit, et
    le suivi de son envoi."""

    class Status(models.TextChoices):
        READY = "pret"  # Produit, pas envoyé.
        PENDING = "en_attente"
        SENT = "envoye"
        FAILED = "echec"

    reservation = models.ForeignKey(
        Reservation,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="confirmations",
    )
    group = models.ForeignKey(
        ReservationGroup,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="confirmations",
    )
    # Personne nommée dans le document : la réservation peut ensuite changer de client.
    customer = models.ForeignKey(
        "socle.Customer", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    # Ce que dit le document : comparé à la réservation pour savoir s'il est encore à jour.
    content = models.JSONField()
    document = models.ForeignKey("core.StoredFile", on_delete=models.PROTECT, related_name="+")
    email = models.EmailField(blank=True)
    status = models.CharField(max_length=20, choices=Status, default=Status.READY)
    attempts = models.PositiveSmallIntegerField(default=0)
    next_attempt_at = models.DateTimeField(null=True, blank=True)
    sent_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["organisation", "id"], name="confirmation_org_id"),
            models.CheckConstraint(
                condition=models.Q(reservation=None, group__isnull=False)
                | models.Q(reservation__isnull=False, group=None),
                name="confirmation_one_target",
            ),
        ]
        indexes = [
            models.Index(
                fields=["organisation", "next_attempt_at"],
                condition=models.Q(status="en_attente"),
                name="confirmation_due",
            )
        ]

    def __str__(self):
        return f"{self.group_id or self.reservation_id} {self.status}"

    @property
    def target(self):
        """Ce que le document confirme : une réservation ou un groupe."""
        return self.group if self.group_id else self.reservation


class HealthNote(TenantModel):
    """Consigne liée à la santé d'un client (7.7, EF-PMS-37).

    `detail` est une donnée sensible : chiffrée, lue avec une permission et journalisée.
    `instruction` dit seulement quoi faire ; l'accueil et le ménage la voient, sans la raison.
    """

    customer = models.ForeignKey(
        "socle.Customer", on_delete=models.PROTECT, related_name="health_notes"
    )
    detail_encrypted = models.TextField()
    instruction = models.CharField(max_length=200, blank=True)

    class Meta:
        indexes = [models.Index(fields=["organisation", "customer"], name="health_note_customer")]

    def __str__(self):
        return f"{self.customer_id}"
