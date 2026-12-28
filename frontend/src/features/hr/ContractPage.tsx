import { useState, type ReactNode } from 'react'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { Link, useParams } from 'react-router'
import { Badge, Button, CardTitle, ErrorMessage, Field, Form, Loading } from '@/components/ui'
import { DownloadButton } from '@/features/accounting/shared'
import { useHereQuery, useOrganisation, useOrgMutation } from '@/features/admin/api'
import { Select } from '@/features/admin/shared'
import { FileButton } from '@/features/maintenance/shared'
import { amount, upload } from '@/features/socle/billing'
import { showDates } from '@/lib/dates'
import { ContractForm } from './ContractForm'
import { TermsFields } from './contractFields'
import { END_REASONS, contractPhase, isoToday, termsBody, type Contract, type Issue, type Salary, type Terms } from './model'
import { ContractBadge, HrPage } from './shared'

const PAPERS = 'application/pdf,image/jpeg,image/png'

/** E218 : un contrat, ses avenants, sa signature et sa fin. */
export function ContractPage() {
  const { t } = useTranslation()
  const { id } = useParams()
  const { canHere } = useOrganisation()
  const query = useHereQuery<Contract>(`hr/contracts/${id}`)
  const row = query.data
  const phase = row && contractPhase(row)
  const draft = phase === 'preparation'
  const alive = phase === 'a_venir' || phase === 'actif' || phase === 'suspendu'
  return (
    <HrPage title={t('hr.contract.title')} subtitle={row && `${row.employee} · ${row.legal_entity}`} back={row ? `/salaries/${row.employee_id}` : '/salaries'} loading={query.isPending} error={query.error}>
      {row && (
        <>
          <Summary row={row} />
          {draft && <Draft row={row} />}
          {!draft && row.versions.map((v) => v.signed_on && <Conditions key={v.id} row={row} version={v} />)}
          {alive && <Amendment row={row} />}
          {(phase === 'actif' || phase === 'suspendu') && canHere('employment_contract.terminate') && <Ending row={row} />}
          {(draft || phase === 'a_venir') && canHere(draft ? 'employment_contract.create' : 'employment_contract.sign') && <Abandon row={row} />}
        </>
      )}
    </HrPage>
  )
}

function Fact({ label, children }: { label: string; children: ReactNode }) {
  return <div><dt className="text-sm text-neutral-600">{label}</dt><dd className="break-words">{children}</dd></div>
}

function Summary({ row }: { row: Contract }) {
  const { t } = useTranslation()
  const passed = (row.override_codes as string[] | undefined) ?? []
  return (
    <section className="space-y-3">
      <CardTitle action={<ContractBadge row={row} />}>{t(`hr.contract.kinds.${row.kind}`)}</CardTitle>
      <dl className="grid gap-x-8 gap-y-3 sm:grid-cols-2 lg:grid-cols-3">
        <Fact label={t('hr.startsOn')}>{showDates(row.starts_on)}</Fact>
        {row.ends_on && <Fact label={t('hr.contract.term')}>{showDates(row.ends_on)}</Fact>}
        {row.reason && <Fact label={t('hr.contract.reason')}>{row.reason}</Fact>}
        {row.trial_ends_on && <Fact label={t('hr.contract.trialEnds')}>{showDates(row.trial_ends_on)}</Fact>}
        {row.signed_on && <Fact label={t('hr.contract.signedOn')}>{showDates(row.signed_on)}</Fact>}
        {row.ended_on && <Fact label={t(row.status === 'termine' ? 'hr.contract.endedOn' : 'hr.contract.endAnnounced')}>{showDates(row.ended_on)}{row.end_reason && ` · ${t(`hr.contract.endReasons.${row.end_reason}`)}`}</Fact>}
      </dl>
      {row.suspensions.length > 0 && (
        <ul className="text-sm">{row.suspensions.map((s) => <li key={s.starts_on}>{showDates(s.resumed_on ? t('hr.contract.suspendedFromTo', { start: s.starts_on, end: s.resumed_on }) : t('hr.contract.suspendedSince', { start: s.starts_on }))}</li>)}</ul>
      )}
      {passed.length > 0 && <p className="text-sm">{t('hr.contract.overridden', { reason: row.override_reason })}</p>}
    </section>
  )
}

