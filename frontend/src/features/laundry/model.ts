import type { components } from '@/api/schema'
import type { Tone } from '@/components/ui'
import { useHereQuery } from '@/features/admin/api'

type Schemas = components['schemas']
export type LinenBoard = Schemas['LinenBoard']
export type LinenPlaceContent = Schemas['LinenPlaceContent']
export type LinenType = Schemas['LinenType']
export type LinenPlace = Schemas['LinenPlace']
export type LinenBatch = Schemas['LinenBatch']
export type LinenBatchRow = Schemas['LinenBatchRow']
export type LinenBilling = Schemas['LinenBilling']
export type LinenBillingProvider = Schemas['LinenBillingProvider']
export type LinenOptions = Schemas['LinenOptions']
export type LinenMovement = Schemas['LinenMovement']
export type LinenDiscard = Schemas['LinenDiscard']
export type LinenCount = Schemas['LinenCount']
export type LinenCountRow = Schemas['LinenCountRow']
export type LinenSupply = Schemas['LinenSupply']
export type LaundryProgram = Schemas['LaundryProgram']
export type LaundryReport = Schemas['LaundryReport']
export type UniformIssue = Schemas['UniformIssue']
export type UniformPerson = Schemas['UniformPerson']
export type Page<T> = { count: number; next: string | null; results: T[] }

/** Dans l'ordre du parcours du linge. */
export const STATES = ['propre', 'en_service', 'sale', 'en_lavage', 'en_reparation'] as const
export const CAUSES = ['rebut', 'perte', 'vol'] as const
export const TARGETS = ['chambre', 'type_chambre', 'table', 'personne', 'autre'] as const
export const KINDS = ['entree', 'deplacement', 'sortie', 'inventaire', 'annulation'] as const

export const COUNT_TONES: Record<LinenCountRow['status'], Tone> = { ouvert: 'info', a_valider: 'warning', valide: 'good', annule: 'neutral' }
export const BATCH_TONES: Record<LinenBatchRow['status'], Tone> = { a_envoyer: 'neutral', envoye: 'info', recu: 'warning', clos: 'good', annule: 'neutral' }
export const DISCARD_TONES: Record<LinenDiscard['status'], Tone> = { a_approuver: 'warning', sortie: 'neutral', refusee: 'critical' }

export const useBoard = () => useHereQuery<LinenBoard>('laundry/balances')
export const useOptions = () => useHereQuery<LinenOptions>('laundry/options')
export const useTypes = (archived = false) => useHereQuery<LinenType[]>(`laundry/linen-types${archived ? '?archived=true' : ''}`)

/** Ce que tiennent le Stock et les Achats, s'ils sont actifs. */
export const useSupply = () => useHereQuery<LinenSupply>('laundry/supply')
export const usePrograms = (archived = false) => useHereQuery<LaundryProgram[]>(`laundry/programs${archived ? '?archived=true' : ''}`)

export const usePlaces = () => useHereQuery<LinenPlace[]>('laundry/places')

/** Nombre entier saisi ; vide ou illisible : rien. */
export const pieces = (value: string) => (/^\d+$/.test(value.trim()) ? Number(value) : null)
/** Nombre à virgule ou à point, tel que l'API l'attend ; vide : rien. */
export const decimal = (value: string) => value.trim().replace(',', '.') || null
export const figure = (value: string | number) => Number(value).toLocaleString('fr-FR', { maximumFractionDigits: 4 })
/** Seul lieu possible : il est déjà choisi. */
export const only = (places: { id: string }[]) => (places.length === 1 ? places[0].id : '')
export const count = (value: number) => value.toLocaleString('fr-FR')
export const moment = (value: string) => new Date(value).toLocaleString('fr-FR', { dateStyle: 'short', timeStyle: 'short' })
/** Heure de l'appareil, au format des champs date et heure. */
export const localTime = (value: string) => { const d = new Date(value); return new Date(d.getTime() - d.getTimezoneOffset() * 60_000).toISOString().slice(0, 16) }

export type LaundryTicket = Schemas['LaundryTicket']
export type LaundryTicketRow = Schemas['LaundryTicketRow']
export type LaundryTicketOptions = Schemas['LaundryTicketOptions']
export type LaundryTicketPreview = Schemas['LaundryTicketPreview']
export type LaundryArticle = Schemas['LaundryArticle']
export type LaundryStay = Schemas['LaundryStay']
export type LaundryCustomer = Schemas['LaundryCustomer']

export const SERVICES = ['lavage', 'repassage', 'nettoyage_sec'] as const
export const TICKET_TONES: Record<LaundryTicketRow['status'], Tone> = { depose: 'neutral', confirme: 'info', en_traitement: 'info', pret: 'good', remis: 'neutral', en_litige: 'critical', non_reclame: 'neutral', annule: 'neutral' }
/** Le linge est encore à la blanchisserie. */
export const isLive = (row: LaundryTicketRow) => !['remis', 'annule', 'non_reclame'].includes(row.status)
export const useTicketOptions = () => useHereQuery<LaundryTicketOptions>('laundry/tickets/options')

export type Service = (typeof SERVICES)[number]
/** Une ligne de ticket en cours de saisie ; `unit_price` seulement pour une correction. */
export type TicketLine = { article_id: string; service: Service; name: string; quantity: string; colour: string; brand: string; condition: string; unit_price?: string }
export const linesOf = (ticket: LaundryTicket, priced = false): TicketLine[] => ticket.lines.map((l) => ({ article_id: l.article_id, service: l.service, name: l.name, quantity: String(l.quantity), colour: l.colour, brand: l.brand, condition: l.condition, ...(priced && { unit_price: l.unit_price }) }))
export const bodyOf = (lines: TicketLine[]) => lines.map((l) => ({ article_id: l.article_id, service: l.service, quantity: pieces(l.quantity) ?? 0, colour: l.colour, brand: l.brand, condition: l.condition, ...(l.unit_price !== undefined && { unit_price: decimal(l.unit_price) }) }))
export const totalOf = (lines: TicketLine[]) => lines.reduce((n, l) => n + (pieces(l.quantity) ?? 0), 0)
