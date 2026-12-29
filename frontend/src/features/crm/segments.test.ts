import { beforeAll, expect, test } from 'vitest'
import i18n from '@/i18n'
import { because, complete, fresh, sentence, type Criterion, type Rule, type Shape } from './segments'

const group = (criteria: Criterion[], match: 'all' | 'any' = 'all', exclude = false) => ({ match, exclude, criteria })
const stays: Criterion = { criterion: 'stays', op: 'at_least', value: '4' }
const visits: Criterion = { criterion: 'visits', op: 'exactly', value: '0' }
const said = (rule: Rule, labels = {}) => sentence(rule, labels, 'USD', i18n.t)

beforeAll(async () => { if (!i18n.isInitialized) await new Promise((done) => i18n.on('initialized', done)) })

test('la règle se lit en une phrase', () => {
  expect(said({ match: 'all', groups: [group([stays])] })).toBe('Clients qui ont séjourné au moins 4 fois.')
  expect(said({ match: 'any', groups: [
    group([stays, { criterion: 'last_visit', op: 'older', unit: 'months', value: '9' }]),
    group([{ criterion: 'nights', op: 'at_least', value: '1', months: 12 }]),
    group([visits, { criterion: 'company', choices: ['x'] }], 'any', true),
  ] }, { x: 'Transco' })).toBe('Clients qui (ont séjourné au moins 4 fois et ne sont plus passés depuis 9 mois) ou ont passé au moins 1 nuit sur les 12 derniers mois, sauf ceux qui ne sont pas venus au restaurant ni au bar ou sont rattachés à Transco.')
  expect(said({ match: 'all', groups: [group([{ criterion: 'paid', op: 'at_most', value: '1200.50' }])] })).toMatch(/^Clients qui ont payé au plus 1\s200,5 USD hors taxe\.$/)
})

test('la présence d’un client s’explique', () => {
  const reason = (rule: Criterion, more: object) => because({ rule, count: null, on: null, amount: null, ...more }, {}, 'USD', i18n.t)
  expect(reason(stays, { count: 5, on: '2026-11-12' })).toBe('5 séjours terminés, le dernier le 12/11/2026')
  expect(reason(visits, { count: 0 })).toBe('Aucun repas ni passage au bar')
  expect(reason({ criterion: 'arrival_days', op: 'at_least', value: '2', choices: ['5', '6'] }, { count: 2, on: '2026-11-07' })).toBe('2 arrivées un vendredi ou samedi, la dernière le 07/11/2026')
})

test('une règle incomplète ne se compte pas', () => {
  const shapes: Shape[] = [
    { code: 'stays', family: 'stays', count: true, since: false, period: true, choices: '', optional: false },
    { code: 'kind', family: 'profile', count: false, since: false, period: false, choices: 'kinds', optional: false },
  ]
  const whole = (...criteria: Criterion[]) => complete({ match: 'all', groups: [group(criteria)] }, shapes)
  expect(whole()).toBe(false)
  expect(whole(fresh(shapes[0]))).toBe(false)
  expect(whole(stays, fresh(shapes[1]))).toBe(false)
  expect(whole(stays, { criterion: 'kind', choices: ['societe'] })).toBe(true)
  expect(complete({ match: 'all', groups: [group([stays], 'all', true)] }, shapes)).toBe(false)
})
