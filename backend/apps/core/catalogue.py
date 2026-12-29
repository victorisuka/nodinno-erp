"""Catalogue des modules, permissions, groupes et rôles modèles (spécifications CORE, 6, 8 et 9).

Le catalogue vit dans le code, comme les manifestes (RG-PER-01) : un client n'en crée pas.
Les modules métier qui n'existent pas encore sont déclarés ici ; un module livré comme
application Django fournit son propre `manifest.py`, lu au démarrage. Les permissions métier
sont les premiers exemples de la section 9.3. Un code publié ne change plus (RG-PER-03).
"""

import importlib
import importlib.util

from django.conf import settings

from .manifest import (
    ESTABLISHMENT,
    ESTABLISHMENT_LEVEL,
    ORGANISATION,
    ORGANISATION_LEVEL,
    OWN,
    PLATFORM_LEVEL,
    Manifest,
    Permission,
    Setting,
    declare,
)

__all__ = ["ESTABLISHMENT", "ORGANISATION", "Permission"]

CORE = "core"
SHARED = "socle"

_CORE = [
    *declare(CORE, ORGANISATION, "organisation", "view edit", sensitive=("edit",)),
    *declare(CORE, ORGANISATION, "legal_entity", "view create edit archive", ("edit", "archive")),
    *declare(CORE, ORGANISATION, "establishment", "create close", ("close",)),
    *declare(CORE, ESTABLISHMENT, "establishment", "view edit suspend", ("suspend",)),
    *declare(CORE, ESTABLISHMENT, "module", "view activate deactivate", ("activate", "deactivate")),
    *declare(
        CORE,
        ESTABLISHMENT,
        "user",
        "view create edit suspend reset_password",
        ("suspend", "reset_password"),
    ),
    *declare(CORE, ORGANISATION, "role", "view create edit archive", ("create", "edit", "archive")),
    *declare(CORE, ESTABLISHMENT, "role", "assign", ("assign",)),
    *declare(CORE, ORGANISATION, "organisation_setting", "view edit", ("edit",)),
    *declare(CORE, ESTABLISHMENT, "setting", "view edit", ("edit",)),
    *declare(CORE, ESTABLISHMENT, "sequence", "view edit", ("edit",)),
    *declare(CORE, ESTABLISHMENT, "audit", "view export", ("export",)),
    *declare(CORE, ORGANISATION, "session", "view revoke", ("revoke",)),
    *declare(CORE, ORGANISATION, "support_access", "grant revoke", ("grant", "revoke")),
]

PLA, ORG, EST = PLATFORM_LEVEL, ORGANISATION_LEVEL, ESTABLISHMENT_LEVEL
# Paramètres du CORE (spécifications 3.9). La plateforme fixe ses valeurs par commande.
_CORE_SETTINGS = [
    Setting(
        "security.password_min_length",
        CORE,
        "settings.passwordMinLength",
        "integer",
        12,
        (PLA, ORG),
        minimum=12,
        maximum=128,
        stricter="higher",
    ),
    Setting(
        "security.max_login_attempts",
        CORE,
        "settings.maxLoginAttempts",
        "integer",
        5,
        (PLA, ORG),
        minimum=3,
        maximum=20,
        stricter="lower",
    ),
    Setting(
        "security.session_timeout_minutes",
        CORE,
        "settings.sessionTimeout",
        "integer",
        60,
        (PLA, ORG, EST),
        minimum=5,
        maximum=1440,
        stricter="lower",
    ),
    Setting(
        "locale.date_format",
        CORE,
        "settings.dateFormat",
        "choice",
        "DD/MM/YYYY",
        (PLA, ORG, EST),
        choices=("DD/MM/YYYY", "MM/DD/YYYY", "YYYY-MM-DD"),
    ),
    Setting(
        "audit.retention_months",
        CORE,
        "settings.auditRetention",
        "integer",
        24,
        (PLA, ORG),
        minimum=12,
        maximum=120,
        stricter="higher",
    ),
    Setting(
        "approval.reminder_hours",
        CORE,
        "settings.approvalReminder",
        "integer",
        24,
        (PLA, ORG, EST),
        minimum=1,
        maximum=720,
    ),
]

# Menus du CORE : des écrans d'organisation, sans contrôle de module.
CORE_MENUS = [
    ("menu.establishments", "/etablissements", "establishment.view", 10),
    ("menu.modules", "/modules", "module.view", 20),
    ("menu.users", "/utilisateurs", "user.view", 30),
    ("menu.roles", "/roles", "role.view", 40),
    ("menu.legalEntities", "/entites", "legal_entity.view", 50),
    ("menu.settings", "/parametres", "organisation_setting.view", 60),
    ("menu.organisation", "/organisation", "organisation.view", 5),
    ("menu.audit", "/journal", "audit.view", 70),
    ("menu.events", "/evenements", "audit.view", 75),
    ("menu.support", "/support", "support_access.grant", 80),
]

