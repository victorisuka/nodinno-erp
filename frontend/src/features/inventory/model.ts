import type { components } from '@/api/schema'
import type { Tone } from '@/components/ui'
import { useHereQuery } from '@/features/admin/api'

type Schemas = components['schemas']
export type StockItem = Required<Schemas['StockItem']>
export type StockList = Omit<Schemas['StockList'], 'items'> & { items: StockItem[] }
export type Warehouse = Required<Schemas['Warehouse']>
export type CountSheet = Schemas['CountSheet']
export type CountLine = Schemas['CountLine']
export type Movement = Schemas['StockMovement']
export type Batch = Schemas['StockBatchRow']
export type BatchList = Schemas['StockBatchList']
export type MovementPage = { count: number; next: string | null; results: Movement[] }

export const UNITS = ['kg', 'g', 'l', 'cl', 'ml', 'piece'] as const
/** Ce que le magasinier saisit ; les ventes et leurs retours s'écrivent seuls. */
export const MANUAL = ['entree', 'sortie', 'perte', 'transfert'] as const
export const KINDS = [...MANUAL, 'vente', 'retour', 'inventaire'] as const

export const useStock = (archived = false, enabled = true) => useHereQuery<StockList>(`inventory/items${archived ? '?archived=1' : ''}`, enabled)
export const useWarehouses = (archived = false) => useHereQuery<Warehouse[]>(`inventory/warehouses${archived ? '?archived=1' : ''}`)

export const useBatches = (enabled = true) => useHereQuery<BatchList>('inventory/batches', enabled)
export const EXPIRY_TONES: Record<string, Tone> = { perime: 'critical', proche: 'warning', bon: 'good' }

/** « 1,5 kg » : sans les zéros que garde la base. */
export const quantity = (value: string | number, unit?: string) =>
  `${Number(value).toLocaleString('fr-FR', { maximumFractionDigits: 3 })}${unit ? ` ${unit}` : ''}`

/** Nombre saisi avec une virgule ou un point. */
export const decimal = (value: string) => value.trim().replace(',', '.')
export const NUMBER = '[0-9]+([.,][0-9]+)?'
export const plain = (value: string | null | undefined) => (value === null || value === undefined ? '' : String(Number(value)))

export const COUNT_TONES: Record<string, Tone> = { ouvert: 'info', a_valider: 'warning', valide: 'good' }
