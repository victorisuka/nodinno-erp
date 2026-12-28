import { expect, test } from 'vitest'
import { sectionsOf } from './nav'

test('chaque écran du linge et du personnel paraît dans le menu, sous sa rubrique', () => {
  const items = ['/linge', '/linge/tickets', '/linge/uniformes', '/linge/rapports', '/linge/tarif', '/mon-espace', '/planning-equipe', '/presences', '/feuilles-de-temps', '/absences', '/compteurs-conges', '/primes-retenues', '/periode-paie', '/salaries', '/arrivees-departs', '/formations', '/pourboires', '/rapports-rh', '/echeances-rh', '/horaires-types', '/reglages-rh', '/ecran-inconnu'].map((route) => ({ label: route, route }))
  const shown = sectionsOf(items)
  expect(shown.map((s) => s.section)).toEqual(['linen', 'staff', 'setup', undefined])
  expect(shown.flatMap((s) => s.items)).toHaveLength(items.length)
})
