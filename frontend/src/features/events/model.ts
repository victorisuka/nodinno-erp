import type { components } from '@/api/schema'
import type { Tone } from '@/components/ui'
import { showDates } from '@/lib/dates'

type Schemas = components['schemas']
export type Space = Schemas['EventSpace']
export type Resource = Schemas['EventResource']
export type Calendar = Schemas['EventCalendar']
export type CalendarSlot = Schemas['CalendarSlot']
export type Availability = Schemas['EventAvailability']
export type SpaceState = Schemas['SpaceAvailability']
export type Options = Schemas['EventOptions']
export type BookingRow = Schemas['EventBookingRow']
export type BookingPage = Schemas['EventBookingPage']
export type Booking = Schemas['EventBooking']
export type Slot = Schemas['EventSlot']
export type SlotState = CalendarSlot['state']
export type Layout = Slot['layout']
export type Contract = Schemas['EventContract']
export type Instalment = Schemas['EventInstalment']
export type Deposit = Schemas['EventDeposit']
export type Due = Schemas['EventDue']
export type Account = Schemas['EventAccount']
export type AccountLine = Schemas['AccountLine']

export const LAYOUTS: Layout[] = ['banquet', 'cocktail', 'theatre', 'classe', 'u']
export const TYPES: BookingRow['type'][] = ['mariage', 'seminaire', 'conference', 'banquet', 'autre']
export const STATUSES: BookingRow['status'][] = ['demande', 'option', 'confirme', 'en_cours', 'termine', 'clos', 'annule', 'perdu']
/** Le dossier se modifie encore : créneaux, devis, acomptes. */
export const OPEN: BookingRow['status'][] = ['demande', 'option', 'confirme']
/** Vendu, et pas annulé : le point de vente et le bilan le suivent. */
export const SERVED: BookingRow['status'][] = ['confirme', 'en_cours', 'termine', 'clos']
export const UNITS: Schemas['SpaceRate']['unit'][] = ['heure', 'demi_journee', 'journee', 'soiree']
export const STATUS_TONES: Record<BookingRow['status'], Tone> = {
  demande: 'warning', option: 'info', confirme: 'good', en_cours: 'info', termine: 'warning', clos: 'neutral', annule: 'critical', perdu: 'neutral',
}
export const INSTALMENT_TONES: Record<Instalment['state'], Tone> = { recue: 'good', partielle: 'warning', a_venir: 'info', depassee: 'critical', solde: 'neutral' }
export const SPACE_TONES: Record<Space['status'], Tone> = { actif: 'good', indisponible: 'warning', archive: 'neutral' }
export const AVAILABLE_TONES: Record<SpaceState['state'], Tone> = { libre: 'good', occupe: 'critical', trop_petit: 'warning', sans_disposition: 'neutral', indisponible: 'neutral' }

/** Les heures de l'API sont celles de l'établissement, sans fuseau : on les compte en UTC. */
export const minutesOf = (moment: string) => Date.parse(`${moment.length === 10 ? `${moment}T00:00` : moment}:00Z`) / 60_000
export const momentOf = (minutes: number) => new Date(minutes * 60_000).toISOString().slice(0, 16)
export const addDays = (day: string, count: number) => momentOf(minutesOf(day) + count * 1440).slice(0, 10)
export const dayOf = (moment: string) => moment.slice(0, 10)
export const hourOf = (moment: string) => moment.slice(11, 16)
/** Lundi de la semaine. */
export const monday = (day: string) => addDays(day, -((new Date(`${day}T00:00:00Z`).getUTCDay() + 6) % 7))
export const shown = (moment: string) => `${showDates(dayOf(moment))} ${hourOf(moment)}`
/** « 12/03 18:00 – 23:00 », avec la date de fin seulement si elle change. */
export const span = (from: string, to: string) => `${shown(from)} – ${dayOf(from) === dayOf(to) ? hourOf(to) : shown(to)}`

export const period = (row: { starts_on: string; ends_on: string }) => (row.starts_on === row.ends_on ? showDates(row.starts_on) : `${showDates(row.starts_on)} – ${showDates(row.ends_on)}`)

/** Une journée d'événement va de 6 h à 6 h : une soirée tient sur une seule vue. */
export const DAY_START = 6 * 60
export const DAY_LENGTH = 24 * 60

/** Le créneau occupe-t-il cette ligne, même en partie ? */
export const onRow = (slot: CalendarSlot, space: Calendar['spaces'][number]) =>
  (space.is_composite ? space.part_ids : [space.id]).some((id) => slot.space_ids.includes(id))

export type SlotDraft = {
  space_id: string
  layout: Layout
  guests: string
  starts_at: string
  ends_at: string
  /** Vide : la durée réglée pour la disposition. */
  setup: string
  teardown: string
  resources: Record<string, string>
}

export const emptySlot = (values: Partial<SlotDraft> = {}): SlotDraft => ({
  space_id: '', layout: 'banquet', guests: '', starts_at: '', ends_at: '', setup: '', teardown: '', resources: {}, ...values,
})

export const draftOf = (slot: Slot): SlotDraft => ({
  space_id: slot.space_id, layout: slot.layout, guests: String(slot.guests), starts_at: slot.starts_at, ends_at: slot.ends_at,
  setup: String(slot.setup_minutes), teardown: String(slot.teardown_minutes),
  resources: Object.fromEntries(slot.resources.map((r) => [r.resource_id, String(r.quantity)])),
})

const minutes = (text: string) => (text === '' ? null : Number(text))
export const slotBody = (draft: SlotDraft) => ({
  space_id: draft.space_id, layout: draft.layout, guests: Number(draft.guests), starts_at: draft.starts_at, ends_at: draft.ends_at,
  setup_minutes: minutes(draft.setup), teardown_minutes: minutes(draft.teardown),
  resources: Object.entries(draft.resources).filter(([, q]) => Number(q) > 0).map(([id, q]) => ({ resource_id: id, quantity: Number(q) })),
})

export const timed = (draft: Pick<SlotDraft, 'starts_at' | 'ends_at'>) => Boolean(draft.starts_at && draft.ends_at && draft.starts_at < draft.ends_at)
export const ready = (draft: SlotDraft) => timed(draft) && draft.space_id !== '' && Number(draft.guests) > 0
