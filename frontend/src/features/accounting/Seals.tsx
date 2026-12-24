import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Badge, Button, CardTitle, ErrorMessage, Field, Form, Loading } from '@/components/ui'
import { useHereQuery, useOrganisation, useOrgMutation } from '@/features/admin/api'
import { Select } from '@/features/admin/shared'
import { showDates } from '@/lib/dates'
import type { BookSeal, Check, Period, Seals as Situation } from './model'
import { DownloadButton } from './shared'

const nameOf = (period: Period) => `${period.starts_on.slice(5, 7)}/${period.starts_on.slice(0, 4)}`

/** Clôture informatique : demandée par l'un, prononcée par l'autre, sans retour possible (5.2). */
export function Seals({ periods }: { periods: Period[] }) {
  const { t } = useTranslation()
  const { canHere } = useOrganisation()
  const seals = useHereQuery<Situation>('accounting/seals')
  const [asking, setAsking] = useState(false)
  if (seals.isPending) return <Loading />
  if (seals.error) return <ErrorMessage error={seals.error} />
  if (!seals.data) return null
  const { deadline, pending, seals: done } = seals.data
  const months = periods.filter((p) => p.kind === 'mois' && p.status === 'fermee')
  return (
    <section className="space-y-3">
      <CardTitle>{t('accounting.seal.title')}</CardTitle>
      <p className="text-sm text-neutral-600">{t('accounting.seal.help')}</p>
      {deadline && (
        <p className="flex flex-wrap items-center gap-2 text-sm">
          {(deadline.late || deadline.soon) && <Badge tone={deadline.late ? 'critical' : 'warning'}>{t(deadline.late ? 'accounting.seal.late' : 'accounting.seal.soon')}</Badge>}
          {showDates(t('accounting.seal.deadline', { period: deadline.period, date: deadline.due_on }))}
        </p>
      )}
      {pending && <Pending key={pending.id} seal={pending} />}
      {!pending && canHere('period.seal') && months.length > 0 && (asking
        ? <Asking months={months} onDone={() => setAsking(false)} />
        : <Button onClick={() => setAsking(true)}>{t('accounting.seal.prepare')}</Button>)}
      {done.length > 0 && <ul className="divide-y">{done.map((s) => <Sealed key={s.id} seal={s} />)}</ul>}
    </section>
  )
}

function Asking({ months, onDone }: { months: Period[]; onDone: () => void }) {
  const { t } = useTranslation()
  const [chosen, setChosen] = useState(months[0].id)
  const checks = useHereQuery<Check[]>(`accounting/periods/${chosen}/seal-checks`)
  const ask = useOrgMutation<Situation>(() => ({ path: 'accounting/seals', here: true, body: { period_id: chosen } }), onDone)
  return (
    <div className="space-y-3">
      <Select label={t('accounting.seal.through')} value={chosen} onChange={(e) => setChosen(e.target.value)}>
        {months.map((m) => <option key={m.id} value={m.id}>{nameOf(m)}</option>)}
      </Select>
      {checks.isPending && <Loading />}
      <ErrorMessage error={checks.error ?? ask.error} />
      {checks.data?.length === 0 && <p className="text-sm">{t('accounting.seal.ready')}</p>}
      {!!checks.data?.length && <ul className="space-y-2">{checks.data.map((c) => <li key={c.code} className="flex flex-wrap items-center gap-2"><Badge tone="critical">{t('accounting.checks.blocking')}</Badge> {t(`accounting.checks.${c.code}`, { detail: c.detail })}</li>)}</ul>}
      <div className="flex flex-wrap gap-2">
        {checks.data?.length === 0 && <Button variant="primary" disabled={ask.isPending} onClick={() => ask.mutate(undefined)}>{t('accounting.seal.ask')}</Button>}
        <Button onClick={onDone}>{t('common.cancel')}</Button>
      </div>
    </div>
  )
}

function Pending({ seal }: { seal: BookSeal }) {
  const { t } = useTranslation()
  const { canHere } = useOrganisation()
  const [typed, setTyped] = useState('')
  const act = useOrgMutation<Situation, string>((action) => ({ path: `accounting/seals/${seal.id}/${action}`, here: true, body: { version: seal.version } }))
  const mine = seal.requested_by_me
  const cancel = canHere('period.seal') && <Button disabled={act.isPending} onClick={() => act.mutate('cancel')}>{t(mine ? 'accounting.seal.withdraw' : 'accounting.seal.deny')}</Button>
  return (
    <div className="space-y-3 rounded border border-amber-400 bg-amber-50 p-3 text-sm">
      <p>{showDates(t('accounting.seal.askedBy', { name: seal.requested_by, period: seal.through, date: seal.requested_at.slice(0, 10) }))}</p>
      {mine || !canHere('period.seal') ? (
        <>
          {mine && <p>{t('accounting.seal.waitOther')}</p>}
          <ErrorMessage error={act.error} />
          {cancel}
        </>
      ) : (
        <Form pending={act.isPending || typed.trim() !== seal.through} error={act.error} submit={t(act.isPending ? 'accounting.seal.sealing' : 'accounting.seal.confirm')} onSubmit={() => act.mutate('confirm')}>
          <p><strong>{t('accounting.seal.warning')}</strong></p>
          <Field label={t('accounting.seal.type', { period: seal.through })} value={typed} onChange={(e) => setTyped(e.target.value)} autoComplete="off" required />
          {cancel}
        </Form>
      )}
    </div>
  )
}

function Sealed({ seal }: { seal: BookSeal }) {
  const { t } = useTranslation()
  const { canHere } = useOrganisation()
  return (
    <li className="space-y-2 py-3 text-sm">
      <p className="flex flex-wrap items-center gap-2"><strong>{t('accounting.seal.sealed', { period: seal.through })}</strong> <Badge tone="good">{t('accounting.period.statuses.cloturee')}</Badge></p>
      <p className="text-neutral-600">{showDates(t('accounting.seal.facts', { count: seal.entries, asked: seal.requested_by, name: seal.sealed_by, date: seal.sealed_at!.slice(0, 10) }))}</p>
      <p className="break-all text-neutral-600">{t('accounting.seal.hash', { hash: seal.hash })}</p>
      {canHere('accounting_report.export') && <div className="flex flex-wrap gap-2">{seal.books.map((kind) => <DownloadButton key={kind} path={`accounting/seals/${seal.id}/books/${kind}`} label={t(`accounting.seal.books.${kind}`)} />)}</div>}
    </li>
  )
}
