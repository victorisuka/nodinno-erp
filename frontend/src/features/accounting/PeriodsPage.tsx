import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Badge, Button, CardTitle, ErrorMessage, Field, Form, Loading } from '@/components/ui'
import { useHereQuery, useOrganisation, useOrgMutation } from '@/features/admin/api'
import { showDates } from '@/lib/dates'
import { PERIOD_TONES, useYears, type Check, type Period, type Year } from './model'
import { Seals } from './Seals'
import { LedgerFrame } from './shared'

/** E154 : exercices et périodes, contrôles, fermeture et réouverture à deux (Comptabilité, section 5). */
export function PeriodsPage() {
  const { t } = useTranslation()
  const { canHere } = useOrganisation()
  const years = useYears()
  const add = useOrgMutation<Year[]>(() => ({ path: 'accounting/fiscal-years', here: true, body: {} }))
  const next = years.data?.[0] && Number(years.data[0].ends_on.slice(0, 4)) + 1
  // Les mois se ferment dans l'ordre : seul le premier qui reste à fermer le propose.
  const due = years.data?.flatMap((y) => y.periods).filter((p) => p.kind === 'mois' && (p.status === 'ouverte' || p.needs_review))
    .sort((a, b) => a.starts_on.localeCompare(b.starts_on))[0]?.id
  const open = years.data?.filter((y) => y.status === 'ouvert').length ?? 0
  return (
    <LedgerFrame title={t('menu.accounting.periods')} help={t('accounting.period.help')} loading={years.isPending} error={years.error}>
      {(situation) => (
        <>
          {situation.ledger!.status !== 'actif' && <p>{t('accounting.period.preparing')}</p>}
          {years.data?.length === 0 && <p>{t('accounting.period.none')}</p>}
          <ErrorMessage error={add.error} />
          {canHere('ledger.manage') && situation.ledger!.status === 'actif' && open < 2 && next && (
            <Button disabled={add.isPending} onClick={() => { if (window.confirm(t('accounting.period.addYearConfirm', { year: next }))) add.mutate(undefined) }}>{t('accounting.period.addYear', { year: next })}</Button>
          )}
          {situation.ledger!.status === 'actif' && years.data && <Seals periods={years.data.flatMap((y) => y.periods).sort((a, b) => b.starts_on.localeCompare(a.starts_on))} />}
          {years.data?.map((year) => (
            <section key={year.id}>
              <CardTitle action={<Badge tone={year.status === 'ouvert' ? 'info' : 'good'}>{t(`accounting.period.yearStatus.${year.status}`)}</Badge>}>
                {showDates(t('accounting.yearFromTo', { start: year.starts_on, end: year.ends_on }))}
              </CardTitle>
              <ul className="divide-y">{year.periods.map((p) => <Line key={p.id} period={p} due={p.kind === 'inventaire' || p.id === due} active={situation.ledger!.status === 'actif'} today={situation.today} />)}</ul>
            </section>
          ))}
        </>
      )}
    </LedgerFrame>
  )
}

