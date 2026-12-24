import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useSearchParams } from 'react-router'
import { Badge, Button, CardTitle, ErrorMessage, Field, Form, Loading } from '@/components/ui'
import { useHereQuery, useOrganisation, useOrgMutation } from '@/features/admin/api'
import { Select } from '@/features/admin/shared'
import { amount } from '@/features/socle/billing'
import { showDates } from '@/lib/dates'
import { InventoryWorks } from './InventoryWorks'
import { useYears, type YearClosing } from './model'
import { DownloadButton, LedgerFrame } from './shared'
import { YearOpening } from './YearOpening'

const VIEWS = ['etapes', 'travaux', 'a_nouveaux'] as const

/** Inventaire et clôture annuelle : chaque étape attend la précédente (Comptabilité, 12.2 et 12.3). */
export function YearClosingPage() {
  const { t } = useTranslation()
  const years = useYears()
  const [params, setParams] = useSearchParams()
  const change = (name: string, value: string) => {
    const next = new URLSearchParams(params)
    next.set(name, value)
    setParams(next, { replace: true })
  }
  // Le plus ancien exercice encore ouvert : c'est lui qui reste à clôturer.
  const oldest = years.data && ([...years.data].reverse().find((y) => y.status === 'ouvert') ?? years.data[0])
  const chosen = years.data?.find((y) => y.id === params.get('exercice')) ?? oldest
  const view = VIEWS.find((v) => v === params.get('view')) ?? 'etapes'
  return (
    <LedgerFrame title={t('menu.accounting.closing')} help={t('accounting.closing.help')} loading={years.isPending} error={years.error}>
      {(situation) => {
        if (situation.ledger!.status !== 'actif') return <p>{t('accounting.entry.inactive')}</p>
        if (!chosen) return <p>{t('accounting.period.none')}</p>
        return (
          <>
            <Select label={t('accounting.closing.year')} value={chosen.id} onChange={(e) => change('exercice', e.target.value)}>
              {years.data!.map((y) => <option key={y.id} value={y.id}>{y.ends_on.slice(0, 4)} ({t(`accounting.period.yearStatus.${y.status}`)})</option>)}
            </Select>
            <div className="flex flex-wrap gap-2">
              {VIEWS.map((v) => <button key={v} type="button" aria-pressed={view === v} className="tab min-h-11" onClick={() => change('view', v)}>{t(`accounting.closing.views.${v}`)}</button>)}
            </div>
            <Chosen key={chosen.id} id={chosen.id} view={view} today={situation.today} />
          </>
        )
      }}
    </LedgerFrame>
  )
}

function Chosen({ id, view, today }: { id: string; view: (typeof VIEWS)[number]; today: string }) {
  const found = useHereQuery<YearClosing>(`accounting/fiscal-years/${id}/closing`)
  if (found.isPending) return <Loading />
  if (found.error) return <ErrorMessage error={found.error} />
  if (view === 'travaux') return <InventoryWorks year={found.data} />
  if (view === 'a_nouveaux') return <YearOpening year={found.data} today={today} />
  return <Steps year={found.data} />
}

