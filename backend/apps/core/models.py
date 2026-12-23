import datetime
import uuid

from django.contrib.auth.base_user import AbstractBaseUser, BaseUserManager
from django.db import models
from django.db.models.functions import Lower

from . import context, manifest


class UUIDModel(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    created_by = models.ForeignKey(
        "core.User", null=True, editable=False, on_delete=models.PROTECT, related_name="+"
    )
    updated_by = models.ForeignKey(
        "core.User", null=True, editable=False, on_delete=models.PROTECT, related_name="+"
    )

    class Meta:
        abstract = True

    def save(self, *args, **kwargs):
        user_id = context.current().user_id
        if user_id:
            if self._state.adding:
                self.created_by_id = user_id
            self.updated_by_id = user_id
        super().save(*args, **kwargs)


class TenantManager(models.Manager):
    """Filtre sur l'organisation du contexte ; sans contexte, ne renvoie rien."""

    def get_queryset(self):
        organisation_id = context.current().organisation_id
        queryset = super().get_queryset()
        if organisation_id is None:
            return queryset.none()
        return queryset.filter(organisation_id=organisation_id)


class TenantModel(UUIDModel):
    organisation = models.ForeignKey(
        "core.Organisation", editable=False, on_delete=models.PROTECT, related_name="+"
    )

    objects = TenantManager()
    # Sans filtre applicatif (la RLS s'applique toujours) : réservé au code du CORE.
    unscoped = models.Manager()  # noqa: DJ012

    class Meta:
        abstract = True

    def save(self, *args, **kwargs):
        organisation_id = context.current().organisation_id
        if self.organisation_id is None:
            self.organisation_id = organisation_id
        if organisation_id is None or str(self.organisation_id) != str(organisation_id):
            raise PermissionError("Écriture hors de l'organisation du contexte.")
        super().save(*args, **kwargs)


class UserManager(BaseUserManager):
    def create_user(self, password=None, **fields):
        for name in ("email", "phone"):
            fields[name] = (fields.get(name) or "").strip() or None
        if fields["email"]:
            fields["email"] = fields["email"].lower()
        user = self.model(**fields)
        user.set_password(password)
        user.save(using=self._db)
        return user


class User(AbstractBaseUser):
    """Identité d'une personne, commune à toutes les organisations (D4)."""

    class Status(models.TextChoices):
        PENDING = "en_attente"
        ACTIVE = "actif"
        LOCKED = "verrouille"
        DISABLED = "desactive"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    first_name = models.CharField(max_length=150)
    last_name = models.CharField(max_length=150)
    language = models.CharField(max_length=10, default="fr")
    email = models.EmailField(null=True, blank=True)  # noqa: DJ001
    phone = models.CharField(max_length=30, null=True, blank=True, unique=True)
    status = models.CharField(max_length=20, choices=Status, default=Status.PENDING)
    email_verified = models.BooleanField(default=False)
    must_change_password = models.BooleanField(default=False)
    provisional_expires_at = models.DateTimeField(null=True, blank=True)
    # Verrouillage temporaire après des échecs (RG-USR-07).
    failed_attempts = models.PositiveSmallIntegerField(default=0)
    locked_until = models.DateTimeField(null=True, blank=True)
    is_platform_staff = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    objects = UserManager()

    # La connexion (lot 2) se fait par e-mail ou par code organisation + identifiant local.
    USERNAME_FIELD = "id"
    EMAIL_FIELD = "email"

    class Meta:
        constraints = [models.UniqueConstraint(Lower("email"), name="user_email_unique")]

    def __str__(self):
        return f"{self.first_name} {self.last_name}"

    @property
    def is_active(self):
        return self.status == self.Status.ACTIVE


class Organisation(UUIDModel):
    class Status(models.TextChoices):
        SETUP = "en_preparation"
        ACTIVE = "active"
        SUSPENDED = "suspendue"
        TERMINATED = "resiliee"

    code = models.CharField(max_length=20, unique=True)
    name = models.CharField(max_length=200)
    status = models.CharField(max_length=20, choices=Status, default=Status.SETUP)
    country = models.CharField(max_length=2)
    language = models.CharField(max_length=10, default="fr")
    timezone = models.CharField(max_length=64)
    base_currency = models.CharField(max_length=3)
    contact_name = models.CharField(max_length=200)
    contact_email = models.EmailField()
    contact_phone = models.CharField(max_length=30)
    max_establishments = models.PositiveIntegerField(null=True, blank=True)
    max_users = models.PositiveIntegerField(null=True, blank=True)
    # Jeton jamais réutilisé, même après une transaction annulée : clé du cache des droits.
    permissions_version = models.UUIDField(default=uuid.uuid4)

    def __str__(self):
        return self.code


class Membership(TenantModel):
    """Appartenance d'une personne à une organisation. Ne donne aucun droit à elle seule."""

    class Status(models.TextChoices):
        INVITED = "invitee"
        ACTIVE = "active"
        SUSPENDED = "suspendue"
        REVOKED = "revoquee"

    user = models.ForeignKey(User, on_delete=models.PROTECT, related_name="+")
    local_username = models.CharField(max_length=150, null=True, blank=True)  # noqa: DJ001
    employee_number = models.CharField(max_length=50, blank=True)
    job_title = models.CharField(max_length=150, blank=True)
    status = models.CharField(max_length=20, choices=Status, default=Status.INVITED)
    valid_from = models.DateTimeField(null=True, blank=True)
    valid_to = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["organisation", "id"], name="membership_org_id"),
            models.UniqueConstraint(fields=["organisation", "user"], name="membership_org_user"),
            models.UniqueConstraint(
                "organisation", Lower("local_username"), name="membership_org_username"
            ),
            models.CheckConstraint(
                condition=models.Q(valid_to__gt=models.F("valid_from"))
                | models.Q(valid_from__isnull=True)
                | models.Q(valid_to__isnull=True),
                name="membership_validity",
            ),
        ]

    def __str__(self):
        return f"{self.user_id} @ {self.organisation_id}"


