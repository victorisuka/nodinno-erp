import type { TFunction } from 'i18next'
import type { components } from '@/api/schema'
import { showDates } from '@/lib/dates'

type Schemas = components['schemas']
export type Rule = Schemas['SegmentRule']
export type Group = Schemas['SegmentGroup']
export type Criterion = Schemas['SegmentCriterion']
export type Shape = Schemas['SegmentCriterionShape']
export type Options = Schemas['SegmentOptions']
export type SegmentRow = Schemas['SegmentRow']
export type Segment = Schemas['Segment']
export type Reasons = Schemas['SegmentReasons']
export type Labels = Record<string, string>

export const SEGMENT_TONES = { brouillon: 'neutral', actif: 'good', archive: 'warning' } as const
export const FAMILIES = ['stays', 'bookings', 'restaurant', 'events', 'amounts', 'profile', 'relation', 'loyalty'] as const
/** Ces comptes n'ont pas de sens « exactement ». */
const NO_EXACT = ['lead_time', 'paid', 'average']
export const operatorsOf = (shape: Shape) => (shape.since ? ['within', 'older'] as const
  : NO_EXACT.includes(shape.code) ? ['at_least', 'at_most'] as const : ['at_least', 'at_most', 'exactly'] as const)

export const emptyGroup = (exclude = false): Group => ({ match: 'all', exclude, criteria: [] })
export const emptyRule = (): Rule => ({ match: 'all', groups: [emptyGroup()] })

/** Critère neuf : l'opérateur habituel, et aucune valeur choisie à la place de l'utilisateur. */
export function fresh(shape: Shape): Criterion {
  return {
    criterion: shape.code,
    ...(shape.count && { op: 'at_least' as const, value: '' }),
    ...(shape.since && { op: 'older' as const, unit: 'months' as const, value: '' }),
    ...(shape.choices && { choices: [] }),
  }
}

/** Rien ne se compte tant qu'une case attendue est vide. */
export function complete(rule: Rule, shapes: Shape[]) {
  const known = new Map(shapes.map((s) => [s.code, s]))
  return rule.groups.some((g) => !g.exclude) && rule.groups.every((g) => g.criteria.length > 0 && g.criteria.every((c) => {
    const shape = known.get(c.criterion)
    if (!shape) return false
    if ((shape.count || shape.since) && !/^\d{1,10}(\.\d{1,4})?$/.test(c.value ?? '')) return false
    return !shape.choices || shape.optional || !!c.choices?.length
  }))
}

/** Listes dont les valeurs sont des codes : leur nom vient des traductions. */
const CODED: Record<string, string> = { arrival_days: 'days', booking_source: 'sources', event: 'event_types', kind: 'kinds', language: 'languages' }

export function nameOf(criterion: string, value: string, labels: Labels, t: TFunction) {
  const list = CODED[criterion]
  return list ? t(`segments.values.${list}.${value}`) : labels[value] || value
}

const names = (c: Criterion, labels: Labels, t: TFunction) => (c.choices ?? []).map((v) => nameOf(c.criterion, v, labels, t)).join(t('segments.or'))

/** « ont séjourné au moins 4 fois sur les 12 derniers mois » */
export function say(c: Criterion, labels: Labels, currency: string, t: TFunction): string {
  const count = Number(c.value ?? 0)
  const none = count === 0 && (c.op === 'exactly' || c.op === 'at_most')
  const variant = c.op === 'within' || c.op === 'older' ? `_${c.op}`
    : none && ['stays', 'visits', 'cancellations'].includes(c.criterion) ? '_none'
    : ['event', 'campaign', 'member'].includes(c.criterion) && !c.choices?.length ? '_all' : ''
  const said = t(`segments.say.${c.criterion}${variant}`, {
    count,
    n: count.toLocaleString('fr-FR'),
    op: c.op ? t(`segments.ops.${c.op}`) : '',
    since: c.unit ? t(`segments.units.${c.unit}`, { count }) : '',
    names: names(c, labels, t),
    currency,
  })
  return c.months ? `${said} ${t('segments.period', { count: c.months })}` : said
}

/** La règle en une phrase (6.1). Les parenthèses n'apparaissent que si elles changent le sens. */
export function sentence(rule: Rule, labels: Labels, currency: string, t: TFunction): string {
  const word = (match: Rule['match']) => t(match === 'all' ? 'segments.and' : 'segments.or')
  const told = (group: Group) => group.criteria.map((c) => say(c, labels, currency, t)).join(word(group.match))
  const inside = rule.groups.filter((g) => !g.exclude && g.criteria.length)
  const outside = rule.groups.filter((g) => g.exclude && g.criteria.length)
  if (!inside.length) return ''
  const wrap = inside.length > 1
  const chosen = inside.map((g) => (wrap && g.criteria.length > 1 ? `(${told(g)})` : told(g))).join(word(rule.match))
  return t('segments.sentence', { rule: [chosen, ...outside.map((g) => t('segments.except', { rule: told(g) }))].join(', ') })
}

/** « 5 séjours terminés, le dernier le 12/11/2026 » */
export function because(reason: Reasons['reasons'][number], labels: Labels, currency: string, t: TFunction): string {
  const { rule, count, on, amount } = reason
  const key = `segments.why.${rule.criterion}`
  const day = on ? showDates(on) : ''
  const said = count === 0 && rule.criterion !== 'average' ? t(`${key}_none`, { defaultValue: t('segments.why.none') })
    : t(key, { count: count ?? 0, day, amount: amount ? `${Number(amount).toLocaleString('fr-FR', { minimumFractionDigits: 2 })} ${currency}` : '', names: names(rule, labels, t) })
  return rule.months ? `${said} ${t('segments.period', { count: rule.months })}` : said
}