function Steps({ year }: { year: YearClosing }) {
  const { t } = useTranslation()
  const { canHere } = useOrganisation()
  const name = year.ends_on.slice(0, 4)
  return (
    <>
      <section className="space-y-2 text-sm">
        <p className="flex flex-wrap items-center gap-2">
          <Badge tone={year.closed ? 'good' : 'info'}>{t(`accounting.period.yearStatus.${year.closed ? 'cloture' : 'ouvert'}`)}</Badge>
          {t(Number(year.result) < 0 ? 'accounting.closing.loss' : 'accounting.closing.profit', { amount: amount(Math.abs(Number(year.result)), year.currency) })}
        </p>
        {!year.closed && (
          <p className="flex flex-wrap items-center gap-2">
            {year.days_left < 60 && <Badge tone={year.days_left < 0 ? 'critical' : 'warning'}>{t(year.days_left < 0 ? 'accounting.seal.late' : 'accounting.seal.soon')}</Badge>}
            {showDates(t('accounting.closing.due', { date: year.due_on }))}
          </p>
        )}
      </section>
      {!year.closed && (
        <section>
          <CardTitle>{t('accounting.closing.steps')}</CardTitle>
          <ol className="divide-y">
            {year.steps.map((step, i) => (
              <li key={step.code} className="space-y-2 py-3">
                <p className="flex flex-wrap items-center gap-2">
                  <strong>{i + 1}. {t(`accounting.closing.step.${step.code}`)}</strong>
                  <Badge tone={step.done ? 'good' : step.open ? 'info' : 'neutral'}>{t(`accounting.closing.${step.done ? 'done' : step.open ? 'todo' : 'later'}`)}</Badge>
                </p>
                <ul className="space-y-1 text-sm">
                  {year.checks.filter((c) => c.step === step.code).map((c) => (
                    <li key={c.code} className="flex flex-wrap items-center gap-2">
                      <Badge tone={c.blocking ? 'critical' : 'warning'}>{t(c.blocking ? 'accounting.checks.blocking' : 'accounting.closing.toJustify')}</Badge> {t(`accounting.closing.checks.${c.code}`, { detail: c.detail, defaultValue: t(`accounting.checks.${c.code}`, { detail: c.detail }) })}
                    </li>
                  ))}
                </ul>
                {step.code === 'mois' && !step.done && canHere('period.view') && <Link className="text-sm underline" to="/exercices">{t('menu.accounting.periods')}</Link>}
                {step.code === 'travaux' && step.open && <Link className="text-sm underline" to={`?exercice=${year.id}&view=travaux`}>{t('accounting.closing.views.travaux')}</Link>}
                {step.code === 'revision' && step.open && <Review year={year} />}
                {step.code === 'cloture' && (year.pending ? <Pending key={year.pending.version} year={year} /> : step.open && canHere('fiscal_year.close') && <Asking year={year} />)}
              </li>
            ))}
          </ol>
        </section>
      )}
      {year.done && (
        <section className="space-y-2 text-sm">
          <CardTitle>{t('accounting.closing.sealed', { year: name })}</CardTitle>
          <p>{showDates(t('accounting.closing.facts', { asked: year.done.requested_by, name: year.done.sealed_by, date: year.done.sealed_at.slice(0, 10) }))}</p>
          {year.done.result_entry && <p>{t('accounting.closing.resultEntry', { reference: year.done.result_entry })}</p>}
          {Object.entries(year.done.justifications).map(([code, reason]) => <p key={code} className="text-neutral-600">{t('accounting.period.justified', { reason })}</p>)}
          <p className="break-all text-neutral-600">{t('accounting.seal.hash', { hash: year.done.hash })}</p>
        </section>
      )}
      {canHere('accounting_report.export') && (
        <section className="space-y-3">
          <CardTitle>{t(year.closed ? 'accounting.closing.kept' : 'accounting.closing.drafts')}</CardTitle>
          <div className="flex flex-wrap gap-2">
            {(['livre-inventaire', 'flux-et-notes', 'a-nouveaux'] as const).map((kind) => <DownloadButton key={kind} path={`accounting/fiscal-years/${year.id}/books/${kind}`} label={t(`accounting.seal.books.${kind}`)} />)}
          </div>
          {year.closed && canHere('period.view') && <p className="text-sm"><Link className="underline" to="/exercices">{t('accounting.closing.otherBooks')}</Link></p>}
        </section>
      )}
    </>
  )
}

const useStep = (year: YearClosing, action: string, onDone?: () => void) =>
  useOrgMutation<YearClosing, Record<string, unknown>>((body) => ({ path: `accounting/fiscal-years/${year.id}/${action}`, here: true, body }), onDone)

