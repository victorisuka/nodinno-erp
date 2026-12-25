import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useSearchParams } from 'react-router'
import { Badge, Button, CardTitle, ErrorMessage, Field, Form, Loading } from '@/components/ui'
import { useHereQuery, useOrganisation, useOrgMutation } from '@/features/admin/api'
import { AdminPage, Select } from '@/features/admin/shared'
import { amount, imageUrl } from '@/features/socle/billing'
import { showDates } from '@/lib/dates'
import { dayOf, deadlineTone, type Contract, type ContractOptions, type Inspection } from './model'
import { OpenOrder } from './PlansPages'
import { Area, ChoiceField, FileButton, Tick } from './shared'
import { useUpload } from './upload'

const OUTCOMES = ['conforme', 'avec_reserves', 'non_conforme'] as const
const OUTCOME_TONES = { conforme: 'good', avec_reserves: 'warning', non_conforme: 'critical' } as const
const DOCUMENTS = 'application/pdf,image/jpeg,image/png'
type Body = Record<string, unknown>
type Send = { pending: boolean; error: unknown; onSubmit: (body: Body) => void }
type Act = { action?: string; method?: string; body: Body }

/** E187 : contrôles obligatoires avec leurs rapports, contrats avec leurs échéances. */
export function ContractsPage() {
  const { t } = useTranslation()
  const { establishmentId } = useOrganisation()
  const [params, setParams] = useSearchParams()
  const tab = params.get('view') === 'contrats' ? 'contrats' : 'controles'
  const title = t('menu.maintenance.contracts')
  if (!establishmentId) return <AdminPage title={title}><p>{t('context.chooseEstablishment')}</p></AdminPage>
  return (
    <AdminPage title={title}>
      <div role="tablist" className="tabs">
        {(['controles', 'contrats'] as const).map((name) => <button key={name} type="button" role="tab" className="tab" aria-selected={tab === name} onClick={() => setParams(name === 'contrats' ? { view: name } : {}, { replace: true })}>{t(`maintenance.contracts.tabs.${name}`)}</button>)}
      </div>
      {tab === 'contrats' ? <Contracts /> : <Inspections />}
    </AdminPage>
  )
}

function DaysLeft({ days }: { days: number }) {
  const { t } = useTranslation()
  if (days > 60) return null
  return <Badge tone={deadlineTone(days)}>{days < 0 ? t('maintenance.contracts.overdue', { count: -days }) : t('maintenance.contracts.daysLeft', { count: days })}</Badge>
}

/** Ouvre un document gardé par l'API dans un nouvel onglet. */
function OpenFile({ path, label }: { path: string; label: string }) {
  const { organisationId, establishmentId } = useOrganisation()
  const [failure, setFailure] = useState<unknown>(null)
  return (
    <>
      <Button aria-label={label} onClick={() => {
        setFailure(null)
        imageUrl(path, { organisationId, establishmentId }).then((url) => window.open(url, '_blank', 'noopener'), setFailure)
      }}>{label}</Button>
      <ErrorMessage error={failure} />
    </>
  )
}

function useWrite(path: string, onDone: () => void) {
  return useOrgMutation<unknown, Act>(({ action = '', method, body }) => ({ path: `maintenance/${path}${action}`, here: true, method, body }), onDone)
}

// Contrôles obligatoires.

function Inspections() {
  const { t } = useTranslation()
  const { canHere } = useOrganisation()
  const [archived, setArchived] = useState(false)
  const [adding, setAdding] = useState(false)
  const list = useHereQuery<Inspection[]>(`maintenance/inspections${archived ? '?archived=1' : ''}`)
  const add = useWrite('inspections', () => setAdding(false))
  if (!list.data) return list.error ? <ErrorMessage error={list.error} /> : <Loading />
  return (
    <section className="space-y-4">
      <CardTitle action={canHere('maintenance_contract.edit') && <Button variant="primary" onClick={() => { add.reset(); setAdding(!adding) }}>{t('maintenance.contracts.newCheck')}</Button>}>{t('maintenance.contracts.checks')}</CardTitle>
      <p className="text-sm text-neutral-600">{t('maintenance.contracts.checksHelp')}</p>
      {adding && <InspectionForm pending={add.isPending} error={add.error} onSubmit={(body) => add.mutate({ body })} />}
      <Tick label={t('maintenance.contracts.showArchived')} checked={archived} onChange={setArchived} />
      {list.data.length === 0 && <p>{t('maintenance.contracts.noCheck')}</p>}
      <ul className="divide-y">{list.data.map((row) => <InspectionLine key={row.id} row={row} />)}</ul>
    </section>
  )
}

