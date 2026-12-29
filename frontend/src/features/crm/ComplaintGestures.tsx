import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Badge, Button, CardTitle, ErrorMessage, Field } from '@/components/ui'
import { useOrgMutation } from '@/features/admin/api'
import { Select } from '@/features/admin/shared'
import { amount } from '@/features/socle/billing'
import { GESTURES, GESTURE_TONES, LIVE, type Complaint, type Options } from './complaints'

/** Gestes commerciaux : le dossier les demande, la facturation ou le service concerné les réalise. */
export function ComplaintGestures({ row, options }: { row: Complaint; options?: Options }) {
  const { t } = useTranslation()
  const [asking, setAsking] = useState(false)
  const may = LIVE.includes(row.status) && !!row.owner_id && !!options && !row.gestures.some((g) => g.status === 'a_approuver')
  const ask = useOrgMutation<Complaint, Record<string, unknown>>((body) => ({ path: `crm/complaints/${row.id}/gestures`, here: true, body: { version: row.version, ...body } }), () => setAsking(false))
  if (!may && row.gestures.length === 0) return null
  return (
    <section className="card space-y-3">
      <CardTitle action={may && <Button onClick={() => setAsking(!asking)}>{t(asking ? 'common.cancel' : 'complaints.newGesture')}</Button>}>{t('complaints.gestures')}</CardTitle>
      {row.gestures.length === 0 && !asking && <p className="text-sm text-neutral-600">{t('complaints.noGesture')}</p>}
      <ul className="divide-y">{row.gestures.map((g) => <Line key={g.id} gesture={g} />)}</ul>
      {asking && options && (
        <form className="space-y-3" onSubmit={(e) => { e.preventDefault(); ask.mutate(Object.fromEntries(new FormData(e.currentTarget))) }}>
          <Select name="kind" label={t('complaints.gesture')}>
            {GESTURES.map((g) => <option key={g} value={g}>{t(`complaints.gestureKinds.${g}`)}</option>)}
          </Select>
          <Field name="amount" type="number" min="0.01" step="0.01" inputMode="decimal" label={t('complaints.value', { currency: options.currency })} required />
          <Field name="reason" label={t('complaints.why')} required maxLength={300} />
          <p className="text-sm text-neutral-600">{Number(options.threshold) > 0 ? t('complaints.approvalAbove', { value: amount(options.threshold, options.currency) }) : t('complaints.approvalAlways')}</p>
          <ErrorMessage error={ask.error} />
          <Button type="submit" variant="primary" disabled={ask.isPending}>{t('complaints.askGesture')}</Button>
        </form>
      )}
    </section>
  )
}

function Line({ gesture: g }: { gesture: Complaint['gestures'][number] }) {
  const { t } = useTranslation()
  const end = useOrgMutation<Complaint, { name: 'done' | 'drop'; reference?: string }>(({ name, ...body }) => ({ path: `crm/gestures/${g.id}/${name}`, here: true, body: name === 'done' ? body : {} }))
  return (
    <li className="space-y-2 py-3">
      <p className="flex flex-wrap items-center gap-2">
        <strong>{t(`complaints.gestureKinds.${g.kind}`)}</strong> <span className="tabular-nums">{amount(g.amount, g.currency)}</span>
        <Badge tone={GESTURE_TONES[g.status]}>{t(`complaints.gestureStatuses.${g.status}`)}</Badge>
      </p>
      <p className="text-sm text-neutral-600">{[g.reason, g.requested_by, g.reference && t('complaints.doneUnder', { reference: g.reference })].filter(Boolean).join(' · ')}</p>
      {g.status === 'accorde' && (
        <form className="flex flex-wrap items-end gap-2" onSubmit={(e) => { e.preventDefault(); end.mutate({ name: 'done', reference: String(new FormData(e.currentTarget).get('reference')) }) }}>
          <div className="grow"><Field name="reference" label={t(`complaints.references.${g.kind}`)} required maxLength={100} /></div>
          <Button type="submit" variant="primary" disabled={end.isPending}>{t('complaints.gestureDone')}</Button>
        </form>
      )}
      {['a_approuver', 'accorde'].includes(g.status) && <Button disabled={end.isPending} onClick={() => { if (window.confirm(t('complaints.confirmDrop'))) end.mutate({ name: 'drop' }) }}>{t('complaints.dropGesture')}</Button>}
      <ErrorMessage error={end.error} />
    </li>
  )
}