function Line({ period, due, active, today }: { period: Period; due: boolean; active: boolean; today: string }) {
  const { t, i18n } = useTranslation()
  const { canHere } = useOrganisation()
  const [panel, setPanel] = useState<'close' | 'reopen' | null>(null)
  const act = useOrgMutation<Year[], { action: string; body?: Record<string, unknown> }>(({ action, body }) => ({ path: `accounting/periods/${period.id}/${action}`, here: true, body: { version: period.version, ...body } }), () => setPanel(null))
  const month = new Date(`${period.starts_on}T00:00:00`).toLocaleDateString(i18n.language, { month: 'long', year: 'numeric' })
  const name = period.kind === 'inventaire' ? t('accounting.period.inventory') : month
  const asked = !!period.reopen_requested_at
  const over = period.ends_on < today
  const closable = due && active && over && (period.status === 'ouverte' || period.needs_review)
  return (
    <li className="space-y-3 py-3">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <p className="flex flex-wrap items-center gap-2">
            <strong className="first-letter:uppercase">{name}</strong>
            <Badge tone={PERIOD_TONES[period.status!]}>{t(`accounting.period.statuses.${period.status}`)}</Badge>
            {period.needs_review && <Badge tone="warning">{t('accounting.period.needsReview')}</Badge>}
            {asked && <Badge tone="warning">{t('accounting.period.asked')}</Badge>}
          </p>
          {period.closed_at && <p className="text-sm text-neutral-600">{showDates(t('accounting.period.closedBy', { name: period.closed_by, date: period.closed_at.slice(0, 10) }))}</p>}
          {Object.entries(period.justifications as Record<string, string>).map(([code, reason]) => <p key={code} className="text-sm text-neutral-600">{t('accounting.period.justified', { reason })}</p>)}
        </div>
        <div className="flex flex-wrap gap-2">
          {active && period.status === 'a_venir' && canHere('period.close') && <Button disabled={act.isPending} aria-label={t('accounting.period.openNamed', { name })} onClick={() => act.mutate({ action: 'open' })}>{t('accounting.period.open')}</Button>}
          {closable && canHere('period.close') && panel !== 'close' && <Button variant="primary" aria-label={t('accounting.period.closeNamed', { name })} onClick={() => setPanel('close')}>{t(period.needs_review ? 'accounting.period.review' : 'accounting.period.close')}</Button>}
          {active && period.status === 'fermee' && !asked && canHere('period.reopen') && panel !== 'reopen' && <Button aria-label={t('accounting.period.reopenNamed', { name })} onClick={() => setPanel('reopen')}>{t('accounting.period.reopen')}</Button>}
        </div>
      </div>
      {!panel && <ErrorMessage error={act.error} />}
      {panel === 'close' && <Closing period={period} pending={act.isPending} error={act.error} onCancel={() => setPanel(null)} onSubmit={(justifications) => act.mutate({ action: 'close', body: { justifications } })} />}
      {panel === 'reopen' && (
        <Form pending={act.isPending} error={act.error} submit={t('accounting.period.askReopen')} onSubmit={(v) => act.mutate({ action: 'reopen', body: { reason: v.reason } })}>
          <p className="text-sm text-neutral-600">{t('accounting.period.reopenHelp')}</p>
          <Field name="reason" label={t('accounting.period.reason')} maxLength={300} required />
          <Button onClick={() => setPanel(null)}>{t('common.cancel')}</Button>
        </Form>
      )}
      {asked && (
        <div className="space-y-2 rounded border border-amber-400 bg-amber-50 p-3 text-sm">
          <p>{t('accounting.period.askedBy', { name: period.reopen_requested_by, reason: period.reopen_reason })}</p>
          {period.requested_by_me && <p>{t('accounting.period.waitOther')}</p>}
          {canHere('period.reopen') && (
            <div className="flex flex-wrap gap-2">
              {!period.requested_by_me && <Button variant="primary" disabled={act.isPending} onClick={() => act.mutate({ action: 'reopen/confirm' })}>{t('accounting.period.grant')}</Button>}
              <Button disabled={act.isPending} onClick={() => act.mutate({ action: 'reopen/cancel' })}>{t(period.requested_by_me ? 'accounting.period.withdraw' : 'accounting.period.deny')}</Button>
            </div>
          )}
        </div>
      )}
    </li>
  )
}

/** Les contrôles d'abord : un point bloquant empêche, un avertissement se justifie (5.3). */
function Closing({ period, pending, error, onSubmit, onCancel }: { period: Period; pending: boolean; error: unknown; onSubmit: (justifications: Record<string, string>) => void; onCancel: () => void }) {
  const { t } = useTranslation()
  const checks = useHereQuery<Check[]>(`accounting/periods/${period.id}/checks`)
  if (checks.isPending) return <Loading />
  if (checks.error) return <ErrorMessage error={checks.error} />
  const cancel = <Button onClick={onCancel}>{t('common.cancel')}</Button>
  const text = (c: Check) => t(`accounting.checks.${c.code}`, { detail: c.detail })
  const blocking = checks.data.filter((c) => c.blocking)
  if (blocking.length > 0) {
    return (
      <div className="space-y-2">
        <ul>{blocking.map((c) => <li key={c.code} className="flex flex-wrap items-center gap-2"><Badge tone="critical">{t('accounting.checks.blocking')}</Badge> {text(c)}</li>)}</ul>
        {cancel}
      </div>
    )
  }
  return (
    <Form pending={pending} error={error} submit={t('accounting.period.confirmClose')} onSubmit={onSubmit}>
      <p className="text-sm text-neutral-600">{t('accounting.period.closeHelp')}</p>
      {checks.data.map((c) => (
        <div key={c.code} className="space-y-1">
          <p className="flex flex-wrap items-center gap-2"><Badge tone="warning">{t('accounting.checks.warning')}</Badge> {text(c)}</p>
          <Field name={c.code} label={t('accounting.period.justify')} maxLength={300} required />
        </div>
      ))}
      {cancel}
    </Form>
  )
}