function InspectionLine({ row }: { row: Inspection }) {
  const { t } = useTranslation()
  const { canHere } = useOrganisation()
  const [panel, setPanel] = useState<'' | 'report' | 'edit' | 'stop'>('')
  const act = useWrite(`inspections/${row.id}`, () => setPanel(''))
  const active = row.status === 'actif'
  const toggle = (name: typeof panel) => { act.reset(); setPanel(panel === name ? '' : name) }
  return (
    <li className="space-y-2 py-3">
      <p className="flex flex-wrap items-center gap-2">
        <strong>{row.name}</strong>
        {active && !row.equipment_out && <DaysLeft days={row.days_left} />}
        {row.equipment_out && <Badge>{t('maintenance.contracts.equipmentOut')}</Badge>}
        {!active && <Badge>{t('maintenance.contracts.notApplicable')}</Badge>}
      </p>
      <p className="text-sm text-neutral-600">{[row.equipment, row.location, t('maintenance.plans.every.mois', { count: row.interval_months }), row.body_name || t('maintenance.contracts.noBody')].filter(Boolean).join(' · ')}</p>
      {active && <p className="text-sm">{t('maintenance.contracts.nextCheck', { date: showDates(row.next_due_on) })}</p>}
      {row.archive_reason && <p className="text-sm">{row.archive_reason}</p>}
      {row.note && <p className="whitespace-pre-line text-sm">{row.note}</p>}
      {row.order && <p className="text-sm">{t('maintenance.plans.current')} <OpenOrder order={row.order} /></p>}
      {canHere('maintenance_contract.edit') && (
        <div className="flex flex-wrap gap-2">
          {active && <Button variant="primary" aria-label={t('maintenance.contracts.depositFor', { name: row.name })} onClick={() => toggle('report')}>{t('maintenance.contracts.deposit')}</Button>}
          {active && <Button aria-label={t('maintenance.editNamed', { name: row.name })} onClick={() => toggle('edit')}>{t('maintenance.edit')}</Button>}
          {active
            ? <Button aria-label={t('maintenance.contracts.stopNamed', { name: row.name })} onClick={() => toggle('stop')}>{t('maintenance.contracts.stop')}</Button>
            : <Button disabled={act.isPending} aria-label={t('maintenance.reactivateNamed', { name: row.name })} onClick={() => act.mutate({ action: '/archive', body: { version: row.version, archived: false } })}>{t('maintenance.reactivate')}</Button>}
        </div>
      )}
      {panel !== 'edit' && <ErrorMessage error={act.error} />}
      {panel === 'report' && <Deposit row={row} onDone={() => setPanel('')} />}
      {panel === 'edit' && <InspectionForm row={row} pending={act.isPending} error={act.error} onSubmit={(body) => act.mutate({ method: 'PUT', body: { version: row.version, ...body } })} />}
      {panel === 'stop' && (
        <Form pending={act.isPending} error={null} submit={t('maintenance.contracts.stop')} onSubmit={(v) => act.mutate({ action: '/archive', body: { version: row.version, archived: true, reason: v.reason } })}>
          <p className="text-sm text-neutral-600">{t('maintenance.contracts.stopHelp')}</p>
          <Field name="reason" label={t('maintenance.contracts.stopReason')} maxLength={300} required />
        </Form>
      )}
      {row.reports.length > 0 && (
        <details>
          <summary className="cursor-pointer text-sm underline">{t('maintenance.contracts.reports', { count: row.reports.length })}</summary>
          <ul className="mt-2 space-y-3">
            {row.reports.map((r) => (
              <li key={r.id} className="space-y-1 text-sm">
                <p className="flex flex-wrap items-center gap-2">{showDates(r.done_on)} · {r.body_name} <Badge tone={OUTCOME_TONES[r.outcome]}>{t(`maintenance.contracts.outcomes.${r.outcome}`)}</Badge> <OpenFile path={`maintenance/inspection-reports/${r.id}`} label={t('maintenance.contracts.openReport', { date: showDates(r.done_on) })} /></p>
                {r.remarks && <p className="whitespace-pre-line">{r.remarks}</p>}
              </li>
            ))}
          </ul>
        </details>
      )}
    </li>
  )
}

