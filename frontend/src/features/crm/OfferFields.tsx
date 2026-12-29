import { useTranslation } from 'react-i18next'
import { CardTitle, Field } from '@/components/ui'
import type { Offered } from './MessagePreview'

/** Un geste promis porte ses conditions et sa date de fin (RG-CAM-08). */
export function OfferFields({ offer, onChange }: { offer: Offered; onChange: (offer: Offered) => void }) {
  const { t } = useTranslation()
  return (
    <section className="card space-y-4">
      <CardTitle>{t('campaigns.offerTitle')}</CardTitle>
      <p className="text-sm text-neutral-600">{t('campaigns.offerHelp')}</p>
      <Field label={t('campaigns.offer')} value={offer.offer} maxLength={200} autoComplete="off" onChange={(e) => onChange({ ...offer, offer: e.target.value })} />
      <Field label={t('campaigns.conditions')} value={offer.offer_conditions} maxLength={500} autoComplete="off" onChange={(e) => onChange({ ...offer, offer_conditions: e.target.value })} />
      <Field label={t('campaigns.until')} type="date" value={offer.offer_until ?? ''} onChange={(e) => onChange({ ...offer, offer_until: e.target.value || null })} />
    </section>
  )
}