E = ESTABLISHMENT
# Modules annoncés avant d'être livrés comme application Django ; aucun aujourd'hui.
_BUILT_IN: list[Manifest] = []


def _app_manifests():
    found = []
    for app in settings.INSTALLED_APPS:
        if app.startswith("apps.") and app != "apps.core":
            if importlib.util.find_spec(f"{app}.manifest"):
                found.append(importlib.import_module(f"{app}.manifest").MANIFEST)
    return found


def _check_graph(modules):
    """Dépendances connues et sans cycle (RG-MOD-08)."""
    for module in modules.values():
        for other in (*module.requires, *module.optional):
            if other not in modules:
                raise RuntimeError(f"{module.code} dépend d'un module inconnu : {other}")
    state = {}

    def visit(code, path):
        if state.get(code) == "fait":
            return
        if state.get(code) == "en_cours":
            raise RuntimeError(f"Cycle de dépendances : {' -> '.join([*path, code])}")
        state[code] = "en_cours"
        for other in modules[code].requires:
            visit(other, [*path, code])
        state[code] = "fait"

    for code in modules:
        visit(code, [])


def _index(permissions, modules):
    """Un doublon, ou une ressource partagée entre modules, bloque le démarrage (RG-PER-02)."""
    by_code, owners = {}, {}
    for permission in permissions:
        resource = permission.code.split(".")[0]
        if permission.code in by_code or owners.setdefault(resource, permission.module) != (
            permission.module
        ):
            raise RuntimeError(f"Permission en doublon : {permission.code}")
        by_code[permission.code] = permission
    for module in modules.values():
        for menu in module.menus:
            if menu.permission == OWN:
                continue
            if by_code.get(menu.permission, Permission("", "", "")).module != module.code:
                raise RuntimeError(f"Menu de {module.code} sur une permission étrangère")
    return by_code


def _keyed(items, kind, modules):
    """Une clé appartient à un seul module déclaré (même règle que les permissions)."""
    result = {}
    for item in items:
        key = getattr(item, "key", None) or item.code
        if key in result or item.module not in (CORE, SHARED, *modules):
            raise RuntimeError(f"{kind} en doublon ou de module inconnu : {key}")
        result[key] = item
    return result


def _build():
    """Le Socle partagé (code « socle ») fournit un manifeste sans être un module du catalogue :
    il s'active avec le premier module qui facture (spécifications CORE, 6.1)."""
    modules, shared = {}, []
    for manifest in [*_BUILT_IN, *_app_manifests()]:
        if manifest.code == SHARED and not shared:
            shared.append(manifest)
            continue
        if manifest.code in modules or manifest.code in (CORE, SHARED):
            raise RuntimeError(f"Module en doublon : {manifest.code}")
        if any(p.module != manifest.code for p in manifest.permissions):
            raise RuntimeError(f"{manifest.code} déclare une permission d'un autre module")
        modules[manifest.code] = manifest
    _check_graph(modules)
    owners = [*modules.values(), *shared]
    for manifest in owners:
        items = (*manifest.permissions, *manifest.settings, *manifest.sequences)
        items += manifest.approvals
        if any(i.module != manifest.code for i in items):
            raise RuntimeError(f"{manifest.code} déclare un élément d'un autre module")
    permissions = [*_CORE, *(p for m in owners for p in m.permissions)]
    settings_ = _keyed(
        [*_CORE_SETTINGS, *(s for m in owners for s in m.settings)], "Paramètre", modules
    )
    sequences = _keyed([s for m in owners for s in m.sequences], "Numérotation", modules)
    by_code = _index(permissions, {**modules, **{m.code: m for m in shared}})
    approvals = _keyed([a for m in owners for a in m.approvals], "Approbation", modules)
    for kind in approvals.values():
        own = [by_code.get(code) for code in (kind.permission, kind.manage)]
        if any(p is None or p.module != kind.module for p in own) or not own[0].accepts_limit:
            raise RuntimeError(f"Approbation {kind.code} : permission absente ou sans plafond")
    return modules, (shared[0] if shared else None), by_code, settings_, sequences, approvals


MODULES, SHARED_MANIFEST, PERMISSIONS, SETTINGS, SEQUENCES, APPROVALS = _build()


