import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { CardTitle, ErrorMessage } from '@/components/ui'
import { useHereQuery } from '@/features/admin/api'
import { because, type Reasons } from './segments'

/** Un clic explique la présence : « 5 séjours terminés, le dernier le… » (6.3). */
export function WhySegment({ segmentId, customerId, label }: { segmentId: string; customerId: string; label: string }) {
  const { t } = useTranslation()
  const [open, setOpen] = useState(false)
  const why = useHereQuery<Reasons>(`crm/segments/${segmentId}/members/${customerId}`, open)
  return (
    <div className="text-sm">
      <button type="button" className="underline" aria-expanded={open} aria-label={label} onClick={() => setOpen(!open)}>{t('segments.whyShort')}</button>
      {open && why.isPending && <p>{t('common.loading')}</p>}
      {open && <ErrorMessage error={why.error} />}
      {open && why.data && (why.data.reasons.length
        ? <ul className="list-disc pl-5">{why.data.reasons.map((r, i) => <li key={i}>{because(r, why.data.labels, why.data.currency, t)}</li>)}</ul>
        : <p>{t('segments.noLonger')}</p>)}
    </div>
  )
}

/** Sur la fiche du client. */
export function CustomerSegments({ id }: { id: string }) {
  const { t } = useTranslation()
  const list = useHereQuery<{ id: string; name: string }[]>(`crm/profiles/${id}/segments`)
  return (
    <section className="space-y-3">
      <CardTitle>{t('segments.ofGuest')}</CardTitle>
      <ErrorMessage error={list.error} />
      {list.data?.length === 0 && <p>{t('segments.noneOfGuest')}</p>}
      <ul className="divide-y">
        {list.data?.map((s) => <li key={s.id} className="space-y-1 py-2"><strong>{s.name}</strong><WhySegment segmentId={s.id} customerId={id} label={t('segments.whyOne', { name: s.name })} /></li>)}
      </ul>
    </section>
  )
}
