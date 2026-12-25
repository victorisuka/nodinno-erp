"""Manifeste de la maintenance (spécifications Maintenance, Blanchisserie et Événements, 3 à 5).

`work_order.view`, `create` et `close` étaient publiés avant le module et le restent (RG-PER-03).
"""

from apps.core.manifest import (
    ESTABLISHMENT,
    ESTABLISHMENT_LEVEL,
    EVENTS,
    HOTEL,
    ORGANISATION_LEVEL,
    PLATFORM_LEVEL,
    Manifest,
    Menu,
    SequenceType,
    Setting,
    Subscription,
    declare,
)

MAINTENANCE = "maintenance"
LEVELS = (PLATFORM_LEVEL, ORGANISATION_LEVEL, ESTABLISHMENT_LEVEL)


def initialise(establishment_id):
    from .services import lists, locations

    lists.defaults(establishment_id)
    locations.follow_rooms(establishment_id)


def discard(establishment_id):
    from .services import lists

    lists.discard(establishment_id)


def blockers(establishment_id):
    """Un ordre, une demande ou une chambre bloquée empêchent la désactivation (11.3)."""
    from .services import orders, requests, room_blocks

    return [
        *orders.pending(establishment_id),
        *requests.pending(establishment_id),
        *room_blocks.pending(establishment_id),
    ]


def _delay(key, label, default, maximum):
    return Setting(key, MAINTENANCE, label, "integer", default, LEVELS, minimum=1, maximum=maximum)


MANIFEST = Manifest(
    code=MAINTENANCE,
    name="Maintenance",
    version="0.1.0",
    optional=("pms", "inventory", "purchasing", "accounting"),
    suggested_for=(HOTEL, EVENTS),
    permissions=(
        *declare(MAINTENANCE, ESTABLISHMENT, "maintenance_request", "view create"),
        # `create` crée un ordre ; signaler une panne relève de `maintenance_request.create`.
        *declare(MAINTENANCE, ESTABLISHMENT, "work_order", "view create plan execute check close"),
        # Retire une chambre de la vente, par l'hébergement (4.6).
        *declare(MAINTENANCE, ESTABLISHMENT, "work_order", "block_room", ("block_room",)),
        *declare(MAINTENANCE, ESTABLISHMENT, "equipment", "view edit"),
        *declare(MAINTENANCE, ESTABLISHMENT, "maintenance_plan", "manage"),
        *declare(MAINTENANCE, ESTABLISHMENT, "maintenance_contract", "view edit"),
        *declare(MAINTENANCE, ESTABLISHMENT, "maintenance_report", "view"),
        *declare(MAINTENANCE, ESTABLISHMENT, "maintenance_config", "manage"),
    ),
    menus=(
        Menu("menu.maintenance.board", "/tableau-technique", "work_order.view", 30),
        Menu("menu.maintenance.report", "/signaler-une-panne", "maintenance_request.create", 31),
        Menu("menu.maintenance.mine", "/mes-ordres", "work_order.execute", 29),
        Menu("menu.maintenance.requests", "/demandes-intervention", "maintenance_request.view", 32),
        Menu("menu.maintenance.orders", "/ordres-de-travail", "work_order.view", 33),
        Menu("menu.maintenance.planning", "/planning-technique", "work_order.plan", 34),
        Menu("menu.maintenance.equipment", "/equipements", "equipment.view", 35),
        Menu("menu.maintenance.plans", "/plans-entretien", "maintenance_plan.manage", 36),
        Menu("menu.maintenance.contracts", "/controles", "maintenance_contract.view", 37),
        Menu("menu.maintenance.reports", "/couts-maintenance", "maintenance_report.view", 38),
        Menu("menu.maintenance.config", "/reglages-maintenance", "maintenance_config.manage", 60),
    ),
    settings=(
        # Délai de prise en charge par priorité (4.3) ; une priorité basse se planifie.
        _delay("maintenance.urgent_minutes", "settings.maintenanceUrgentMinutes", 30, 1440),
        _delay("maintenance.high_hours", "settings.maintenanceHighHours", 4, 168),
        _delay("maintenance.normal_days", "settings.maintenanceNormalDays", 2, 60),
        # Avance de création des ordres du préventif et des contrôles (5.1).
        _delay("maintenance.plan_lead_days", "settings.maintenancePlanLeadDays", 14, 90),
        # Alertes avant la fin d'un contrat, d'une garantie, ou avant un contrôle (3.3).
        _delay("maintenance.alert_first_days", "settings.maintenanceAlertFirst", 60, 365),
        _delay("maintenance.alert_second_days", "settings.maintenanceAlertSecond", 30, 365),
        _delay("maintenance.alert_last_days", "settings.maintenanceAlertLast", 7, 365),
        # Heure de travail d'un technicien, dans la devise de l'établissement. Vide : le temps passé
        # reste sans prix (décision N8). Copié sur l'ordre à sa clôture (RG-MPR-04).
        Setting(
            "maintenance.hourly_rate",
            MAINTENANCE,
            "settings.maintenanceHourlyRate",
            "decimal",
            "",
            (ESTABLISHMENT_LEVEL,),
            minimum=0,
            maximum=1_000_000,
        ),
        # Un ordre urgent ou bloquant se contrôle toujours, quel que soit ce choix (4.5).
        Setting(
            "maintenance.check_before_close",
            MAINTENANCE,
            "settings.maintenanceCheck",
            "boolean",
            False,
            LEVELS,
        ),
        # RG-ODT-05 : l'exécutant contrôle son propre travail ; le cas est tracé.
        Setting(
            "maintenance.self_check",
            MAINTENANCE,
            "settings.maintenanceSelfCheck",
            "boolean",
            False,
            LEVELS,
        ),
    ),
    sequences=(
        SequenceType(
            "maintenance_request",
            MAINTENANCE,
            "sequences.maintenanceRequest",
            "DI-{ETB}-{YYYY}-{N}",
            6,
        ),
        SequenceType("work_order", MAINTENANCE, "sequences.workOrder", "OT-{ETB}-{YYYY}-{N}", 6),
        SequenceType(
            "equipment", MAINTENANCE, "sequences.equipment", "EQ-{ETB}-{N}", 5, yearly=False
        ),
    ),
    subscriptions=(
        # La pièce demandée est arrivée (14.4).
        Subscription(
            "purchasing.goods_received",
            "maintenance.parts",
            "apps.maintenance.services.parts:on_goods",
        ),
        Subscription(
            "room.saved", "maintenance.locations", "apps.maintenance.services.locations:on_room"
        ),
        # Le ménage signale une panne : elle devient une demande (14.4).
        Subscription(
            "room.issue_reported", "maintenance.issues", "apps.maintenance.services.issues:on_issue"
        ),
    ),
    initialise=initialise,
    discard=discard,
    blockers=blockers,
)