def subscriptions(kind: str) -> list:
    """Lecteurs abonnés à un type d'événement, tous modules confondus."""
    owners = [*MODULES.values(), *([SHARED_MANIFEST] if SHARED_MANIFEST else [])]
    return [s for m in owners for s in m.subscriptions if s.event == kind]


# Droits de l'équipe Nodinno, distincts du catalogue client : aucun rôle client ne peut les
# contenir (spécifications 4.4 et table platform_staff_permission).
PLATFORM_PERMISSIONS = {
    "platform_organisation.view": "Voir les organisations",
    "platform_organisation.manage": "Créer, modifier, suspendre ou résilier une organisation",
    "platform_subscription.manage": "Ouvrir ou fermer des modules",
    "platform_support.request": "Demander un accès support",
    "platform_staff.manage": "Gérer le personnel Nodinno",
    "platform_user.disable": "Désactiver une identité",
    "platform_setting.manage": "Régler les valeurs de la plateforme",
    "platform_audit.view": "Consulter l'audit de la plateforme",
}


def is_reading(code: str) -> bool:
    """Consultation et export restent permis en lecture seule (spécifications 6.3)."""
    return code.split(".")[1] in {"view", "export"}


# Lots de permissions d'un même module, non modifiables par un client (RG-GRP-01 à 04).
GROUPS = {
    "reception": {
        "name": "Réception – opérations courantes",
        "module": "pms",
        "permissions": [
            "reservation.create",
            "reservation.edit",
            "stay.check_in",
            "stay.check_out",
        ],
    },
    "parc_chambres": {
        "name": "Parc de chambres",
        "module": "pms",
        "permissions": ["room.create", "room.edit"],
    },
    "caisse": {
        "name": "Caisse",
        "module": "pos",
        "permissions": ["cash_session.open", "cash_session.close"],
    },
}

ADMIN = "administrateur_organisation"

# Cumuls signalés à l'administrateur (RG-ROL-08).
RISKY_PAIRS = [
    ("purchase_order.create", "purchase_order.approve"),
    ("supplier.edit_bank", "supplier.approve_bank"),
    ("employee.edit_bank", "employee.approve_bank"),
    ("payroll_item.create", "payroll_item.approve"),
    ("purchase_order.create", "goods_receipt.create"),
    ("goods_receipt.create", "supplier_invoice.approve"),
]

# Plafond 0 : « A » dans la matrice 9.4, l'accord d'un responsable est requis.
NEEDS_APPROVAL = 0

