"""Tables de la relation client (spécifications du CRM, 13.4).

Accords de contact : les textes présentés, le journal des décisions, la liste d'opposition et les
liens personnels. Aucun nom, numéro ni adresse n'est recopié du Socle : le contact n'est cité que
par une empreinte.
"""

from django.conf import settings
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.db.models import Q

from apps.core.models import Establishment, LegalEntity, StoredFile, TenantModel
from apps.socle.models import Customer


class Channel(models.TextChoices):
    EMAIL = "email"
    SMS = "sms"
    MESSAGING = "messagerie"
    CALL = "appel"


class Purpose(models.TextChoices):
    OFFERS = "offres"
    BIRTHDAY = "anniversaire"
    SURVEY = "satisfaction"


class Decision(models.TextChoices):
    GRANTED = "accord"
    REFUSED = "refus"
    WITHDRAWN = "retrait"


# Ce que le client peut répondre ; un retrait est un autre geste.
ANSWERS = [Decision.GRANTED.value, Decision.REFUSED.value]


class Method(models.TextChoices):
    """Comment la décision a été recueillie (5.2)."""

    TABLET = "tablette"  # Le client choisit lui-même, à la réception.
    PAPER = "papier"  # Fiche signée, jointe.
    PHONE = "telephone"  # Oral : une confirmation part avec un lien de retrait.
    DESK = "reception"  # Retrait demandé de vive voix.
    ONLINE = "pre_enregistrement"
    LINK = "lien"  # Centre de préférences.
    IMPORT = "import"
    MERGE = "fusion"
    ERASURE = "anonymisation"
    COMPLAINT = "plainte"  # Message signalé comme indésirable.
    STOP = "stop"  # Réponse STOP à un SMS.


def org_id(name):
    """Unicité (organisation, id) : elle porte les clés étrangères composées (A7)."""
    return models.UniqueConstraint(fields=["organisation", "id"], name=f"crm_{name}_org_id")


def cited(model, **options):
    return models.ForeignKey(model, on_delete=models.PROTECT, related_name="+", **options)


def person(**options):
    return cited(settings.AUTH_USER_MODEL, null=True, blank=True, **options)


class ConsentText(TenantModel):
    """Question posée au client pour un usage. Publiée, elle ne change plus (RG-ACC-06)."""

    purpose = models.CharField(max_length=20, choices=Purpose)
    language = models.CharField(max_length=2)
    body = models.TextField()
    # Donnée à la publication, par usage et par langue.
    version = models.PositiveIntegerField(null=True, blank=True)
    published_at = models.DateTimeField(null=True, blank=True)
    published_by = person()
    # Retiré de l'usage : plus aucun accord ne se recueille avec lui.
    withdrawn_at = models.DateTimeField(null=True, blank=True)
    revision = models.PositiveIntegerField(default=1)

    class Meta:
        constraints = [
            org_id("text"),
            models.UniqueConstraint(
                fields=["organisation", "purpose", "language", "version"],
                condition=Q(version__isnull=False),
                name="crm_text_version",
            ),
            models.CheckConstraint(
                condition=Q(version=None, published_at=None, withdrawn_at=None)
                | Q(version__isnull=False, published_at__isnull=False),
                name="crm_text_published",
            ),
        ]

    def __str__(self):
        return f"{self.purpose} {self.language} {self.version or ''}".strip()


class TextSender(TenantModel):
    """Société nommée dans le texte : l'accord ne vaut que pour elle (5.1)."""

    text = models.ForeignKey(ConsentText, on_delete=models.CASCADE, related_name="senders")
    legal_entity = cited(LegalEntity)

    class Meta:
        constraints = [
            org_id("sender"),
            models.UniqueConstraint(
                fields=["organisation", "text", "legal_entity"], name="crm_sender_once"
            ),
        ]

    def __str__(self):
        return f"{self.text_id} {self.legal_entity_id}"


class ConsentPaper(TenantModel):
    """Fiche signée, gardée comme preuve."""

    customer = cited(Customer)
    file = cited(StoredFile)
    added_by = person()

    class Meta:
        constraints = [org_id("paper")]

    def __str__(self):
        return str(self.file_id)


class ConsentEvent(TenantModel):
    """Ligne du journal des accords : elle ne se modifie ni ne se supprime (RG-ACC-01).

    L'état en vigueur est la dernière ligne d'un client pour un contact, un canal, un usage et une
    société ; sans ligne, c'est un refus (RG-ACC-02).
    """

    customer = cited(Customer)
    contact_hash = models.CharField(max_length=64)
    channel = models.CharField(max_length=20, choices=Channel)
    purpose = models.CharField(max_length=20, choices=Purpose)
    legal_entity = cited(LegalEntity)
    decision = models.CharField(max_length=20, choices=Decision)
    text = cited(ConsentText, null=True, blank=True)
    method = models.CharField(max_length=20, choices=Method)
    establishment = cited(Establishment, null=True, blank=True)
    collected_by = person()
    paper = cited(ConsentPaper, null=True, blank=True)
    # Origine d'un accord importé.
    note = models.CharField(max_length=200, blank=True)
    # Celle du fait : un accord importé porte sa date d'origine.
    occurred_at = models.DateTimeField()

    class Meta:
        constraints = [
            org_id("event"),
            # La preuve : le texte affiché, ou l'origine d'un accord importé.
            models.CheckConstraint(
                condition=~Q(decision="accord")
                | Q(text__isnull=False) & ~Q(method="import")
                | Q(method="import") & ~Q(note=""),
                name="crm_event_proof",
            ),
            models.CheckConstraint(
                condition=~Q(method="papier") | Q(paper__isnull=False), name="crm_event_paper"
            ),
        ]
        indexes = [
            models.Index(fields=["organisation", "customer", "occurred_at"], name="crm_event_who"),
            models.Index(
                fields=["organisation", "legal_entity", "occurred_at"], name="crm_event_when"
            ),
        ]

    def __str__(self):
        return f"{self.decision} {self.channel} {self.purpose}"


class Suppression(TenantModel):
    """Opposition : ce contact ne reçoit plus rien, quel que soit le client qui le porte (5.5).

    Seule l'empreinte est gardée : elle survit à l'anonymisation (RG-ACC-05).
    """

    contact_hash = models.CharField(max_length=64)
    channel = models.CharField(max_length=20, choices=Channel)
    purpose = models.CharField(max_length=20, choices=Purpose)
    legal_entity = cited(LegalEntity)
    reason = models.CharField(max_length=20, choices=Method)
    # Levée par le client lui-même, qui redonne son accord.
    lifted_at = models.DateTimeField(null=True, blank=True)
    lifted_by = cited(ConsentEvent, null=True, blank=True)

    class Meta:
        constraints = [
            org_id("suppression"),
            models.UniqueConstraint(
                fields=["organisation", "contact_hash", "channel", "purpose", "legal_entity"],
                condition=Q(lifted_at=None),
                name="crm_suppression_active",
            ),
            models.CheckConstraint(
                condition=Q(lifted_at=None, lifted_by=None)
                | Q(lifted_at__isnull=False, lifted_by__isnull=False),
                name="crm_suppression_lifted",
            ),
        ]

    def __str__(self):
        return f"{self.channel} {self.purpose}"