/** Salaire masqué : l'afficher est un geste, journalisé (12.3). */
function SalaryLine({ version }: { version: Terms }) {
  const { t } = useTranslation()
  const { canHere } = useOrganisation()
  const [shown, setShown] = useState<Salary | null>(null)
  const read = useOrgMutation<Salary>(() => ({ path: `hr/contract-versions/${version.id}/salary`, here: true }), setShown)
  if (!version.has_salary) return <>{t('hr.none')}</>
  if (shown?.salary) return <>{t('hr.contract.per', { amount: amount(shown.salary.amount, shown.salary.currency), frequency: t(`hr.contract.frequencies.${shown.salary.frequency}`) })}</>
  if (!canHere('employment_contract.view_salary')) return <>{t('hr.contract.hidden')}</>
  return <><Button disabled={read.isPending} onClick={() => read.mutate(undefined)}>{t('hr.contract.showSalary')}</Button><ErrorMessage error={read.error} /></>
}

function TermsList({ version }: { version: Terms }) {
  const { t } = useTranslation()
  const time = version.weekly_hours ? t('hr.contract.hours', { value: Number(version.weekly_hours).toLocaleString('fr-FR') }) : t('hr.contract.daysCount', { value: Number(version.weekly_days).toLocaleString('fr-FR') })
  return (
    <dl className="grid gap-x-8 gap-y-3 sm:grid-cols-2 lg:grid-cols-4">
      <Fact label={t('hr.position')}>{version.position}</Fact>
      {version.category && <Fact label={t('hr.config.category')}>{version.category}</Fact>}
      <Fact label={t('hr.contract.time')}>{time}</Fact>
      <Fact label={t('hr.contract.salary')}><SalaryLine version={version} /></Fact>
    </dl>
  )
}

/** Conditions signées : la version d'origine, puis chaque avenant. */
function Conditions({ row, version }: { row: Contract; version: Terms }) {
  const { t } = useTranslation()
  const { canHere } = useOrganisation()
  const path = `hr/contract-versions/${version.id}`
  return (
    <section className="space-y-3">
      <CardTitle action={version.id === row.current_version_id && row.status !== 'termine' && <Badge tone="good">{t('hr.contract.inForce')}</Badge>}>
        {version.number === 1 ? t('hr.contract.original') : showDates(t('hr.contract.amendmentOf', { number: (version.number ?? 1) - 1, date: version.effective_on }))}
      </CardTitle>
      {version.reason && <p>{version.reason}</p>}
      <TermsList version={version} />
      <p className="text-sm text-neutral-600">{showDates(t('hr.contract.signedBy', { date: version.signed_on, name: version.signed_by }))}</p>
      <div className="flex flex-wrap items-start gap-3">
        {version.has_file && canHere('employment_contract.view_salary') && <DownloadButton path={`${path}/file`} label={t('hr.contract.signedCopy')} />}
        {version.has_file && !canHere('employment_contract.view_salary') && <p className="text-sm">{t('hr.contract.copyKept')}</p>}
        {!version.has_file && <Badge tone="warning">{t('hr.contract.copyMissing')}</Badge>}
        {version.id === row.current_version_id && row.status !== 'termine' && <DownloadButton path={`hr/contracts/${row.id}/certificate`} label={t('hr.contract.certificate')} />}
        {version.id === row.current_version_id && row.ended_on && <DownloadButton path={`hr/contracts/${row.id}/end-document`} label={t('hr.contract.endDocument')} />}
      </div>
      {!version.has_file && canHere('employment_contract.sign') && <FileButton path={`${path}/file`} fields={{ version: String(version.version) }} accept={PAPERS} label={t('hr.contract.attach')} />}
    </section>
  )
}

function Draft({ row }: { row: Contract }) {
  const { t } = useTranslation()
  const { canHere } = useOrganisation()
  const [editing, setEditing] = useState(false)
  const save = useOrgMutation<Contract, object>((body) => ({ path: `hr/contracts/${row.id}`, method: 'PATCH', here: true, body }), () => setEditing(false))
  return (
    <>
      <section className="space-y-3">
        <CardTitle action={canHere('employment_contract.create') && <Button onClick={() => { save.reset(); setEditing(!editing) }}>{t(editing ? 'common.cancel' : 'hr.edit')}</Button>}>{t('hr.contract.conditions')}</CardTitle>
        {editing ? <ContractForm employeeId={row.employee_id} contract={row} send={save.mutate} pending={save.isPending} error={save.error} /> : (
          <>
            <TermsList version={row.versions[0]} />
            <div><DownloadButton path={`hr/contract-versions/${row.versions[0].id}/document`} label={t('hr.contract.print')} /></div>
          </>
        )}
      </section>
      {!editing && canHere('employment_contract.sign') && <Signing row={row} path={`hr/contracts/${row.id}/sign`} checked />}
    </>
  )
}

