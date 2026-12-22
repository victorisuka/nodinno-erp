"""Manifeste du Socle partagé (spécifications du Socle, décision S7).

Le socle n'est pas un module du catalogue : il s'active avec le premier module qui facture.
Les codes restent en anglais, comme ceux du CORE (décision A1 du lot Socle) :
customer = client, invoice = facture.
"""

from apps.core.manifest import (
    ESTABLISHMENT,
    ESTABLISHMENT_LEVEL,
    ORGANISATION,
    ORGANISATION_LEVEL,
    PLATFORM_LEVEL,
    Manifest,
    Menu,
    SequenceType,
    Setting,
    declare,
)

SHARED = "socle"

MANIFEST = Manifest(
    code=SHARED,
    name="Socle partagé",
    version="0.1.0",
    permissions=(
        *declare(
            SHARED,
            ESTABLISHMENT,
            "customer",
            "view create edit sensitive merge anonymise",
            sensitive=("sensitive", "merge", "anonymise"),
        ),
        *declare(
            SHARED, ESTABLISHMENT, "invoice", "view create cancel discount", (), ("discount",)
        ),
        # Paramétrage commun à toute l'organisation : taxes, devises et taux de change.
        # Émettre fige et numérote une pièce fiscale ; antidater exige un motif (RG-FAC-08).
        *declare(SHARED, ESTABLISHMENT, "invoice", "issue backdate", ("issue", "backdate")),
        *declare(SHARED, ORGANISATION, "document_template", "manage", ("manage",)),
        # Encaissements (lot L4) ; avoirs, contrepassation et remboursement (lot L5).
        *declare(SHARED, ESTABLISHMENT, "payment", "view create"),
        *declare(SHARED, ESTABLISHMENT, "payment", "reverse refund", ("reverse", "refund")),
        *declare(SHARED, ESTABLISHMENT, "credit_note", "create", ("create",)),
        # Caisses et bons cadeaux (lot L6) ; les caisses se paramètrent avec les moyens.
        *declare(SHARED, ESTABLISHMENT, "cash", "use validate", ("validate",)),
        *declare(SHARED, ESTABLISHMENT, "gift_card", "manage"),
        # Rapprochement avec les relevés (lot L7).
        *declare(SHARED, ESTABLISHMENT, "payment", "reconcile", ("reconcile",)),
        # Relances des factures échues : préparées par le logiciel, envoyées par une personne.
        *declare(SHARED, ESTABLISHMENT, "reminder", "send"),
        *declare(SHARED, ESTABLISHMENT, "payment_method", "manage", ("manage",)),
        *declare(SHARED, ORGANISATION, "tax", "manage", sensitive=("manage",)),
        *declare(SHARED, ORGANISATION, "currency", "manage", sensitive=("manage",)),
    ),
    menus=(
        Menu("menu.socle.customers", "/clients", "customer.view", 10),
        Menu("menu.socle.invoices", "/factures", "invoice.view", 20),
        Menu("menu.socle.approvals", "/approbations", "invoice.discount", 30),
        Menu("menu.socle.payments", "/encaissements", "payment.view", 25),
        Menu("menu.socle.paymentMethods", "/moyens-paiement", "payment_method.manage", 75),
        Menu("menu.socle.refunds", "/remboursements", "payment.refund", 35),
        Menu("menu.socle.cash", "/caisse", "cash.use", 22),
        Menu("menu.socle.cashValidation", "/caisses-a-valider", "cash.validate", 36),
        Menu("menu.socle.giftCards", "/bons-cadeaux", "gift_card.manage", 40),
        Menu("menu.socle.reconciliation", "/rapprochement", "payment.reconcile", 45),
        Menu("menu.socle.reminders", "/relances", "reminder.send", 27),
        Menu("menu.socle.statements", "/releves", "reminder.send", 26),
        Menu("menu.socle.duplicates", "/clients/doublons", "customer.merge", 15),
        Menu("menu.socle.templates", "/modeles-documents", "document_template.manage", 70),
        Menu("menu.socle.taxes", "/taxes", "tax.manage", 80),
        Menu("menu.socle.currencies", "/devises", "currency.manage", 90),
    ),
    settings=(
        Setting(
            "socle.payment_days",
            SHARED,
            "settings.paymentDays",
            "integer",
            30,
            (PLATFORM_LEVEL, ORGANISATION_LEVEL),
            minimum=0,
            maximum=365,
        ),
        # Relances : jours après l'échéance avant la première, puis entre deux.
        Setting(
            "socle.reminder_first_days",
            SHARED,
            "settings.reminderFirstDays",
            "integer",
            3,
            (PLATFORM_LEVEL, ORGANISATION_LEVEL, ESTABLISHMENT_LEVEL),
            minimum=1,
            maximum=365,
        ),
        Setting(
            "socle.reminder_interval_days",
            SHARED,
            "settings.reminderIntervalDays",
            "integer",
            15,
            (PLATFORM_LEVEL, ORGANISATION_LEVEL, ESTABLISHMENT_LEVEL),
            minimum=1,
            maximum=365,
        ),
        # Au-delà, en devise principale, un remboursement attend l'accord d'un responsable.
        Setting(
            "socle.refund_approval_threshold",
            SHARED,
            "settings.refundThreshold",
            "integer",
            100,
            (PLATFORM_LEVEL, ORGANISATION_LEVEL, ESTABLISHMENT_LEVEL),
            minimum=0,
            maximum=1_000_000_000,
        ),
        # Caisses (spécifications 13.2) : montants en devise principale de l'établissement.
        Setting(
            "socle.cash_discrepancy_threshold",
            SHARED,
            "settings.cashDiscrepancyThreshold",
            "integer",
            5,
            (PLATFORM_LEVEL, ORGANISATION_LEVEL, ESTABLISHMENT_LEVEL),
            minimum=0,
            maximum=1_000_000,
        ),
        Setting(
            "socle.blind_count",
            SHARED,
            "settings.blindCount",
            "boolean",
            True,
            (PLATFORM_LEVEL, ORGANISATION_LEVEL, ESTABLISHMENT_LEVEL),
        ),
        Setting(
            "socle.max_session_hours",
            SHARED,
            "settings.maxSessionHours",
            "integer",
            24,
            (PLATFORM_LEVEL, ORGANISATION_LEVEL, ESTABLISHMENT_LEVEL),
            minimum=1,
            maximum=168,
        ),
        Setting(
            "socle.cash_receipt_threshold",
            SHARED,
            "settings.cashReceiptThreshold",
            "integer",
            50,
            (PLATFORM_LEVEL, ORGANISATION_LEVEL, ESTABLISHMENT_LEVEL),
            minimum=0,
            maximum=1_000_000,
        ),
    ),
    sequences=(
        SequenceType(
            "invoice", SHARED, "sequences.invoice", "FAC-{ETB}-{YYYY}-{N}", 6, fiscal=True
        ),
        SequenceType("payment", SHARED, "sequences.payment", "ENC-{ETB}-{YYYY}-{N}", 6),
        SequenceType(
            "credit_note", SHARED, "sequences.creditNote", "AV-{ETB}-{YYYY}-{N}", 6, fiscal=True
        ),
    ),
)
