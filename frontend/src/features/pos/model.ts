import type { components } from '@/api/schema'
import { useHereQuery } from '@/features/admin/api'

export type Outlet = Required<components['schemas']['Outlet']>
export type Station = Required<components['schemas']['Station']>
export type Terminal = Required<components['schemas']['Terminal']>
export type Category = Required<components['schemas']['Category']>
export type OptionGroup = Required<components['schemas']['OptionGroup']>
export type Item = Required<components['schemas']['PosItem']>
export type Setup = Required<components['schemas']['PosSetup']>

export const useSetup = () => useHereQuery<Setup>('pos/setup')
export const listPath = (path: string, archived: boolean) => `pos/${path}${archived ? '?archived=1' : ''}`

/** Nom anglais facultatif, sans perdre une autre langue déjà saisie. */
export function translations(current: Record<string, string> | undefined, english?: string) {
  const { en: _, ...others } = current ?? {}
  return english?.trim() ? { ...others, en: english.trim() } : others
}

/** Repas qu'un séjour peut comprendre. */
export const MEALS = ['petit_dejeuner', 'dejeuner', 'diner'] as const

/** Premier groupe dont le minimum n'est pas atteint. */
export const missing = (groups: OptionGroup[], picked: string[]) =>
  groups.find((g) => g.options.filter((o) => picked.includes(o.id)).length < g.minimum)

export const groupsOf = (ids: string[] | undefined, groups: OptionGroup[]) =>
  (ids ?? []).map((id) => groups.find((g) => g.id === id)).filter((g) => g !== undefined)
