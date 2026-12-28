import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { Badge, Button, CardTitle, ErrorMessage, Field, Loading } from '@/components/ui'
import { useOrgMutation, useOrgQuery } from '@/features/admin/api'
import { Select } from '@/features/admin/shared'
import { showDates } from '@/lib/dates'
import { LEAVE_TONES, days, type LeavePreview, type OwnLeave, type OwnLeaveRow } from './model'
import { Balances } from './shared'

/** E225 : ses soldes, ses demandes, et une nouvelle demande dont l'effet se lit avant l'envoi. */
export function OwnLeaveSection() {
  const { t } = useTranslation()
  const [asking, setAsking] = useState(false)
  const found = useOrgQuery<OwnLeave>('hr/me/leave')
  const mine = found.data
  return (
    <section className="space-y-4">
      <CardTitle action={mine && mine.types.length > 0 && <Button variant="primary" onClick={() => setAsking(!asking)}>{t(asking ? 'common.cancel' : 'hr.leave.ask')}</Button>}>{t('hr.leave.mine')}</CardTitle>
      {found.isPending && <Loading />}
      <ErrorMessage error={found.error} />
      {mine && (
        <>
          <Balances rows={mine.balances} />
          {asking && <AskForm mine={mine} onDone={() => setAsking(false)} />}
          {mine.requests.length === 0 && <p>{t('hr.leave.noRequest')}</p>}
          <ul className="divide-y">{mine.requests.map((row) => <Mine key={row.id} row={row} today={mine.today} />)}</ul>
        </>
      )}
    </section>
  )
}

function AskForm({ mine, onDone }: { mine: OwnLeave; onDone: () => void }) {
  const { t } = useTranslation()
  const [form, setForm] = useState({ type_id: '', starts_on: '', ends_on: '' })
  // Seule la dernière réponse compte : `data` suit l'aperçu demandé en dernier.
  const look = useOrgMutation<LeavePreview, typeof form>((body) => ({ path: 'hr/me/leave/preview', body, reads: true }))
  const seen = look.data
  const send = useOrgMutation<OwnLeaveRow>(() => ({ path: 'hr/me/leave', body: form }), onDone)
  const type = mine.types.find((x) => x.id === form.type_id)

  function change(values: Partial<typeof form>) {
    const next = { ...form, ...values }
    // Une seule journée est le cas courant : la fin suit le début tant qu'elle le précède.
    if (next.starts_on && next.ends_on < next.starts_on) next.ends_on = next.starts_on
    setForm(next)
    look.reset()
    send.reset()
    if (next.type_id && next.starts_on && next.ends_on) look.mutate(next)
  }

  return (
    <form className="card space-y-4" aria-label={t('hr.leave.ask')} onSubmit={(e) => { e.preventDefault(); send.mutate(undefined) }}>
      <Select label={t('hr.leave.type')} required value={form.type_id} onChange={(e) => change({ type_id: e.target.value })}>
        <option value="">{t('hr.choose')}</option>
        {mine.types.map((x) => <option key={x.id} value={x.id}>{x.name}</option>)}
      </Select>
      <div className="flex flex-wrap gap-3">
        <Field type="date" label={t('hr.leave.first')} required value={form.starts_on} onChange={(e) => change({ starts_on: e.target.value })} />
        <Field type="date" label={t('hr.leave.last')} required min={form.starts_on} value={form.ends_on} onChange={(e) => change({ ends_on: e.target.value })} />
      </div>
      {type?.proof === 'certificat' && <p className="text-sm text-neutral-600">{t('hr.leave.medicalHelp')}</p>}
      {(type?.proof === 'justificatif' || type?.proof === 'accord_ecrit') && <p className="text-sm text-neutral-600">{t('hr.leave.proofHelp')}</p>}
      {seen && (
        <div role="status" className="space-y-1">
          {seen.days && <p><strong>{t('hr.leave.counted', { count: Number(seen.days), days: days(seen.days) })}.</strong>{seen.left !== null && ` ${t('hr.leave.after', { before: days(seen.available), left: days(seen.left) })}`}</p>}
          {seen.code && <p className="text-red-700">{seen.message}</p>}
        </div>
      )}
      {seen && !seen.code && mine.can_delegate && <p className="text-sm">{t('hr.leave.delegateHelp')} <Link className="underline" to="/approbations">{t('hr.leave.delegate')}</Link></p>}
      <ErrorMessage error={look.error ?? send.error} />
      <Button type="submit" variant="primary" disabled={!seen || !!seen.code || send.isPending}>{t('hr.leave.send')}</Button>
    </form>
  )
}

function Mine({ row, today }: { row: OwnLeaveRow; today: string }) {
  const { t } = useTranslation()
  const [asking, setAsking] = useState(false)
  const act = useOrgMutation<OwnLeaveRow, 'withdraw' | 'accept'>((what) => ({ path: `hr/me/leave/${row.id}/${what}`, body: { version: row.version } }), () => setAsking(false))
  const status = row.status ?? 'soumise'
  const open = status === 'soumise' || status === 'a_revoir'
  const stoppable = open || (row.status === 'approuvee' && !row.cancel_asked && row.ends_on >= today)
  return (
    <li className="space-y-2 py-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <p><strong>{row.type}</strong> · {showDates(t('hr.fromTo', { start: row.starts_on, end: row.ends_on }))}<br /><span className="text-sm text-neutral-600">{t('hr.leave.counted', { count: Number(row.days), days: days(row.days) })}</span></p>
        <Badge tone={LEAVE_TONES[status]}>{t(`hr.leave.statuses.${status}`)}</Badge>
      </div>
      {row.answer && <p className="text-sm">{t('hr.leave.answered', { reason: row.answer })}</p>}
      {row.status === 'a_revoir' && (
        <div className="flex flex-wrap items-center gap-3 rounded border border-amber-400 bg-amber-50 p-3">
          <p>{showDates(t('hr.leave.offered', { start: row.offered_starts_on, end: row.offered_ends_on }))}</p>
          <Button variant="primary" disabled={act.isPending} onClick={() => act.mutate('accept')}>{t('hr.leave.acceptDates')}</Button>
        </div>
      )}
      {row.cancel_asked && <p className="text-sm">{t('hr.leave.cancelWaiting')}</p>}
      {row.proof_on && <p className="text-sm text-neutral-600">{showDates(t('hr.leave.proofReceived', { date: row.proof_on }))}</p>}
      <ErrorMessage error={act.error} />
      {stoppable && (asking
        ? (
          <div className="flex flex-wrap items-center gap-3">
            <p>{t(open ? 'hr.leave.withdrawConfirm' : 'hr.leave.askCancelConfirm')}</p>
            <Button variant="danger" disabled={act.isPending} onClick={() => act.mutate('withdraw')}>{t(open ? 'hr.leave.withdraw' : 'hr.leave.askCancel')}</Button>
            <Button onClick={() => setAsking(false)}>{t('common.close')}</Button>
          </div>
        )
        : <Button onClick={() => setAsking(true)}>{t(open ? 'hr.leave.withdraw' : 'hr.leave.askCancel')}</Button>)}
    </li>
  )
}
