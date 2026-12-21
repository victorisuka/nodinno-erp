"""Manifeste du Socle partagé (spécifications du Socle, décision S7).

Le socle n'est pas un module du catalogue : il s'active avec le premier module qui facture.
Les codes restent en anglais, comme ceux du CORE (décision A1 du lot Socle) :
customer = client, invoice = facture.
"""

from apps.core.manifest import (
    ESTABLISHMENT,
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
        # Encaissements (lot L4) ; contrepasser et rembourser arriveront avec le lot L5.
        *declare(SHARED, ESTABLISHMENT, "payment", "view create"),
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
    ),
    sequences=(
        SequenceType(
            "invoice", SHARED, "sequences.invoice", "FAC-{ETB}-{YYYY}-{N}", 6, fiscal=True
        ),
        SequenceType("payment", SHARED, "sequences.payment", "ENC-{ETB}-{YYYY}-{N}", 6),
    ),
)
