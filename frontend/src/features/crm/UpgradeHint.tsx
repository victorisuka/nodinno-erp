import { useTranslation } from 'react-i18next'
import type { components } from '@/api/schema'
import { useHereQuery, useOrganisation } from '@/features/admin/api'

/** Surclassement du membre : montré seulement si une chambre reste libre à la vente (RG-FID-10). */
export function UpgradeHint({ reservationId }: { reservationId: string }) {
  const { t } = useTranslation()
  const { canHere } = useOrganisation()
  const { data } = useHereQuery<components['schemas']['LoyaltyUpgrade']>(`crm/loyalty/upgrades/${reservationId}`, canHere('loyalty_account.view'))
  if (!data?.level || !data.rooms.length) return null
  return <p className="text-sm">{t('points.upgrade', { level: data.level, rooms: data.rooms.map((r) => t('points.upgradeRoom', { name: r.name, count: r.free })).join(', ') })}</p>
}