class LegalEntity(TenantModel):
    class Status(models.TextChoices):
        ACTIVE = "active"
        ARCHIVED = "archivee"

    legal_name = models.CharField(max_length=200)
    legal_form = models.CharField(max_length=100)
    legal_identifiers = models.JSONField(default=list)
    head_office_address = models.TextField()
    accounting_currency = models.CharField(max_length=3)
    fiscal_year_start_month = models.PositiveSmallIntegerField(default=1)
    fiscal_year_start_day = models.PositiveSmallIntegerField(default=1)
    # Dernier jour des livres fermés, déposé par la Comptabilité (services/books.py).
    books_closed_through = models.DateField(null=True, blank=True)
    status = models.CharField(max_length=20, choices=Status, default=Status.ACTIVE)
    version = models.PositiveIntegerField(default=1)

    class Meta:
        verbose_name_plural = "legal entities"
        constraints = [
            models.UniqueConstraint(fields=["organisation", "id"], name="legal_entity_org_id"),
            models.CheckConstraint(
                condition=models.Q(fiscal_year_start_month__range=(1, 12))
                & models.Q(fiscal_year_start_day__range=(1, 31)),
                name="legal_entity_fiscal_start",
            ),
        ]

    def __str__(self):
        return self.legal_name


class AuditLog(models.Model):
    """Journal en ajout seul : le compte applicatif n'a ni UPDATE ni DELETE."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    organisation = models.ForeignKey(
        Organisation, null=True, on_delete=models.PROTECT, related_name="+"
    )
    actor = models.ForeignKey(User, null=True, on_delete=models.PROTECT, related_name="+")
    action = models.CharField(max_length=100)
    object_type = models.CharField(max_length=100)
    object_id = models.UUIDField()
    before = models.JSONField(null=True)
    after = models.JSONField(null=True)
    ip_address = models.GenericIPAddressField(null=True)
    # Accès support pendant lequel l'action a eu lieu ; l'auteur est alors un technicien.
    support_access_id = models.UUIDField(null=True, blank=True)
    correlation_id = models.UUIDField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        indexes = [models.Index(fields=["organisation", "-created_at"], name="audit_org_date")]

    def __str__(self):
        return f"{self.action} {self.object_id}"


class Invitation(TenantModel):
    """Lien à usage unique, valable 72 heures. Seule l'empreinte du jeton est conservée."""

    membership = models.ForeignKey(Membership, on_delete=models.PROTECT, related_name="+")
    token_hash = models.CharField(max_length=64, unique=True)
    expires_at = models.DateTimeField()
    used_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["organisation", "id"], name="invitation_org_id")
        ]

    def __str__(self):
        return f"invitation {self.membership_id}"