/** Signature : date, version signée, et motif quand un contrôle demande de passer outre. */
function Signing({ row, path, checked = false }: { row: Contract; path: string; checked?: boolean }) {
  const { t } = useTranslation()
  const { organisationId, establishmentId } = useOrganisation()
  const client = useQueryClient()
  const [day, setDay] = useState(isoToday())
  // Gardé ici : le champ disparaît le temps d'un nouveau contrôle, pas ce qui y est écrit.
  const [motive, setMotive] = useState('')
  const issues = useHereQuery<Issue[]>(`hr/contracts/${row.id}/check?signed_on=${day}`, checked && !!day)
  const send = useMutation({
    mutationFn: (form: FormData) => {
      form.set('version', String(row.version))
      if (!(form.get('file') as File | null)?.size) form.delete('file')
      return upload<Contract>(path, { organisationId, establishmentId }, form)
    },
    // Sauf le contrôle avant signature : le contrat est signé, le serveur le refuserait.
    onSuccess: () => client.invalidateQueries({ queryKey: ['org', organisationId], predicate: (q) => !String(q.queryKey.at(-1)).startsWith(`hr/contracts/${row.id}/check`) }),
  })
  // Un avenant n'a pas ces contrôles ; la réponse du contrat peut être encore en mémoire.
  const found = (checked && issues.data) || []
  const blocked = found.some((i) => i.blocking)
  return (
    <section className="space-y-4">
      <CardTitle>{t(checked ? 'hr.contract.signTitle' : 'hr.contract.signAmendmentTitle')}</CardTitle>
      <p className="text-sm text-neutral-600">{t('hr.contract.signHelp')}</p>
      {checked && issues.isPending && <Loading />}
      <ErrorMessage error={issues.error} />
      {found.length > 0 && (
        <ul className="space-y-2" aria-label={t('hr.contract.issues')}>
          {found.map((i, n) => <li key={n} className="flex items-start gap-2"><span className="shrink-0"><Badge tone={i.blocking ? 'critical' : 'warning'}>{t(i.blocking ? 'hr.contract.blocking' : 'hr.contract.toJustify')}</Badge></span><span>{i.message}</span></li>)}
        </ul>
      )}
      <form className="form-grid" aria-label={t('hr.contract.signTitle')} onSubmit={(e) => { e.preventDefault(); send.mutate(new FormData(e.currentTarget)) }}>
        <Field name="signed_on" type="date" label={t('hr.contract.signedOn')} value={day} max={isoToday()} onChange={(e) => setDay(e.target.value)} required />
        <Field name="file" type="file" accept={PAPERS} label={t('hr.contract.fileOptional')} />
        {found.length > 0 && !blocked && <Field name="override_reason" label={t('hr.contract.overrideReason')} value={motive} onChange={(e) => setMotive(e.target.value)} maxLength={300} required />}
        <ErrorMessage error={send.error} />
        <Button type="submit" variant="primary" disabled={send.isPending || blocked || (checked && !issues.data)}>{t('hr.contract.sign')}</Button>
      </form>
    </section>
  )
}

/** Avenant en préparation, un seul à la fois ; signé, il s'ajoute aux conditions. */
function Amendment({ row }: { row: Contract }) {
  const { t } = useTranslation()
  const { canHere } = useOrganisation()
  const [editing, setEditing] = useState(false)
  const draft = row.versions.find((v) => !v.signed_on)
  const last = row.versions.filter((v) => v.signed_on).at(-1)
  const path = `hr/contracts/${row.id}/amendment`
  const save = useOrgMutation<Contract, Record<string, string>>((v) => ({ path, method: 'PUT', here: true, body: { ...termsBody(v), version: row.version, effective_on: v.effective_on, reason: v.reason } }), () => setEditing(false))
  const drop = useOrgMutation(() => ({ path: `${path}?version=${row.version}`, method: 'DELETE', here: true }))
  const may = canHere('employment_contract.create')
  if (!draft && !may) return null
  return (
    <>
      <section className="space-y-3">
        <CardTitle action={may && <Button onClick={() => { save.reset(); setEditing(!editing) }}>{t(editing ? 'common.cancel' : draft ? 'hr.edit' : 'hr.contract.amend')}</Button>}>{t(draft ? 'hr.contract.amendmentDraft' : 'hr.contract.amendments')}</CardTitle>
        {!draft && !editing && <p className="text-sm text-neutral-600">{t('hr.contract.amendHelp')}</p>}
        {editing && (
          <Form onSubmit={save.mutate} pending={save.isPending} error={save.error} submit={t('hr.contract.saveAmendment')}>
            <Field name="effective_on" type="date" label={t('hr.contract.effectiveOn')} defaultValue={draft?.effective_on} required />
            <Field name="reason" label={t('hr.contract.amendReason')} defaultValue={draft?.reason} maxLength={300} required />
            <TermsFields current={draft ?? last} />
          </Form>
        )}
        {draft && !editing && (
          <>
            <p>{showDates(t('hr.contract.effective', { date: draft.effective_on }))} · {draft.reason}</p>
            <TermsList version={draft} />
            <div className="flex flex-wrap gap-3">
              <DownloadButton path={`hr/contract-versions/${draft.id}/document`} label={t('hr.contract.printAmendment')} />
              {may && <Button disabled={drop.isPending} onClick={() => drop.mutate(undefined)}>{t('hr.contract.dropAmendment')}</Button>}
            </div>
            <ErrorMessage error={drop.error} />
          </>
        )}
      </section>
      {draft && !editing && canHere('employment_contract.sign') && <Signing row={row} path={`${path}/sign`} />}
    </>
  )
}

