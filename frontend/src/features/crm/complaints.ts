import type { components } from '@/api/schema'
import type { Tone } from '@/components/ui'

type Schemas = components['schemas']
export type ComplaintRow = Schemas['ComplaintRow']
export type Complaint = Schemas['Complaint']
export type Options = Schemas['ComplaintOptions']
export type Status = ComplaintRow['status']
export type Priority = ComplaintRow['priority']

export const LIVE: Status[] = ['ouverte', 'prise_en_charge', 'repondue']
export const PRIORITIES: Priority[] = ['critique', 'haute', 'normale', 'basse']
export const ORIGINS = ['parole', 'appel', 'courrier'] as const
export const CATEGORIES = ['chambre', 'proprete', 'bruit', 'restauration', 'service', 'facturation', 'technique', 'securite', 'autre'] as const
export const REPLY_CHANNELS = ['de_vive_voix', 'telephone', 'email', 'courrier'] as const
export const GESTURES = ['remise', 'avoir', 'service_offert'] as const

export const STATUS_TONES: Record<Status, Tone> = {
  ouverte: 'warning', prise_en_charge: 'info', repondue: 'info', resolue: 'good', close: 'neutral',
}
export const PRIORITY_TONES: Record<Priority, Tone> = { critique: 'critical', haute: 'warning', normale: 'neutral', basse: 'neutral' }
export const GESTURE_TONES: Record<Schemas['ComplaintGesture']['status'], Tone> = {
  a_approuver: 'warning', accorde: 'info', refuse: 'critical', fait: 'good', abandonne: 'neutral',
}

/** Temps qui reste ou qui manque avant une échéance, dans l'unité la plus parlante. */
export function gap(dueAt: string, now: number): { late: boolean; unit: 'minutes' | 'hours' | 'days'; count: number } {
  const left = new Date(dueAt).getTime() - now
  const minutes = Math.max(1, Math.floor(Math.abs(left) / 60_000))
  const late = left < 0
  if (minutes < 60) return { late, unit: 'minutes', count: minutes }
  const hours = Math.floor(minutes / 60)
  return hours < 48 ? { late, unit: 'hours', count: hours } : { late, unit: 'days', count: Math.floor(hours / 24) }
}
