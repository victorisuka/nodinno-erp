"""Manifeste du Socle partagé (spécifications du Socle, décision S7).

Le socle n'est pas un module du catalogue : il s'active avec le premier module qui facture.
Les codes restent en anglais, comme ceux du CORE (décision A1 du lot Socle) :
customer = client, invoice = facture.
"""

from apps.core.manifest import (
    ESTABLISHMENT,
    ORGANISATION,
    Manifest,
    Menu,
    SequenceType,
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
        *declare(SHARED, ORGANISATION, "tax", "manage", sensitive=("manage",)),
        *declare(SHARED, ORGANISATION, "currency", "manage", sensitive=("manage",)),
    ),
    menus=(
        Menu("menu.socle.customers", "/clients", "customer.view", 10),
        Menu("menu.socle.taxes", "/taxes", "tax.manage", 80),
        Menu("menu.socle.currencies", "/devises", "currency.manage", 90),
    ),
    sequences=(
        SequenceType(
            "invoice", SHARED, "sequences.invoice", "FAC-{ETB}-{YYYY}-{N}", 6, fiscal=True
        ),
    ),
)