class PasswordResetToken(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(User, on_delete=models.PROTECT, related_name="+")
    token_hash = models.CharField(max_length=64, unique=True)
    expires_at = models.DateTimeField()
    used_at = models.DateTimeField(null=True, blank=True)

    def __str__(self):
        return f"réinitialisation {self.user_id}"


class UserMfa(models.Model):
    """Second facteur TOTP. Le secret est chiffré, les codes de secours sont hachés."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.OneToOneField(User, on_delete=models.PROTECT, related_name="+")
    secret = models.TextField()
    confirmed_at = models.DateTimeField(null=True, blank=True)
    last_used_step = models.BigIntegerField(default=0)
    recovery_hashes = models.JSONField(default=list)

    def __str__(self):
        return f"second facteur {self.user_id}"


def _org_id_unique(name: str):
    """Cible des clés étrangères composées (organisation_id, id)."""
    return models.UniqueConstraint(fields=["organisation", "id"], name=f"{name}_org_id")


class Establishment(TenantModel):
    """Lieu d'exploitation : contexte de travail et périmètre des droits (spécifications 3.3)."""

    class Status(models.TextChoices):
        DRAFT = "brouillon"
        ACTIVE = "actif"
        SUSPENDED = "suspendu"
        CLOSED = "ferme"

    code = models.CharField(max_length=20)
    name = models.CharField(max_length=200)
    type = models.CharField(
        max_length=20, choices=[(t, t) for t in manifest.TYPES], default=manifest.HOTEL
    )
    status = models.CharField(max_length=20, choices=Status, default=Status.DRAFT)
    legal_entity = models.ForeignKey(LegalEntity, on_delete=models.PROTECT, related_name="+")
    parent = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    address = models.TextField(blank=True)
    phone = models.CharField(max_length=30, blank=True)
    email = models.EmailField(blank=True)
    timezone = models.CharField(max_length=64, blank=True)
    language = models.CharField(max_length=10, blank=True)
    main_currency = models.CharField(max_length=3, blank=True)
    accepted_currencies = models.JSONField(default=list, blank=True)
    # Début de la journée d'exploitation (RG-ETB-09).
    cutover_time = models.TimeField(default=datetime.time(6, 0))
    logo = models.ForeignKey(
        "StoredFile", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    version = models.PositiveIntegerField(default=1)

    class Meta:
        constraints = [
            _org_id_unique("establishment"),
            models.UniqueConstraint(fields=["organisation", "code"], name="establishment_code"),
            models.CheckConstraint(
                condition=~models.Q(parent=models.F("id")), name="establishment_not_own_parent"
            ),
        ]

    def __str__(self):
        return self.name


class OrganisationModule(TenantModel):
    """Souscription d'un module par l'organisation, décidée par la plateforme (RG-MOD-01)."""

    module_code = models.CharField(max_length=40)
    starts_on = models.DateField()
    ends_on = models.DateField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["organisation", "module_code"], name="organisation_module"
            ),
            models.CheckConstraint(
                condition=models.Q(ends_on__gt=models.F("starts_on"))
                | models.Q(ends_on__isnull=True),
                name="organisation_module_dates",
            ),
        ]

    def __str__(self):
        return self.module_code


