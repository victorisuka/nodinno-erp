import type { IconName } from '@/components/Icon'
import type { MenuGroup } from '@/features/admin/api'

/** Rubriques, dans l'ordre du menu. Une rubrique absente d'ici ne s'afficherait pas : le type l'interdit. */
const SECTIONS = ['reception', 'floors', 'steering', 'service', 'events', 'store', 'buying', 'upkeep', 'linen', 'staff', 'customers', 'billing', 'money', 'setup'] as const
type Section = (typeof SECTIONS)[number]

/**
 * Habillage du menu : une icône et une rubrique par écran. Les droits et la liste des écrans
 * viennent toujours du serveur ; un écran absent d'ici s'affiche quand même, sans rubrique.
 */
const LOOK: Record<string, [IconName, Section?]> = {
  '/aujourdhui': ['today', 'reception'],
  '/planning': ['calendar', 'reception'],
  '/reservations': ['key', 'reception'],
  '/disponibilite': ['search', 'reception'],
  '/groupes': ['group', 'reception'],
  '/liste-attente': ['hourglass', 'reception'],
  '/prix': ['tag', 'reception'],
  '/vigilance': ['shield', 'reception'],
  '/menage': ['sparkle', 'floors'],
  '/mes-taches': ['checklist', 'floors'],
  '/signalements': ['wrench', 'floors'],
  '/objets-trouves': ['box', 'floors'],
  '/cloture': ['moon', 'steering'],
  '/rapports': ['chart', 'steering'],
  '/agences': ['briefcase', 'steering'],
  '/chambres': ['bed', 'setup'],
  '/types-chambres': ['grid', 'setup'],
  '/tarifs': ['percent', 'setup'],
  '/salle': ['grid', 'service'],
  '/a-emporter': ['box', 'service'],
  '/reservations-tables': ['calendar', 'service'],
  '/additions': ['document', 'service'],
  '/rapports-de-vente': ['chart', 'service'],
  '/preparation': ['checklist', 'service'],
  '/carte': ['invoice', 'service'],
  '/articles-epuises': ['hourglass', 'service'],
  '/points-de-vente': ['building', 'setup'],
  '/terminaux': ['register', 'setup'],
  '/cet-appareil': ['link', 'setup'],
  '/synchronisation': ['link', 'service'],
  '/codes-pin': ['key', 'setup'],
  '/recettes': ['percent', 'service'],
  '/stock': ['box', 'store'],
  '/mouvements-stock': ['history', 'store'],
  '/inventaires': ['checklist', 'store'],
  '/peremptions': ['hourglass', 'store'],
  '/rapports-de-stock': ['chart', 'store'],
  '/depots': ['building', 'setup'],
  '/suivi-achats': ['calendar', 'buying'],
  '/demandes-achat': ['checklist', 'buying'],
  '/commandes-achat': ['invoice', 'buying'],
  '/receptions': ['box', 'buying'],
  '/factures-fournisseurs': ['invoice', 'buying'],
  '/retours-fournisseurs': ['box', 'buying'],
  '/fournisseurs': ['briefcase', 'buying'],
  '/prix-fournisseurs': ['tag', 'buying'],
  '/a-approuver': ['check', 'buying'],
  '/rapports-achats': ['chart', 'buying'],
  '/banquets': ['calendar', 'events'],
  '/banquets/dossiers': ['briefcase', 'events'],
  '/banquets/echeances': ['invoice', 'events'],
  '/banquets/fiches': ['checklist', 'events'],
  '/banquets/jour-j': ['check', 'events'],
  '/banquets/equipes': ['briefcase', 'setup'],
  '/banquets/espaces': ['building', 'setup'],
  '/banquets/offres': ['tag', 'setup'],
  '/linge': ['grid', 'linen'],
  '/linge/mouvements': ['history', 'linen'],
  '/linge/lots': ['box', 'linen'],
  '/linge/factures': ['invoice', 'linen'],
  '/linge/inventaires': ['checklist', 'linen'],
  '/linge/tickets': ['tag', 'linen'],
  '/linge/uniformes': ['briefcase', 'linen'],
  '/linge/rapports': ['chart', 'linen'],
  '/linge/tarif': ['tag', 'setup'],
  '/reglages-linge': ['settings', 'setup'],
  '/mon-espace': ['user', 'staff'],
  '/planning-equipe': ['calendar', 'staff'],
  '/presences': ['calendar', 'staff'],
  '/feuilles-de-temps': ['checklist', 'staff'],
  '/absences': ['calendar', 'staff'],
  '/compteurs-conges': ['checklist', 'staff'],
  '/primes-retenues': ['wallet', 'staff'],
  '/periode-paie': ['document', 'staff'],
  '/salaries': ['group', 'staff'],
  '/arrivees-departs': ['checklist', 'staff'],
  '/formations': ['check', 'staff'],
  '/pourboires': ['coins', 'staff'],
  '/rapports-rh': ['chart', 'staff'],
  '/echeances-rh': ['hourglass', 'staff'],
  '/horaires-types': ['calendar', 'setup'],
  '/reglages-rh': ['settings', 'setup'],
  '/tableau-technique': ['chart', 'upkeep'],
  '/mes-ordres': ['checklist', 'upkeep'],
  '/signaler-une-panne': ['alert', 'upkeep'],
  '/demandes-intervention': ['bell', 'upkeep'],
  '/ordres-de-travail': ['wrench', 'upkeep'],
  '/planning-technique': ['calendar', 'upkeep'],
  '/equipements': ['box', 'upkeep'],
  '/plans-entretien': ['calendar', 'upkeep'],
  '/controles': ['check', 'upkeep'],
  '/couts-maintenance': ['chart', 'upkeep'],
  '/reglages-maintenance': ['settings', 'setup'],
  '/circuits-approbation': ['checklist', 'setup'],
  '/reglages-achats': ['settings', 'setup'],
  '/ecritures': ['invoice'],
  '/balance': ['chart'],
  '/etats-financiers': ['document'],
  '/balance-agee': ['calendar'],
  '/factures-frais': ['invoice'],
  '/reglements': ['wallet'],
  '/lettrage': ['link'],
  '/tiers': ['user'],
  '/services-comptables': ['group'],
  '/comptabilite': ['briefcase'],
  '/plan-comptable': ['checklist'],
  '/journaux-comptables': ['document'],
  '/exercices': ['calendar'],
  '/cloture-annuelle': ['check'],
  '/immobilisations': ['tag'],
  '/budgets': ['chart'],
  '/prevision-tresorerie': ['coins'],
  '/consolidation': ['group'],
  '/clients': ['user', 'customers'],
  '/clients/doublons': ['group', 'customers'],
  '/relation-client': ['chart', 'customers'],
  '/reclamations': ['alert', 'customers'],
  '/historique-clients': ['history', 'customers'],
  '/segments': ['group', 'customers'],
  '/campagnes': ['mail', 'customers'],
  '/modeles-messages': ['document', 'customers'],
  '/messages-automatiques': ['calendar', 'customers'],
  '/fidelite': ['gift', 'customers'],
  '/avis': ['checklist', 'customers'],
  '/accords': ['check', 'customers'],
  '/demandes-donnees': ['shield', 'customers'],
  '/programme-fidelite': ['percent', 'setup'],
  '/rapports-crm': ['chart', 'customers'],
  '/valeur-points': ['chart', 'customers'],
  '/reglages-crm': ['settings', 'setup'],
  '/bons-cadeaux': ['gift', 'customers'],
  '/factures': ['invoice', 'billing'],
  '/releves': ['document', 'billing'],
  '/relances': ['mail', 'billing'],
  '/approbations': ['check', 'billing'],
  '/caisse': ['register', 'money'],
  '/encaissements': ['wallet', 'money'],
  '/remboursements': ['history', 'money'],
  '/caisses-a-valider': ['checklist', 'money'],
  '/rapprochement': ['link', 'money'],
  '/modeles-documents': ['document', 'setup'],
  '/moyens-paiement': ['wallet', 'setup'],
  '/taxes': ['percent', 'setup'],
  '/devises': ['coins', 'setup'],
  '/etablissements': ['building'],
  '/entites': ['briefcase'],
  '/modules': ['grid'],
  '/utilisateurs': ['group'],
  '/roles': ['shield'],
  '/parametres': ['settings'],
  '/organisation': ['building'],
  '/journal': ['history'],
  '/evenements': ['bell'],
  '/support': ['wrench'],
  '/console/organisations': ['building'],
  '/console/personnel': ['group'],
  '/console/catalogue': ['grid'],
  '/console/parametres': ['settings'],
  '/console/audit': ['history'],
}

