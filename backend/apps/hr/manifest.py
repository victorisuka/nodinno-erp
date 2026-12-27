"""Manifeste des ressources humaines (spécifications RH, section 10).

Les salariés, leurs services et leurs fonctions ; leurs données privées et de paiement, à part.
"""

from apps.core.manifest import ESTABLISHMENT, Manifest, Menu, declare

HR = "hr"

MANIFEST = Manifest(
    code=HR,
    name="Ressources humaines",
    version="0.1.0",
    permissions=(
        # Seule, elle ne montre que les services que la personne dirige (portée « équipe », 10.2).
        *declare(HR, ESTABLISHMENT, "employee", "view view_all create edit"),
        *declare(
            HR,
            ESTABLISHMENT,
            "employee",
            "view_private view_bank edit_bank approve_bank",
            ("view_private", "view_bank", "edit_bank", "approve_bank"),
        ),
        *declare(HR, ESTABLISHMENT, "hr_config", "manage"),
    ),
    menus=(
        Menu("menu.hr.directory", "/salaries", "employee.view", 50),
        Menu("menu.hr.config", "/reglages-rh", "hr_config.manage", 63),
    ),
)
