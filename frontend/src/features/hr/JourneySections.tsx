import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useNavigate } from 'react-router'
import { Badge, Button, CardTitle, ErrorMessage, Field, Form, Loading } from '@/components/ui'
import { DownloadButton } from '@/features/accounting/shared'
import { useHereQuery, useOrganisation, useOrgMutation } from '@/features/admin/api'
import { Select } from '@/features/admin/shared'
import { FileButton } from '@/features/maintenance/shared'
import { upload } from '@/features/socle/billing'
import { showDates } from '@/lib/dates'
import { ACCESS_ENDS, END_REASONS, SKILL_TONES, days, isoToday, type Certificate, type DeparturePreview, type Employee, type IssuedItem, type IssuedItemList, type Journey, type JourneyRow, type Training, type Uniform } from './model'
import { JourneyLine } from './shared'

const PAPERS = 'application/pdf,image/jpeg,image/png'

/** Certificats de la personne ; un renouvellement garde l'ancien (RG-FOR-02). */
export function CertificatesSection({ employeeId, editable }: { employeeId: string; editable: boolean }) {
  const { t } = useTranslation()
  const { organisationId, establishmentId, canHere } = useOrganisation()
  const client = useQueryClient()
  const [adding, setAdding] = useState(false)
  const [removing, setRemoving] = useState('')
  const path = `hr/employees/${employeeId}/certificates`
  const list = useHereQuery<Certificate[]>(path)
  const may = editable && canHere('training.manage')
  const trainings = useHereQuery<Training[]>('hr/trainings', adding)
  const add = useMutation({
    mutationFn: (form: FormData) => {
      if (!form.get('expires_on')) form.delete('expires_on')
      if (!(form.get('file') as File | null)?.size) form.delete('file')
      return upload<Certificate[]>(path, { organisationId, establishmentId }, form)
    },
    onSuccess: async () => { await client.invalidateQueries({ queryKey: ['org', organisationId] }); setAdding(false) },
  })
  const withdraw = useOrgMutation<void, { id: string; reason: string }>(({ id, reason }) => ({ path: `hr/certificates/${id}/withdraw`, here: true, body: { reason } }), () => setRemoving(''))
  return (
    <section className="space-y-3">
      <CardTitle action={may && <Button onClick={() => { add.reset(); setAdding(!adding) }}>{t(adding ? 'common.cancel' : 'hr.certificates.add')}</Button>}>{t('hr.certificates.title')}</CardTitle>
      {adding && trainings.data && (
        <form className="card form-grid" aria-label={t('hr.certificates.add')} onSubmit={(e) => { e.preventDefault(); add.mutate(new FormData(e.currentTarget)) }}>
          <Select name="training_id" label={t('hr.trainings.training')} defaultValue="" required>
            <option value="" disabled>{t('hr.choose')}</option>
            {trainings.data.filter((x) => x.status === 'actif').map((x) => <option key={x.id} value={x.id}>{x.name}</option>)}
          </Select>
          <Field name="issuer" label={t('hr.certificates.issuer')} maxLength={150} required />
          <Field name="issued_on" type="date" max={isoToday()} label={t('hr.certificates.issuedOn')} required />
          <Field name="expires_on" type="date" label={t('hr.certificates.expiresOn')} />
          <Field name="file" type="file" accept={PAPERS} label={t('hr.certificates.file')} />
          <ErrorMessage error={add.error} />
          <Button type="submit" disabled={add.isPending}>{t('hr.save')}</Button>
        </form>
      )}
      <ErrorMessage error={list.error ?? trainings.error} />
      {list.data?.length === 0 && !adding && <p>{t('hr.certificates.none')}</p>}
      <ul className="divide-y">
        {list.data?.map((c) => (
          <li key={c.id} className="space-y-3 py-3">
            <div className="flex flex-wrap items-start justify-between gap-2">
              <div>
                <p><strong>{c.training}</strong> {c.withdrawn_reason ? <Badge>{t('hr.certificates.withdrawn')}</Badge> : <Badge tone={SKILL_TONES[c.state]}>{t(`hr.trainings.states.${c.state}`)}</Badge>}</p>
                <p className="text-sm text-neutral-600">{showDates(c.expires_on ? t('hr.fromTo', { start: c.issued_on, end: c.expires_on }) : t('hr.since', { start: c.issued_on }))} · {c.issuer}</p>
                {c.withdrawn_reason && <p className="text-sm">{c.withdrawn_reason}</p>}
              </div>
              <span className="flex flex-wrap gap-2">
                {c.has_file && <DownloadButton path={`hr/certificates/${c.id}/file`} label={t('hr.papers.open')} />}
                {may && !c.has_file && !c.withdrawn_reason && <FileButton path={`hr/certificates/${c.id}/file`} accept={PAPERS} label={t('hr.certificates.attach')} />}
                {may && !c.withdrawn_reason && <Button aria-label={t('hr.certificates.withdrawNamed', { name: c.training })} onClick={() => { withdraw.reset(); setRemoving(removing === c.id ? '' : c.id) }}>{t(removing === c.id ? 'common.cancel' : 'hr.certificates.withdraw')}</Button>}
              </span>
            </div>
            {removing === c.id && (
              <div className="card">
                <Form onSubmit={(v) => withdraw.mutate({ id: c.id, reason: v.reason })} pending={withdraw.isPending} error={withdraw.error} submit={t('hr.certificates.withdraw')}>
                  <Field name="reason" label={t('hr.certificates.reason')} maxLength={300} required />
                </Form>
              </div>
            )}
          </li>
        ))}
      </ul>
    </section>
  )
}