export const iconOf = (route: string): IconName => LOOK[route]?.[0] ?? 'document'

/** L'exploitation d'abord, l'administration en dernier. */
export function orderGroups(groups: MenuGroup[]) {
  const rank = (module: string) => (module === 'core' ? 2 : module === 'socle' ? 1 : 0)
  return [...groups].sort((a, b) => rank(a.module) - rank(b.module))
}

/** Écrans d'un module rangés par rubrique, dans l'ordre du serveur à l'intérieur de chacune. */
export function sectionsOf(items: MenuGroup['items']) {
  return [...SECTIONS, undefined]
    .map((section) => ({ section, items: items.filter((item) => LOOK[item.route]?.[1] === section) }))
    .filter((entry) => entry.items.length > 0)
}

/** L'écran du menu auquel appartient l'adresse : le plus précis l'emporte. */
export function currentRoute(groups: MenuGroup[], pathname: string) {
  return groups
    .flatMap((group) => group.items.map((item) => item.route))
    .filter((route) => pathname === route || pathname.startsWith(`${route}/`))
    .sort((a, b) => b.length - a.length)[0]
}

/** Recherche sans accents ni majuscules. */
export const plain = (text: string) => text.normalize('NFD').replace(/\p{Diacritic}/gu, '').toLowerCase()
