"""Configuration pilotée par variables d'environnement.

Les valeurs par défaut visent le développement local (infra/docker-compose.yml).
"""

import os
from pathlib import Path

from celery.schedules import crontab
from django.core.exceptions import ImproperlyConfigured

BASE_DIR = Path(__file__).resolve().parent.parent

DEBUG = os.environ.get("DJANGO_DEBUG", "0") == "1"

SECRET_KEY = os.environ.get("DJANGO_SECRET_KEY", "")
if not SECRET_KEY:
    if not DEBUG:
        raise ImproperlyConfigured("DJANGO_SECRET_KEY est obligatoire hors mode debug.")
    SECRET_KEY = "dev-only-insecure-key"  # noqa: S105

ALLOWED_HOSTS = os.environ.get("DJANGO_ALLOWED_HOSTS", "localhost,127.0.0.1").split(",")

INSTALLED_APPS = [
    "daphne",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.staticfiles",
    "channels",
    "rest_framework",
    "drf_spectacular",
    "apps.core",
    "apps.socle",
    "apps.pms",
    "apps.inventory",
    "apps.purchasing",
    "apps.pos",
    "apps.accounting",
    "apps.maintenance",
    "apps.events",
    "apps.laundry",
    "apps.hr",
    "apps.crm",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "apps.core.middleware.CorrelationIdMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.locale.LocaleMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "config.urls"
ASGI_APPLICATION = "config.asgi.application"
WSGI_APPLICATION = "config.wsgi.application"
TEMPLATES = [
    {"BACKEND": "django.template.backends.django.DjangoTemplates", "APP_DIRS": True},
]

# Deux comptes PostgreSQL (infra/postgres/init.sql) : l'application ne possède aucune table.
# DJANGO_DB_ROLE=owner sert uniquement aux migrations.
if os.environ.get("DJANGO_DB_ROLE") == "owner":
    DB_USER = os.environ.get("POSTGRES_OWNER_USER", "nodinno_owner")
    DB_PASSWORD = os.environ.get("POSTGRES_OWNER_PASSWORD", "nodinno_owner_dev" if DEBUG else "")
else:
    DB_USER = os.environ.get("POSTGRES_USER", "nodinno_app")
    DB_PASSWORD = os.environ.get("POSTGRES_PASSWORD", "nodinno_dev" if DEBUG else "")

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": os.environ.get("POSTGRES_DB", "nodinno_erp_db"),
        "USER": DB_USER,
        "PASSWORD": DB_PASSWORD,
        "HOST": os.environ.get("POSTGRES_HOST", "127.0.0.1"),
        "PORT": os.environ.get("POSTGRES_PORT", "5432"),
    }
}

