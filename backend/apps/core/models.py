import uuid

from django.contrib.auth.base_user import AbstractBaseUser, BaseUserManager
from django.db import models
from django.db.models.functions import Lower

from . import context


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
    permissions_version = models.PositiveIntegerField(default=1)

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
