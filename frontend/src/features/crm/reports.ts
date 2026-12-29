import type { components } from '@/api/schema'

export type CrmReport = components['schemas']['CrmReport']

/** « 42,5 % », ou un tiret quand il n'y a rien à diviser. */
export const rate = (value: string | null) => (value === null ? '–' : `${Number(value).toLocaleString('fr-FR', { maximumFractionDigits: 1 })} %`)
export const number = (value: string | null) => (value === null ? '–' : Number(value).toLocaleString('fr-FR', { maximumFractionDigits: 1 }))
/** Le jour de cet appareil, et non celui de Greenwich. */
export function isoToday(now = new Date()) {
  return [now.getFullYear(), String(now.getMonth() + 1).padStart(2, '0'), String(now.getDate()).padStart(2, '0')].join('-')
}
/** « mars 2027 », sans décalage de fuseau. */
export const monthName = (iso: string) => new Date(`${iso.slice(0, 7)}-15T12:00:00Z`).toLocaleDateString('fr-FR', { month: 'long', year: 'numeric', timeZone: 'UTC' })