REDIS_URL = os.environ.get("REDIS_URL", "redis://127.0.0.1:6379")
CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.redis.RedisCache",
        "LOCATION": f"{REDIS_URL}/0",
    }
}
CHANNEL_LAYERS = {
    "default": {
        "BACKEND": "channels_redis.core.RedisChannelLayer",
        "CONFIG": {"hosts": [f"{REDIS_URL}/1"]},
    }
}
CELERY_BROKER_URL = f"{REDIS_URL}/2"
# celery -A config beat : relance chaque minute les événements restés en attente.
CELERY_BEAT_SCHEDULE = {
    "redispatch-pending": {"task": "apps.core.tasks.redispatch_pending", "schedule": 60.0},
    "approvals-remind": {"task": "apps.core.tasks.remind_approvals", "schedule": 900.0},
    "socle-redispatch-reminders": {
        "task": "apps.socle.tasks.redispatch_reminders",
        "schedule": 60.0,
    },
    "socle-redispatch-statements": {
        "task": "apps.socle.tasks.redispatch_statements",
        "schedule": 60.0,
    },
    "socle-notify-due-reminders": {
        "task": "apps.socle.tasks.notify_due_reminders",
        "schedule": 86400.0,
    },
    "inventory-remind-expiries": {
        "task": "apps.inventory.tasks.remind_expiries",
        "schedule": 3600.0,
    },
    "purchasing-remind-documents": {
        "task": "apps.purchasing.tasks.remind_documents",
        "schedule": 86400.0,
    },
    "purchasing-warn-late-orders": {
        "task": "apps.purchasing.tasks.warn_late_orders",
        "schedule": 3600.0,
    },
    "purchasing-redispatch-orders": {
        "task": "apps.purchasing.tasks.redispatch_orders",
        "schedule": 60.0,
    },
    "maintenance-warn-late-requests": {
        "task": "apps.maintenance.tasks.warn_late_requests",
        "schedule": 300.0,
    },
    "maintenance-follow-room-blocks": {
        "task": "apps.maintenance.tasks.follow_room_blocks",
        "schedule": 300.0,
    },
    "maintenance-prepare-work": {
        "task": "apps.maintenance.tasks.prepare_work",
        "schedule": 3600.0,
    },
    "maintenance-warn-deadlines": {
        "task": "apps.maintenance.tasks.warn_deadlines",
        "schedule": 3600.0,
    },
    "hr-follow-contracts": {
        "task": "apps.hr.tasks.follow_contracts",
        "schedule": 3600.0,
    },
    "crm-follow-measures": {
        "task": "apps.crm.tasks.follow_measures",
        "schedule": 3600.0,
    },
    "crm-follow-complaints": {
        "task": "apps.crm.tasks.follow_complaints",
        "schedule": 60.0,
    },
    "crm-follow-campaigns": {
        "task": "apps.crm.tasks.follow_campaigns",
        "schedule": 60.0,
    },
    "crm-follow-senders": {
        "task": "apps.crm.tasks.follow_senders",
        "schedule": 3600.0,
    },
    "crm-follow-segments": {
        "task": "apps.crm.tasks.follow_segments",
        "schedule": crontab(hour=2, minute=0),
    },
    "crm-follow-loyalty": {
        "task": "apps.crm.tasks.follow_loyalty",
        "schedule": 3600.0,
    },
    "crm-follow-knowledge": {
        "task": "apps.crm.tasks.follow_knowledge",
        "schedule": 3600.0,
    },
    "hr-watch-attendance": {
        "task": "apps.hr.tasks.watch_attendance",
        "schedule": 300.0,
    },
    "laundry-warn-late-batches": {
        "task": "apps.laundry.tasks.warn_late_batches",
        "schedule": 3600.0,
    },
    "events-follow-options": {
        "task": "apps.events.tasks.follow_options",
        "schedule": 60.0,
    },
    "events-follow-deposits": {
        "task": "apps.events.tasks.follow_deposits",
        "schedule": 60.0,
    },
    "events-follow-quotes": {
        "task": "apps.events.tasks.follow_quotes",
        "schedule": 60.0,
    },
    "events-forget-allergies": {
        "task": "apps.events.tasks.forget_allergies",
        "schedule": 86400.0,
    },
    "accounting-open-months": {
        "task": "apps.accounting.tasks.open_months",
        "schedule": 3600.0,
    },
    "accounting-group-documents": {
        "task": "apps.accounting.tasks.group_documents",
        "schedule": 3600.0,
    },
    "accounting-check-documents": {
        "task": "apps.accounting.tasks.check_documents",
        "schedule": 86400.0,
    },
    "accounting-verify-chains": {
        "task": "apps.accounting.tasks.verify_chains",
        "schedule": 86400.0,
    },
    "accounting-remind-seals": {
        "task": "apps.accounting.tasks.remind_seals",
        "schedule": 86400.0,
    },
    "accounting-watch-budgets": {
        "task": "apps.accounting.tasks.watch_budgets",
        "schedule": 86400.0,
    },
    "pms-expire-options": {"task": "apps.pms.tasks.expire_options", "schedule": 60.0},
    "pms-release-allotments": {
        "task": "apps.pms.tasks.release_allotments",
        "schedule": 60.0,
    },
    "pos-redispatch-invoices": {
        "task": "apps.pos.tasks.redispatch_invoices",
        "schedule": 60.0,
    },
    "pos-remind-table-reservations": {
        "task": "apps.pos.tasks.remind_table_reservations",
        "schedule": 300.0,
    },
    "pms-redispatch-confirmations": {
        "task": "apps.pms.tasks.redispatch_confirmations",
        "schedule": 60.0,
    },
    "pms-send-pre-registrations": {
        "task": "apps.pms.tasks.send_pre_registrations",
        "schedule": 300.0,
    },
    "pms-purge-pre-registrations": {
        "task": "apps.pms.tasks.purge_pre_registrations",
        "schedule": 86400.0,
    },
    "pms-remind-late-closures": {
        "task": "apps.pms.tasks.remind_late_closures",
        "schedule": 3600.0,
    },
}
SESSION_ENGINE = "django.contrib.sessions.backends.cache"

# Développement sur un poste sans Redis (DJANGO_SANS_REDIS=1), avec un seul serveur lancé :
# cache en mémoire, sessions en base, temps réel dans le processus, tâches exécutées aussitôt
# (aucun worker Celery nécessaire). Refusé hors debug : la production garde Redis.
SANS_REDIS = os.environ.get("DJANGO_SANS_REDIS") == "1"
if SANS_REDIS:
    if not DEBUG:
        raise ImproperlyConfigured(
            "DJANGO_SANS_REDIS est réservé au développement (DJANGO_DEBUG=1)."
        )
    CACHES = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}
    CHANNEL_LAYERS = {"default": {"BACKEND": "channels.layers.InMemoryChannelLayer"}}
    SESSION_ENGINE = "django.contrib.sessions.backends.db"
    CELERY_TASK_ALWAYS_EAGER = True

