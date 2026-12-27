import type { components } from '@/api/schema'
import type { Tone } from '@/components/ui'
import { useHereQuery } from '@/features/admin/api'

type Schemas = components['schemas']
export type LinenBoard = Schemas['LinenBoard']
export type LinenPlaceContent = Schemas['LinenPlaceContent']
export type LinenType = Schemas['LinenType']
export type LinenPlace = Required<Schemas['LinenPlace']>
export type LinenOptions = Schemas['LinenOptions']
export type LinenMovement = Schemas['LinenMovement']
export type LinenDiscard = Schemas['LinenDiscard']
export type LinenCount = Schemas['LinenCount']
export type LinenCountRow = Schemas['LinenCountRow']
export type Page<T> = { count: number; next: string | null; results: T[] }

/** Dans l'ordre du parcours du linge. */
export const STATES = ['propre', 'en_service', 'sale', 'en_lavage', 'en_reparation'] as const
export const CAUSES = ['rebut', 'perte', 'vol'] as const
export const TARGETS = ['chambre', 'type_chambre', 'table', 'personne', 'autre'] as const
export const KINDS = ['entree', 'deplacement', 'sortie', 'inventaire', 'annulation'] as const

export const COUNT_TONES: Record<LinenCountRow['status'], Tone> = { ouvert: 'info', a_valider: 'warning', valide: 'good', annule: 'neutral' }
export const DISCARD_TONES: Record<LinenDiscard['status'], Tone> = { a_approuver: 'warning', sortie: 'neutral', refusee: 'critical' }

export const useBoard = () => useHereQuery<LinenBoard>('laundry/balances')
export const useOptions = () => useHereQuery<LinenOptions>('laundry/options')
export const useTypes = (archived = false) => useHereQuery<LinenType[]>(`laundry/linen-types${archived ? '?archived=true' : ''}`)

/** Nombre entier saisi ; vide ou illisible : rien. */
export const pieces = (value: string) => (/^\d+$/.test(value.trim()) ? Number(value) : null)
export const count = (value: number) => value.toLocaleString('fr-FR')
export const moment = (value: string) => new Date(value).toLocaleString('fr-FR', { dateStyle: 'short', timeStyle: 'short' })