/** Matériel remis ; les uniformes viennent de la Blanchisserie quand elle est active (8.2). */
export function ItemsSection({ employeeId, editable }: { employeeId: string; editable: boolean }) {
  const { t } = useTranslation()
  const [open, setOpen] = useState('')
  const path = `hr/employees/${employeeId}/items`
  const list = useHereQuery<IssuedItemList>(path)
  const add = useOrgMutation<IssuedItem, Record<string, string>>((body) => ({ path, here: true, body }), () => setOpen(''))
  const held = list.data?.items.some((i) => i.status === 'remis')
  return (
    <section className="space-y-3">
      <CardTitle action={editable && <Button onClick={() => { add.reset(); setOpen(open === 'new' ? '' : 'new') }}>{t(open === 'new' ? 'common.cancel' : 'hr.items.add')}</Button>}>{t('hr.items.title')}</CardTitle>
      {list.data && <p className="text-sm text-neutral-600">{t(list.data.laundry ? 'hr.items.helpLaundry' : 'hr.items.help')}</p>}
      {open === 'new' && (
        <div className="card">
          <Form onSubmit={add.mutate} pending={add.isPending} error={add.error} submit={t('hr.save')}>
            <Field name="label" label={t('hr.items.label')} maxLength={120} required />
            <Field name="reference" label={t('hr.items.reference')} maxLength={80} />
            <Field name="issued_on" type="date" max={isoToday()} defaultValue={isoToday()} label={t('hr.items.issuedOn')} required />
          </Form>
        </div>
      )}
      <ErrorMessage error={list.error} />
      {list.data && <HeldItems data={list.data} editable={editable} />}
      {held && <DownloadButton path={`${path}/receipt`} label={t('hr.items.receipt')} />}
    </section>
  )
}

export function HeldItems({ data, editable }: { data: IssuedItemList; editable: boolean }) {
  const { t } = useTranslation()
  const [closing, setClosing] = useState('')
  return (
    <>
      {data.items.length === 0 && data.uniforms.length === 0 && <p>{t('hr.items.none')}</p>}
      <ul className="divide-y">
        {data.items.map((i) => (
          <li key={i.id} className="space-y-3 py-3">
            <div className="flex flex-wrap items-start justify-between gap-2">
              <div>
                <p><strong>{i.label}</strong>{i.reference && ` · ${i.reference}`} <Badge tone={i.status === 'remis' ? 'info' : i.status === 'rendu' ? 'good' : 'critical'}>{t(`hr.items.statuses.${i.status ?? 'remis'}`)}</Badge></p>
                <p className="text-sm text-neutral-600">{showDates(i.closed_on ? t('hr.items.closed', { start: i.issued_on, end: i.closed_on }) : t('hr.items.since', { date: i.issued_on }))}{i.note && ` · ${i.note}`}</p>
              </div>
              {editable && i.status === 'remis' && <Button aria-label={t('hr.items.closeNamed', { name: i.label })} onClick={() => setClosing(closing === i.id ? '' : i.id)}>{t(closing === i.id ? 'common.cancel' : 'hr.items.close')}</Button>}
            </div>
            {closing === i.id && <CloseItem row={i} onDone={() => setClosing('')} />}
          </li>
        ))}
        <Uniforms rows={data.uniforms} />
      </ul>
    </>
  )
}

