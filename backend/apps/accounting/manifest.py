"""Manifeste de la comptabilité (spécifications, section 18.1).

Une permission se donne par établissement, comme partout. Un dossier couvre toute la société :
ce qui le modifie exige donc le droit dans chacun de ses établissements (décision 0070, K9).
"""

from apps.core.manifest import (
    ESTABLISHMENT,
    ORGANISATION_LEVEL,
    PLATFORM_LEVEL,
    ApprovalKind,
    Manifest,
    Menu,
    SequenceType,
    Setting,
    Subscription,
    declare,
)

ACCOUNTING = "accounting"
# Un dossier couvre plusieurs établissements : ses seuils se fixent pour l'organisation.
LEVELS = (PLATFORM_LEVEL, ORGANISATION_LEVEL)
# Faits des autres modules à compter (15.6) ; traduits par services/integration.py.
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
    # Lot C-L5.
    "purchasing.goods_received",
    "purchasing.receipt_reversed",
    "purchasing.goods_returned",
    "purchasing.return_reversed",
    "purchasing.supplier_invoice_approved",
    "purchasing.supplier_credit_note_approved",
    "inventory.stock_moved",
)


def blockers(establishment_id):
    """Un ordre de règlement en cours empêche la désactivation."""
    from .services import payments

    return payments.pending(establishment_id)


def decided(approval):
    from .services import payments

    payments.decided(approval)