class PreferenceLink(TenantModel):
    """Page personnelle du client ; seule l'empreinte du jeton est gardée (15.3)."""

    customer = cited(Customer)
    establishment = cited(Establishment)
    # Le contact qui a reçu le lien : sur lui, le client peut lever son opposition.
    contact_hash = models.CharField(max_length=64)
    token_hash = models.CharField(max_length=64, unique=True)
    expires_at = models.DateTimeField()
    # Message de campagne qui portait ce lien ; vide pour un lien envoyé par l'hôtel.
    message = cited("crm.Message", null=True)

    class Meta:
        constraints = [org_id("link")]

    def __str__(self):
        return str(self.customer_id)


class ConsentPass(TenantModel):
    """Question passée à une visite : elle revient à la suivante, pas avant (11.3)."""

    customer = cited(Customer)
    source_module = models.CharField(max_length=30)
    source_ref = models.CharField(max_length=100)
    passed_by = person()

    class Meta:
        constraints = [
            org_id("pass"),
            models.UniqueConstraint(
                fields=["organisation", "customer", "source_module", "source_ref"],
                name="crm_pass_once",
            ),
        ]

    def __str__(self):
        return self.source_ref


# Profil, historique et mesures (lot CRM-L2).


class CustomerProfile(TenantModel):
    """Prolongement de la fiche du Socle, né au premier fait (RG-PRF-01). Aucune identité ici.

    L'anniversaire est donné par le client pour recevoir une attention : jour et mois, sans
    l'année. Il ne vient jamais de la date de naissance de sa pièce d'identité (4.4).
    """

    customer = cited(Customer)
    birthday_day = models.PositiveSmallIntegerField(null=True)
    birthday_month = models.PositiveSmallIntegerField(null=True)
    # Dernier jour où la réception a été prévenue : une fois par anniversaire.
    greeted_on = models.DateField(null=True)

    class Meta:
        constraints = [
            org_id("profile"),
            models.UniqueConstraint(fields=["organisation", "customer"], name="crm_profile_once"),
            models.CheckConstraint(
                condition=Q(birthday_day=None, birthday_month=None)
                | Q(
                    birthday_day__isnull=False,
                    birthday_month__isnull=False,
                    birthday_day__range=(1, 31),
                    birthday_month__range=(1, 12),
                ),
                name="crm_profile_birthday",
            ),
        ]

    def __str__(self):
        return str(self.customer_id)


class CustomerFact(TenantModel):
    """Ce qui s'est passé, copié du module d'origine et jamais corrigé ici (RG-PRF-02).

    L'objet d'origine est cité par son identifiant. Sans profil, le fait est celui d'une personne
    anonymisée : il compte dans les rapports, il ne mène plus à elle (RG-PRF-05).
    """

    class Kind(models.TextChoices):
        RESERVATION = "reservation"
        CANCELLATION = "cancellation"
        NO_SHOW = "no_show"
        STAY = "stay"
        VISIT = "visit"
        EVENT = "event"
        EVENT_CANCELLED = "event_cancelled"
        INVOICE = "invoice"
        CREDIT_NOTE = "credit_note"
        # Facture de son séjour, au nom d'un autre payeur : ce n'est pas lui qui a payé.
        COVERED = "covered"

    profile = models.ForeignKey(
        CustomerProfile, null=True, on_delete=models.PROTECT, related_name="facts"
    )
    establishment = cited(Establishment)
    kind = models.CharField(max_length=20, choices=Kind)
    source_module = models.CharField(max_length=20)
    source_ref = models.CharField(max_length=36)
    occurred_on = models.DateField()
    # Période concernée : dates du séjour ou de l'événement.
    starts_on = models.DateField(null=True)
    ends_on = models.DateField(null=True)
    reference = models.CharField(max_length=60, blank=True)
    # Code du type d'événement ; jamais un texte saisi.
    detail = models.CharField(max_length=30, blank=True)
    # Sorte de vente du séjour (direct, agence, société, plateforme).
    origin = models.CharField(max_length=20, blank=True)
    # Type de chambre du séjour ou point de vente de la visite, cité par son identifiant.
    item_ref = models.CharField(max_length=36, blank=True)
    # Un séjour en cours n'est pas encore un séjour passé.
    done = models.BooleanField(default=True)
    # Le client de la réservation, et non une personne qui l'accompagne.
    main = models.BooleanField(default=True)
    nights = models.PositiveIntegerField(default=0)
    covers = models.PositiveIntegerField(default=0)
    # Hors taxe ; un avoir est négatif. `base_amount` : devise principale de l'organisation,
    # vide quand aucun taux n'existait ce jour-là.
    amount = models.DecimalField(max_digits=20, decimal_places=4, null=True)
    currency = models.CharField(max_length=3, blank=True)
    base_amount = models.DecimalField(max_digits=20, decimal_places=4, null=True)
    # Qui paie, quand ce n'est pas le client : la facture qu'il voit, ou ses nuits.
    payer = cited(Customer, null=True)
    # Facture qu'un avoir annule, en tout ou partie.
    reverses = models.CharField(max_length=36, blank=True)

    class Meta:
        constraints = [
            org_id("fact"),
            # Un message rejoué n'ajoute rien (RG-PRF-03).
            models.UniqueConstraint(
                fields=["organisation", "source_module", "source_ref", "kind", "profile"],
                name="crm_fact_once",
            ),
            models.CheckConstraint(
                condition=Q(kind__in=["invoice", "credit_note", "covered"], amount__isnull=False)
                | ~Q(kind__in=["invoice", "credit_note", "covered"]) & Q(amount=None),
                name="crm_fact_amount",
            ),
        ]
        indexes = [
            models.Index(
                fields=["organisation", "profile", "-occurred_on"], name="crm_fact_timeline"
            ),
            models.Index(
                fields=["organisation", "establishment", "source_module"], name="crm_fact_place"
            ),
        ]

    def __str__(self):
        return f"{self.kind} {self.reference}"


class CustomerMetric(TenantModel):
    """Mesures d'un client dans un établissement ; celles du groupe s'additionnent (3.4)."""

    profile = models.ForeignKey(CustomerProfile, on_delete=models.CASCADE, related_name="metrics")
    establishment = cited(Establishment)
    stays = models.PositiveIntegerField(default=0)
    nights = models.PositiveIntegerField(default=0)
    visits = models.PositiveIntegerField(default=0)
    events = models.PositiveIntegerField(default=0)
    # Séjours terminés dans les douze derniers mois : deux font un client revenu.
    stays_year = models.PositiveIntegerField(default=0)
    no_shows = models.PositiveIntegerField(default=0)
    due = models.PositiveIntegerField(default=0)  # Réservations arrivées à échéance.
    last_visit_on = models.DateField(null=True)
    # Jour où un séjour sort des douze mois : la mesure se refait seule.
    refresh_on = models.DateField(null=True)

    class Meta:
        constraints = [
            org_id("metric"),
            models.UniqueConstraint(
                fields=["organisation", "profile", "establishment"], name="crm_metric_once"
            ),
        ]
        indexes = [
            models.Index(
                fields=["organisation", "establishment", "-last_visit_on"], name="crm_metric_recent"
            )
        ]

    def __str__(self):
        return str(self.profile_id)


# Préférences, remarques et demandes du client (section 4 ; lot CRM-L3).


