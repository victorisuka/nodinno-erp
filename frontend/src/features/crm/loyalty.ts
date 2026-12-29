import type { components } from '@/api/schema'

type Schemas = components['schemas']
export type Program = Schemas['LoyaltyProgram']
export type Rules = Schemas['LoyaltyVersion']
export type Level = Schemas['LoyaltyLevel']
export type Simulation = Schemas['LoyaltySimulation']
export type AccountRow = Schemas['LoyaltyAccountRow']
export type Account = Schemas['LoyaltyAccount']
export type Movement = Schemas['LoyaltyMovement']
export type Membership = Schemas['LoyaltyCustomer']
export type Colleague = Schemas['LoyaltyColleague']

export const ACCOUNT_TONES = { actif: 'good', suspendu: 'warning', clos: 'neutral' } as const
export const PROGRAM_TONES = { brouillon: 'neutral', a_venir: 'info', actif: 'good', termine: 'warning' } as const
export const METHODS = ['tablette', 'papier', 'telephone'] as const
export const MAX_LEVELS = 6

/** « +444 », « −20 » : un mouvement se lit avec son signe. */
export const pointsOf = (value: number) => (value > 0 ? '+' : value < 0 ? '−' : '') + Math.abs(value).toLocaleString('fr-FR')
export const count = (value: number) => value.toLocaleString('fr-FR')
/** « 7,5 % » : le serveur calcule, l'écran met en forme. */
export const percent = (value: string) => `${Number(value).toLocaleString('fr-FR', { maximumFractionDigits: 2 })} %`
/** « 1,25 » : sans les zéros de la base. */
export const figure = (value: string) => Number(value).toLocaleString('fr-FR', { maximumFractionDigits: 4 })

export const emptyLevel = (): Level => ({ key: '', name: { fr: '', en: '' }, nights: null, points: null, multiplier: '', benefits: { fr: [], en: [] }, upgrade: false })

/** Un nombre entier saisi, ou rien. */
export const whole = (text: string) => (/^\d+$/.test(text) ? Number(text) : null)

/** Ce qui manque au membre pour le niveau suivant ; une condition suffit. */
export function missing(account: Pick<Account, 'nights_year' | 'points_year' | 'next'>) {
  const { next } = account
  if (!next) return null
  return {
    nights: next.nights ? Math.max(0, next.nights - account.nights_year) : null,
    points: next.points ? Math.max(0, next.points - account.points_year) : null,
  }
}
