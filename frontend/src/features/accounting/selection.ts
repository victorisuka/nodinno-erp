import type { OpenLines } from './model'

export type OpenLine = OpenLines['lines'][number]

/** Somme en dix-millièmes : une addition de décimaux ne laisse pas de poussière. */
export const units = (value: string) => Math.round(Number(value) * 10_000)

/** Les lignes se compensent dans leur devise commune ; sinon, en monnaie légale. */
export function selection(lines: OpenLine[], legal: string) {
  const codes = new Set(lines.map((l) => l.currency))
  const currency = codes.size === 1 ? [...codes][0] : ''
  const total = (side: string) => lines.filter((l) => l.side === side)
    .reduce((sum, l) => sum + units(currency ? l.left_original! : l.left), 0)
  const [debit, credit] = [total('debit'), total('credit')]
  const legalGap = lines.reduce((sum, l) => sum + (l.side === 'debit' ? 1 : -1) * units(l.left), 0)
  return { currency: currency || legal, foreign: !!currency, debit: debit / 10_000, credit: credit / 10_000, gap: (debit - credit) / 10_000, legalGap: legalGap / 10_000 }
}