class PreferenceType(TenantModel):
    """Valeur du catalogue ajoutée par l'organisation, ou valeur fournie qu'elle a retirée.

    Les valeurs fournies vivent dans le code (`services/tastes.py`). Une valeur ajoutée est relue
    avant de servir (RG-PRE-01).
    """

    class Family(models.TextChoices):
        ROOM = "chambre"
        BEDDING = "literie"
        FOOD = "restauration"
        CONTACT = "communication"
        TRANSPORT = "transport"

    class Status(models.TextChoices):
        PROPOSED = "proposee"
        ACTIVE = "active"
        RETIRED = "retiree"

    code = models.CharField(max_length=40)
    family = models.CharField(max_length=20, choices=Family)
    label = models.CharField(max_length=80)
    label_en = models.CharField(max_length=80, blank=True)
    # Le client seul peut la demander : un employé ne la note jamais de lui-même (RG-PRE-02).
    client_only = models.BooleanField(default=False)
    status = models.CharField(max_length=10, choices=Status, default=Status.PROPOSED)
    proposed_by = cited(settings.AUTH_USER_MODEL, null=True)
    reviewed_by = cited(settings.AUTH_USER_MODEL, null=True)

    class Meta:
        constraints = [
            org_id("preferencetype"),
            models.UniqueConstraint(
                fields=["organisation", "code"], name="crm_preferencetype_once"
            ),
        ]

    def __str__(self):
        return self.label


class CustomerPreference(TenantModel):
    """Goût d'un client, connu de tout le groupe : un souhait, pas une garantie (4.2)."""

    class Source(models.TextChoices):
        CLIENT = "client"
        ONLINE = "pre_enregistrement"
        TEAM = "equipe"

    customer = cited(Customer)
    code = models.CharField(max_length=40)
    source = models.CharField(max_length=20, choices=Source)
    # Observations de l'équipe, une par jour au plus.
    observations = models.PositiveSmallIntegerField(default=0)
    observed_on = models.DateField(null=True)
    # Dite par le client, ou confirmée par un employé ; vide tant qu'elle est seulement observée.
    confirmed_at = models.DateTimeField(null=True)
    establishment = cited(Establishment)
    author = cited(settings.AUTH_USER_MODEL, null=True)

    class Meta:
        constraints = [
            org_id("preference"),
            models.UniqueConstraint(
                fields=["organisation", "customer", "code"], name="crm_preference_once"
            ),
            models.CheckConstraint(
                condition=Q(confirmed_at__isnull=False)
                | Q(source="equipe", observations__gt=0, observed_on__isnull=False),
                name="crm_preference_known",
            ),
        ]

    def __str__(self):
        return self.code


class CustomerNote(TenantModel):
    """Remarque d'un employé, qu'on doit pouvoir lire au client (4.3)."""

    class Visibility(models.TextChoices):
        ESTABLISHMENT = "etablissement"
        RELATION = "relation"

    customer = cited(Customer)
    establishment = cited(Establishment)
    body = models.CharField(max_length=280)
    visibility = models.CharField(
        max_length=20, choices=Visibility, default=Visibility.ESTABLISHMENT
    )
    author = cited(settings.AUTH_USER_MODEL, null=True)
    # La remarque que celle-ci remplace ; l'ancienne reste tracée (RG-PRE-03).
    replaces = models.OneToOneField(
        "self", null=True, on_delete=models.SET_NULL, related_name="replacement"
    )
    hidden_at = models.DateTimeField(null=True)
    hidden_by = cited(settings.AUTH_USER_MODEL, null=True)
    hidden_reason = models.CharField(max_length=200, blank=True)

    class Meta:
        constraints = [
            org_id("note"),
            models.CheckConstraint(
                condition=Q(hidden_at=None, hidden_by=None, hidden_reason="")
                | Q(hidden_at__isnull=False) & ~Q(hidden_reason=""),
                name="crm_note_hidden",
            ),
        ]
        indexes = [
            models.Index(
                fields=["organisation", "customer", "-created_at"], name="crm_note_customer"
            )
        ]

    def __str__(self):
        return str(self.pk)


class DataRequest(TenantModel):
    """Le client demande ses données, ou leur effacement (11.4)."""

    class Kind(models.TextChoices):
        ACCESS = "acces"
        ERASURE = "effacement"

    class Status(models.TextChoices):
        OPEN = "ouverte"
        ANSWERED = "repondue"
        REFUSED = "refusee"

    customer = cited(Customer)
    establishment = cited(Establishment)
    kind = models.CharField(max_length=20, choices=Kind)
    status = models.CharField(max_length=10, choices=Status, default=Status.OPEN)
    received_on = models.DateField()
    due_on = models.DateField()
    identity_checked_by = cited(settings.AUTH_USER_MODEL, null=True)
    # Dernière remise du fichier : une demande d'accès ne se clôt pas sans elle.
    file_given_at = models.DateTimeField(null=True)
    closed_at = models.DateTimeField(null=True)
    closed_by = cited(settings.AUTH_USER_MODEL, null=True)
    refusal_reason = models.CharField(max_length=300, blank=True)
    reminded = models.BooleanField(default=False)

    class Meta:
        constraints = [
            org_id("datarequest"),
            models.UniqueConstraint(
                fields=["organisation", "customer", "kind"],
                condition=Q(status="ouverte"),
                name="crm_datarequest_open",
            ),
            models.CheckConstraint(
                condition=Q(status="ouverte", closed_at=None)
                | ~Q(status="ouverte") & Q(closed_at__isnull=False),
                name="crm_datarequest_closed",
            ),
        ]
        indexes = [
            models.Index(fields=["organisation", "status", "due_on"], name="crm_datarequest_due")
        ]

    def __str__(self):
        return f"{self.kind} {self.received_on}"


# Réclamations (9.4 à 9.7).


def person(**options):
    return cited(settings.AUTH_USER_MODEL, null=True, **options)