class EstablishmentModule(TenantModel):
    """État d'un module dans un établissement. La ligne reste quand le module est désactivé."""

    class State(models.TextChoices):
        INACTIVE = "inactif"
        ACTIVATING = "en_activation"
        ACTIVE = "actif"
        READ_ONLY = "lecture_seule"

    establishment = models.ForeignKey(Establishment, on_delete=models.PROTECT, related_name="+")
    module_code = models.CharField(max_length=40)
    state = models.CharField(max_length=20, choices=State, default=State.INACTIVE)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["establishment", "module_code"], name="establishment_module"
            )
        ]

    def __str__(self):
        return f"{self.module_code} : {self.state}"


class Role(TenantModel):
    class Status(models.TextChoices):
        ACTIVE = "actif"
        ARCHIVED = "archive"

    code = models.CharField(max_length=60)
    name = models.CharField(max_length=150)
    description = models.TextField(blank=True)
    template_code = models.CharField(max_length=60, blank=True)
    template_version = models.PositiveIntegerField(null=True, blank=True)
    is_locked = models.BooleanField(default=False)
    is_modified = models.BooleanField(default=False)
    status = models.CharField(max_length=20, choices=Status, default=Status.ACTIVE)

    class Meta:
        constraints = [
            _org_id_unique("role"),
            models.UniqueConstraint(fields=["organisation", "code"], name="role_code"),
        ]

    def __str__(self):
        return self.name


class RolePermission(TenantModel):
    role = models.ForeignKey(Role, on_delete=models.PROTECT, related_name="permissions")
    code = models.CharField(max_length=100)
    limit_value = models.DecimalField(max_digits=18, decimal_places=4, null=True, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["role", "code"], name="role_permission")]

    def __str__(self):
        return self.code


class RoleGroup(TenantModel):
    role = models.ForeignKey(Role, on_delete=models.PROTECT, related_name="groups")
    group_code = models.CharField(max_length=60)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["role", "group_code"], name="role_group")]

    def __str__(self):
        return self.group_code


class RoleAssignment(TenantModel):
    """Un rôle donné à une adhésion sur un périmètre (D5). Retirée, elle reste en historique."""

    class Scope(models.TextChoices):
        ORGANISATION = "organisation"
        ESTABLISHMENTS = "etablissements"

    membership = models.ForeignKey(Membership, on_delete=models.PROTECT, related_name="+")
    role = models.ForeignKey(Role, on_delete=models.PROTECT, related_name="+")
    scope = models.CharField(max_length=20, choices=Scope)
    include_children = models.BooleanField(default=False)
    valid_from = models.DateTimeField(null=True, blank=True)
    valid_to = models.DateTimeField(null=True, blank=True)
    revoked_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            _org_id_unique("role_assignment"),
            models.CheckConstraint(
                condition=models.Q(valid_to__gt=models.F("valid_from"))
                | models.Q(valid_from__isnull=True)
                | models.Q(valid_to__isnull=True),
                name="role_assignment_validity",
            ),
        ]

    def __str__(self):
        return f"{self.membership_id} : {self.role_id}"


class RoleAssignmentEstablishment(TenantModel):
    assignment = models.ForeignKey(
        RoleAssignment, on_delete=models.PROTECT, related_name="establishments"
    )
    establishment = models.ForeignKey(Establishment, on_delete=models.PROTECT, related_name="+")

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["assignment", "establishment"], name="assignment_establishment"
            )
        ]

    def __str__(self):
        return f"{self.assignment_id} : {self.establishment_id}"


class PlatformSetting(UUIDModel):
    """Valeur fixée par la plateforme pour tous les clients ; ne contient aucune donnée cliente."""

    key = models.CharField(max_length=100, unique=True)
    value = models.JSONField()
    is_locked = models.BooleanField(default=False)

    def __str__(self):
        return self.key


class SettingValue(TenantModel):
    """Valeur d'organisation (établissement vide) ou d'établissement (RG-PAR-01)."""

    key = models.CharField(max_length=100)
    establishment = models.ForeignKey(
        Establishment, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    value = models.JSONField()
    is_locked = models.BooleanField(default=False)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["organisation", "key"],
                condition=models.Q(establishment__isnull=True),
                name="setting_value_organisation",
            ),
            models.UniqueConstraint(
                fields=["organisation", "key", "establishment"],
                condition=models.Q(establishment__isnull=False),
                name="setting_value_establishment",
            ),
        ]

    def __str__(self):
        return self.key


