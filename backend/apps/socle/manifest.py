"""Manifeste du Socle partagé (spécifications du Socle, décision S7).

Le socle n'est pas un module du catalogue : il s'active avec le premier module qui facture.
Les codes restent en anglais, comme ceux du CORE (décision A1 du lot Socle) :
customer = client, invoice = facture.
"""

from apps.core.manifest import ESTABLISHMENT, Manifest, Menu, SequenceType, declare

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
    ),
    menus=(Menu("menu.socle.customers", "/clients", "customer.view", 10),),
    sequences=(
        SequenceType(
            "invoice", SHARED, "sequences.invoice", "FAC-{ETB}-{YYYY}-{N}", 6, fiscal=True
        ),
    ),
)