class Complaint(TenantModel):
    """Dossier ouvert pour un problème : un responsable, une échéance, une réponse."""

    class Origin(models.TextChoices):
        SPOKEN = "parole"
        CALL = "appel"
        LETTER = "courrier"
        SURVEY = "enquete"
        REVIEW = "avis"

    class Category(models.TextChoices):
        ROOM = "chambre"
        CLEANING = "proprete"
        NOISE = "bruit"
        FOOD = "restauration"
        SERVICE = "service"
        BILLING = "facturation"
        TECHNICAL = "technique"
        SAFETY = "securite"
        OTHER = "autre"

    class Priority(models.TextChoices):
        CRITICAL = "critique"
        HIGH = "haute"
        NORMAL = "normale"
        LOW = "basse"

    class Status(models.TextChoices):
        OPEN = "ouverte"
        TAKEN = "prise_en_charge"
        ANSWERED = "repondue"
        RESOLVED = "resolue"
        CLOSED = "close"

    LIVE = (Status.OPEN, Status.TAKEN, Status.ANSWERED)

    establishment = cited(Establishment)
    number = models.CharField(max_length=40)
    origin = models.CharField(max_length=10, choices=Origin, default=Origin.SPOKEN)
    # Quoi, qui, où : les trois champs de l'ouverture (12.4).
    description = models.CharField(max_length=1000, blank=True)
    customer = cited(Customer, null=True)
    # Quand la personne n'a pas de fiche : ce qui permet de la retrouver.
    contact_name = models.CharField(max_length=100, blank=True)
    place = models.CharField(max_length=100)
    present = models.BooleanField(default=True)
    category = models.CharField(max_length=15, choices=Category, blank=True)
    priority = models.CharField(max_length=10, choices=Priority)
    # Indemnité, blessure ou menace de procédure : la direction répond elle-même (RG-REC-06).
    reserved = models.BooleanField(default=False)
    status = models.CharField(max_length=20, choices=Status, default=Status.OPEN)
    opened_by = person()
    owner = person()
    # Personne mise en cause : ni traitement, ni clôture, ni lecture (RG-REC-04).
    implicated = person()
    # Les délais courent depuis ici : l'ouverture, ou la dernière réouverture.
    clock_at = models.DateTimeField()
    accept_due_at = models.DateTimeField()
    reply_due_at = models.DateTimeField()
    escalated_at = models.DateTimeField(null=True)
    late_warned_at = models.DateTimeField(null=True)
    late_escalated_at = models.DateTimeField(null=True)
    departure_warned_on = models.DateField(null=True)
    taken_at = models.DateTimeField(null=True)
    replied_at = models.DateTimeField(null=True)
    # Première réponse dans son délai ; ne change plus, même si le dossier se rouvre.
    in_time = models.BooleanField(null=True)
    cause = models.CharField(max_length=500, blank=True)
    resolved_at = models.DateTimeField(null=True)
    closed_at = models.DateTimeField(null=True)
    reopened = models.PositiveSmallIntegerField(default=0)
    source_module = models.CharField(max_length=30, blank=True)
    source_ref = models.CharField(max_length=100, blank=True)
    # Demande de maintenance créée d'un geste, citée sans clé étrangère.
    repair_ref = models.CharField(max_length=100, blank=True)
    version = models.PositiveIntegerField(default=1)

    class Meta:
        constraints = [
            org_id("complaint"),
            models.UniqueConstraint(
                fields=["organisation", "establishment", "number"], name="crm_complaint_number"
            ),
            models.CheckConstraint(
                condition=Q(status__in=["ouverte", "close"]) | Q(owner__isnull=False),
                name="crm_complaint_owner",
            ),
            models.CheckConstraint(
                condition=Q(implicated=None) | Q(owner=None) | ~Q(implicated=models.F("owner")),
                name="crm_complaint_implicated",
            ),
            # RG-REC-02.
            models.CheckConstraint(
                condition=~Q(status="resolue")
                | Q(replied_at__isnull=False, resolved_at__isnull=False)
                & ~Q(cause="")
                & ~Q(category=""),
                name="crm_complaint_resolved",
            ),
            models.CheckConstraint(
                condition=Q(status="close", closed_at__isnull=False)
                | ~Q(status="close") & Q(closed_at=None),
                name="crm_complaint_closed",
            ),
            models.CheckConstraint(
                condition=Q(reserved=False) | Q(priority="critique"),
                name="crm_complaint_reserved",
            ),
        ]
        indexes = [
            models.Index(
                fields=["organisation", "establishment", "status"], name="crm_complaint_status"
            ),
            models.Index(fields=["organisation", "customer"], name="crm_complaint_customer"),
        ]

    def __str__(self):
        return self.number


class ComplaintStep(TenantModel):
    """Journal d'un dossier ; immuable, sauf l'effacement de son texte."""

    class Kind(models.TextChoices):
        OPENED = "ouverture"
        TAKEN = "prise_en_charge"
        EDITED = "correction"
        ACTION = "action"
        REPLY = "reponse"
        GESTURE = "geste"
        REPAIR = "maintenance"
        ESCALATED = "escalade"
        RESOLVED = "resolution"
        REOPENED = "reouverture"
        CLOSED = "cloture"

    complaint = models.ForeignKey(Complaint, on_delete=models.PROTECT, related_name="steps")
    kind = models.CharField(max_length=20, choices=Kind)
    body = models.CharField(max_length=1000, blank=True)
    # Précision en code : canal d'une réponse, état d'un geste, délai dépassé.
    detail = models.CharField(max_length=40, blank=True)
    author = person()

    class Meta:
        constraints = [org_id("complaintstep")]
        indexes = [
            models.Index(
                fields=["organisation", "complaint", "created_at"], name="crm_complaintstep_order"
            )
        ]

    def __str__(self):
        return self.kind


class ComplaintGesture(TenantModel):
    """Geste commercial demandé par un dossier. Le module concerné le réalise (9.6)."""

    class Kind(models.TextChoices):
        DISCOUNT = "remise"
        CREDIT = "avoir"
        OFFERED = "service_offert"

    class Status(models.TextChoices):
        PENDING = "a_approuver"
        GRANTED = "accorde"
        REFUSED = "refuse"
        DONE = "fait"
        DROPPED = "abandonne"

    complaint = models.ForeignKey(Complaint, on_delete=models.PROTECT, related_name="gestures")
    kind = models.CharField(max_length=20, choices=Kind)
    amount = models.DecimalField(max_digits=18, decimal_places=4)
    currency = models.CharField(max_length=3)
    reason = models.CharField(max_length=300, blank=True)
    status = models.CharField(max_length=15, choices=Status)
    requested_by = person()
    # Pièce ou réservation où le geste a été fait.
    reference = models.CharField(max_length=100, blank=True)
    done_by = person()

    class Meta:
        constraints = [
            org_id("complaintgesture"),
            models.CheckConstraint(condition=Q(amount__gt=0), name="crm_complaintgesture_amount"),
            models.UniqueConstraint(
                fields=["organisation", "complaint"],
                condition=Q(status="a_approuver"),
                name="crm_complaintgesture_pending",
            ),
            models.CheckConstraint(
                condition=~Q(status="fait") | ~Q(reference=""), name="crm_complaintgesture_done"
            ),
        ]

    def __str__(self):
        return self.kind


class ComplaintPhoto(TenantModel):
    complaint = models.ForeignKey(Complaint, on_delete=models.PROTECT, related_name="photos")
    file = cited(StoredFile)
    added_by = person()

    class Meta:
        constraints = [org_id("complaintphoto")]

    def __str__(self):
        return str(self.pk)


# Segments (section 6 ; lot CRM-L5).


class Segment(TenantModel):
    """Règle qui désigne des clients. Elle ne donne aucun droit de leur écrire (RG-SEG-01)."""

    class Status(models.TextChoices):
        DRAFT = "brouillon"
        ACTIVE = "actif"
        ARCHIVED = "archive"

    # Vide : tous les établissements du groupe où le module est actif.
    establishment = cited(Establishment, null=True)
    name = models.CharField(max_length=80)
    # Critères connus de `services/criteria.py`, relus avant d'être gardés.
    rule = models.JSONField()
    rule_version = models.PositiveIntegerField(default=1)
    # Sa règle cite un montant : lue seulement avec le droit de voir les montants.
    uses_amounts = models.BooleanField(default=False)
    status = models.CharField(max_length=10, choices=Status, default=Status.DRAFT)
    size = models.PositiveIntegerField(null=True)
    counted_at = models.DateTimeField(null=True)
    archived_at = models.DateTimeField(null=True)
    version = models.PositiveIntegerField(default=1)

    class Meta:
        constraints = [
            org_id("segment"),
            models.CheckConstraint(
                condition=Q(status="brouillon", size=None, counted_at=None)
                | ~Q(status="brouillon") & Q(size__isnull=False, counted_at__isnull=False),
                name="crm_segment_counted",
            ),
        ]

    def __str__(self):
        return self.name


