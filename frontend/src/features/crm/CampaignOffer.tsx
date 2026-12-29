import { useTranslation } from 'react-i18next'
import { ApiError } from '@/api/client'
import type { components } from '@/api/schema'
import { ErrorMessage } from '@/components/ui'
import { useHereQuery, useOrganisation } from '@/features/admin/api'
import { showDates } from '@/lib/dates'

type Found = components['schemas']['CampaignOffer']

/** Le geste promis par un code, pour qui prend la réservation (RG-CAM-08). */
export function CampaignOffer({ code }: { code: string }) {
  const { t } = useTranslation()
  const { canHere } = useOrganisation()
  const may = canHere('customer_profile.view_summary')
  const found = useHereQuery<Found>(`crm/campaigns/offer?${new URLSearchParams({ code })}`, may && !!code)
  if (!may || !code) return null
  if (found.error instanceof ApiError && found.error.status === 404) return <p className="text-sm text-amber-800" role="status">{t('campaigns.unknownCode')}</p>
  if (found.error) return <ErrorMessage error={found.error} />
  const row = found.data
  if (!row) return null
  return (
    <p className="text-sm" role="status">
      <strong>{row.name}</strong> ({row.establishment}){' : '}
      {row.offer ? [row.offer, row.offer_conditions, t('campaigns.validUntil', { date: showDates(row.offer_until ?? '') })].join(' · ') : t('campaigns.noOffer')}
    </p>
  )
}