/** Le rapport part avec ses réponses, en un seul envoi. */
function Deposit({ row, onDone }: { row: Inspection; onDone: () => void }) {
  const { t } = useTranslation()
  const [today] = useState(() => dayOf(new Date()))
  const [file, setFile] = useState<File | null>(null)
  const [fields, setFields] = useState<Record<string, string>>({ done_on: '', outcome: 'conforme', body_name: row.body_name, next_due_on: '', remarks: '' })
  const { next_due_on, ...rest } = fields
  const send = useUpload<Inspection>(`maintenance/inspections/${row.id}/reports`, { version: String(row.version), ...rest, ...(next_due_on ? { next_due_on } : {}) }, onDone)
  const bind = (name: string) => ({ value: fields[name], onChange: (e: { target: { value: string } }) => setFields({ ...fields, [name]: e.target.value }) })
  return (
    <form className="form-grid" onSubmit={(e) => { e.preventDefault(); if (file) send.mutate(file) }}>
      <Field type="file" accept={DOCUMENTS} label={t('maintenance.contracts.reportFile')} required onChange={(e) => setFile(e.target.files?.[0] ?? null)} />
      <Field type="date" max={today} label={t('maintenance.contracts.doneOn')} required {...bind('done_on')} />
      <Select label={t('maintenance.contracts.outcome')} {...bind('outcome')}>{OUTCOMES.map((o) => <option key={o} value={o}>{t(`maintenance.contracts.outcomes.${o}`)}</option>)}</Select>
      <Field label={t('maintenance.contracts.body')} maxLength={150} required {...bind('body_name')} />
      <Field type="date" label={t('maintenance.contracts.nextAsk', { count: row.interval_months })} {...bind('next_due_on')} />
      <Area label={t('maintenance.contracts.remarks')} maxLength={2000} {...bind('remarks')} />
      <ErrorMessage error={send.error} />
      <Button type="submit" disabled={send.isPending || !file}>{t('maintenance.contracts.deposit')}</Button>
    </form>
  )
}

/** Fiche des Achats, ou un nom libre. */
function Provider({ options, id, name, label, onChange }: { options: ContractOptions; id: string; name: string; label: string; onChange: (id: string, name: string) => void }) {
  const { t } = useTranslation()
  // Une fiche sortie de la liste reste proposée telle quelle.
  const gone = id && !options.suppliers.some((s) => s.id === id)
  return (
    <>
      {(options.suppliers.length > 0 || gone) && (
        <Select label={label} value={id} onChange={(e) => onChange(e.target.value, '')}>
          <option value="">{t('maintenance.otherSupplier')}</option>
          {gone && <option value={id}>{name}</option>}
          {options.suppliers.map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}
        </Select>
      )}
      {!id && <Field label={options.suppliers.length > 0 ? t('maintenance.providerName') : label} value={name} maxLength={150} onChange={(e) => onChange('', e.target.value)} />}
    </>
  )
}

function InspectionForm({ row, pending, error, onSubmit }: Send & { row?: Inspection }) {
  const { t } = useTranslation()
  const options = useHereQuery<ContractOptions>('maintenance/contracts/options')
  const [on, setOn] = useState<'equipment' | 'location'>('equipment')
  const [target, setTarget] = useState('')
  const [body, setBody] = useState({ id: row?.body_id ?? '', name: row?.body_name ?? '' })
  if (!options.data) return options.error ? <ErrorMessage error={options.error} /> : <Loading />
  const { equipment, locations } = options.data
  return (
    <Form pending={pending || (!row && !target)} error={error} submit={t(row ? 'maintenance.save' : 'maintenance.create')} onSubmit={(v) => onSubmit({
      name: v.name, interval_months: Number(v.interval_months), next_due_on: v.next_due_on, note: v.note,
      body_id: body.id || null, body_name: body.name,
      ...(row ? {} : { [`${on}_id`]: target }),
    })}>
      <Field name="name" label={t('maintenance.contracts.checkName')} defaultValue={row?.name} maxLength={120} required />
      {!row && (
        <>
          <Select label={t('maintenance.contracts.about')} value={on} onChange={(e) => { setOn(e.target.value as typeof on); setTarget('') }}>
            <option value="equipment">{t('maintenance.contracts.anEquipment')}</option>
            <option value="location">{t('maintenance.contracts.aPlace')}</option>
          </Select>
          <ChoiceField key={on} label={t(on === 'equipment' ? 'maintenance.equipmentName' : 'maintenance.place')} value={target} onChange={setTarget} required
            choices={on === 'equipment' ? equipment.map((e) => ({ id: e.id, label: `${e.name} (${e.code})` })) : locations.map((l) => ({ id: l.id, label: l.path }))} />
        </>
      )}
      <Field name="interval_months" type="number" min={1} max={240} label={t('maintenance.contracts.everyMonths')} defaultValue={row?.interval_months ?? ''} required />
      <Field name="next_due_on" type="date" label={t('maintenance.contracts.nextDate')} defaultValue={row?.next_due_on ?? ''} required />
      <Provider options={options.data} id={body.id} name={body.name} label={t('maintenance.contracts.body')} onChange={(id, name) => setBody({ id, name })} />
      <Field name="note" label={t('maintenance.contracts.checkNote')} defaultValue={row?.note} maxLength={500} />
    </Form>
  )
}