class SegmentMember(TenantModel):
    """Passage d'un client dans un segment ; sans date de sortie, il y est encore."""

    segment = models.ForeignKey(Segment, on_delete=models.CASCADE, related_name="members")
    customer = cited(Customer)
    entered_at = models.DateTimeField()
    left_at = models.DateTimeField(null=True)

    class Meta:
        constraints = [
            org_id("segmentmember"),
            models.UniqueConstraint(
                fields=["organisation", "segment", "customer"],
                condition=Q(left_at=None),
                name="crm_segmentmember_once",
            ),
        ]
        indexes = [
            models.Index(fields=["organisation", "customer"], name="crm_segmentmember_who"),
            models.Index(
                fields=["organisation", "segment", "entered_at"], name="crm_segmentmember_when"
            ),
        ]

    def __str__(self):
        return f"{self.segment_id} {self.customer_id}"


class SegmentList(TenantModel):
    """Segment figé un jour donné, avec la règle de ce jour-là (6.3)."""

    segment = models.ForeignKey(Segment, on_delete=models.PROTECT, related_name="lists")
    name = models.CharField(max_length=80)
    rule = models.JSONField()
    size = models.PositiveIntegerField()
    author = person()

    class Meta:
        constraints = [org_id("segmentlist")]

    def __str__(self):
        return self.name


class SegmentListEntry(TenantModel):
    list = models.ForeignKey(SegmentList, on_delete=models.CASCADE, related_name="entries")
    customer = cited(Customer)

    class Meta:
        constraints = [
            org_id("segmentlistentry"),
            models.UniqueConstraint(
                fields=["organisation", "list", "customer"], name="crm_segmentlistentry_once"
            ),
        ]
        indexes = [
            models.Index(fields=["organisation", "customer"], name="crm_segmentlistentry_who")
        ]

    def __str__(self):
        return f"{self.list_id} {self.customer_id}"


# Campagnes par e-mail (section 7 ; lot CRM-L6).


class MailSender(TenantModel):
    """Adresse d'envoi des campagnes d'un établissement. Rien ne part sans domaine vérifié (7.7)."""

    establishment = cited(Establishment)
    address = models.EmailField()
    reply_to = models.EmailField(blank=True)
    # Nom de la clé DKIM, donné par le prestataire d'envoi.
    dkim_selector = models.CharField(max_length=63)
    # Dernière lecture du domaine : {contrôle: trouvé}.
    checks = models.JSONField(default=dict)
    checked_at = models.DateTimeField(null=True)
    verified_at = models.DateTimeField(null=True)
    version = models.PositiveIntegerField(default=1)

    class Meta:
        constraints = [
            org_id("mailsender"),
            models.UniqueConstraint(
                fields=["organisation", "establishment"], name="crm_mailsender_once"
            ),
        ]

    def __str__(self):
        return self.address


class MailImage(TenantModel):
    """Image d'un message, redessinée à la réception ; elle ne change plus."""

    file = cited(StoredFile)
    name = models.CharField(max_length=100)
    size = models.PositiveIntegerField()

    class Meta:
        constraints = [org_id("mailimage")]

    def __str__(self):
        return self.name


class MailTemplate(TenantModel):
    """Modèle de message (7.4) : un brouillon modifiable et des versions publiées."""

    class Status(models.TextChoices):
        ACTIVE = "actif"
        ARCHIVED = "archive"

    name = models.CharField(max_length=80)
    purpose = models.CharField(max_length=20, choices=Purpose)
    channel = models.CharField(max_length=20, choices=Channel, default=Channel.EMAIL)
    status = models.CharField(max_length=10, choices=Status, default=Status.ACTIVE)
    draft = models.JSONField(default=dict)
    version = models.PositiveIntegerField(default=1)

    class Meta:
        constraints = [org_id("template")]

    def __str__(self):
        return self.name


class MailTemplateVersion(TenantModel):
    """Texte publié d'un modèle : ni modifié ni supprimé."""

    template = models.ForeignKey(MailTemplate, on_delete=models.PROTECT, related_name="versions")
    number = models.PositiveIntegerField()
    contents = models.JSONField()
    author = person()

    class Meta:
        constraints = [
            org_id("templateversion"),
            models.UniqueConstraint(
                fields=["organisation", "template", "number"], name="crm_templateversion_once"
            ),
        ]

    def __str__(self):
        return f"{self.template_id} {self.number}"


class Survey(TenantModel):
    """Questionnaire d'un établissement : une recommandation, trois thèmes, un commentaire (9.1).

    Actif, il ne change plus : ses notes restent comparables. On le remplace par une copie.
    """

    class Variant(models.TextChoices):
        STAY = "sejour"
        MEAL = "repas"
        EVENT = "evenement"

    class Status(models.TextChoices):
        DRAFT = "brouillon"
        ACTIVE = "actif"
        ARCHIVED = "archive"

    establishment = cited(Establishment)
    variant = models.CharField(max_length=10, choices=Variant)
    name = models.CharField(max_length=80)
    # Trois thèmes écrits par l'hôtel : [{"fr", "en"}].
    themes = models.JSONField(default=list)
    # Page où publier un avis, proposée à tous quelle que soit la note (K12).
    review_url = models.CharField(max_length=500, blank=True)
    status = models.CharField(max_length=10, choices=Status, default=Status.DRAFT)
    # Le QR code affiché dans l'établissement : public, il ne désigne personne.
    token = models.CharField(max_length=64)
    token_hash = models.CharField(max_length=64, unique=True)
    version = models.PositiveIntegerField(default=1)

    class Meta:
        constraints = [org_id("survey")]

    def __str__(self):
        return self.name


class Campaign(TenantModel):
    """Message envoyé une fois à une audience figée au lancement (7.1, 7.2).

    Avec un déclencheur, c'est un message automatique (7.5) : ses mots sont figés de la même façon,
    mais il ne finit pas ; chaque fait qui l'intéresse ajoute un destinataire.
    """

    class Status(models.TextChoices):
        DRAFT = "brouillon"
        WAITING = "a_approuver"
        SCHEDULED = "programmee"
        RUNNING = "en_cours"
        PAUSED = "suspendue"
        DONE = "terminee"
        STOPPED = "arretee"

    LIVE = [Status.WAITING, Status.SCHEDULED, Status.RUNNING, Status.PAUSED]

    class Trigger(models.TextChoices):
        STAY = "sejour"
        MEAL = "repas"
        EVENT = "evenement"
        BIRTHDAY = "anniversaire"
        RETURN = "retour"

    AFTER = [Trigger.STAY, Trigger.MEAL, Trigger.EVENT]

    trigger = models.CharField(max_length=15, choices=Trigger, blank=True)
    survey = cited(Survey, null=True)
    # Jours entre deux messages « revenez » à la même personne.
    repeat_days = models.PositiveIntegerField(null=True)
    # Dernière recherche de nouveaux destinataires.
    filled_at = models.DateTimeField(null=True)
    # L'expéditeur : l'accord vaut pour sa société.
    establishment = cited(Establishment)
    name = models.CharField(max_length=80)
    purpose = models.CharField(max_length=20, choices=Purpose)
    channel = models.CharField(max_length=20, choices=Channel, default=Channel.EMAIL)
    # Qui a créé ou modifié : aucune de ces personnes n'approuve (RG-CAM-03).
    editors = models.JSONField(default=list)
    segment = cited(Segment, null=True)
    list = cited(SegmentList, null=True)
    template_version = cited(MailTemplateVersion, null=True)
    contents = models.JSONField(default=dict)
    # Cité par le client à la réservation : la seule mesure du résultat (7.6).
    code = models.CharField(max_length=20)
    offer = models.CharField(max_length=200, blank=True)
    offer_conditions = models.CharField(max_length=500, blank=True)
    offer_until = models.DateField(null=True)
    status = models.CharField(max_length=15, choices=Status, default=Status.DRAFT)
    scheduled_at = models.DateTimeField(null=True)
    author = person()
    # Version de la règle du segment au moment de l'accord ; vide : pas d'accord donné.
    approved_rule = models.PositiveIntegerField(null=True)
    # Pourquoi elle est revenue en brouillon, ou s'est suspendue seule.
    note = models.CharField(max_length=30, blank=True)
    audience = models.JSONField(default=dict)
    launched_at = models.DateTimeField(null=True)
    finished_at = models.DateTimeField(null=True)
    # Panne du serveur d'envoi : depuis quand, et prochain essai (RG-CAM-07).
    outage_since = models.DateTimeField(null=True)
    retry_at = models.DateTimeField(null=True)
    version = models.PositiveIntegerField(default=1)

    class Meta:
        constraints = [
            org_id("campaign"),
            models.UniqueConstraint(fields=["organisation", "code"], name="crm_campaign_code"),
            models.CheckConstraint(
                condition=Q(status__in=["brouillon", "a_approuver"])
                | Q(scheduled_at__isnull=False) & (Q(segment__isnull=False) | ~Q(trigger="")),
                name="crm_campaign_ready",
            ),
            # Une seule version d'un message automatique écrit à la fois.
            models.UniqueConstraint(
                fields=["organisation", "establishment", "trigger"],
                condition=Q(status__in=["en_cours", "suspendue"]) & ~Q(trigger=""),
                name="crm_automation_once",
            ),
            models.CheckConstraint(
                condition=Q(offer="", offer_conditions="", offer_until=None)
                | Q(offer__gt="", offer_conditions__gt="", offer_until__isnull=False),
                name="crm_campaign_offer",
            ),
        ]
        indexes = [
            models.Index(
                fields=["organisation", "establishment", "status"], name="crm_campaign_status"
            )
        ]

    def __str__(self):
        return self.name