_DIRECTOR = [
    "management_report.view",
    "budget.edit",
    "budget.approve",
    "fixed_asset.view",
    "establishment.edit",
    "payment.create",
    "payment_method.manage",
    "credit_note.create",
    "payment.reverse",
    "payment.refund",
    "cash.use",
    "cash.validate",
    "gift_card.manage",
    "customer.merge",
    "user.create",
    "user.edit",
    "user.suspend",
    "user.reset_password",
    "role.assign",
    "audit.view",
    "reservation.create",
    "reservation.edit",
    "reservation.delete",
    "room.create",
    "room.edit",
    "room.block",
    "rate.manage",
    "reservation.override",
    "reservation.overbook",
    "reservation.cancel",
    "stay.check_in",
    "stay.check_out",
    "stay.unpaid_departure",
    "folio.view",
    "folio.post",
    "folio.transfer",
    "housekeeping.manage",
    "housekeeping.execute",
    "room_issue.report",
    "room_issue.resolve",
    "closure.run",
    "report.view",
    "agency.manage",
    "credit.override",
    "reminder.send",
    "watchlist.view",
    "watchlist.manage",
    "health_note.view",
    "health_note.manage",
    "lost_item.view",
    "lost_item.report",
    "lost_item.manage",
    "invoice.create",
    "invoice.discount",
    "invoice.cancel",
    "order.create",
    "order.cancel",
    "order.view_all",
    "order.set_price",
    "order.transfer",
    "pos_report.view",
    "bill.create",
    "bill.settle",
    "bill.refund",
    "bill.charge_to_room",
    "bill.charge_to_event",
    "bill.discount",
    "bill.offer",
    "table_reservation.manage",
    "table_reservation.override",
    "sync_conflict.resolve",
    "preparation.execute",
    "menu_item.edit",
    "menu_item.set_availability",
    "recipe.edit",
    "stock_item.edit",
    "warehouse.manage",
    "stock_movement.create",
    "stock_count.validate",
    "stock_report.view",
    "purchase_request.create",
    "purchase_request.cancel",
    "purchase_request.approve",
    "purchase_order.create",
    "purchase_order.edit",
    "purchase_order.cancel",
    "purchase_order.send",
    "purchase_order.close",
    "purchase_order.buy_direct",
    "purchase_report.view",
    ("purchase_order.approve", NEEDS_APPROVAL),
    "goods_receipt.create",
    "goods_receipt.reverse",
    "goods_receipt.exceed",
    "supplier_return.create",
    "supplier_invoice.view",
    ("supplier_invoice.accept_variance", NEEDS_APPROVAL),
    "expense_invoice.approve",
    ("payment_order.approve", NEEDS_APPROVAL),
    "supplier.create",
    "supplier.edit",
    "supplier.block",
    "supplier.archive",
    "supplier.merge",
    "supplier.view_bank",
    "supplier.approve_bank",
    "supplier_price.edit",
    "maintenance_request.create",
    "complaint.create",
    "work_order.create",
    "work_order.plan",
    "work_order.execute",
    "work_order.check",
    "work_order.close",
    "work_order.block_room",
    "equipment.edit",
    "maintenance_contract.edit",
    "maintenance_report.view",
    "event.create",
    "event.edit",
    "event.confirm",
    "event.cancel",
    "event.override",
    "event.bill",
    "event_quote.create",
    "event_quote.send",
    "event_quote.discount",
    "event_quote.view_margin",
    "event_sheet.edit",
    "event_sheet.execute",
    "event_report.view",
    "linen.view",
    "linen.move",
    "linen.count",
    "linen.discard",
    "linen.approve_count",
    "laundry_batch.manage",
    "laundry_batch.bill",
    "laundry_ticket.create",
    "laundry_ticket.hand_over",
    "laundry_ticket.adjust",
    "customer.create",
    "customer.edit",
    "customer.sensitive",
    "customer.merge",
    "customer.anonymise",
    "invoice.issue",
    "employee.view",
    "employee.view_all",
    "employee.approve_bank",
    "employment_contract.view",
    "employment_contract.view_salary",
    "shift.view",
    "shift.publish",
    "shift.override",
    "leave_request.approve",
    "timesheet.validate",
    "payroll_item.approve",
    "training.view",
    "tip_pool.manage",
    "hr_report.view",
    "customer_profile.view_summary",
    "loyalty_account.view",
    "loyalty_account.create",
    "loyalty_account.redeem",
    "loyalty_account.adjust",
    "loyalty_account.approve",
    "loyalty_program.manage",
    "loyalty_value.view",
    "crm_report.view",
    "customer_profile.view",
    "customer_profile.view_amounts",
    "customer_profile.export",
    "customer_preference.edit",
    "customer_note.create",
    "customer_note.view_restricted",
    "customer_note.hide",
    "complaint.handle",
    "complaint.close",
    "complaint.direct",
    "complaint_gesture.approve",
    "campaign.approve",
    "guest_review.view",
    "contact_consent.view",
    "contact_consent.create",
]

_ACCOUNTANT = [
    # La comptabilité : saisir ; un chef comptable valide.
    "journal_entry.create",
    "journal_entry.edit",
    "posting_rule.edit",
    "source_document.replay",
    "third_party.view",
    "third_party.manage",
    "third_party.match",
    "third_party.unmatch",
    "accounting_report.view",
    "expense_invoice.create",
    "payment_order.create",
    "payment_order.execute",
    "bank_statement.manage",
    "analytic_entry.manage",
    "management_report.view",
    "fixed_asset.edit",
    "budget.view",
    "cash_forecast.edit",
    "audit.view",
    "report.view",
    "pos_report.view",
    "stock_report.view",
    "loyalty_value.view",
    # Pour associer un article à son fournisseur.
    "stock_item.view",
    "supplier.create",
    "supplier.edit",
    "supplier.block",
    "supplier.archive",
    "supplier.merge",
    "supplier.view_bank",
    "supplier.edit_bank",
    "supplier_price.edit",
    "supplier_invoice.create",
    "supplier_invoice.approve",
    "purchase_order.view",
    "purchase_report.view",
    "goods_receipt.view",
    "supplier_return.view",
    "agency.manage",
    "reminder.send",
    "invoice.create",
    "invoice.cancel",
    "customer.view",
    "tax.manage",
    "currency.manage",
    "invoice.issue",
    "invoice.backdate",
    "event.bill",
    "payment.view",
    "payment_method.manage",
    "credit_note.create",
    "payment.reverse",
    "payment.refund",
    "cash.validate",
    "payment.reconcile",
    # Le dossier, les clôtures et la publication des règles restent au chef comptable.
    "account.create",
    "account.edit",
    "account.archive",
    "period.view",
]

