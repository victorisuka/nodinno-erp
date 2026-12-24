import type { StatementRead } from './model'

export type Columns = Record<string, string>

/** Le modèle gardé sert s'il convient à ce fichier ; sinon, les colonnes reconnues. */
export function firstColumns(found: StatementRead): Columns {
  const saved = found.template?.columns
  return saved && Object.values(saved).every((title) => found.header.includes(title)) ? saved : found.columns
}

/** Dernier jour d'un mois « AAAA-MM ». */
export function monthEnd(month: string) {
  const [year, number] = month.split('-').map(Number)
  return `${month}-${String(new Date(year, number, 0).getDate()).padStart(2, '0')}`
}