// Contrats.

function Contracts() {
  const { t } = useTranslation()
  const { canHere } = useOrganisation()
  const [archived, setArchived] = useState(false)
  const [adding, setAdding] = useState(false)
  const list = useHereQuery<Contract[]>(`maintenance/contracts${archived ? '?archived=1' : ''}`)
  const add = useWrite('contracts', () => setAdding(false))
  if (!list.data) return list.error ? <ErrorMessage error={list.error} /> : <Loading />
  return (
    <section className="space-y-4">
      <CardTitle action={canHere('maintenance_contract.edit') && <Button variant="primary" onClick={() => { add.reset(); setAdding(!adding) }}>{t('maintenance.contracts.new')}</Button>}>{t('maintenance.contracts.title')}</CardTitle>
      {adding && <ContractForm pending={add.isPending} error={add.error} onSubmit={(body) => add.mutate({ body })} />}
      <Tick label={t('maintenance.contracts.showArchived')} checked={archived} onChange={setArchived} />
      {list.data.length === 0 && <p>{t('maintenance.contracts.none')}</p>}
      <ul className="divide-y">{list.data.map((row) => <ContractLine key={row.id} row={row} />)}</ul>
    </section>
  )
}

function ContractLine({ row }: { row: Contract }) {
  const { t } = useTranslation()
  const { canHere } = useOrganisation()
  const [editing, setEditing] = useState(false)
  const act = useWrite(`contracts/${row.id}`, () => setEditing(false))
  const active = row.status === 'actif'
  const seesEquipment = canHere('equipment.view')
  return (
    <li className="space-y-2 py-3">
      <p className="flex flex-wrap items-center gap-2"><strong>{row.name}</strong> {row.reference && <span className="text-sm text-neutral-600">{row.reference}</span>} {active && row.days_left !== null && <DaysLeft days={row.days_left} />} {!active && <Badge>{t('maintenance.archived')}</Badge>}</p>
      <p className="text-sm text-neutral-600">
        {[
          row.supplier_name, row.contact,
          row.ends_on ? t('maintenance.contracts.period', { from: showDates(row.starts_on), to: showDates(row.ends_on) }) : t('maintenance.contracts.openEnded', { from: showDates(row.starts_on) }),
          row.tacit_renewal && t('maintenance.contracts.tacitShort'),
        ].filter(Boolean).join(' · ')}
      </p>
      <p className="text-sm">
        {[
          row.amount !== null && amount(row.amount, row.currency),
          row.visits_per_year !== null && t('maintenance.contracts.visits', { count: row.visits_per_year }),
          row.response_hours !== null && t('maintenance.contracts.response', { count: row.response_hours }),
        ].filter(Boolean).join(' · ')}
      </p>
      {row.equipment.length > 0 && <p className="text-sm">{t('maintenance.contracts.covers')} {row.equipment.map((e, i) => <span key={e.id}>{i > 0 && ', '}{seesEquipment ? <Link className="underline" to={`/equipements/${e.id}`}>{e.name}</Link> : e.name}</span>)}</p>}
      {row.note && <p className="whitespace-pre-line text-sm">{row.note}</p>}
      <div className="flex flex-wrap gap-2">
        {row.has_file && <OpenFile path={`maintenance/contracts/${row.id}/file`} label={t('maintenance.contracts.openFile', { name: row.name })} />}
        {canHere('maintenance_contract.edit') && active && <Button aria-label={t('maintenance.editNamed', { name: row.name })} onClick={() => { act.reset(); setEditing(!editing) }}>{t('maintenance.contracts.editOrRenew')}</Button>}
        {canHere('maintenance_contract.edit') && <Button disabled={act.isPending} aria-label={t(active ? 'maintenance.archiveNamed' : 'maintenance.reactivateNamed', { name: row.name })} onClick={() => act.mutate({ action: '/archive', body: { version: row.version, archived: active } })}>{t(active ? 'maintenance.archive' : 'maintenance.reactivate')}</Button>}
      </div>
      {!editing && <ErrorMessage error={act.error} />}
      {editing && (
        <>
          <ContractForm row={row} pending={act.isPending} error={act.error} onSubmit={(body) => act.mutate({ method: 'PUT', body: { version: row.version, ...body } })} />
          <FileButton path={`maintenance/contracts/${row.id}/file`} accept={DOCUMENTS} label={t(row.has_file ? 'maintenance.contracts.changeFile' : 'maintenance.contracts.addFile')} />
        </>
      )}
    </li>
  )
}