/** Suspension, reprise et fin. Aucun motif de suspension : il peut être médical (H11). */
function Ending({ row }: { row: Contract }) {
  const { t } = useTranslation()
  const [doing, setDoing] = useState('')
  const suspended = row.status === 'suspendu'
  const done = () => setDoing('')
  const pause = useOrgMutation<Contract, Record<string, string>>((v) => ({ path: `hr/contracts/${row.id}/${suspended ? 'resume' : 'suspend'}`, here: true, body: { version: row.version, day: v.day } }), done)
  const end = useOrgMutation<Contract, Record<string, string> | null>((v) => ({ path: `hr/contracts/${row.id}/terminate`, here: true, body: { version: row.version, ended_on: v?.ended_on ?? null, end_reason: v?.end_reason ?? '' } }), done)
  return (
    <section className="space-y-3">
      <CardTitle>{t('hr.contract.life')}</CardTitle>
      <div className="flex flex-wrap gap-2">
        <Button onClick={() => setDoing(doing === 'pause' ? '' : 'pause')}>{t(suspended ? 'hr.contract.resume' : 'hr.contract.suspend')}</Button>
        <Button onClick={() => setDoing(doing === 'end' ? '' : 'end')}>{t(row.ended_on ? 'hr.contract.changeEnd' : 'hr.contract.end')}</Button>
        {row.ended_on && <Button disabled={end.isPending} onClick={() => end.mutate(null)}>{t('hr.contract.withdrawEnd')}</Button>}
      </div>
      {doing === 'pause' && (
        <div className="card space-y-3">
          {!suspended && <p className="text-sm text-neutral-600">{t('hr.contract.suspendHelp')}</p>}
          <Form onSubmit={pause.mutate} pending={pause.isPending} error={pause.error} submit={t(suspended ? 'hr.contract.resume' : 'hr.contract.suspend')}>
            <Field name="day" type="date" max={isoToday()} defaultValue={isoToday()} label={t(suspended ? 'hr.contract.resumedOn' : 'hr.contract.suspendedOn')} required />
          </Form>
        </div>
      )}
      {doing === 'end' && (
        <div className="card space-y-3">
          <p className="text-sm text-neutral-600">{t('hr.contract.endHelp')}</p>
          <Form onSubmit={end.mutate} pending={end.isPending} error={end.error} submit={t('hr.contract.saveEnd')}>
            <Field name="ended_on" type="date" label={t('hr.contract.lastDay')} defaultValue={row.ended_on ?? ''} required />
            <Select name="end_reason" label={t('hr.contract.endReason')} defaultValue={row.end_reason || ''} required>
              <option value="" disabled>{t('hr.choose')}</option>
              {END_REASONS.map((r) => <option key={r} value={r}>{t(`hr.contract.endReasons.${r}`)}</option>)}
            </Select>
          </Form>
        </div>
      )}
      {doing !== 'end' && <ErrorMessage error={end.error} />}
    </section>
  )
}

function Abandon({ row }: { row: Contract }) {
  const { t } = useTranslation()
  const [asking, setAsking] = useState(false)
  const send = useOrgMutation<Contract>(() => ({ path: `hr/contracts/${row.id}/abandon`, here: true, body: { version: row.version } }))
  return (
    <section className="space-y-3">
      {asking ? (
        <>
          <p>{t('hr.contract.abandonConfirm')}</p>
          <div className="flex gap-2">
            <Button variant="danger" disabled={send.isPending} onClick={() => send.mutate(undefined)}>{t('hr.contract.abandon')}</Button>
            <Button onClick={() => setAsking(false)}>{t('common.back')}</Button>
          </div>
        </>
      ) : <Button onClick={() => setAsking(true)}>{t('hr.contract.abandon')}</Button>}
      <ErrorMessage error={send.error} />
      <p className="text-sm"><Link className="underline" to={`/salaries/${row.employee_id}`}>{t('hr.contract.backToFile')}</Link></p>
    </section>
  )
}
