import { expect, test } from 'vitest'
import { sectionsOf } from './nav'

test('chaque écran du linge, du personnel et des accords paraît dans le menu, sous sa rubrique', () => {
  const items = ['/linge', '/linge/tickets', '/linge/uniformes', '/linge/rapports', '/linge/tarif', '/mon-espace', '/planning-equipe', '/presences', '/feuilles-de-temps', '/absences', '/compteurs-conges', '/primes-retenues', '/periode-paie', '/salaries', '/arrivees-departs', '/formations', '/pourboires', '/rapports-rh', '/echeances-rh', '/horaires-types', '/reglages-rh', '/relation-client', '/reclamations', '/historique-clients', '/segments', '/campagnes', '/modeles-messages', '/messages-automatiques', '/fidelite', '/programme-fidelite', '/avis', '/accords', '/demandes-donnees', '/reglages-crm', '/rapports-crm', '/valeur-points', '/ecran-inconnu'].map((route) => ({ label: route, route }))
  const shown = sectionsOf(items)
  expect(shown.map((s) => s.section)).toEqual(['linen', 'staff', 'customers', 'setup', undefined])
  expect(shown.flatMap((s) => s.items)).toHaveLength(items.length)
})
