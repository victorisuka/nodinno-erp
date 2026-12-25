import type { components } from '@/api/schema'
import type { Tone } from '@/components/ui'
import { showDates } from '@/lib/dates'

type Schemas = components['schemas']
export type Place = Schemas['Location']
export type Options = Schemas['MaintenanceOptions']
export type EquipmentOptions = Schemas['EquipmentOptions']
export type EquipmentRow = Schemas['EquipmentRow']
export type EquipmentPage = Schemas['EquipmentPage']
export type Equipment = Schemas['Equipment']
export type History = Schemas['EquipmentHistory']
export type RequestRow = Schemas['MaintenanceRequestRow']
export type RequestPage = Schemas['MaintenanceRequestPage']
export type Request = Schemas['MaintenanceRequest']
export type OrderRow = Schemas['WorkOrderRow']
export type OrderPage = Schemas['WorkOrderPage']
export type Order = Schemas['WorkOrder']
export type Planning = Schemas['TechnicalPlanning']
export type Board = Schemas['TechnicalBoard']
export type Family = Schemas['MaintenanceFamily']
export type Teams = Schemas['MaintenanceTeams']
export type Team = Schemas['MaintenanceTeam']

export type PlanRow = Schemas['PlanRow']
export type Plan = Schemas['MaintenancePlan']
export type PlanOptions = Schemas['PlanOptions']
export type PlanLoad = Schemas['PlanLoad']
export type ForeseenOrder = Schemas['ForeseenOrder']
export type Contract = Schemas['MaintenanceContract']
export type ContractOptions = Schemas['ContractOptions']
export type Inspection = Schemas['Inspection']
export type Deadline = Schemas['Deadline']
export type PartOptions = Schemas['PartOptions']
export type Costs = Schemas['WorkOrderCost']
export type ProviderInvoice = Schemas['ProviderInvoice']
export type MaintenanceReport = Schemas['MaintenanceReport']

export type Priority = RequestRow['priority']
export type OrderStatus = OrderRow['status']
export const PRIORITIES: Priority[] = ['urgente', 'haute', 'normale', 'basse']
export const PRIORITY_TONES: Record<Priority, Tone> = { urgente: 'critical', haute: 'warning', normale: 'neutral', basse: 'neutral' }
export const REQUEST_STATUSES: RequestRow['status'][] = ['nouvelle', 'prise_en_charge', 'resolue', 'refusee']
export const REQUEST_TONES: Record<RequestRow['status'], Tone> = { nouvelle: 'warning', prise_en_charge: 'info', resolue: 'good', refusee: 'neutral' }
export const ORDER_STATUSES: OrderStatus[] = ['a_planifier', 'planifie', 'en_cours', 'en_attente', 'termine', 'cloture', 'annule']
export const ORDER_TONES: Record<OrderStatus, Tone> = { a_planifier: 'warning', planifie: 'info', en_cours: 'info', en_attente: 'warning', termine: 'warning', cloture: 'good', annule: 'neutral' }
type RoomFlag = 'doNotDisturb' | 'occupied' | 'outOfService' | 'asked' | 'toBlock'
/** Ce que l'on dit d'une chambre à côté d'un ordre. Une chambre n'est « hors service » que si l'hébergement le dit. */
export function roomFlags(row: Pick<OrderRow, 'room' | 'room_block' | 'is_blocking'>): { name: RoomFlag; tone: Tone }[] {
  const { room, room_block: block } = row
  if (!room) return []
  const found: { name: RoomFlag; tone: Tone }[] = []
  if (room.do_not_disturb) found.push({ name: 'doNotDisturb', tone: 'critical' })
  else if (room.occupied) found.push({ name: 'occupied', tone: 'info' })
  if (block && ['demande', 'conflit', 'occupee'].includes(block.status)) found.push({ name: 'asked', tone: 'warning' })
  else if (room.out_of_service) found.push({ name: 'outOfService', tone: 'critical' })
  else if (row.is_blocking && !block) found.push({ name: 'toBlock', tone: 'warning' })
  return found
}
/** L'exécutant et la date peuvent encore changer. */
export const LIVE: OrderStatus[] = ['a_planifier', 'planifie', 'en_cours', 'en_attente']
export const KINDS: OrderRow['kind'][] = ['correctif', 'preventif', 'amelioration', 'controle']
export const WAITS = ['pause', 'piece', 'prestataire', 'acces', 'autre'] as const
export const PLACE_KINDS: Place['kind'][] = ['batiment', 'etage', 'local', 'zone', 'chambre']
export const EQUIPMENT_STATUSES: EquipmentRow['status'][] = ['en_service', 'en_panne', 'en_reserve', 'sorti']
export const EQUIPMENT_TONES: Record<EquipmentRow['status'], Tone> = { en_service: 'good', en_panne: 'critical', en_reserve: 'info', sorti: 'neutral' }
export const CRITICALITIES: EquipmentRow['criticality'][] = ['vitale', 'importante', 'ordinaire']

const two = (value: number) => String(value).padStart(2, '0')
/** Jour de l'appareil, au format de l'API. */
export const dayOf = (date: Date) => `${date.getFullYear()}-${two(date.getMonth() + 1)}-${two(date.getDate())}`
/** Date et heure de l'appareil, dans le format réglé. */
export function moment(iso: string) {
  const date = new Date(iso)
  return `${showDates(dayOf(date))} ${two(date.getHours())}:${two(date.getMinutes())}`
}
export function addDays(day: string, count: number) {
  const [y, m, d] = day.split('-').map(Number)
  return dayOf(new Date(y, m - 1, d + count))
}
/** Lundi de la semaine de ce jour. */
export function monday(day: string) {
  const [y, m, d] = day.split('-').map(Number)
  return addDays(day, -((new Date(y, m - 1, d).getDay() + 6) % 7))
}
export const monthName = (month: number) => new Date(2026, month - 1, 1).toLocaleDateString('fr-FR', { month: 'long' })
/** Une échéance passée ou à moins de sept jours se voit de loin. */
export const deadlineTone = (days: number): Tone => (days < 0 ? 'critical' : days <= 30 ? 'warning' : 'info')
/** Une consigne faite demandait une photo, et l'ordre n'en a aucune. */
export const photoMissing = (order: Pick<Order, 'tasks' | 'photos'>, kept = false) => !kept && order.photos.length === 0 && order.tasks.some((x) => x.needs_photo && x.state === 'faite')
/** Part entière en pour cent ; jamais 100 % tant qu'il en manque une. */
export const share = (part: number, whole: number) => `${part < whole ? Math.min(Math.round((100 * part) / whole), 99) : Math.round((100 * part) / whole)} %`
export const duration = (minutes: number) => (minutes < 60 ? `${minutes} min` : `${Math.floor(minutes / 60)} h ${two(minutes % 60)}`)