class NumberSequence(TenantModel):
    """Compteur d'un type de pièce, par établissement et par exercice."""

    establishment = models.ForeignKey(Establishment, on_delete=models.PROTECT, related_name="+")
    document_type = models.CharField(max_length=60)
    period = models.CharField(max_length=20, blank=True)
    pattern = models.CharField(max_length=60)
    padding = models.PositiveSmallIntegerField(default=5)
    last_number = models.PositiveBigIntegerField(default=0)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["establishment", "document_type", "period"], name="number_sequence"
            ),
            models.CheckConstraint(
                condition=models.Q(padding__range=(1, 12)), name="number_sequence_padding"
            ),
        ]

    def __str__(self):
        return f"{self.document_type} {self.period}"


class Notification(TenantModel):
    """Message pour une personne, toujours dans une organisation ; texte traduit à l'écran."""

    membership = models.ForeignKey(Membership, on_delete=models.PROTECT, related_name="+")
    kind = models.CharField(max_length=60)
    params = models.JSONField(default=dict)
    read_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        indexes = [
            models.Index(
                fields=["organisation", "membership", "-created_at"], name="notification_member"
            )
        ]

    def __str__(self):
        return self.kind


class OutboxEvent(TenantModel):
    """Événement écrit avec l'action métier : ni perdu, ni émis pour une action annulée."""

    kind = models.CharField(max_length=60)
    # "org" pour toute l'organisation, ou "member.<adhésion>" pour une personne.
    audience = models.CharField(max_length=80)
    payload = models.JSONField(default=dict)
    sent_at = models.DateTimeField(null=True, blank=True)
    attempts = models.PositiveSmallIntegerField(default=0)

    class Meta:
        indexes = [models.Index(fields=["organisation", "sent_at"], name="outbox_pending")]

    def __str__(self):
        return self.kind


class PlatformStaffPermission(UUIDModel):
    """Droit d'un membre de l'équipe Nodinno sur la console (catalogue.PLATFORM_PERMISSIONS)."""

    user = models.ForeignKey(User, on_delete=models.PROTECT, related_name="+")
    code = models.CharField(max_length=60)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["user", "code"], name="platform_staff_permission")
        ]

    def __str__(self):
        return self.code


class SupportAccess(TenantModel):
    """Intervention de l'équipe Nodinno, accordée par le client pour une durée limitée."""

    class Level(models.TextChoices):
        READ = "lecture"
        WRITE = "ecriture"

    class Status(models.TextChoices):
        REQUESTED = "demandee"
        GRANTED = "accordee"
        REFUSED = "refusee"
        REVOKED = "revoquee"

    requested_by = models.ForeignKey(User, on_delete=models.PROTECT, related_name="+")
    reason = models.TextField()
    level = models.CharField(max_length=20, choices=Level, default=Level.READ)
    duration_hours = models.PositiveSmallIntegerField(default=4)
    status = models.CharField(max_length=20, choices=Status, default=Status.REQUESTED)
    decided_by = models.ForeignKey(
        User, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    granted_at = models.DateTimeField(null=True, blank=True)
    ends_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=models.Q(duration_hours__range=(1, 24)), name="support_access_duration"
            )
        ]

    def __str__(self):
        return f"{self.level} {self.status}"