AUTH_USER_MODEL = "core.User"
AUTHENTICATION_BACKENDS = ["apps.core.auth_backend.IdentityBackend"]

# Chiffrement des secrets en base (EN-SEC-05).
FIELD_ENCRYPTION_KEY = os.environ.get("DJANGO_FIELD_ENCRYPTION_KEY", "")
if not FIELD_ENCRYPTION_KEY:
    if not DEBUG:
        raise ImproperlyConfigured("DJANGO_FIELD_ENCRYPTION_KEY est obligatoire hors mode debug.")
    FIELD_ENCRYPTION_KEY = SECRET_KEY

# Fichiers chiffrés (PDF des pièces, justificatifs) ; hors du dépôt et hors du site public.
FILE_STORAGE_ROOT = os.environ.get("DJANGO_FILE_STORAGE_ROOT", str(BASE_DIR / "var" / "files"))
# Facturation certifiée (Socle, RG-FAC-13) : chemin de l'adaptateur, vide = désactivée.
SOCLE_CERTIFICATION_ADAPTER = os.environ.get("DJANGO_CERTIFICATION_ADAPTER", "")

# Adresse de l'interface, pour les liens envoyés par e-mail.
FRONTEND_URL = os.environ.get("FRONTEND_URL", "http://localhost:5173")
EMAIL_BACKEND = (
    "django.core.mail.backends.console.EmailBackend"
    if DEBUG
    else "django.core.mail.backends.smtp.EmailBackend"
)
EMAIL_HOST = os.environ.get("EMAIL_HOST", "localhost")
EMAIL_PORT = int(os.environ.get("EMAIL_PORT", "587"))
EMAIL_HOST_USER = os.environ.get("EMAIL_HOST_USER", "")
EMAIL_HOST_PASSWORD = os.environ.get("EMAIL_HOST_PASSWORD", "")
EMAIL_USE_TLS = True
# Un serveur muet ne bloque pas le worker : l'envoi échoue, puis se rejoue.
EMAIL_TIMEOUT = 20
DEFAULT_FROM_EMAIL = os.environ.get("DEFAULT_FROM_EMAIL", "ne-pas-repondre@localhost")
# Campagnes : un serveur à part, pour protéger les confirmations de réservation (décision 0109).
CAMPAIGN_EMAIL_BACKEND = "django.core.mail.backends.smtp.EmailBackend"
CAMPAIGN_EMAIL = {
    "host": os.environ.get("CAMPAIGN_EMAIL_HOST", ""),
    "port": int(os.environ.get("CAMPAIGN_EMAIL_PORT", "587")),
    "username": os.environ.get("CAMPAIGN_EMAIL_HOST_USER", ""),
    "password": os.environ.get("CAMPAIGN_EMAIL_HOST_PASSWORD", ""),
    "use_tls": True,
}
# Ce que le domaine d'un hôtel doit autoriser, par exemple « include:spf.prestataire.example ».
CAMPAIGN_SPF = os.environ.get("CAMPAIGN_SPF", "")
CAMPAIGN_MESSAGES_PER_MINUTE = int(os.environ.get("CAMPAIGN_MESSAGES_PER_MINUTE", "60"))
# Prestataire de SMS. Vide : canal fermé. « simulation » ne sert qu'en développement.
SMS_PROVIDER = os.environ.get("SMS_PROVIDER", "simulation" if DEBUG else "")
# Retours signés du prestataire ; vide : la route n'existe pas.
MESSAGING_WEBHOOK_SECRET = os.environ.get("MESSAGING_WEBHOOK_SECRET", "")
# Résolveurs DNS pour vérifier un domaine ; vide : ceux du système (/etc/resolv.conf).
DNS_SERVERS = [s.strip() for s in os.environ.get("DNS_SERVERS", "").split(",") if s.strip()]
PASSWORD_HASHERS = ["django.contrib.auth.hashers.Argon2PasswordHasher"]
AUTH_PASSWORD_VALIDATORS = [
    {"NAME": f"django.contrib.auth.password_validation.{name}"}
    for name in (
        "UserAttributeSimilarityValidator",
        "CommonPasswordValidator",
        "NumericPasswordValidator",
    )
] + [
    {
        "NAME": "django.contrib.auth.password_validation.MinimumLengthValidator",
        "OPTIONS": {"min_length": 12},
    }
]