MANIFEST = Manifest(
    code=ACCOUNTING,
    name="Comptabilité",
    version="0.1.0",
    permissions=(
        *declare(ACCOUNTING, ESTABLISHMENT, "ledger", "manage", ("manage",)),
        *declare(ACCOUNTING, ESTABLISHMENT, "account", "view create edit archive"),
        *declare(ACCOUNTING, ESTABLISHMENT, "journal", "manage"),
        *declare(ACCOUNTING, ESTABLISHMENT, "period", "view close reopen seal", ("reopen", "seal")),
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
        # Lot C-L5. `payment_order.approve` : plafond dans la devise de l'établissement.
        *declare(ACCOUNTING, ESTABLISHMENT, "expense_invoice", "view create approve"),
        *declare(
            ACCOUNTING,
            ESTABLISHMENT,
            "payment_order",
            "view create approve execute",
            ("approve", "execute"),
            ("approve",),
        ),
        # Lot C-L7.
        *declare(ACCOUNTING, ESTABLISHMENT, "bank_statement", "manage"),
        *declare(ACCOUNTING, ESTABLISHMENT, "tax_return", "manage", ("manage",)),
        # Lot C-L8.
        *declare(ACCOUNTING, ESTABLISHMENT, "analytic_entry", "manage"),
        *declare(ACCOUNTING, ESTABLISHMENT, "management_report", "view"),
        # Lot C-L9.
        *declare(ACCOUNTING, ESTABLISHMENT, "fiscal_year", "close", ("close",)),
        # Lot C-L10.
        *declare(ACCOUNTING, ESTABLISHMENT, "fixed_asset", "view edit dispose", ("dispose",)),
        *declare(ACCOUNTING, ESTABLISHMENT, "budget", "view edit approve", ("approve",)),
        *declare(ACCOUNTING, ESTABLISHMENT, "cash_forecast", "view edit"),
        *declare(ACCOUNTING, ESTABLISHMENT, "consolidation", "view manage", ("manage",)),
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
        # Lot C-L5. Zéro : toute facture de frais demande un accord.
        Setting(
            "accounting.expense_approval_threshold",
            ACCOUNTING,
            "settings.accountingExpenseApproval",
            "integer",
            0,
            LEVELS,
            minimum=0,
            maximum=1_000_000_000,
        ),
        # Lot C-L7. Même référence et même montant, sans autre réponse : pointé à l'import (9.2).
        Setting(
            "accounting.bank_auto_match",
            ACCOUNTING,
            "settings.accountingBankAutoMatch",
            "boolean",
            False,
            LEVELS,
        ),
        # Lot C-L10. En % du budget du mois ; zéro : aucune alerte.
        Setting(
            "accounting.budget_alert",
            ACCOUNTING,
            "settings.accountingBudgetAlert",
            "integer",
            10,
            LEVELS,
            minimum=0,
            maximum=1000,
        ),
        # Solde minimal de trésorerie, en monnaie légale.
        Setting(
            "accounting.cash_floor",
            ACCOUNTING,
            "settings.accountingCashFloor",
            "integer",
            0,
            LEVELS,
            minimum=0,
            maximum=1_000_000_000,
        ),
    ),
    sequences=(
        SequenceType(
            "payment_order", ACCOUNTING, "sequences.paymentOrder", "OR-{ETB}-{YYYY}-{N}", 6
        ),
        SequenceType("fixed_asset", ACCOUNTING, "sequences.fixedAsset", "IMM-{ETB}-{YYYY}-{N}", 5),
    ),
    approvals=(
        ApprovalKind(
            "payment_order",
            ACCOUNTING,
            "approvals.kinds.payment_order",
            "payment_order.approve",
            "ledger.manage",
            route="/reglements",
            decided=decided,
        ),
    ),
    subscriptions=tuple(
        Subscription(event, "accounting", "apps.accounting.services.documents:on_event")
        for event in EVENTS
    ),
    menus=(
        Menu("menu.accounting.documents", "/pieces-comptables", "posting_rule.view", 2),
        Menu("menu.accounting.expenses", "/factures-frais", "expense_invoice.view", 3),
        Menu("menu.accounting.payments", "/reglements", "payment_order.view", 3),
        Menu("menu.accounting.bank", "/rapprochement-bancaire", "bank_statement.manage", 4),
        Menu("menu.accounting.entries", "/ecritures", "journal_entry.view", 4),
        Menu("menu.accounting.hotel", "/resultat-hotel", "management_report.view", 5),
        Menu("menu.accounting.budgets", "/budgets", "budget.view", 5),
        Menu("menu.accounting.forecast", "/prevision-tresorerie", "cash_forecast.view", 5),
        Menu("menu.accounting.assets", "/immobilisations", "fixed_asset.view", 6),
        Menu("menu.accounting.consolidation", "/consolidation", "consolidation.view", 8),
        Menu("menu.accounting.balance", "/balance", "accounting_report.view", 6),
        Menu("menu.accounting.statements", "/etats-financiers", "accounting_report.view", 7),
        Menu("menu.accounting.taxes", "/declarations-taxe", "tax_return.manage", 7),
        Menu("menu.accounting.analytics", "/analytique", "analytic_entry.manage", 7),
        Menu("menu.accounting.exports", "/exports-comptables", "accounting_report.export", 8),
        Menu("menu.accounting.aging", "/balance-agee", "third_party.view", 7),
        Menu("menu.accounting.matching", "/lettrage", "third_party.match", 8),
        Menu("menu.accounting.parties", "/tiers", "third_party.view", 9),
        Menu("menu.accounting.ledger", "/comptabilite", "account.view", 10),
        Menu("menu.accounting.accounts", "/plan-comptable", "account.view", 20),
        Menu("menu.accounting.journals", "/journaux-comptables", "account.view", 30),
        Menu("menu.accounting.rules", "/regles-imputation", "posting_rule.view", 32),
        Menu("menu.accounting.departments", "/services-comptables", "account.view", 35),
        Menu("menu.accounting.periods", "/exercices", "period.view", 40),
        Menu("menu.accounting.closing", "/cloture-annuelle", "accounting_report.view", 42),
        # Écrans communs : le menu ne les montre qu'une fois.
        Menu("menu.approvals.inbox", "/a-approuver", "payment_order.approve", 5),
        Menu("menu.approvals.circuits", "/circuits-approbation", "ledger.manage", 45),
    ),
    blockers=blockers,
)