class UserSession(models.Model):
    """Connexion d'une personne (spécifications 3.10). Seule l'empreinte de la clé est gardée."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(User, on_delete=models.PROTECT, related_name="+")
    key_hash = models.CharField(max_length=64, unique=True)
    user_agent = models.CharField(max_length=300, blank=True)
    ip_address = models.GenericIPAddressField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    last_seen_at = models.DateTimeField()
    revoked_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        indexes = [models.Index(fields=["user", "-last_seen_at"], name="user_session_recent")]

    def __str__(self):
        return f"session {self.user_id}"


class StoredFile(TenantModel):
    """Fichier d'une organisation, chiffré sur disque ; l'empreinte porte sur le contenu clair."""

    name = models.CharField(max_length=200)
    content_type = models.CharField(max_length=100)
    size = models.PositiveBigIntegerField()
    sha256 = models.CharField(max_length=64)
    path = models.CharField(max_length=300)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["organisation", "id"], name="stored_file_org_id")
        ]

    def __str__(self):
        return self.name


class DomainEvent(TenantModel):
    """Événement métier publié dans la transaction du fait (spécifications du Socle, S8).

    L'identifiant est celui de l'événement : un lecteur s'en sert pour ne le traiter qu'une
    fois. Conservé, contrairement aux événements d'affichage (`OutboxEvent`).
    """

    kind = models.CharField(max_length=60)
    schema_version = models.PositiveSmallIntegerField(default=1)
    producer = models.CharField(max_length=30)
    occurred_at = models.DateTimeField()
    payload = models.JSONField(default=dict)
    correlation_id = models.UUIDField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["organisation", "id"], name="domain_event_org_id")
        ]
        indexes = [
            models.Index(fields=["organisation", "kind", "occurred_at"], name="domain_event_kind")
        ]

    def __str__(self):
        return self.kind


class EventDelivery(TenantModel):
    """Livraison d'un événement à un lecteur, rejouée jusqu'à l'accusé de réception."""

    event = models.ForeignKey(DomainEvent, on_delete=models.CASCADE, related_name="deliveries")
    reader = models.CharField(max_length=60)
    handler = models.CharField(max_length=200)
    acknowledged_at = models.DateTimeField(null=True, blank=True)
    attempts = models.PositiveSmallIntegerField(default=0)
    next_attempt_at = models.DateTimeField()
    last_error = models.TextField(blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["organisation", "event", "reader"], name="event_delivery_once"
            )
        ]
        indexes = [
            models.Index(
                fields=["organisation", "acknowledged_at", "next_attempt_at"],
                name="event_delivery_due",
            )
        ]

    def __str__(self):
        return f"{self.reader} {self.event_id}"


class ApprovalPolicy(TenantModel):
    """Circuit d'approbation d'un type de pièce : étapes par tranche de montant (Achats, 6.1).

    Sans établissement, il vaut pour toute l'organisation ; celui d'un établissement passe avant.
    """

    kind = models.CharField(max_length=40)
    establishment = models.ForeignKey(
        Establishment, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    # Devise des tranches : un montant dans une autre devise ne s'y compare pas.
    currency = models.CharField(max_length=3)
    version = models.PositiveIntegerField(default=1)

    class Meta:
        constraints = [
            _org_id_unique("approval_policy"),
            models.UniqueConstraint(
                fields=["organisation", "kind", "establishment"],
                nulls_distinct=False,
                name="approval_policy_place",
            ),
        ]

    def __str__(self):
        return self.kind


class ApprovalPolicyStep(TenantModel):
    """Un accord demandé à un rôle, jusqu'au montant `up_to` compris (vide : au-delà de tout)."""

    policy = models.ForeignKey(ApprovalPolicy, on_delete=models.CASCADE, related_name="steps")
    up_to = models.DecimalField(max_digits=18, decimal_places=4, null=True, blank=True)
    position = models.PositiveSmallIntegerField()
    role = models.ForeignKey(Role, on_delete=models.PROTECT, related_name="+")

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["policy", "up_to", "position"],
                nulls_distinct=False,
                name="approval_policy_step_position",
            ),
            models.CheckConstraint(
                condition=models.Q(up_to=None) | models.Q(up_to__gt=0),
                name="approval_policy_step_amount",
            ),
        ]

    def __str__(self):
        return f"{self.up_to} {self.position}"


