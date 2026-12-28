import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Badge, Button, ErrorMessage, Field, Form, Loading } from '@/components/ui'
import { useHereQuery, useOrgMutation } from '@/features/admin/api'
import { showDates } from '@/lib/dates'
import { LEAVE_TONES, days, isoToday, type LeaveDetail, type LeaveRow } from './model'
import { Balances } from './shared'

type Step = '' | 'refuse' | 'offer' | 'cancel' | 'proof'

/** Une absence et ce que la personne connectée peut en faire. Le motif caché se lit « Absent ». */
export function LeaveAnswer({ row }: { row: LeaveRow }) {
  const { t } = useTranslation()
  const [open, setOpen] = useState(false)
  const [step, setStep] = useState<Step>('')
  const act = useOrgMutation<LeaveRow, { what: string; body?: Record<string, unknown> }>(({ what, body }) => ({ path: `hr/leave-requests/${row.id}/${what}`, here: true, body: { version: row.version, ...body } }), () => setStep(''))
  const name = row.employee
  const go = (next: Step) => { act.reset(); setStep(step === next ? '' : next) }
  const granted = row.status === 'approuvee'
  const period = showDates(t('hr.fromTo', { start: row.starts_on, end: row.ends_on }))
  return (
    <li className="space-y-3 py-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <p><strong>{name}</strong> · {row.type || t('hr.leave.away')}<br />
          <span className="text-sm text-neutral-600">{period} · {t('hr.leave.counted', { count: Number(row.days), days: days(row.days) })} · {row.department}</span></p>
        <span className="flex flex-wrap items-center gap-2">
          {row.cancel_asked && <Badge tone="warning">{t('hr.leave.cancelAsked')}</Badge>}
          <Badge tone={LEAVE_TONES[row.status]}>{t(row.first_by && row.status === 'soumise' ? 'hr.leave.secondWaiting' : `hr.leave.statuses.${row.status}`)}</Badge>
          <Button aria-expanded={open} aria-label={t('hr.leave.seeNamed', { name })} onClick={() => setOpen(!open)}>{t(open ? 'common.close' : 'hr.leave.see')}</Button>
        </span>
      </div>
      {row.first_by && row.status === 'soumise' && <p className="text-sm">{t('hr.leave.firstBy', { name: row.first_by })}</p>}
      {row.status === 'a_revoir' && <p className="text-sm">{showDates(t('hr.leave.offered', { start: row.offered_starts_on, end: row.offered_ends_on }))}</p>}
      {open && <Around row={row} />}
      {open && row.proof && (row.proof_on
        ? <p className="text-sm">{showDates(t('hr.leave.proofReceived', { date: row.proof_on }))}</p>
        : <p className="flex flex-wrap items-center gap-3 text-sm">{t(`hr.leave.proofs.${row.proof}`)} <Button onClick={() => go('proof')}>{t('hr.leave.received')}</Button></p>)}
      <div className="flex flex-wrap gap-2">
        {row.can_answer && <Button variant="primary" aria-label={t('hr.leave.approveNamed', { name })} disabled={act.isPending} onClick={() => act.mutate({ what: 'approve' })}>{t('hr.leave.approve')}</Button>}
        {row.can_answer && <Button aria-label={t('hr.leave.refuseNamed', { name })} onClick={() => go('refuse')}>{t('hr.leave.refuse')}</Button>}
        {row.can_answer && <Button aria-label={t('hr.leave.offerNamed', { name })} onClick={() => go('offer')}>{t('hr.leave.offer')}</Button>}
        {row.can_cancel && !row.can_answer && (open || row.cancel_asked) && <Button aria-label={t('hr.leave.cancelNamed', { name })} onClick={() => go('cancel')}>{t('hr.leave.cancel')}</Button>}
      </div>
      {step === '' && <ErrorMessage error={act.error} />}
      {step !== '' && (
        <div className="card">
          {step === 'refuse' && (
            <Form submit={t('hr.leave.refuse')} pending={act.isPending} error={act.error} onSubmit={(v) => act.mutate({ what: 'refuse', body: v })}>
              <Field name="reason" label={t('hr.leave.reason')} maxLength={300} required />
            </Form>
          )}
          {step === 'offer' && (
            <Form submit={t('hr.leave.sendOffer')} pending={act.isPending} error={act.error} onSubmit={(v) => act.mutate({ what: 'offer', body: v })}>
              <Field name="starts_on" type="date" label={t('hr.leave.first')} defaultValue={row.starts_on} required />
              <Field name="ends_on" type="date" label={t('hr.leave.last')} defaultValue={row.ends_on} required />
              <Field name="reason" label={t('hr.leave.reasonOptional')} maxLength={300} />
            </Form>
          )}
          {step === 'cancel' && (
            <Form submit={t('hr.leave.cancel')} pending={act.isPending} error={act.error} onSubmit={(v) => act.mutate({ what: 'cancel', body: { back_on: v.back_on || null } })}>
              <p>{t(granted ? 'hr.leave.cancelHelp' : 'hr.leave.cancelOpenHelp')}</p>
              {granted && row.starts_on < row.ends_on && <Field name="back_on" type="date" label={t('hr.leave.backOn')} min={row.starts_on} max={row.ends_on} />}
            </Form>
          )}
          {step === 'proof' && (
            <Form submit={t('hr.save')} pending={act.isPending} error={act.error} onSubmit={(v) => act.mutate({ what: 'proof', body: v })}>
              <Field name="received_on" type="date" label={t('hr.leave.receivedOn')} defaultValue={isoToday()} max={isoToday()} required />
              <p className="text-sm text-neutral-600">{t('hr.leave.receivedHelp')}</p>
            </Form>
          )}
        </div>
      )}
    </li>
  )
}

/** Avant de répondre : absents du même service, créneaux libérés, besoins et solde. */
function Around({ row }: { row: LeaveRow }) {
  const { t } = useTranslation()
  const found = useHereQuery<LeaveDetail>(`hr/leave-requests/${row.id}`)
  if (found.isPending) return <Loading />
  if (!found.data) return <ErrorMessage error={found.error} />
  const { absent, shifts, uncovered, balance } = found.data
  return (
    <div className="space-y-2 text-sm">
      {balance && <Balances rows={[balance]} />}
      <p>{absent.length === 0 ? t('hr.leave.nobodyElse') : showDates(t('hr.leave.alsoAway', { names: absent.map((a) => `${a.employee} (${a.starts_on} – ${a.ends_on})`).join(', ') }))}</p>
      {row.status !== 'approuvee' && <p>{t('hr.leave.frees', { count: shifts })}</p>}
      {uncovered > 0 && <p className="text-red-700">{t('hr.leave.uncovered', { count: uncovered })}</p>}
    </div>
  )
}
