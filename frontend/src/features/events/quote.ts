import type { components } from '@/api/schema'
import type { Tone } from '@/components/ui'
import { plain } from '@/features/inventory/model'

type Schemas = components['schemas']
export type Offers = Schemas['EventOffers']
export type Service = Schemas['EventService']
export type Package = Schemas['EventPackage']
export type Terms = Schemas['EventTerms']
export type Quote = Schemas['EventQuote']
export type QuoteRow = Schemas['EventQuoteRow']
export type QuoteLine = Schemas['QuoteLine']
export type RoomPrice = Schemas['RoomPrice']
export type Family = QuoteLine['family']
export type Channel = Schemas['QuoteSending']['channel']

export const FAMILIES: Family[] = ['salle', 'restauration', 'materiel', 'prestataire', 'hebergement']
export const CHANNELS: Channel[] = ['email', 'main_propre', 'messagerie']
export const QUOTE_TONES: Record<QuoteRow['status'], Tone> = {
  brouillon: 'neutral', en_accord: 'warning', envoye: 'info', accepte: 'good', refuse: 'critical', expire: 'warning', remplace: 'neutral',
}
export const CHANGE_TONES: Record<Schemas['QuoteChange']['change'], Tone> = { ajoutee: 'good', retiree: 'critical', changee: 'info' }

export const decimal = (value: string) => value.trim().replace(',', '.')
export const optional = (value: string) => decimal(value) || null

/** Ligne en cours de saisie ; `key` ne sert qu'à l'écran. */
export type LineDraft = {
  key: string; id: string | null; service_id: string | null; package: string; family: Family; label: string; on_date: string; per_person: boolean
  quantity: string; unit_price: string; discount_percent: string; sales_family: string; cost: string
}

/** Famille de vente proposée : celle du même nom si le Socle la connaît ; elle reste modifiable. */
export function usualFamily(offers: Offers, family: Family) {
  const wanted = family === 'restauration' || family === 'hebergement' ? family : 'services'
  return offers.sales_families.some((f) => f.code === wanted) ? wanted : ''
}

export const lineDraft = (values: Partial<LineDraft> & { key: string }): LineDraft => ({
  id: null, service_id: null, package: '', family: 'materiel', label: '', on_date: '', per_person: false, quantity: '1', unit_price: '', discount_percent: '', sales_family: '', cost: '', ...values,
})

export const draftOfLine = (line: QuoteLine): LineDraft => ({
  key: line.id, id: line.id, service_id: line.service_id, package: line.package, family: line.family, label: line.label, on_date: line.on_date ?? '', per_person: line.per_person,
  quantity: plain(line.quantity), unit_price: plain(line.unit_price), discount_percent: Number(line.discount_percent) ? plain(line.discount_percent) : '', sales_family: line.sales_family, cost: plain(line.cost),
})

export const draftOfService = (service: Service, key: string, values: Partial<LineDraft> = {}) => lineDraft({
  key, service_id: service.id, family: service.family, label: service.label, per_person: service.per_person, unit_price: plain(service.unit_price), sales_family: service.sales_family, cost: plain(service.cost), ...values,
})

/** `costs` : la personne voit les coûts ; sinon, seul celui d'un prestataire se saisit, et le serveur garde les autres. */
export const lineBody = (line: LineDraft, costs: boolean) => ({
  id: line.id, service_id: line.service_id, package: line.package, family: line.family, label: line.label, on_date: line.on_date || null, per_person: line.per_person,
  quantity: decimal(line.quantity), unit_price: decimal(line.unit_price), discount_percent: optional(line.discount_percent) ?? '0', sales_family: line.sales_family,
  ...(costs || line.family === 'prestataire' ? { cost: optional(line.cost) } : {}),
})

/** Montant hors taxe estimé pendant la saisie ; le serveur calcule le vrai. */
export function estimate(line: LineDraft, guests: string) {
  const count = Number(decimal(line.quantity)) * (line.per_person ? Number(guests) : 1)
  const value = count * Number(decimal(line.unit_price)) * (1 - Number(decimal(line.discount_percent) || 0) / 100)
  return Number.isFinite(value) ? value : 0
}