class Approval(TenantModel):
    """Demande d'accord sur une version d'une pièce ; le CORE ignore la table de la pièce."""

    class Status(models.TextChoices):
        PENDING = "en_attente"
        APPROVED = "approuvee"
        REFUSED = "refusee"
        RETURNED = "renvoyee"
        CANCELLED = "annulee"

    kind = models.CharField(max_length=40)
    establishment = models.ForeignKey(Establishment, on_delete=models.PROTECT, related_name="+")
    object_id = models.UUIDField()
    object_version = models.PositiveIntegerField(default=1)
    reference = models.CharField(max_length=60)
    title = models.CharField(max_length=200, blank=True)
    amount = models.DecimalField(max_digits=18, decimal_places=4)
    currency = models.CharField(max_length=3)
    requested_by = models.ForeignKey("core.User", on_delete=models.PROTECT, related_name="+")
    # Qui a créé ou modifié cette version : aucune de ces personnes ne peut l'approuver.
    authors = models.JSONField(default=list)
    status = models.CharField(max_length=20, choices=Status, default=Status.PENDING)
    closed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            _org_id_unique("approval"),
            models.UniqueConstraint(
                fields=["organisation", "kind", "object_id"],
                condition=models.Q(status="en_attente"),
                name="approval_one_pending",
            ),
            models.CheckConstraint(condition=models.Q(amount__gte=0), name="approval_amount"),
        ]
        indexes = [
            models.Index(fields=["organisation", "status", "-created_at"], name="approval_status")
        ]

    def __str__(self):
        return self.reference


class ApprovalStep(TenantModel):
    """Étape copiée du circuit à la soumission : un réglage changé ensuite n'y touche pas."""

    approval = models.ForeignKey(Approval, on_delete=models.PROTECT, related_name="steps")
    position = models.PositiveSmallIntegerField()
    role = models.ForeignKey(Role, on_delete=models.PROTECT, related_name="+")
    role_name = models.CharField(max_length=150)
    # Vide tant que l'étape précédente n'a pas donné son accord.
    asked_at = models.DateTimeField(null=True, blank=True)
    reminded_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["position"]
        constraints = [
            _org_id_unique("approval_step"),
            models.UniqueConstraint(fields=["approval", "position"], name="approval_step_position"),
        ]

    def __str__(self):
        return f"{self.position} {self.role_name}"


class ApprovalDecision(TenantModel):
    """Réponse d'une personne à une étape ; ni modifiée ni supprimée, même en base."""

    class Outcome(models.TextChoices):
        APPROVED = "approuve"
        REFUSED = "refuse"
        RETURNED = "renvoye"

    approval = models.ForeignKey(Approval, on_delete=models.PROTECT, related_name="decisions")
    step = models.ForeignKey(ApprovalStep, on_delete=models.PROTECT, related_name="+")
    outcome = models.CharField(max_length=20, choices=Outcome)
    user = models.ForeignKey("core.User", on_delete=models.PROTECT, related_name="+")
    # Personne dont le pouvoir a servi, si elle l'avait délégué.
    on_behalf_of = models.ForeignKey(
        "core.User", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    amount = models.DecimalField(max_digits=18, decimal_places=4)
    object_version = models.PositiveIntegerField()
    comment = models.CharField(max_length=500, blank=True)

    class Meta:
        ordering = ["created_at"]
        constraints = [
            models.UniqueConstraint(fields=["step"], name="approval_decision_step"),
            models.UniqueConstraint(fields=["approval", "user"], name="approval_decision_user"),
        ]

    def __str__(self):
        return self.outcome


class ApprovalDelegation(TenantModel):
    """Pouvoir d'approuver prêté pour une période, dernier jour compris (EF-TRA-51)."""

    delegator = models.ForeignKey(Membership, on_delete=models.PROTECT, related_name="+")
    delegate = models.ForeignKey(Membership, on_delete=models.PROTECT, related_name="+")
    starts_on = models.DateField()
    ends_on = models.DateField()
    reason = models.CharField(max_length=200, blank=True)
    revoked_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=models.Q(ends_on__gte=models.F("starts_on")),
                name="approval_delegation_period",
            ),
            models.CheckConstraint(
                condition=~models.Q(delegate=models.F("delegator")),
                name="approval_delegation_other",
            ),
        ]

    def __str__(self):
        return f"{self.starts_on} {self.ends_on}"