class Message(TenantModel):
    """Un message commercial à une personne ; l'adresse n'est citée que par son empreinte.

    La base refuse un message parti sans l'accord qui l'autorise (13.5).
    """

    class Status(models.TextChoices):
        QUEUED = "en_file"
        SENDING = "envoi"
        SENT = "envoye"
        DELIVERED = "remis"
        BOUNCED = "rejete"
        SKIPPED = "ecarte"
        DROPPED = "abandonne"

    LEFT = [Status.SENDING, Status.SENT, Status.DELIVERED, Status.BOUNCED]

    campaign = models.ForeignKey(Campaign, on_delete=models.PROTECT, related_name="messages")
    # Vide après une anonymisation : le bilan garde son compte.
    customer = cited(Customer, null=True)
    channel = models.CharField(max_length=20, choices=Channel, default=Channel.EMAIL)
    # Le fait qui déclenche un message automatique ; vide pour une campagne.
    occasion = models.CharField(max_length=60, blank=True)
    # SMS facturés.
    parts = models.PositiveSmallIntegerField(default=0)
    contact_hash = models.CharField(max_length=64, blank=True)
    consent = cited(ConsentEvent, null=True)
    status = models.CharField(max_length=10, choices=Status, default=Status.QUEUED)
    reason = models.CharField(max_length=20, blank=True)
    attempts = models.PositiveSmallIntegerField(default=0)
    next_attempt_at = models.DateTimeField(null=True)
    sent_at = models.DateTimeField(null=True)

    class Meta:
        constraints = [
            org_id("message"),
            # Une campagne n'écrit qu'une fois à un client (RG-CAM-02).
            models.UniqueConstraint(
                fields=["organisation", "campaign", "customer", "occasion"], name="crm_message_once"
            ),
            models.CheckConstraint(
                condition=~Q(status__in=["envoi", "envoye", "remis", "rejete"])
                | Q(consent__isnull=False, sent_at__isnull=False),
                name="crm_message_consent",
            ),
        ]
        indexes = [
            models.Index(
                fields=["organisation", "campaign", "status", "next_attempt_at"],
                name="crm_message_queue",
            ),
            models.Index(
                fields=["organisation", "contact_hash", "sent_at"], name="crm_message_contact"
            ),
            models.Index(
                fields=["organisation", "customer", "sent_at"], name="crm_message_customer"
            ),
            models.Index(
                fields=["organisation", "customer", "occasion"],
                condition=~Q(occasion=""),
                name="crm_message_occasion",
            ),
        ]

    def __str__(self):
        return f"{self.campaign_id} {self.status}"


class MessageEvent(TenantModel):
    """Ce que le prestataire ou le client a renvoyé ; ni modifié ni supprimé (13.5)."""

    class Kind(models.TextChoices):
        DELIVERED = "remis"
        LASTING = "rejet_definitif"
        TEMPORARY = "rejet_temporaire"
        COMPLAINT = "plainte"
        CLICK = "clic"

    message = models.ForeignKey(Message, on_delete=models.PROTECT, related_name="events")
    kind = models.CharField(max_length=20, choices=Kind)
    occurred_at = models.DateTimeField()
    # Un prestataire répète ses retours.
    provider_event_id = models.CharField(max_length=150, blank=True)

    class Meta:
        constraints = [
            org_id("messageevent"),
            models.UniqueConstraint(
                fields=["organisation", "provider_event_id"],
                condition=~Q(provider_event_id=""),
                name="crm_messageevent_once",
            ),
        ]

    def __str__(self):
        return self.kind


class DeadContact(TenantModel):
    """Contact en quarantaine : un rejet définitif l'a dit injoignable (7.6)."""

    contact_hash = models.CharField(max_length=64)
    channel = models.CharField(max_length=20, choices=Channel)

    class Meta:
        constraints = [
            org_id("deadcontact"),
            models.UniqueConstraint(
                fields=["organisation", "contact_hash", "channel"], name="crm_deadcontact_once"
            ),
        ]

    def __str__(self):
        return self.channel


# Questionnaires et avis (section 9 ; lot CRM-L7).


class SurveyInvitation(TenantModel):
    """Lien personnel vers un questionnaire : trente jours, une seule réponse (9.1)."""

    survey = models.ForeignKey(Survey, on_delete=models.PROTECT, related_name="invitations")
    message = cited(Message, null=True)
    customer = cited(Customer, null=True)
    token_hash = models.CharField(max_length=64, unique=True)
    expires_at = models.DateTimeField()
    opened_at = models.DateTimeField(null=True)
    answered_at = models.DateTimeField(null=True)

    class Meta:
        constraints = [org_id("invitation")]
        indexes = [models.Index(fields=["organisation", "customer"], name="crm_invitation_person")]

    def __str__(self):
        return str(self.survey_id)


def note(low, high, **options):
    return models.PositiveSmallIntegerField(
        validators=[MinValueValidator(low), MaxValueValidator(high)], **options
    )


