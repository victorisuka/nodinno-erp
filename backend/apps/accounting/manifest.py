"""Manifeste de la comptabilité (spécifications, section 18.1).

Une permission se donne par établissement, comme partout. Un dossier couvre toute la société :
ce qui le modifie exige donc le droit dans chacun de ses établissements (décision 0070, K9).
"""

from apps.core.manifest import (
    ESTABLISHMENT,
    ORGANISATION_LEVEL,
    PLATFORM_LEVEL,
    Manifest,
    Menu,
    Setting,
    Subscription,
    declare,
)

ACCOUNTING = "accounting"
# Un dossier couvre plusieurs établissements : ses seuils se fixent pour l'organisation.
LEVELS = (PLATFORM_LEVEL, ORGANISATION_LEVEL)
# Faits du Socle et de l'hôtel à compter (15.6) ; traduits par services/integration.py.
EVENTS = (
    "invoice.issued",
    "credit_note.issued",
    "payment.validated",
    "payment.allocated",
    "payment.reversed",
    "payment.refunded",
    "cash_movement.recorded",
    "cash_session.validated",
    "charge.posted",
    "commission.calculated",
)

MANIFEST = Manifest(
    code=ACCOUNTING,
    name="Comptabilité",
    version="0.1.0",
    permissions=(
        *declare(ACCOUNTING, ESTABLISHMENT, "ledger", "manage", ("manage",)),
        *declare(ACCOUNTING, ESTABLISHMENT, "account", "view create edit archive"),
        *declare(ACCOUNTING, ESTABLISHMENT, "journal", "manage"),
        *declare(ACCOUNTING, ESTABLISHMENT, "period", "view close reopen", ("reopen",)),
        # Lot C-L2. `validate` : plafond pour une saisie manuelle, en monnaie légale.
        *declare(
            ACCOUNTING,
            ESTABLISHMENT,
            "journal_entry",
            "view create edit validate correct",
            ("validate", "correct"),
            ("validate",),
        ),
        *declare(ACCOUNTING, ESTABLISHMENT, "third_party", "view manage match unmatch"),
        # Lot C-L3.
        *declare(ACCOUNTING, ESTABLISHMENT, "posting_rule", "view edit publish", ("publish",)),
        *declare(ACCOUNTING, ESTABLISHMENT, "source_document", "replay discard", ("discard",)),
        *declare(ACCOUNTING, ESTABLISHMENT, "accounting_report", "view export", ("export",)),
    ),
    settings=(
        # Montants en monnaie légale. Zéro : toute saisie manuelle est concernée.
        Setting(
            "accounting.self_validation_limit",
            ACCOUNTING,
            "settings.accountingSelfValidation",
            "integer",
            0,
            LEVELS,
            minimum=0,
            maximum=1_000_000_000,
        ),
        Setting(
            "accounting.attachment_threshold",
            ACCOUNTING,
            "settings.accountingAttachment",
            "integer",
            0,
            LEVELS,
            minimum=0,
            maximum=1_000_000_000,
        ),
        Setting(
            "accounting.draft_alert_days",
            ACCOUNTING,
            "settings.accountingDraftAlert",
            "integer",
            15,
            LEVELS,
            minimum=1,
            maximum=90,
        ),
        # Lot C-L4. Zéro : aucun écart ne se solde au lettrage.
        Setting(
            "accounting.settlement_tolerance",
            ACCOUNTING,
            "settings.accountingSettlementTolerance",
            "integer",
            0,
            LEVELS,
            minimum=0,
            maximum=1_000_000_000,
        ),
    ),
    subscriptions=tuple(
        Subscription(event, "accounting", "apps.accounting.services.documents:on_event")
        for event in EVENTS
    ),
    menus=(
        Menu("menu.accounting.documents", "/pieces-comptables", "posting_rule.view", 2),
        Menu("menu.accounting.entries", "/ecritures", "journal_entry.view", 4),
        Menu("menu.accounting.balance", "/balance", "accounting_report.view", 6),
        Menu("menu.accounting.aging", "/balance-agee", "third_party.view", 7),
        Menu("menu.accounting.matching", "/lettrage", "third_party.match", 8),
        Menu("menu.accounting.parties", "/tiers", "third_party.view", 9),
        Menu("menu.accounting.ledger", "/comptabilite", "account.view", 10),
        Menu("menu.accounting.accounts", "/plan-comptable", "account.view", 20),
        Menu("menu.accounting.journals", "/journaux-comptables", "account.view", 30),
        Menu("menu.accounting.rules", "/regles-imputation", "posting_rule.view", 32),
        Menu("menu.accounting.departments", "/services-comptables", "account.view", 35),
        Menu("menu.accounting.periods", "/exercices", "period.view", 40),
    ),
)