function Review({ year }: { year: YearClosing }) {
  const { t } = useTranslation()
  const { canHere } = useOrganisation()
  const act = useStep(year, 'review')
  const stale = year.checks.some((c) => c.step === 'revision')
  return (
    <div className="space-y-3 text-sm">
      {year.reviewed_at && <p>{showDates(t('accounting.closing.reviewed', { name: year.reviewed_by, date: year.reviewed_at.slice(0, 10) }))} {year.review_note}</p>}
      {year.missing_notes.length > 0 && <p className="flex flex-wrap items-center gap-2"><Badge tone="warning">{t('accounting.checks.warning')}</Badge> <Link className="underline" to="/etats-financiers?view=notes">{t('accounting.closing.missingNotes', { names: year.missing_notes.join(', ') })}</Link></p>}
      {stale && canHere('fiscal_year.close') && (
        <Form pending={act.isPending} error={act.error} submit={t('accounting.closing.review')} onSubmit={(v) => act.mutate({ note: v.note })}>
          <p>{t('accounting.closing.reviewHelp')}</p>
          <Field name="note" label={t('accounting.closing.reviewNote')} maxLength={500} />
        </Form>
      )}
    </div>
  )
}

function Asking({ year }: { year: YearClosing }) {
  const { t } = useTranslation()
  const act = useStep(year, 'closing')
  const warnings = year.checks.filter((c) => !c.blocking)
  if (year.result_accounts.length === 0) return <p className="text-sm">{t('accounting.closing.noResultAccount')}</p>
  return (
    <Form pending={act.isPending} error={act.error} submit={t('accounting.closing.ask')} onSubmit={({ result_account_id, ...justifications }) => act.mutate({ result_account_id, justifications })}>
      <p className="text-sm">{t('accounting.closing.askHelp')}</p>
      <Select name="result_account_id" label={t('accounting.closing.resultAccount')} defaultValue={year.result_accounts[0].id}>
        {year.result_accounts.map((a) => <option key={a.id} value={a.id}>{a.number} {a.label}</option>)}
      </Select>
      {warnings.map((c) => <Field key={c.code} name={c.code} label={t('accounting.closing.justify', { what: t(`accounting.closing.checks.${c.code}`, { detail: c.detail, defaultValue: t(`accounting.checks.${c.code}`, { detail: c.detail }) }) })} maxLength={300} required />)}
    </Form>
  )
}

function Pending({ year }: { year: YearClosing }) {
  const { t } = useTranslation()
  const { canHere } = useOrganisation()
  const [typed, setTyped] = useState('')
  const pending = year.pending!
  const name = year.ends_on.slice(0, 4)
  const confirm = useStep(year, 'closing/confirm')
  const cancel = useStep(year, 'closing/cancel')
  const body = { version: pending.version }
  const may = canHere('fiscal_year.close')
  const refuse = may && <Button disabled={cancel.isPending || confirm.isPending} onClick={() => cancel.mutate(body)}>{t(pending.requested_by_me ? 'accounting.seal.withdraw' : 'accounting.seal.deny')}</Button>
  return (
    <div className="space-y-3 rounded border border-amber-400 bg-amber-50 p-3 text-sm">
      <p>{showDates(t('accounting.closing.askedBy', { name: pending.requested_by, year: name, date: pending.requested_at.slice(0, 10) }))}</p>
      {Object.entries(pending.justifications).map(([code, reason]) => <p key={code}>{t('accounting.period.justified', { reason })}</p>)}
      <ErrorMessage error={cancel.error} />
      {pending.requested_by_me || !may ? (
        <>
          <p>{t('accounting.seal.waitOther')}</p>
          {refuse}
        </>
      ) : (
        <Form pending={confirm.isPending || typed.trim() !== name} error={confirm.error} submit={t(confirm.isPending ? 'accounting.seal.sealing' : 'accounting.closing.confirm', { year: name })} onSubmit={() => confirm.mutate(body)}>
          <p><strong>{t('accounting.closing.warning')}</strong></p>
          <Field label={t('accounting.seal.type', { period: name })} value={typed} onChange={(e) => setTyped(e.target.value)} autoComplete="off" required />
          {refuse}
        </Form>
      )}
    </div>
  )
}
