"""Tables de la relation client (spécifications du CRM, 13.4).

Accords de contact : les textes présentés, le journal des décisions, la liste d'opposition et les
liens personnels. Aucun nom, numéro ni adresse n'est recopié du Socle : le contact n'est cité que
par une empreinte.
"""

from django.conf import settings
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
