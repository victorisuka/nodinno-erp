import { useTranslation } from 'react-i18next'
import type { components } from '@/api/schema'

export type Mode = components['schemas']['PosOrderModeEnum']
/** Commandes sans table, attendues à une heure (4.7). */
export const SCHEDULED: Mode[] = ['a_emporter', 'en_chambre']

type Placed = { table_number?: string | null; mode: Mode; room?: string; contact_name?: string }

/** Où va la commande : la table, la chambre, la personne qui viendra la prendre, ou le comptoir. */
export function usePlaceName() {
  const { t } = useTranslation()
  return ({ table_number, mode, room, contact_name }: Placed) => {
    if (table_number) return t('pos.floor.table', { number: table_number })
    if (mode === 'en_chambre') return t('pos.room.room', { number: room })
    if (mode === 'a_emporter') return contact_name ? t('pos.scheduled.takeawayOf', { name: contact_name }) : t('pos.scheduled.takeaway')
    return t('pos.order.counter')
  }
}