function ContractForm({ row, pending, error, onSubmit }: Send & { row?: Contract }) {
  const { t } = useTranslation()
  const options = useHereQuery<ContractOptions>('maintenance/contracts/options')
  const [supplier, setSupplier] = useState({ id: row?.supplier_id ?? '', name: row?.supplier_name ?? '' })
  const [covered, setCovered] = useState<{ id: string; label: string }[]>(() => row?.equipment.map((e) => ({ id: e.id, label: `${e.name} (${e.code})` })) ?? [])
  const [end, setEnd] = useState(row?.ends_on ?? '')
  const [tacit, setTacit] = useState(row?.tacit_renewal ?? false)
  const [round, setRound] = useState(0)
  if (!options.data) return options.error ? <ErrorMessage error={options.error} /> : <Loading />
  const left = options.data.equipment.filter((e) => !covered.some((c) => c.id === e.id)).map((e) => ({ id: e.id, label: `${e.name} (${e.code})` }))
  const number = (value: string) => (value === '' ? null : Number(value))
  return (
    <Form pending={pending || (!supplier.id && !supplier.name.trim())} error={error} submit={t(row ? 'maintenance.save' : 'maintenance.create')} onSubmit={(v) => onSubmit({
      name: v.name, reference: v.reference, contact: v.contact, note: v.note,
      supplier_id: supplier.id || null, supplier_name: supplier.name,
      starts_on: v.starts_on, ends_on: end || null, tacit_renewal: !!end && tacit,
      visits_per_year: number(v.visits_per_year), response_hours: number(v.response_hours),
      amount: v.amount.trim() === '' ? null : v.amount.replace(/\s/g, '').replace(',', '.'),
      equipment_ids: covered.map((c) => c.id),
    })}>
      <Field name="name" label={t('maintenance.contracts.name')} defaultValue={row?.name} maxLength={120} required />
      <Provider options={options.data} id={supplier.id} name={supplier.name} label={t('maintenance.contracts.provider')} onChange={(id, name) => setSupplier({ id, name })} />
      <Field name="contact" label={t('maintenance.contracts.contact')} defaultValue={row?.contact} maxLength={200} />
      <Field name="reference" label={t('maintenance.contracts.reference')} defaultValue={row?.reference} maxLength={60} />
      <div className="grid gap-4 sm:grid-cols-2">
        <Field name="starts_on" type="date" label={t('maintenance.contracts.startsOn')} defaultValue={row?.starts_on ?? ''} required />
        <Field type="date" label={t('maintenance.contracts.endsOn')} value={end} onChange={(e) => setEnd(e.target.value)} />
        <Field name="visits_per_year" type="number" min={0} max={366} label={t('maintenance.contracts.visitsAsk')} defaultValue={row?.visits_per_year ?? ''} />
        <Field name="response_hours" type="number" min={0} max={8784} label={t('maintenance.contracts.responseAsk')} defaultValue={row?.response_hours ?? ''} />
      </div>
      {end && <Tick label={t('maintenance.contracts.tacit')} checked={tacit} onChange={setTacit} />}
      <Field name="amount" inputMode="decimal" label={t('maintenance.contracts.amount', { currency: row?.currency || options.data.currency })} defaultValue={row?.amount ?? ''} />
      <div className="space-y-2">
        <ChoiceField key={round} label={t('maintenance.contracts.addCovered')} value="" choices={left} onChange={(id) => { const found = left.find((e) => e.id === id); if (found) { setCovered([...covered, found]); setRound(round + 1) } }} />
        <ul className="space-y-1">{covered.map((c) => <li key={c.id} className="flex flex-wrap items-center gap-2">{c.label} <Button aria-label={t('maintenance.contracts.uncover', { name: c.label })} onClick={() => setCovered(covered.filter((x) => x.id !== c.id))}>{t('maintenance.remove')}</Button></li>)}</ul>
      </div>
      <Field name="note" label={t('maintenance.note')} defaultValue={row?.note} maxLength={500} />
    </Form>
  )
}
