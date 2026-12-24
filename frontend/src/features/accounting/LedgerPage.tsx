import { useState, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { Badge, Button, CardTitle, ErrorMessage, Field, Form, LinkButton } from '@/components/ui'
import { useOrganisation, useOrgMutation } from '@/features/admin/api'
import { AdminPage } from '@/features/admin/shared'
import { showDates } from '@/lib/dates'
import { ImportPanel } from './ImportPanel'
import { OpeningPanel } from './OpeningPanel'
import { useSituation, useYears, type Situation, type Year } from './model'
import { Company } from './shared'

/** E151 : ouvrir le dossier de la société, puis le suivre (Comptabilité, 4.1). */
export function LedgerPage() {
  const { t } = useTranslation()
  const { establishmentId } = useOrganisation()
  const situation = useSituation()
  const title = t('menu.accounting.ledger')
  if (!establishmentId) return <AdminPage title={title}><p>{t('context.chooseEstablishment')}</p></AdminPage>
  const data = situation.data
  return (
    <AdminPage title={title} subtitle={data && <Company situation={data} />} loading={situation.isPending} error={situation.error}>
      {data && !data.ledger && <Opening situation={data} />}
      {data?.ledger && (data.ledger.status === 'actif' ? <><Active situation={data} /><OpeningPanel situation={data} /></> : <Assistant situation={data} />)}
    </AdminPage>
  )
}

function Opening({ situation }: { situation: Situation }) {
  const { t } = useTranslation()
  const { canHere } = useOrganisation()
  const open = useOrgMutation<Situation>(() => ({ path: 'accounting/ledger', here: true }))
  return (
    <section className="space-y-3">
      <CardTitle>{t('accounting.open.title', { name: situation.legal_entity })}</CardTitle>
      <p>{t('accounting.open.help', { places: situation.establishments.join(', ') })}</p>
      <ErrorMessage error={open.error} />
      {canHere('ledger.manage')
        ? <Button variant="primary" disabled={open.isPending} onClick={() => open.mutate(undefined)}>{t('accounting.open.submit')}</Button>
        : <p className="text-sm text-neutral-600">{t('accounting.open.noRight')}</p>}
    </section>
  )
}

function Step({ number, title, state, children }: { number: number; title: string; state: 'done' | 'todo' | 'later'; children: ReactNode }) {
  const { t } = useTranslation()
  return (
    <section className="space-y-3">
      <CardTitle action={<Badge tone={state === 'done' ? 'good' : state === 'todo' ? 'warning' : 'neutral'}>{t(`accounting.steps.${state}`)}</Badge>}>
        {number}. {title}
      </CardTitle>
      {children}
    </section>
  )
}

function Assistant({ situation }: { situation: Situation }) {
  const { t } = useTranslation()
  const { canHere } = useOrganisation()
  const manage = canHere('ledger.manage')
  const years = useYears(canHere('period.view'))
  const missing = new Set(situation.checks.map((c) => c.code))
  const activate = useOrgMutation<Situation>(() => ({ path: 'accounting/ledger/activate', here: true, body: { version: situation.ledger!.version } }))
  const blocked = situation.checks.some((c) => c.blocking)
  return (
    <>
      <Step number={1} title={t('accounting.steps.framework')} state="done">
        <p>{t('accounting.steps.frameworkHelp')}</p>
        <p className="text-sm text-neutral-600">{t('accounting.steps.fiscalWarning')}</p>
      </Step>
      <Step number={2} title={t('accounting.steps.year')} state={missing.has('EXERCICE_ABSENT') ? 'todo' : 'done'}>
        <p>{t('accounting.steps.currency', { currency: situation.currency })}</p>
        <ErrorMessage error={years.error} />
        {years.data?.[0] && <p><strong>{yearText(years.data[0], t)}</strong></p>}
        {manage && years.data && <FirstYear key={years.data[0]?.id ?? 'new'} today={situation.today} year={years.data[0]} />}
      </Step>
      <Step number={3} title={t('accounting.steps.accounts')} state={missing.has('PLAN_VIDE') ? 'todo' : 'done'}>
        {situation.accounts > 0 && <p>{t('accounting.steps.accountsCount', { count: situation.accounts })}</p>}
        {manage && <ImportPanel />}
        <div className="flex flex-wrap gap-2">
          {situation.accounts > 0 && <LinkButton to="/plan-comptable">{t('menu.accounting.accounts')}</LinkButton>}
          <LinkButton to="/journaux-comptables">{t('menu.accounting.journals')}</LinkButton>
        </div>
      </Step>
      <Step number={4} title={t('accounting.steps.links')} state="later"><p className="text-sm text-neutral-600">{t('accounting.steps.linksHelp')}</p></Step>
      <Step number={5} title={t('accounting.steps.balances')} state="later"><p className="text-sm text-neutral-600">{t('accounting.steps.balancesHelp')}</p></Step>
      <Step number={6} title={t('accounting.steps.activate')} state="todo">
        <Checks situation={situation} />
        <p>{t('accounting.steps.activateHelp', { currency: situation.currency })}</p>
        <ErrorMessage error={activate.error} />
        {manage && (
          <Button variant="primary" disabled={blocked || activate.isPending}
            onClick={() => { if (window.confirm(t('accounting.steps.activateConfirm', { name: situation.legal_entity, currency: situation.currency }))) activate.mutate(undefined) }}>
            {t('accounting.steps.activateSubmit')}
          </Button>
        )}
      </Step>
    </>
  )
}

function Checks({ situation }: { situation: Situation }) {
  const { t } = useTranslation()
  if (situation.checks.length === 0) return null
  return (
    <ul className="space-y-2">
      {situation.checks.map((c) => (
        <li key={c.code} className="flex flex-wrap items-center gap-2">
          <Badge tone={c.blocking ? 'critical' : 'warning'}>{t(c.blocking ? 'accounting.checks.blocking' : 'accounting.checks.warning')}</Badge>
          {t(`accounting.checks.${c.code}`, { detail: c.detail })}
        </li>
      ))}
    </ul>
  )
}

const yearText = (year: Year, t: (key: string, values: Record<string, string>) => string) =>
  showDates(t(year.kept_from === year.starts_on ? 'accounting.yearFromTo' : 'accounting.yearTakenOver', { start: year.starts_on, end: year.ends_on, kept: year.kept_from }))

/** Société existante : l'année civile, reprise à un mois donné. Société nouvelle : sa date de création. */
function FirstYear({ today, year }: { today: string; year?: Year }) {
  const { t } = useTranslation()
  const january = `${today.slice(0, 4)}-01-01`
  const [created, setCreated] = useState(!!year && !year.starts_on.endsWith('-01-01'))
  const [start, setStart] = useState(created ? year!.starts_on : '')
  const save = useOrgMutation<Year[], Record<string, string>>((v) => ({
    path: 'accounting/fiscal-years', here: true,
    body: created
      ? { starts_on: v.starts_on, extended: v.extended === 'on' }
      : { starts_on: `${v.kept_from.slice(0, 4)}-01-01`, kept_from: `${v.kept_from}-01` },
  }))
  return (
    <Form pending={save.isPending} error={save.error} submit={t(year ? 'accounting.firstYear.change' : 'accounting.firstYear.submit')} onSubmit={save.mutate}>
      <fieldset className="space-y-1">
        <legend className="text-sm font-medium">{t('accounting.firstYear.question')}</legend>
        <label className="flex gap-2"><input type="radio" name="kind" checked={!created} onChange={() => setCreated(false)} /> {t('accounting.firstYear.existing')}</label>
        <label className="flex gap-2"><input type="radio" name="kind" checked={created} onChange={() => setCreated(true)} /> {t('accounting.firstYear.new')}</label>
      </fieldset>
      {created
        ? <Field name="starts_on" type="date" label={t('accounting.firstYear.createdOn')} value={start} onChange={(e) => setStart(e.target.value)} required />
        : <Field name="kept_from" type="month" label={t('accounting.firstYear.keptFrom')} defaultValue={(year?.kept_from ?? january).slice(0, 7)} pattern="[0-9]{4}-[0-9]{2}" required />}
      {created && Number(start.slice(5, 7)) >= 7 && (
        <label className="flex gap-2 text-sm"><input type="checkbox" name="extended" defaultChecked={!!year && year.starts_on.slice(0, 4) !== year.ends_on.slice(0, 4)} /> {t('accounting.firstYear.extended')}</label>
      )}
    </Form>
  )
}

function Active({ situation }: { situation: Situation }) {
  const { t } = useTranslation()
  const { canHere } = useOrganisation()
  return (
    <section className="space-y-4">
      <CardTitle>{t('accounting.active.title')}</CardTitle>
      <p>{t('accounting.active.places', { places: situation.establishments.join(', ') })}</p>
      <p>{showDates(t('accounting.active.since', { date: situation.ledger!.activated_at!.slice(0, 10), currency: situation.currency }))}</p>
      <Checks situation={situation} />
      <p className="text-sm text-neutral-600">{t('accounting.active.next')}</p>
      <div className="flex flex-wrap gap-2">
        <LinkButton to="/plan-comptable">{t('accounting.active.accounts', { count: situation.accounts })}</LinkButton>
        <LinkButton to="/journaux-comptables">{t('accounting.active.journals', { count: situation.journals })}</LinkButton>
        {canHere('period.view') && <LinkButton to="/exercices">{t('menu.accounting.periods')}</LinkButton>}
      </div>
    </section>
  )
}