export function Uniforms({ rows }: { rows: readonly Uniform[] }) {
  const { t } = useTranslation()
  return rows.map((u, i) => (
    <li key={`${u.label}${i}`} className="py-3">
      <p><strong>{t('hr.items.uniform', { count: u.quantity, name: u.label })}</strong> <Badge tone="info">{t('hr.items.laundry')}</Badge></p>
      <p className="text-sm text-neutral-600">{showDates(t('hr.items.since', { date: u.issued_on }))} · {u.establishment}{u.by_name && ` · ${t('hr.items.byName')}`}</p>
    </li>
  ))
}

function CloseItem({ row, onDone }: { row: IssuedItem; onDone: () => void }) {
  const { t } = useTranslation()
  const [returned, setReturned] = useState(true)
  const send = useOrgMutation<IssuedItem, Record<string, string>>((v) => ({ path: `hr/items/${row.id}/close`, here: true, body: { version: row.version, returned, closed_on: v.closed_on, note: v.note } }), onDone)
  return (
    <div className="card space-y-4">
      <Form onSubmit={send.mutate} pending={send.isPending} error={send.error} submit={t('hr.save')}>
        <Select label={t('hr.items.outcome')} value={returned ? 'rendu' : 'non_rendu'} onChange={(e) => setReturned(e.target.value === 'rendu')}>
          <option value="rendu">{t('hr.items.statuses.rendu')}</option>
          <option value="non_rendu">{t('hr.items.statuses.non_rendu')}</option>
        </Select>
        <Field name="closed_on" type="date" min={row.issued_on} max={isoToday()} defaultValue={isoToday()} label={t('hr.items.closedOn')} required />
        <Field name="note" label={t(returned ? 'hr.items.noteOptional' : 'hr.items.why')} maxLength={300} required={!returned} />
      </Form>
      {!returned && <p className="text-sm text-neutral-600">{t('hr.items.noDeduction')}</p>}
    </div>
  )
}

/** Arrivée et départ dans le dossier : la liste en cours, ou de quoi en ouvrir une. */
export function JourneySection({ employee }: { employee: Employee }) {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const { canHere } = useOrganisation()
  const [open, setOpen] = useState('')
  const list = useHereQuery<JourneyRow[]>(`hr/journeys?employee=${employee.id}`)
  const arrive = useOrgMutation<Journey, Record<string, string>>((body) => ({ path: `hr/employees/${employee.id}/arrival`, here: true, body }), (row) => navigate(`/arrivees-departs/${row.id}`))
  const leaving = list.data?.some((j) => j.kind === 'depart')
  const mayLeave = employee.status === 'actif' && employee.whole && canHere('employment_contract.terminate') && !leaving
  const mayArrive = employee.status === 'actif' && employee.whole && canHere('employee.edit') && list.data?.length === 0
  if (list.data?.length === 0 && !mayLeave && !mayArrive) return null
  return (
    <section className="space-y-3">
      <CardTitle action={list.data && (
        <span className="flex flex-wrap gap-2">
          {mayArrive && <Button onClick={() => setOpen(open === 'arrivee' ? '' : 'arrivee')}>{t(open === 'arrivee' ? 'common.cancel' : 'hr.journeys.startArrival')}</Button>}
          {mayLeave && <Button onClick={() => setOpen(open === 'depart' ? '' : 'depart')}>{t(open === 'depart' ? 'common.cancel' : 'hr.departure.prepare')}</Button>}
        </span>
      )}>{t('hr.journeys.title')}</CardTitle>
      <ErrorMessage error={list.error} />
      {list.data?.length === 0 && !open && <p>{t('hr.journeys.noneHere')}</p>}
      <ul className="divide-y">{list.data?.map((j) => <JourneyLine key={j.id} row={j} />)}</ul>
      {open === 'arrivee' && (
        <div className="card">
          <Form onSubmit={arrive.mutate} pending={arrive.isPending} error={arrive.error} submit={t('hr.journeys.open')}>
            <Field name="day" type="date" label={t('hr.journeys.firstDay')} defaultValue={employee.place?.starts_on ?? isoToday()} required />
          </Form>
        </div>
      )}
      {open === 'depart' && <Departure employee={employee} />}
    </section>
  )
}

type Wanted = { day: string; reason: string; announced_on: string; access: string }

