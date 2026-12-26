import type { components } from '@/api/schema'
import { useOrgMutation } from '@/features/admin/api'

type Schemas = components['schemas']
export type SheetRow = Schemas['SheetRow']
export type Sheet = Schemas['EventSheet']
export type SheetPart = Schemas['SheetPart']
export type SheetEntry = Schemas['SheetEntry']
export type SheetChange = Schemas['SheetChange']
export type SheetDraft = Schemas['SheetDraft']
export type SheetItem = Schemas['SheetItem']
export type Today = Schemas['EventToday']
export type TodayEvent = Schemas['TodayEvent']
export type TodaySlot = Schemas['TodaySlot']
export type Teams = Schemas['EventTeams']
export type Team = SheetPart['team']

export const TEAMS: Team[] = ['salle', 'cuisine', 'technique', 'hebergement']
/** La fiche s'applique : elle se lit, se confirme et ses étapes se cochent. */
export const LIVE = (status: Sheet['status']) => status === 'confirme' || status === 'en_cours'

type Act = { path: string; method?: string; body?: Record<string, unknown> }
/** Action sur un dossier : fiche, étapes, jour J. */
export const useBookingAct = <T = void>(id: string, onDone?: () => void) =>
  useOrgMutation<T, Act>(({ path, method, body }) => ({ path: `events/bookings/${id}${path}`, here: true, method, body }), onDone)