# Version 2 : clients du Socle ; 3 : taxes et devises ; 4 : émission des factures ;
# 5 : encaissements ; 6 : avoirs, contrepassations, remboursements ;
# 7 : caisses et bons cadeaux ; 8 : rapprochement et fusion de clients (Socle, 13.1) ;
# 9 : parc du PMS (mise hors service, consultation des chambres) ; 10 : tarifs du PMS ;
# 11 : réservations (dérogation et sur-réservation pour le Directeur) ; 12 : arrivée et départ ;
# 13 : folio et départ non soldé ; 14 : ménage (Gouvernante, Femme de chambre) ;
# 15 : clôture de journée et rapports ; 16 : agences et plafond de crédit ;
# 17 : vigilance et objets trouvés ; 18 : relances ;
# 19 : consignes de santé (Directeur, Réceptionniste) ; 20 : carte du point de vente ;
# 21 : commandes (Chef de salle) ; 22 : préparation (Cuisine) ; 23 : additions (Caissier) ;
# 24 : fin de service (transfert de commandes, rapports de vente) ;
# 25 : chambre du client ; 26 : remises et offerts ; 27 : réservations de tables ;
# 28 : conflits de synchronisation (Directeur, Chef de salle) ;
# 29 : stock (Directeur, Magasinier) et recettes (Directeur) ;
# 30 : validation des inventaires (Directeur) ;
# 31 : rapports de stock (Directeur, Magasinier, Comptable) ;
# 32 : fournisseurs et prix convenus (Directeur, Comptable, Magasinier), rôle Acheteur ;
# 33 : commandes d'achat (Directeur, Acheteur, Magasinier ; lecture pour le Comptable) ;
# 34 : réceptions (Directeur, Magasinier ; lecture pour l'Acheteur et le Comptable) ;
# 35 : achat direct (Directeur, Acheteur) ; 36 : rapports d'achat (Directeur, Comptable) ;
# 37 : demandes d'achat (services, Magasinier, Acheteur ; validation par le Directeur) ;
# 38 : factures fournisseurs (Comptable ; écarts acceptés par le Directeur, dans son plafond) ;
# 39 : retours fournisseurs (Directeur, Magasinier ; lecture pour l'Acheteur et le Comptable) ;
# 40 : plan de comptes (Comptable), rôles Chef comptable et Expert-comptable externe ;
# 41 : écritures, tiers et états comptables (Comptable ; validation, correction et export par le
# Chef comptable ; lecture et export pour l'Expert-comptable externe) ;
# 44 : factures de frais et règlements (Comptable ; accord et approbation par le Directeur et le
# Chef comptable, dans leur plafond) ;
# 45 : clôture informatique (Chef comptable) ;
# 46 : relevés de banque (Comptable) et déclarations de taxe (Chef comptable) ;
# 47 : résultat de l'hôtel (Directeur, Comptable, Expert-comptable externe) et analytique
# (Comptable).
# 49 : immobilisations et prévision de trésorerie (Comptable), budgets (Directeur, Chef comptable),
# sorties et consolidation (Chef comptable) ; lecture pour l'Expert-comptable externe.
# 50 : maintenance. Le Technicien termine ses ordres sans les clôturer, le Responsable technique
# (nouveau) planifie, contrôle et clôture, les autres employés signalent une panne.
# 51 : blocage d'une chambre par un ordre de travail (Directeur, Responsable technique).
# 52 : plans d'entretien (Responsable technique), contrats et contrôles obligatoires (Directeur,
# Responsable technique).
# 53 : coûts et indicateurs de la maintenance (Directeur, Responsable technique).
# 56 : confirmation, annulation et facture des événements (Directeur, Commercial), compte
# d'un événement (Comptable), acomptes encaissés par le commercial.
# 57 : fiche d'exécution lue par les équipes, préparée par le Commercial, conduite par le nouveau
# Responsable de banquet.
# 58 : additions au compte d'un événement (Directeur, équipe de salle) et rapports des événements
# (Directeur).
# 59 : linge de l'hôtel. Le Linger (nouveau) déplace et compte ; la Gouvernante et le Directeur
# approuvent aussi les sorties et les écarts.
# 60 : lots de lavage (Linger, Gouvernante, Directeur) ; facture du prestataire rapprochée par la
# Gouvernante et le Directeur.
# 61 : linge des clients. Le Linger et le Réceptionniste reçoivent et rendent ; la Gouvernante et le
# Directeur corrigent un ticket et accordent une réduction.
# 62 : ressources humaines. Le Responsable RH (nouveau) tient les dossiers ; le Chef de service
# (nouveau) voit son équipe ; le Directeur voit l'annuaire et approuve un compte de paiement.
# 63 : contrats. Le Responsable RH les prépare, les signe et les termine ; le Directeur les lit.
# 64 : planning (Responsable RH, Chef de service, Directeur).
# 65 : absences (les mêmes) ; compteurs de congé (Responsable RH).
# 66 : feuilles de temps (les mêmes) ; corriger un pointage (Responsable RH, Chef de service).
# 67 : paie. Le Responsable RH saisit primes et retenues, clôture et exporte ; le Directeur accorde.
# 68 : formations et matériel. Le Responsable RH les tient ; un Chef de service lit les certificats
# de son équipe et remet le matériel.
# 69 : pourboires et rapports RH (Responsable RH, Directeur).
# 70 : relation client. Le Réceptionniste et le Chef de salle recueillent les accords de contact ;
# le Responsable relation client (nouveau) règle les textes, le Chargé de marketing (nouveau) lit.
# 73 : réclamations. Tout employé en ouvre une ; le Responsable relation client les traite ;
# le Directeur répond aux dossiers réservés, reçoit les escalades et accorde les gestes.
# 74 : segments. Le Chargé de marketing et le Responsable relation client les construisent ;
# exporter une liste reste à donner à une personne désignée.
# 75 : campagnes. Le Chargé de marketing les prépare avec leurs modèles ; le Directeur les
# approuve ; le Responsable relation client lit et règle.
# 77 : fidélité. La réception et le chef de salle inscrivent un membre et lisent son compte ;
# le Responsable relation client ajuste ; le Directeur approuve et règle le programme.
# 78 : la réception, le chef de salle et le Directeur font utiliser les points ; le Directeur lit
# les rapports clients et, avec le Comptable, la valeur des points non utilisés.
TEMPLATE_VERSION = 78