/** D'abord ce que le départ change, ensuite son enregistrement. */
function Departure({ employee }: { employee: Employee }) {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const [wanted, setWanted] = useState<Wanted | null>(null)
  const path = `hr/employees/${employee.id}/departure`
  const seen = useHereQuery<DeparturePreview>(`${path}?day=${wanted?.day}&reason=${wanted?.reason}&announced_on=${wanted?.announced_on}`, !!wanted)
  const send = useOrgMutation<Journey>(() => ({ path, here: true, body: wanted as Wanted }), (row) => navigate(`/arrivees-departs/${row.id}`))
  return (
    <div className="card space-y-5">
      <p className="text-sm text-neutral-600">{t('hr.departure.help')}</p>
      <Form onSubmit={(v) => { send.reset(); setWanted(v as Wanted) }} pending={seen.isFetching} error={null} submit={t('hr.departure.see')}>
        <DepartureFields account={!!employee.account} />
        <Field name="announced_on" type="date" max={isoToday()} defaultValue={isoToday()} label={t('hr.departure.announcedOn')} required />
      </Form>
      <ErrorMessage error={seen.error} />
      {wanted && seen.isPending && <Loading />}
      {wanted && seen.data && (
        <div className="space-y-4 border-t pt-4">
          <h3 className="font-semibold">{showDates(t('hr.departure.effects', { day: wanted.day }))}</h3>
          <Effects data={seen.data} access={wanted.access} />
          <ErrorMessage error={send.error} />
          <Button variant="danger" disabled={send.isPending} onClick={() => send.mutate(undefined)}>{showDates(t('hr.departure.save', { day: wanted.day }))}</Button>
        </div>
      )}
    </div>
  )
}

export function DepartureFields({ row, account }: { row?: Journey; account: boolean }) {
  const { t } = useTranslation()
  return (
    <>
      <Field name="day" type="date" label={t('hr.departure.lastDay')} defaultValue={row?.day} required />
      <Select name="reason" label={t('hr.contract.endReason')} defaultValue={row?.reason ?? ''} required>
        <option value="" disabled>{t('hr.choose')}</option>
        {END_REASONS.map((r) => <option key={r} value={r}>{t(`hr.contract.endReasons.${r}`)}</option>)}
      </Select>
      {account
        ? (
          <Select name="access" label={t('hr.departure.access')} defaultValue={row?.access || 'fin_journee'}>
            {ACCESS_ENDS.map((a) => <option key={a} value={a}>{t(`hr.departure.accessEnds.${a}`)}</option>)}
          </Select>
        )
        : <input type="hidden" name="access" value="fin_journee" />}
    </>
  )
}

function Effects({ data, access }: { data: DeparturePreview; access: string }) {
  const { t } = useTranslation()
  const { notice } = data
  const balances = data.balances.filter((b) => Number(b.available) !== 0)
  const lines = [
    notice.applies && (notice.days === null
      ? t('hr.departure.noNoticeRule')
      : showDates(t('hr.departure.notice', { count: notice.days ?? 0, day: notice.earliest }))),
    data.contracts.length > 0 ? t('hr.departure.contracts', { names: data.contracts.join(', ') }) : t('hr.departure.noContract'),
    data.shifts > 0 && t('hr.departure.shifts', { count: data.shifts }),
    data.leaves > 0 && t('hr.departure.leaves', { count: data.leaves }),
    data.has_account && t(`hr.departure.accountEnds.${access as 'immediat'}`),
    ...balances.map((b) => t('hr.departure.balance', { counter: t(`hr.leave.counters.${b.counter as 'recuperation'}`), days: days(b.available) })),
  ].filter(Boolean)
  return (
    <>
      {data.last_admin && <p role="alert" className="rounded border border-red-300 bg-red-50 p-3">{t('hr.departure.lastAdmin')}</p>}
      {data.leads.length > 0 && <p className="rounded border border-amber-400 bg-amber-50 p-3">{t('hr.departure.leads', { names: data.leads.join(', ') })}</p>}
      <ul className="list-disc space-y-1 pl-5">{lines.map((line, i) => <li key={i}>{line}</li>)}</ul>
      {data.items.length + data.uniforms.length > 0 && (
        <div>
          <p className="font-semibold">{t('hr.departure.toReturn')}</p>
          <ul className="divide-y">
            {data.items.map((i) => <li key={i.id} className="py-2">{i.label}{i.reference && ` · ${i.reference}`}</li>)}
            <Uniforms rows={data.uniforms} />
          </ul>
        </div>
      )}
    </>
  )
}
