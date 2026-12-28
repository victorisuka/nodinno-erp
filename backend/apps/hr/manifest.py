"""Manifeste des ressources humaines (spécifications RH, section 10).

Les salariés, leurs services, leurs fonctions et leurs contrats ; données privées, de paiement et
salaires à part.
"""

from apps.core.manifest import (
    ESTABLISHMENT,
    ESTABLISHMENT_LEVEL,
    ORGANISATION_LEVEL,
    OWN,
    Manifest,
    Menu,
    Setting,
    declare,
)

HR = "hr"
LEVELS = (ORGANISATION_LEVEL, ESTABLISHMENT_LEVEL)


def _days(key, label, default):
    return Setting(key, HR, label, "integer", default, LEVELS, minimum=1, maximum=365)


def blockers(establishment_id):
    """Une période de paie en contrôle ou un départ en cours empêche la désactivation (9.3)."""
    from .services import departures, payroll

    return payroll.pending(establishment_id) + departures.pending(establishment_id)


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
        # Planning ; sans « view_all », un chef ne planifie que ses services (RG-PLN-05).
        *declare(HR, ESTABLISHMENT, "shift", "view plan publish override"),
        # Sans « view_all », un chef répond pour ses services ; au-delà d'un seuil, second accord.
        *declare(HR, ESTABLISHMENT, "leave_request", "approve"),
        *declare(HR, ESTABLISHMENT, "leave_balance", "adjust"),
        # Pointage : corriger une heure, puis valider une journée ; jamais les siennes.
        *declare(HR, ESTABLISHMENT, "time_entry", "create_manual"),
        *declare(HR, ESTABLISHMENT, "timesheet", "validate"),
        # Primes et retenues : saisir et accorder sont deux personnes (RG-EVP-05).
        *declare(HR, ESTABLISHMENT, "payroll_item", "view create approve"),
        *declare(HR, ESTABLISHMENT, "payroll_period", "close export", ("export",)),
        # Certificats de la personne : un chef les lit dans ses services, le service RH les tient.
        *declare(HR, ESTABLISHMENT, "training", "view manage"),
        *declare(HR, ESTABLISHMENT, "issued_item", "manage"),
        # Pourboires : règle, calcul et confirmation ; jamais une répartition où l'on a une part.
        *declare(HR, ESTABLISHMENT, "tip_pool", "manage"),
        *declare(HR, ESTABLISHMENT, "hr_report", "view"),
        *declare(HR, ESTABLISHMENT, "hr_config", "manage"),
    ),
    menus=(
        # Sans permission : chaque salarié qui a un compte (10.1).
        Menu("menu.hr.own", "/mon-espace", OWN, 48),
        Menu("menu.hr.planning", "/planning-equipe", "shift.view", 49),
        Menu("menu.hr.attendance", "/presences", "timesheet.validate", 49),
        Menu("menu.hr.timesheets", "/feuilles-de-temps", "timesheet.validate", 49),
        Menu("menu.hr.leaves", "/absences", "leave_request.approve", 49),
        Menu("menu.hr.balances", "/compteurs-conges", "leave_balance.adjust", 50),
        Menu("menu.hr.payItems", "/primes-retenues", "payroll_item.view", 50),
        Menu("menu.hr.tips", "/pourboires", "tip_pool.manage", 50),
        Menu("menu.hr.payroll", "/periode-paie", "payroll_period.close", 50),
        Menu("menu.hr.directory", "/salaries", "employee.view", 50),
        Menu("menu.hr.journeys", "/arrivees-departs", "employee.view", 50),
        Menu("menu.hr.trainings", "/formations", "training.view", 51),
        Menu("menu.hr.deadlines", "/echeances-rh", "employment_contract.view", 51),
        Menu("menu.hr.reports", "/rapports-rh", "hr_report.view", 51),
        Menu("menu.hr.patterns", "/horaires-types", "shift.plan", 62),
        Menu("menu.hr.config", "/reglages-rh", "hr_config.manage", 63),
    ),
    settings=(
        # Alertes avant une fin d'essai, un terme, un permis ou une pièce qui expire (14.4).
        _days("hr.alert_first_days", "settings.hrAlertFirst", 60),
        _days("hr.alert_second_days", "settings.hrAlertSecond", 30),
        _days("hr.alert_last_days", "settings.hrAlertLast", 7),
        # En dessous, la personne confirme qu'elle a vu le changement de son planning (4.4).
        Setting(
            "hr.late_change_hours",
            HR,
            "settings.hrLateChange",
            "integer",
            48,
            LEVELS,
            minimum=0,
            maximum=720,
        ),
        # Au-delà, une seconde personne donne aussi son accord (14.4).
        Setting(
            "hr.leave_second_days",
            HR,
            "settings.hrLeaveSecond",
            "integer",
            5,
            LEVELS,
            minimum=0,
            maximum=365,
        ),
        # Jours pris avant d'être acquis (RG-CGE-03) ; 0 : interdit.
        Setting(
            "hr.leave_advance_days",
            HR,
            "settings.hrLeaveAdvance",
            "integer",
            0,
            LEVELS,
            minimum=0,
            maximum=60,
        ),
        # En dessous, ni retard ni dépassement signalé (5.2).
        Setting(
            "hr.late_tolerance_minutes",
            HR,
            "settings.hrLateTolerance",
            "integer",
            5,
            LEVELS,
            minimum=0,
            maximum=60,
        ),
        # La tablette montre la photo du dossier après le code (5.1).
        Setting("hr.clock_photo", HR, "settings.hrClockPhoto", "boolean", False, LEVELS),
        # Un fichier de paie ne reste pas indéfiniment : l'export se refait (10.3).
        Setting(
            "hr.payroll_file_days",
            HR,
            "settings.hrPayrollFile",
            "integer",
            30,
            (ORGANISATION_LEVEL,),
            minimum=1,
            maximum=365,
        ),
    ),
    blockers=blockers,
)