class SurveyResponse(TenantModel):
    """Réponse d'un client ; elle ne se modifie pas (RG-AVI-01).

    Masquée, elle ne s'affiche plus ; sa note reste comptée.
    """

    survey = models.ForeignKey(Survey, on_delete=models.PROTECT, related_name="responses")
    # Vide : le QR code de l'établissement, sans aucun envoi.
    invitation = models.OneToOneField(SurveyInvitation, null=True, on_delete=models.PROTECT)
    customer = cited(Customer, null=True)
    score = note(0, 10)
    # Un thème peut ne pas concerner le client.
    first = note(1, 5, null=True)
    second = note(1, 5, null=True)
    third = note(1, 5, null=True)
    comment = models.CharField(max_length=2000, blank=True)
    # Par le QR code : ce que le client veut bien dire de lui.
    signature = models.CharField(max_length=150, blank=True)
    language = models.CharField(max_length=2)
    hidden_at = models.DateTimeField(null=True)
    hidden_by = person()
    hidden_reason = models.CharField(max_length=300, blank=True)
    complaint = cited(Complaint, null=True)

    class Meta:
        constraints = [
            org_id("response"),
            models.CheckConstraint(
                condition=Q(score__lte=10)
                & (Q(first=None) | Q(first__range=(1, 5)))
                & (Q(second=None) | Q(second__range=(1, 5)))
                & (Q(third=None) | Q(third__range=(1, 5))),
                name="crm_response_notes",
            ),
        ]
        indexes = [
            models.Index(fields=["organisation", "survey", "-created_at"], name="crm_response_time")
        ]

    def __str__(self):
        return str(self.score)


class Review(TenantModel):
    """Avis publié sur Internet, saisi ou importé (9.3). Reçu, il ne se modifie pas."""

    establishment = cited(Establishment)
    platform = models.CharField(max_length=40)
    published_on = models.DateField()
    rating = models.DecimalField(max_digits=4, decimal_places=1)
    scale = models.PositiveSmallIntegerField()  # Sur 5 ou sur 10.
    author = models.CharField(max_length=100, blank=True)
    body = models.CharField(max_length=4000, blank=True)
    url = models.CharField(max_length=500, blank=True)
    # Un même avis importé deux fois n'en fait qu'un.
    digest = models.CharField(max_length=64)
    # Seulement si le lien est certain.
    customer = cited(Customer, null=True)
    answer = models.CharField(max_length=4000, blank=True)
    answered_on = models.DateField(null=True)
    hidden_at = models.DateTimeField(null=True)
    hidden_by = person()
    hidden_reason = models.CharField(max_length=300, blank=True)
    complaint = cited(Complaint, null=True)
    added_by = person()

    class Meta:
        constraints = [
            org_id("review"),
            models.UniqueConstraint(
                fields=["organisation", "establishment", "digest"], name="crm_review_once"
            ),
            models.CheckConstraint(
                condition=Q(scale__in=[5, 10], rating__gte=0, rating__lte=models.F("scale")),
                name="crm_review_rating",
            ),
        ]
        indexes = [
            models.Index(
                fields=["organisation", "establishment", "-published_on"], name="crm_review_time"
            )
        ]

    def __str__(self):
        return self.platform


# Fidélité (section 8). Le programme appartient à l'organisation.


class LoyaltyProgram(TenantModel):
    """Le programme de l'organisation : des règles datées, et une fin quand elle est décidée."""

    name = models.CharField(max_length=80)
    ends_on = models.DateField(null=True)
    # Rang de la dernière annonce à faire aux membres : baisse d'avantage, ou fin.
    notice = models.PositiveIntegerField(default=0)
    version = models.PositiveIntegerField(default=1)

    class Meta:
        constraints = [
            org_id("loyaltyprogram"),
            models.UniqueConstraint(fields=["organisation"], name="crm_loyaltyprogram_one"),
        ]

    def __str__(self):
        return self.name


class LoyaltyVersion(TenantModel):
    """Règlement et règles de gain, datés. Publiés, ils ne changent plus (RG-FID-01, RG-FID-09)."""

    program = models.ForeignKey(LoyaltyProgram, on_delete=models.PROTECT, related_name="versions")
    # Zéro : le brouillon.
    number = models.PositiveIntegerField(default=0)
    # Points par unité de la devise principale, hors taxe.
    base_rate = models.DecimalField(max_digits=10, decimal_places=4, default=0)
    # Valeur d'un point dans cette devise : elle sert à dire ce que le programme rend.
    point_value = models.DecimalField(max_digits=10, decimal_places=4, default=0)
    currency = models.CharField(max_length=3)
    families = models.JSONField(default=list)
    excluded_sources = models.JSONField(default=list)
    exclude_events = models.BooleanField(default=True)
    expiry_months = models.PositiveSmallIntegerField(default=0)
    approval_over = models.PositiveIntegerField(default=0)
    # [{"key", "name": {fr, en}, "nights", "points", "multiplier", "benefits": {fr: [], en: []},
    #   "upgrade"}]
    levels = models.JSONField(default=list)
    # Règlement validé par l'organisation : {"fr", "en"}.
    terms = models.JSONField(default=dict)
    valid_from = models.DateField(null=True)
    published_at = models.DateTimeField(null=True)
    author = person()
    # Moins favorable que la précédente : annoncée aux membres 60 jours avant.
    reduced = models.BooleanField(default=False)
    # Les niveaux ont été revus à sa prise d'effet.
    started_at = models.DateTimeField(null=True)
    revision = models.PositiveIntegerField(default=1)

    class Meta:
        constraints = [
            org_id("loyaltyversion"),
            models.UniqueConstraint(
                fields=["organisation", "program", "number"], name="crm_loyaltyversion_once"
            ),
            models.CheckConstraint(
                condition=Q(number=0, published_at=None)
                | Q(number__gt=0, published_at__isnull=False, valid_from__isnull=False),
                name="crm_loyaltyversion_state",
            ),
        ]

    def __str__(self):
        return f"{self.program_id} {self.number}"


class LoyaltyHouse(TenantModel):
    """Période où un établissement participe au programme."""

    establishment = cited(Establishment)
    joined_on = models.DateField()
    left_on = models.DateField(null=True)

    class Meta:
        constraints = [
            org_id("loyaltyhouse"),
            models.UniqueConstraint(
                fields=["organisation", "establishment"],
                condition=Q(left_on=None),
                name="crm_loyaltyhouse_open",
            ),
        ]

    def __str__(self):
        return f"{self.establishment_id} {self.joined_on}"


class LoyaltyAccount(TenantModel):
    """Compte d'un membre. Son solde n'est écrit nulle part : c'est la somme de ses mouvements."""

    class Status(models.TextChoices):
        ACTIVE = "actif"
        SUSPENDED = "suspendu"
        CLOSED = "clos"

    # Vide après une anonymisation.
    customer = cited(Customer, null=True)
    number = models.CharField(max_length=12)
    status = models.CharField(max_length=10, choices=Status, default=Status.ACTIVE)
    joined_on = models.DateField()
    establishment = cited(Establishment)
    method = models.CharField(max_length=20, choices=Method)
    collected_by = person()
    # Le règlement accepté.
    terms = cited(LoyaltyVersion)
    level = models.CharField(max_length=36)
    level_since = models.DateField()
    # Anniversaire du niveau, seule date où il peut baisser ; vide au premier niveau.
    review_on = models.DateField(null=True)
    descent_warned_on = models.DateField(null=True)
    # Dernier gain ou dernière utilisation : l'expiration en dépend.
    active_on = models.DateField()
    expiry_warned_on = models.DateField(null=True)
    # Dernière annonce du programme envoyée à ce membre.
    told_notice = models.PositiveIntegerField(default=0)
    # Un salarié ne touche pas à son propre compte (RG-FID-07) ; lien déclaré par un responsable.
    staff = person()
    # Fusion de deux fiches : les mouvements de ce compte se lisent avec ceux de l'autre.
    merged_into = models.ForeignKey(
        "self", on_delete=models.PROTECT, null=True, related_name="absorbed"
    )
    closed_at = models.DateTimeField(null=True)
    version = models.PositiveIntegerField(default=1)

    class Meta:
        constraints = [
            org_id("loyaltyaccount"),
            models.UniqueConstraint(
                fields=["organisation", "number"], name="crm_loyaltyaccount_number"
            ),
            models.UniqueConstraint(
                fields=["organisation", "customer"],
                condition=~Q(status="clos"),
                name="crm_loyaltyaccount_one",
            ),
        ]
        indexes = [
            models.Index(fields=["organisation", "status", "review_on"], name="crm_loyalty_review")
        ]

    def __str__(self):
        return self.number