# Rôles modèles d'une personne extérieure : leur affectation porte une date de fin.
TIME_LIMITED = {"expert_comptable"}

# code : (nom, permissions). L'Administrateur reçoit tout le catalogue et reste verrouillé.
TEMPLATES = {
    ADMIN: ("Administrateur Organisation", []),
    "directeur": ("Directeur", _DIRECTOR),
    "receptionniste": (
        "Réceptionniste",
        [
            "reservation.create",
            "laundry_ticket.create",
            "laundry_ticket.hand_over",
            "reservation.edit",
            "reservation.cancel",
            "stay.check_in",
            "stay.check_out",
            "folio.view",
            "folio.post",
            "folio.transfer",
            "room_issue.report",
            "lost_item.view",
            "lost_item.report",
            "lost_item.manage",
            "room.view",
            "invoice.create",
            ("invoice.discount", NEEDS_APPROVAL),
            "invoice.issue",
            "payment.create",
            "cash.use",
            "gift_card.manage",
            "maintenance_request.create",
            "complaint.create",
            "customer.create",
            "customer.edit",
            "customer.sensitive",
            "health_note.view",
            "health_note.manage",
            "customer_profile.view_summary",
            "loyalty_account.view",
            "loyalty_account.create",
            "loyalty_account.redeem",
            "customer_preference.edit",
            "customer_note.create",
            "contact_consent.create",
            # Prend aussi les réservations du restaurant.
            "table_reservation.manage",
            "event_sheet.view",
        ],
    ),
    "comptable": ("Comptable", [*_ACCOUNTANT, "complaint.create"]),
    "chef_comptable": (
        "Chef comptable",
        [
            *_ACCOUNTANT,
            "complaint.create",
            "ledger.manage",
            "journal.manage",
            "period.close",
            "period.reopen",
            "period.seal",
            "fiscal_year.close",
            "fixed_asset.dispose",
            "budget.edit",
            "budget.approve",
            "consolidation.view",
            "consolidation.manage",
            "journal_entry.validate",
            "journal_entry.correct",
            "posting_rule.publish",
            "tax_return.manage",
            "source_document.discard",
            "accounting_report.export",
            # Zéro : chaque organisation fixe son plafond sur le rôle.
            ("payment_order.approve", NEEDS_APPROVAL),
        ],
    ),
    # Lecture seule, et toujours avec une date de fin (TIME_LIMITED).
    "expert_comptable": (
        "Expert-comptable externe",
        [
            "account.view",
            "period.view",
            "journal_entry.view",
            "posting_rule.view",
            "third_party.view",
            "accounting_report.view",
            "accounting_report.export",
            "management_report.view",
            "fixed_asset.view",
            "budget.view",
            "cash_forecast.view",
            "consolidation.view",
        ],
    ),
    "magasinier": (
        "Magasinier",
        [
            "stock_item.edit",
            "warehouse.manage",
            "stock_movement.create",
            "stock_report.view",
            "purchase_request.create",
            "purchase_request.cancel",
            "purchase_order.create",
            "purchase_order.edit",
            "purchase_order.cancel",
            "goods_receipt.create",
            "supplier_return.create",
            "supplier.view",
            "supplier_price.view",
            "maintenance_request.create",
            "complaint.create",
        ],
    ),
    "acheteur": (
        "Acheteur",
        [
            "complaint.create",
            "stock_item.view",
            "purchase_request.create",
            "purchase_request.cancel",
            "purchase_order.create",
            "purchase_order.edit",
            "purchase_order.cancel",
            "purchase_order.send",
            "purchase_order.close",
            "purchase_order.buy_direct",
            "goods_receipt.view",
            "supplier_return.view",
            "supplier.create",
            "supplier.edit",
            "supplier_price.edit",
        ],
    ),
    "serveur": (
        "Serveur",
        [
            "order.create",
            "menu_item.view",
            "order.transfer",
            ("order.cancel", NEEDS_APPROVAL),
            "bill.create",
            "bill.charge_to_room",
            "bill.charge_to_event",
            "payment.create",
            "cash.use",
            "maintenance_request.create",
            "complaint.create",
            "customer.create",
            "event_sheet.view",
        ],
    ),
    "chef_de_salle": (
        "Chef de salle",
        [
            "order.create",
            "order.cancel",
            "order.view_all",
            "order.set_price",
            "order.transfer",
            "pos_report.view",
            "bill.create",
            "bill.charge_to_room",
            "bill.charge_to_event",
            "bill.settle",
            # Zéro : chaque organisation fixe son plafond sur le rôle (14.2 du POS).
            ("bill.discount", NEEDS_APPROVAL),
            "bill.offer",
            "table_reservation.manage",
            "table_reservation.override",
            "sync_conflict.resolve",
            "menu_item.view",
            "menu_item.set_availability",
            "payment.create",
            "cash.use",
            "purchase_request.create",
            "purchase_request.cancel",
            "maintenance_request.create",
            "complaint.create",
            "customer.create",
            "customer_profile.view_summary",
            "loyalty_account.view",
            "loyalty_account.create",
            "loyalty_account.redeem",
            "customer_preference.edit",
            "customer_note.create",
            "contact_consent.create",
            "event_sheet.view",
        ],
    ),
    # Vend au comptoir et encaisse les commandes de la salle.
    "caissier": (
        "Caissier",
        [
            "order.create",
            "order.view_all",
            ("order.cancel", NEEDS_APPROVAL),
            "order.transfer",
            "bill.create",
            "bill.charge_to_room",
            "bill.charge_to_event",
            "bill.settle",
            "menu_item.view",
            "payment.create",
            "cash.use",
            "customer.create",
            "maintenance_request.create",
            "complaint.create",
        ],
    ),
    # Ni commande ni prix : ce qui est à préparer, et ce qui manque.
    "cuisine": (
        "Cuisine",
        [
            "preparation.execute",
            "menu_item.view",
            "menu_item.set_availability",
            "purchase_request.create",
            "maintenance_request.create",
            "complaint.create",
            "event_sheet.view",
        ],
    ),
    "technicien": (
        "Technicien",
        [
            "maintenance_request.create",
            "complaint.create",
            # Il termine son ordre ; un autre le contrôle et le clôture.
            "work_order.view",
            "work_order.execute",
            "equipment.view",
            "room_issue.resolve",
            "purchase_request.create",
            "purchase_request.cancel",
            "event_sheet.view",
        ],
    ),
    "responsable_technique": (
        "Responsable technique",
        [
            "maintenance_request.create",
            "complaint.create",
            "work_order.create",
            "work_order.plan",
            "work_order.execute",
            "work_order.check",
            "work_order.close",
            "work_order.block_room",
            "equipment.edit",
            "maintenance_plan.manage",
            "maintenance_contract.edit",
            "maintenance_report.view",
            "maintenance_config.manage",
            "room_issue.resolve",
            "purchase_request.create",
            "purchase_request.cancel",
            "event_sheet.view",
        ],
    ),
    # Encaisse les acomptes hors espèces : une caisse a son propre droit.
    "commercial_evenementiel": (
        "Commercial événementiel",
        [
            "complaint.create",
            "event.create",
            "event.edit",
            "event.confirm",
            "event.cancel",
            "event.bill",
            "event_quote.create",
            "event_quote.send",
            "event_sheet.edit",
            "invoice.view",
            "payment.create",
            "customer.create",
            "customer.edit",
            "customer_profile.view_summary",
        ],
    ),
    # Prépare la fiche, conduit le jour J, compte le réel ; ni prix ni facture.
    "responsable_banquet": (
        "Responsable de banquet",
        [
            "event_sheet.edit",
            "event_sheet.execute",
            "maintenance_request.create",
            "complaint.create",
        ],
    ),
    "gouvernante": (
        "Gouvernante",
        [
            "complaint.create",
            "housekeeping.manage",
            "housekeeping.execute",
            "room_issue.report",
            "room_issue.resolve",
            "purchase_request.create",
            "purchase_request.cancel",
            "lost_item.view",
            "lost_item.report",
            "lost_item.manage",
            "room.view",
            "room.block",
            "event_sheet.view",
            "linen.view",
            "linen.move",
            "linen.count",
            "linen.discard",
            "linen.approve_count",
            "laundry_batch.manage",
            "laundry_batch.bill",
            "laundry_ticket.create",
            "laundry_ticket.hand_over",
            "laundry_ticket.adjust",
        ],
    ),
    # Tient le linge ; une sortie importante ou un écart se fait approuver.
    "linger": (
        "Linger",
        [
            "linen.view",
            "linen.move",
            "linen.count",
            "laundry_batch.manage",
            "laundry_ticket.create",
            "laundry_ticket.hand_over",
            "maintenance_request.create",
            "complaint.create",
            "purchase_request.create",
            "purchase_request.cancel",
        ],
    ),
    # Tient les dossiers. Un compte de paiement qu'il propose est approuvé par une autre personne ;
    # le lire en clair revient à une personne désignée, donc à aucun rôle modèle.
    "responsable_rh": (
        "Responsable RH",
        [
            "complaint.create",
            "employee.view",
            "employee.view_all",
            "employee.create",
            "employee.edit",
            "employee.view_private",
            "employee.edit_bank",
            "employment_contract.view",
            "employment_contract.create",
            "employment_contract.sign",
            "employment_contract.terminate",
            "employment_contract.view_salary",
            "shift.view",
            "shift.plan",
            "shift.publish",
            "shift.override",
            "leave_request.approve",
            "leave_balance.adjust",
            "time_entry.create_manual",
            "timesheet.validate",
            "payroll_item.create",
            "payroll_period.close",
            "payroll_period.export",
            "training.view",
            "training.manage",
            "issued_item.manage",
            "tip_pool.manage",
            "hr_report.view",
            "hr_config.manage",
        ],
    ),
    # Sans « view_all », il ne voit que les services qu'il dirige.
    "chef_de_service": (
        "Chef de service",
        [
            "complaint.create",
            "employee.view",
            "shift.view",
            "shift.plan",
            "shift.publish",
            "shift.override",
            "leave_request.approve",
            "time_entry.create_manual",
            "timesheet.validate",
            "training.view",
            "issued_item.manage",
        ],
    ),
    # Dans un petit hôtel, le directeur porte les deux rôles suivants (CRM, 2.2).
    "responsable_relation_client": (
        "Responsable relation client",
        [
            "customer.create",
            "customer.edit",
            "customer_profile.view_summary",
            "loyalty_account.view",
            "loyalty_account.create",
            "loyalty_account.adjust",
            "customer_profile.view",
            "customer_profile.view_amounts",
            "customer_profile.export",
            "customer_preference.edit",
            "customer_note.create",
            "customer_note.view_restricted",
            "customer_note.hide",
            "complaint.create",
            "complaint.handle",
            "complaint.close",
            "contact_consent.view",
            "contact_consent.create",
            "segment.create",
            "campaign.view",
            "guest_review.view",
            "guest_review.manage",
            "crm_config.manage",
        ],
    ),
    "charge_marketing": (
        "Chargé de marketing",
        [
            "complaint.create",
            "customer.view",
            "customer_profile.view_summary",
            "loyalty_account.view",
            "customer_profile.view",
            "contact_consent.view",
            "segment.create",
            "campaign.create",
            "campaign_template.manage",
            "guest_review.view",
        ],
    ),
    # Ni folio ni identité du client (RG-HSK-04).
    "femme_de_chambre": (
        "Femme de chambre",
        ["housekeeping.execute", "lost_item.report", "room_issue.report", "complaint.create"],
    ),
}


def with_implied_views(grants: dict) -> dict:
    """create, edit, cancel et approve exigent aussi view (RG-PER-05)."""
    result = dict(grants)
    for code in grants:
        resource, action = code.split(".")
        view = f"{resource}.view"
        if action in {"create", "edit", "cancel", "approve"} and view in PERMISSIONS:
            result.setdefault(view, None)
    return result
