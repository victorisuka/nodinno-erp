"""Manifeste des ressources humaines (spécifications RH, section 10).

Les salariés, leurs services, leurs fonctions et leurs contrats ; données privées, de paiement et
salaires à part.
"""

from apps.core.manifest import (
    ESTABLISHMENT,
    ESTABLISHMENT_LEVEL,
    ORGANISATION_LEVEL,
    Manifest,
    Menu,
    Setting,
    declare,
)

HR = "hr"
LEVELS = (ORGANISATION_LEVEL, ESTABLISHMENT_LEVEL)


def _days(key, label, default):
    return Setting(key, HR, label, "integer", default, LEVELS, minimum=1, maximum=365)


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
        *declare(
            HR,
            ESTABLISHMENT,
            "employment_contract",
            "view create sign terminate view_salary",
            ("view_salary",),
        ),
        *declare(HR, ESTABLISHMENT, "hr_config", "manage"),
    ),
    menus=(
        Menu("menu.hr.directory", "/salaries", "employee.view", 50),
        Menu("menu.hr.deadlines", "/echeances-rh", "employment_contract.view", 51),
        Menu("menu.hr.config", "/reglages-rh", "hr_config.manage", 63),
    ),
    settings=(
        # Alertes avant une fin d'essai, un terme, un permis ou une pièce qui expire (14.4).
        _days("hr.alert_first_days", "settings.hrAlertFirst", 60),
        _days("hr.alert_second_days", "settings.hrAlertSecond", 30),
        _days("hr.alert_last_days", "settings.hrAlertLast", 7),
    ),
)