class LoyaltyStep(TenantModel):
    """Niveau atteint à une date : les points d'une vente suivent celui du jour du départ."""

    class Reason(models.TextChoices):
        JOINED = "adhesion"
        UP = "montee"
        DOWN = "descente"
        MERGE = "fusion"

    account = models.ForeignKey(LoyaltyAccount, on_delete=models.PROTECT, related_name="steps")
    level = models.CharField(max_length=36)
    since = models.DateField()
    reason = models.CharField(max_length=10, choices=Reason)

    class Meta:
        constraints = [org_id("loyaltystep")]

    def __str__(self):
        return f"{self.account_id} {self.level}"


class LoyaltyMovement(TenantModel):
    """Points gagnés, repris ou ajustés. Un mouvement ne se modifie ni ne se supprime."""

    class Kind(models.TextChoices):
        EARNED = "gain"
        TAKEN_BACK = "reprise"
        ADJUSTED = "ajustement"
        EXPIRED = "expiration"
        CLOSED = "cloture"
        USED = "utilisation"
        RETURNED = "restitution"
        # Vente que le membre s'est rattachée lui-même : zéro point, pour mémoire (RG-FID-07).
        REFUSED = "refus"

    account = models.ForeignKey(LoyaltyAccount, on_delete=models.PROTECT, related_name="movements")
    kind = models.CharField(max_length=15, choices=Kind)
    points = models.IntegerField()
    occurred_on = models.DateField()
    establishment = cited(Establishment, null=True)
    # Montant hors taxe retenu, dans la devise du programme.
    base_amount = models.DecimalField(max_digits=20, decimal_places=4, null=True)
    rule = cited(LoyaltyVersion, null=True)
    multiplier = models.DecimalField(max_digits=6, decimal_places=2, null=True)
    # Facture d'origine : gain et reprises la citent. Sans clé étrangère, comme tout objet cité.
    piece_ref = models.CharField(max_length=36, blank=True)
    reference = models.CharField(max_length=60, blank=True)
    source_ref = models.CharField(max_length=80)
    reason = models.CharField(max_length=300, blank=True)
    author = person()

    class Meta:
        constraints = [
            org_id("loyaltymovement"),
            # RG-FID-03 : dans toute l'organisation, pas seulement dans un compte.
            models.UniqueConstraint(
                fields=["organisation", "kind", "source_ref"], name="crm_loyaltymovement_once"
            ),
            models.CheckConstraint(
                condition=(
                    Q(kind__in=["gain", "restitution"], points__gt=0)
                    | Q(kind__in=["reprise", "expiration", "utilisation"], points__lt=0)
                    | Q(kind__in=["ajustement", "cloture"]) & ~Q(points=0)
                    | Q(kind="refus", points=0)
                ),
                name="crm_loyaltymovement_sign",
            ),
        ]
        indexes = [
            models.Index(
                fields=["organisation", "account", "occurred_on"], name="crm_loyalty_ledger"
            ),
            models.Index(fields=["organisation", "piece_ref"], name="crm_loyalty_piece"),
        ]

    def __str__(self):
        return f"{self.kind} {self.points}"


class LoyaltyAdjustment(TenantModel):
    """Ajustement au-dessus du seuil : il attend l'accord d'une autre personne (RG-FID-06)."""

    class Status(models.TextChoices):
        WAITING = "en_attente"
        GRANTED = "accorde"
        REFUSED = "refuse"
        DROPPED = "abandonne"

    account = models.ForeignKey(
        LoyaltyAccount, on_delete=models.PROTECT, related_name="adjustments"
    )
    establishment = cited(Establishment)
    points = models.IntegerField()
    reason = models.CharField(max_length=300, blank=True)
    status = models.CharField(max_length=10, choices=Status, default=Status.WAITING)
    requested_by = person()

    class Meta:
        constraints = [
            org_id("loyaltyadjustment"),
            models.UniqueConstraint(
                fields=["organisation", "account"],
                condition=Q(status="en_attente"),
                name="crm_loyaltyadjustment_one",
            ),
        ]

    def __str__(self):
        return f"{self.account_id} {self.points}"


class LoyaltyHold(TenantModel):
    """Points réservés pour une remise, jusqu'à la facture (8.4)."""

    class Context(models.TextChoices):
        BILL = "addition"
        FOLIO = "folio"

    class Status(models.TextChoices):
        HELD = "reservee"
        USED = "consommee"
        RELEASED = "liberee"
        EXPIRED = "expiree"

    class Proof(models.TextChoices):
        CODE = "code"
        IDENTITY = "piece_identite"

    account = models.ForeignKey(LoyaltyAccount, on_delete=models.PROTECT, related_name="holds")
    establishment = cited(Establishment)
    # Part d'une addition ou folio : cité, sans clé étrangère.
    context = models.CharField(max_length=10, choices=Context)
    context_ref = models.UUIDField()
    points = models.PositiveIntegerField()
    amount = models.DecimalField(max_digits=18, decimal_places=4)
    currency = models.CharField(max_length=3)
    rule = cited(LoyaltyVersion)
    status = models.CharField(max_length=10, choices=Status, default=Status.HELD)
    expires_at = models.DateTimeField()
    proof = models.CharField(max_length=15, choices=Proof, blank=True)
    requested_by = person()
    confirmed_by = person()
    confirmed_at = models.DateTimeField(null=True)
    # Empreinte du code envoyé au membre ; jamais le code.
    code_hash = models.CharField(max_length=64, blank=True)
    codes_sent = models.PositiveSmallIntegerField(default=0)
    tries = models.PositiveSmallIntegerField(default=0)
    ended_at = models.DateTimeField(null=True)
    piece_ref = models.CharField(max_length=36, blank=True)

    class Meta:
        constraints = [
            org_id("loyaltyhold"),
            models.CheckConstraint(
                condition=Q(points__gt=0, amount__gt=0), name="crm_loyaltyhold_amounts"
            ),
        ]
        indexes = [
            models.Index(
                fields=["organisation", "expires_at"],
                condition=Q(status="reservee"),
                name="crm_loyaltyhold_open",
            )
        ]

    def __str__(self):
        return f"{self.account_id} {self.points}"


class LoyaltyValue(TenantModel):
    """Points promis à la fin d'un mois et leur valeur, pour l'expert-comptable (8.5)."""

    month = models.DateField()  # Premier jour du mois.
    points = models.BigIntegerField()
    accounts = models.PositiveIntegerField()
    point_value = models.DecimalField(max_digits=10, decimal_places=4)
    currency = models.CharField(max_length=3)
    value = models.DecimalField(max_digits=20, decimal_places=4)

    class Meta:
        constraints = [
            org_id("loyaltyvalue"),
            models.UniqueConstraint(
                fields=["organisation", "month"], name="crm_loyaltyvalue_month"
            ),
        ]

    def __str__(self):
        return f"{self.month} {self.points}"