SESSION_COOKIE_HTTPONLY = True
# Expiration après 60 minutes sans activité.
SESSION_COOKIE_AGE = 60 * 60
SESSION_SAVE_EVERY_REQUEST = True
SESSION_COOKIE_SECURE = not DEBUG
CSRF_COOKIE_SECURE = not DEBUG
SECURE_SSL_REDIRECT = not DEBUG
SESSION_COOKIE_SAMESITE = "Lax"
CSRF_COOKIE_SAMESITE = "Lax"
# HTTPS uniquement (spécifications 14.3) : le navigateur refuse ensuite tout accès en clair.
SECURE_HSTS_SECONDS = 0 if DEBUG else 60 * 60 * 24 * 365
SECURE_HSTS_INCLUDE_SUBDOMAINS = not DEBUG
SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_REFERRER_POLICY = "same-origin"
X_FRAME_OPTIONS = "DENY"

LANGUAGE_CODE = "fr"
TIME_ZONE = "UTC"
USE_I18N = True
USE_TZ = True

STATIC_URL = "static/"
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": ["apps.core.authentication.TrackedSessionAuthentication"],
    "DEFAULT_PERMISSION_CLASSES": ["rest_framework.permissions.IsAuthenticated"],
    "DEFAULT_SCHEMA_CLASS": "drf_spectacular.openapi.AutoSchema",
    # Limite par adresse IP des routes publiques d'authentification (EN-SEC-07).
    "DEFAULT_THROTTLE_RATES": {"auth": "20/min", "clock": "180/min", "mail": "600/min"},
    # Ne pas croire X-Forwarded-For tant qu'aucun proxy de confiance n'est déclaré.
    "NUM_PROXIES": 0,
    "DEFAULT_PAGINATION_CLASS": "apps.core.pagination.DefaultPagination",
}
SPECTACULAR_SETTINGS = {
    "TITLE": "Nodinno ERP API",
    "VERSION": "1.0.0",
    "SERVE_INCLUDE_SCHEMA": False,
    "ENUM_NAME_OVERRIDES": {
        "CampaignChannelEnum": "apps.crm.campaign_views.CHANNELS",
        "EventTabLevelEnum": "apps.events.services.tabs.LEVELS",
        "HrContractKindEnum": "apps.hr.models.ContractKind",
        "HrContractStatusEnum": "apps.hr.models.Contract.Status",
        "HrTrialUnitEnum": "apps.hr.models.Contract.TrialUnit",
        "HrEndReasonEnum": "apps.hr.models.Contract.EndReason",
        "EmployeeDocumentCategoryEnum": "apps.hr.models.EmployeeDocument.Category",
        "HrTemplateTargetEnum": "apps.hr.models.DocumentTemplate.Target",
        "HrDeadlineKindEnum": "apps.hr.services.deadlines.KINDS",
        "SocialRuleCodeEnum": "apps.hr.services.social.CODES",
        "SocialThemeEnum": "apps.hr.services.social.THEMES",
        "ShiftIssueLevelEnum": "apps.hr.services.planning_checks.LEVELS",
        "ScheduleStatusEnum": "apps.hr.models.Schedule.Status",
        "LeaveStatusEnum": "apps.hr.models.LeaveRequest.Status",
        "LeaveMovementKindEnum": "apps.hr.models.LeaveMovement.Kind",
        "LeaveCounterEnum": "apps.hr.models.Counter",
        "AbsenceProofEnum": "apps.hr.models.AbsenceType.Proof",
        "AbsencePayEnum": "apps.hr.models.AbsenceType.Pay",
        "ClockStateEnum": "apps.hr.services.clock.STATES",
        "ClockCodeStateEnum": "apps.hr.services.clock.CODE_STATES",
        "ClockResultEnum": "apps.hr.services.clock.RESULTS",
        "TimeEntryKindEnum": "apps.hr.models.TimeEntry.Kind",
        "TimeEntryMethodEnum": "apps.hr.models.TimeEntry.Method",
        "TimesheetStatusEnum": "apps.hr.models.TimesheetDay.Status",
        "TimesheetCodeEnum": "apps.hr.services.attendance.CODES",
        "AttendanceStateEnum": "apps.hr.clock_views.STATES",
        "PayrollPeriodStatusEnum": "apps.hr.models.PayrollPeriod.Status",
        "PayrollEntryStatusEnum": "apps.hr.models.PayrollEntry.Status",
        "PayrollRubricKindEnum": "apps.hr.models.PayrollRubric.Kind",
        "PayrollUnitEnum": "apps.hr.models.PayrollItem.Unit",
        "PayrollSourceEnum": "apps.hr.models.PayrollItem.Source",
        "PayrollLayoutEnum": "apps.hr.models.PayrollExport.Layout",
        "PayrollFormatEnum": "apps.hr.services.payroll_export.FORMATS",
        "PayrollGroupEnum": "apps.hr.services.payroll_export.GROUPS",
        "PayrollMissingEnum": "apps.hr.services.payroll.MISSING",
        "PayrollAlertEnum": "apps.hr.services.payroll.ALERTS",
        "TrainingEffectEnum": "apps.hr.models.TrainingRequirement.Effect",
        "TrainingSessionStatusEnum": "apps.hr.models.TrainingSession.Status",
        "SkillStateEnum": "apps.hr.services.trainings.STATES",
        "IssuedItemStatusEnum": "apps.hr.models.IssuedItem.Status",
        "JourneyKindEnum": "apps.hr.models.JourneyKind",
        "JourneyStatusEnum": "apps.hr.models.Journey.Status",
        "JourneyAccessEnum": "apps.hr.models.Journey.Access",
        "TaskOwnerEnum": "apps.hr.models.TaskOwner",
        "ShiftSwapStatusEnum": "apps.hr.models.ShiftSwap.Status",
        "NeedSourceEnum": "apps.hr.models.NeedSource",
        "StaffingTeamEnum": "apps.hr.swap_views.TEAMS",
        "TipMethodEnum": "apps.hr.models.TipMethod",
        "TipPoolStatusEnum": "apps.hr.models.TipPool.Status",
        "EmployeeBankKindEnum": "apps.hr.models.EmployeeBank.Kind",
        "TypeEnum": "apps.core.manifest.TYPES",
        "EstablishmentStatusEnum": "apps.core.models.Establishment.Status",
        "CustomerKindEnum": "apps.socle.models.Customer.Kind",
        "AddressKindEnum": "apps.socle.models.CustomerAddress.Kind",
        "CustomerCategoryEnum": "apps.socle.models.Customer.Category",
        "CustomerStatusEnum": "apps.socle.models.Customer.Status",
        "TaxKindEnum": "apps.socle.models.Tax.Kind",
        "InvoiceKindEnum": "apps.socle.models.Invoice.Kind",
        "InvoiceStatusEnum": "apps.socle.models.Invoice.Status",
        "ApprovalStatusEnum": "apps.socle.models.ApprovalRequest.Status",
        "ApprovalCircuitStatusEnum": "apps.core.models.Approval.Status",
        "BillStatusEnum": "apps.pos.models.Bill.Status",
        "PaymentMethodKindEnum": "apps.socle.models.PaymentMethod.Kind",
        "PaymentStatusEnum": "apps.socle.models.Payment.Status",
        "CashSessionStatusEnum": "apps.socle.models.CashSession.Status",
        "StatementSendingStatusEnum": "apps.socle.models.StatementSending.Status",
        "StatementLineStatusEnum": "apps.socle.models.StatementLine.Status",
        "BillingGroupModeEnum": "apps.socle.models.BillingGroup.Mode",
        "DocumentLanguageEnum": "apps.socle.services.languages.CHOICES",
        "TaxModeEnum": "apps.socle.models.Tax.Mode",
        "RecordStatusEnum": "apps.pos.models.RecordStatus",
        "RoomStatusEnum": "apps.pms.models.Room.Status",
        "ReservationStatusEnum": "apps.pms.models.Reservation.Status",
        "ChargeKindEnum": "apps.pms.models.Charge.Kind",
        "ChargeOriginEnum": "apps.pms.models.Charge.Origin",
        "SyncOperationKindEnum": "apps.pos.models.SyncOperation.Kind",
        "SyncOperationStatusEnum": "apps.pos.models.SyncOperation.Status",
        "LineDiscountKindEnum": "apps.pos.models.LineDiscount.Kind",
        "RoomChargesModeEnum": "apps.pms.models.Stay.RoomCharges",
        "FolioStatusEnum": "apps.pms.models.Folio.Status",
        "WatchKindEnum": "apps.pms.models.WatchEntry.Kind",
        "LostItemStatusEnum": "apps.pms.models.LostItem.Status",
        "RoomCleanlinessEnum": "apps.pms.models.Room.Cleanliness",
        "SupplementKindEnum": "apps.pms.models.Supplement.Kind",
        "OutletKindEnum": "apps.pos.models.Outlet.Kind",
        "TerminalStatusEnum": "apps.pos.models.Terminal.Status",
        "OptionGroupKindEnum": "apps.pos.models.OptionGroup.Kind",
        "PosOrderStatusEnum": "apps.pos.models.Order.Status",
        "PosOrderModeEnum": "apps.pos.models.Order.Mode",
        "PosLineStatusEnum": "apps.pos.models.OrderLine.Status",
        "PosCourseEnum": "apps.pos.models.OrderLine.Course",
        "PosTicketStatusEnum": "apps.pos.models.PreparationTicket.Status",
        "TreasuryStatementStatusEnum": "apps.accounting.models.TreasuryStatement.Status",
        "TaxReturnStatusEnum": "apps.accounting.models.TaxReturn.Status",
        "ClosingStepEnum": "apps.accounting.services.closing.STEPS",
        "InventoryWorkStateEnum": "apps.accounting.models.InventoryWork.State",
        "AnalyticEntryKindEnum": "apps.accounting.models.AnalyticEntry.Kind",
        "LedgerStatusEnum": "apps.accounting.models.Ledger.Status",
        "AccountStatusEnum": "apps.accounting.models.Account.Status",
        "AccountNatureEnum": "apps.accounting.models.Account.Nature",
        "AccountAxisEnum": "apps.accounting.models.Account.Axis",
        "JournalTypeEnum": "apps.accounting.models.Journal.Type",
        "FiscalYearStatusEnum": "apps.accounting.models.FiscalYear.Status",
        "PeriodStatusEnum": "apps.accounting.models.Period.Status",
        "PeriodKindEnum": "apps.accounting.models.Period.Kind",
        "EntryStatusEnum": "apps.accounting.models.Entry.Status",
        "EntryOriginEnum": "apps.accounting.models.Entry.Origin",
        "ThirdPartyKindEnum": "apps.accounting.models.ThirdParty.Kind",
        "SourceDocumentStatusEnum": "apps.accounting.models.SourceDocument.Status",
        "RuleVersionStatusEnum": "apps.accounting.models.RuleVersion.Status",
        "RuleSideEnum": "apps.accounting.models.RuleLine.Side",
        "RuleSourceEnum": "apps.accounting.models.RuleLine.Source",
        "RuleAmountEnum": "apps.accounting.models.RuleLine.Amount",
        "StockNatureEnum": "apps.accounting.models.StockFamily.Nature",
        "ExpenseStatusEnum": "apps.accounting.models.ExpenseInvoice.Status",
        "PaymentOrderStatusEnum": "apps.accounting.models.PaymentOrder.Status",
        "PaymentOrderMethodEnum": "apps.accounting.models.PaymentOrder.Method",
        "PaymentLineKindEnum": "apps.accounting.models.PaymentLine.Kind",
        "StatementTableStatusEnum": "apps.accounting.models.StatementTable.Status",
        "StatementTableSourceEnum": "apps.accounting.models.StatementTable.Source",
        "StatementItemKindEnum": "apps.accounting.services.statement_tables.KIND_CHOICES",
        "BookSealStatusEnum": "apps.accounting.models.BookSeal.Status",
        "AssetStatusEnum": "apps.accounting.models.Asset.Status",
        "AssetExitEnum": "apps.accounting.models.Asset.Exit",
        "AssetMethodEnum": "apps.accounting.models.AssetFamily.Method",
        "AssetCostKindEnum": "apps.accounting.models.AssetCost.Kind",
        "AssetStateEnum": "apps.accounting.models.AssetSighting.State",
        "BudgetStatusEnum": "apps.accounting.models.Budget.Status",
        "BudgetSourceEnum": "apps.accounting.services.budgets.SOURCES",
        "CashScheduleKindEnum": "apps.accounting.models.CashSchedule.Kind",
        "CashFrequencyEnum": "apps.accounting.models.CashSchedule.Frequency",
        "EliminationKindEnum": "apps.accounting.models.Elimination.Kind",
        "SealedBookKindEnum": "apps.accounting.models.SealedBook.Kind",
        "LinenStateEnum": "apps.laundry.models.State",
        "CustomerFactKindEnum": "apps.crm.models.CustomerFact.Kind",
        "PreferenceFamilyEnum": "apps.crm.models.PreferenceType.Family",
        "PreferenceStatusEnum": "apps.crm.models.PreferenceType.Status",
        "PreferenceSourceEnum": "apps.crm.models.CustomerPreference.Source",
        "PreferenceStateEnum": "apps.crm.services.tastes.STATES",
        "NoteVisibilityEnum": "apps.crm.models.CustomerNote.Visibility",
        "ComplaintStatusEnum": "apps.crm.models.Complaint.Status",
        "ComplaintPriorityEnum": "apps.crm.models.Complaint.Priority",
        "ComplaintCategoryEnum": "apps.crm.models.Complaint.Category",
        "ComplaintOriginEnum": "apps.crm.models.Complaint.Origin",
        "ComplaintStepKindEnum": "apps.crm.models.ComplaintStep.Kind",
        "ComplaintGestureKindEnum": "apps.crm.models.ComplaintGesture.Kind",
        "ComplaintGestureStatusEnum": "apps.crm.models.ComplaintGesture.Status",
        "ComplaintChannelEnum": "apps.crm.services.complaints.CHANNELS",
        "ComplaintSourceEnum": "apps.crm.services.complaints.SOURCES",
        "CampaignStatusEnum": "apps.crm.models.Campaign.Status",
        "MailBlockKindEnum": "apps.crm.services.letters.KINDS",
        "MailCheckEnum": "apps.crm.services.senders.CHECKS",
        "MessageReturnKindEnum": "apps.crm.services.returns.FROM_PROVIDER",
        "SegmentStatusEnum": "apps.crm.models.Segment.Status",
        "SegmentMatchEnum": "apps.crm.services.criteria.MATCHES",
        "SegmentOperatorEnum": "apps.crm.services.criteria.OPERATORS",
        "SegmentUnitEnum": "apps.crm.services.criteria.UNITS",
        "ComplaintStateEnum": "apps.crm.complaint_views.STATES",
        "DataRequestKindEnum": "apps.crm.models.DataRequest.Kind",
        "DataRequestStatusEnum": "apps.crm.models.DataRequest.Status",
        "ConsentStateEnum": "apps.crm.services.consents.STATES",
        "ConsentTextStateEnum": "apps.crm.services.texts.STATES",
        "ConsentImportStatusEnum": "apps.crm.services.imports.STATUSES",
        "ConsentChannelEnum": "apps.crm.models.Channel",
        "ConsentPurposeEnum": "apps.crm.models.Purpose",
        "ConsentDecisionEnum": "apps.crm.models.Decision",
        "ConsentAnswerEnum": "apps.crm.models.ANSWERS",
        "ConsentMethodEnum": "apps.crm.models.Method",
        "LoyaltyStatusEnum": "apps.crm.models.LoyaltyAccount.Status",
        "LoyaltyMethodEnum": "apps.crm.services.loyalty.METHODS",
        "LoyaltyProofEnum": "apps.crm.models.LoyaltyHold.Proof",
        "LinenCauseEnum": "apps.laundry.models.Cause",
        "LinenTargetEnum": "apps.laundry.models.Allotment.Target",
        "LinenMovementKindEnum": "apps.laundry.models.Movement.Kind",
        "LinenCountStatusEnum": "apps.laundry.models.Count.Status",
        "LinenDiscardStatusEnum": "apps.laundry.models.Discard.Status",
        "LinenBatchStatusEnum": "apps.laundry.models.Batch.Status",
        "LinenPriceBasisEnum": "apps.laundry.models.PriceBasis",
        "BasisEnum": "apps.accounting.models.AllocationKey.Basis",
        "TaskReasonEnum": "apps.pms.models.HousekeepingTask.Reason",
        "TaskStatusEnum": "apps.pms.models.HousekeepingTask.Status",
        "LaundryUnitEnum": "apps.laundry.services.stock.UNITS",
        "LaundryDoseBasisEnum": "apps.laundry.models.DoseBasis",
        "LaundryServiceEnum": "apps.laundry.models.Service",
        "LaundryTicketStatusEnum": "apps.laundry.models.Ticket.Status",
        "LaundrySettlementEnum": "apps.laundry.models.Ticket.Settlement",
        "SettlementEnum": "apps.pms.models.Commission.Settlement",
        "LaundryLeavingEnum": "apps.laundry.models.Ticket.Leaving",
        "LaundryPhotoMomentEnum": "apps.laundry.models.TicketPhoto.Moment",
        "LaundryClaimKindEnum": "apps.laundry.models.Claim.Kind",
        "LaundryClaimOutcomeEnum": "apps.laundry.models.Claim.Outcome",
        "MaintenanceLocationKindEnum": "apps.maintenance.models.Location.Kind",
        "MaintenancePriorityEnum": "apps.maintenance.models.Priority",
        "MaintenanceMomentEnum": "apps.maintenance.models.Photo.Moment",
        "EquipmentStatusEnum": "apps.maintenance.models.Equipment.Status",
        "EquipmentCriticalityEnum": "apps.maintenance.models.Equipment.Criticality",
        "EquipmentMeterEnum": "apps.maintenance.models.Equipment.Meter",
        "EventSpaceStatusEnum": "apps.events.models.Space.Status",
        "EventRateUnitEnum": "apps.events.models.SpaceRate.Unit",
        "EventBookingStatusEnum": "apps.events.models.Booking.Status",
        "EventTypeEnum": "apps.events.models.Booking.Type",
        "EventLineFamilyEnum": "apps.events.models.LineFamily",
        "EventQuoteStatusEnum": "apps.events.models.Quote.Status",
        "EventAgreementEnum": "apps.events.models.Quote.Agreement",
        "EventSendingChannelEnum": "apps.events.models.QuoteSending.Channel",
        "EventInstalmentKindEnum": "apps.events.models.Instalment.Kind",
        "EventInstalmentStateEnum": "apps.events.views.INSTALMENTS",
        "EventLodgingStatusEnum": "apps.events.models.Lodging.Status",
        "EventTeamEnum": "apps.events.models.Team",
        "EventSheetItemKindEnum": "apps.events.models.SheetItem.Kind",
        "EventSheetEntryKindEnum": "apps.events.sheet_views.ENTRY_KINDS",
        "EventSheetChangeEnum": "apps.events.sheet_views.CHANGES",
        "EventSlotStateEnum": "apps.events.views.STATES",
        "SpaceAvailabilityStateEnum": "apps.events.views.AVAILABILITY",
        "WorkOrderKindEnum": "apps.maintenance.models.WorkOrder.Kind",
        "WorkOrderStatusEnum": "apps.maintenance.models.WorkOrder.Status",
        "WorkOrderAssigneeEnum": "apps.maintenance.models.Worker",
        "PlanScopeEnum": "apps.maintenance.models.Plan.Scope",
        "PlanUnitEnum": "apps.maintenance.models.Plan.Unit",
        "PlanAnchorEnum": "apps.maintenance.models.Plan.Anchor",
        "InspectionOutcomeEnum": "apps.maintenance.models.InspectionReport.Outcome",
        "DeadlineKindEnum": "apps.maintenance.models.DeadlineWarning.Kind",
        "WorkOrderWaitEnum": "apps.maintenance.models.WorkOrder.Wait",
        "WorkGestureKindEnum": [
            ("commencer", "Start"),
            ("suspendre", "Pause"),
            ("point", "Task"),
            ("terminer", "Finish"),
        ],
        "WorkOrderTaskStateEnum": "apps.maintenance.models.WorkOrderTask.State",
        "MaintenanceRequestStatusEnum": "apps.maintenance.models.Request.Status",
        "OrderRoomBlockStatusEnum": "apps.maintenance.models.RoomBlock.Status",
        "SupplierStatusEnum": "apps.purchasing.models.Supplier.Status",
        "SupplierBankStatusEnum": "apps.purchasing.models.SupplierBankAccount.Status",
        "SupplierAddressKindEnum": "apps.purchasing.models.SupplierAddress.Kind",
        "PurchaseOrderStatusEnum": "apps.purchasing.models.PurchaseOrder.Status",
        "PurchaseVersionStatusEnum": "apps.purchasing.models.PurchaseOrderVersion.Status",
        "PurchaseRequestStatusEnum": "apps.purchasing.models.PurchaseRequest.Status",
        "PurchaseInvoiceStatusEnum": "apps.purchasing.models.PurchaseInvoice.Status",
        "PurchasePaymentMethodEnum": "apps.purchasing.models.PurchaseInvoice.Method",
        "PurchaseGapKindEnum": "apps.purchasing.models.PurchaseInvoiceLine.Gap",
        "PurchaseGapOutcomeEnum": "apps.purchasing.services.invoice_facts.OUTCOMES",
        "OutcomeEnum": "apps.core.models.ApprovalDecision.Outcome",
        "PurchaseFeeKindEnum": "apps.purchasing.models.PurchaseOrderFee.Kind",
        "PurchaseSendingKindEnum": "apps.purchasing.models.PurchaseOrderSending.Kind",
        "PurchaseChannelEnum": "apps.purchasing.models.PurchaseOrderSending.Channel",
        "PurchaseChosenChannelEnum": "apps.purchasing.models.PurchaseOrderSending.CHOSEN",
        "PurchaseReceiptStatusEnum": "apps.purchasing.models.PurchaseReceipt.Status",
        "PurchaseRefusalEnum": "apps.purchasing.models.PurchaseReceiptLine.Reason",
        "PurchaseReturnStatusEnum": "apps.purchasing.models.PurchaseReturn.Status",
        "PurchaseReturnOutcomeEnum": "apps.purchasing.models.PurchaseReturn.Outcome",
        "PurchaseCreditNoteStatusEnum": "apps.purchasing.models.PurchaseCreditNote.Status",
        "PurchaseCreditNoteKindEnum": "apps.purchasing.models.PurchaseCreditNote.Kind",
        "PurchaseProgressEnum": "apps.purchasing.services.progress.STATES",
        "StockUnitEnum": "apps.inventory.models.Unit",
        "StockCountStatusEnum": "apps.inventory.models.StockCount.Status",
        "StockMovementKindEnum": "apps.inventory.models.StockMovement.Kind",
        "BookingSourceCategoryEnum": "apps.pms.models.BookingSource.Category",
    },
}
