import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Badge, Button, CardTitle, ErrorMessage, Field, Form, Loading } from '@/components/ui'
import { useHereQuery, useOrganisation, useOrgMutation, type Paginated } from '@/features/admin/api'
import { Select } from '@/features/admin/shared'
import { Pager } from '@/features/maintenance/shared'
import { amount, download, upload } from '@/features/socle/billing'
import { showDates } from '@/lib/dates'
import { ENTRY_STATUSES, ENTRY_TONES, type PayrollEntry, type PayrollEntryOptions } from './model'
import { HrPage } from './shared'

const PAPERS = 'application/pdf,image/jpeg,image/png'

/** E229 : primes, indemnités, acomptes et retenues ; l'auteur n'accorde pas (RG-EVP-05). */
export function PayItemsPage() {
  const { t } = useTranslation()
  const { canHere } = useOrganisation()
  const may = canHere('payroll_item.create')
  const [status, setStatus] = useState('proposee')
  const [page, setPage] = useState(1)
  const [adding, setAdding] = useState(false)
  const found = useHereQuery<Paginated<PayrollEntry>>(`hr/payroll-items?page=${page}${status && `&status=${status}`}`)
  return (
    <HrPage title={t('menu.hr.payItems')} subtitle={t('hr.payItems.help')} loading={found.isPending} error={found.error}
      actions={may && <Button variant="primary" onClick={() => setAdding(!adding)}>{t(adding ? 'common.cancel' : 'hr.payItems.new')}</Button>}>
      {adding && <NewEntry onDone={() => { setAdding(false); setStatus('proposee'); setPage(1) }} />}
      <section className="space-y-3">
        <Select label={t('hr.payItems.status')} value={status} onChange={(e) => { setStatus(e.target.value); setPage(1) }}>
          <option value="">{t('hr.payItems.all')}</option>
          {ENTRY_STATUSES.map((s) => <option key={s} value={s}>{t(`hr.payItems.statuses.${s}`)}</option>)}
        </Select>
        {found.data?.results.length === 0 && <p>{t('hr.payItems.none')}</p>}
        <ul className="divide-y">{found.data?.results.map((row) => <Entry key={row.id} row={row} />)}</ul>
        <Pager page={page} next={found.data?.next} onPage={setPage} />
      </section>
    </HrPage>
  )
}

function NewEntry({ onDone }: { onDone: () => void }) {
  const { t } = useTranslation()
  const { organisationId, establishmentId } = useOrganisation()
  const client = useQueryClient()
  const found = useHereQuery<PayrollEntryOptions>('hr/payroll-items/options')
  const [rubric, setRubric] = useState('')
  const [repeats, setRepeats] = useState(false)
  const send = useMutation({
    mutationFn: (form: FormData) => {
      form.set('amount', String(form.get('amount')).replace(/\s/g, '').replace(',', '.'))
      form.set('repeats', String(repeats))
      if (!form.get('ends_on')) form.delete('ends_on')
      if (!(form.get('file') as File | null)?.size) form.delete('file')
      return upload<PayrollEntry>('hr/payroll-items', { organisationId, establishmentId }, form)
    },
    onSuccess: async () => { await client.invalidateQueries({ queryKey: ['org', organisationId] }); onDone() },
  })
  if (found.isPending) return <Loading />
  if (!found.data) return <ErrorMessage error={found.error} />
  const { rubrics, employees, currencies, currency, legal_entity } = found.data
  if (rubrics.length === 0) return <section><p>{t('hr.payItems.noRubric')}</p></section>
  const cut = rubrics.find((r) => r.id === rubric)?.kind === 'retenue'
  return (
    <section className="space-y-3">
      <CardTitle>{t('hr.payItems.new')}</CardTitle>
      <p className="text-sm text-neutral-600">{t('hr.payItems.newHelp', { entity: legal_entity })}</p>
      <form className="form-grid" aria-label={t('hr.payItems.new')} onSubmit={(e) => { e.preventDefault(); send.mutate(new FormData(e.currentTarget)) }}>
        <Select name="employee_id" label={t('hr.employee')} defaultValue="" required>
          <option value="">{t('hr.choose')}</option>
          {employees.map((e) => <option key={e.id} value={e.id}>{e.name} ({e.number})</option>)}
        </Select>
        <Select name="rubric_id" label={t('hr.payItems.rubric')} value={rubric} onChange={(e) => setRubric(e.target.value)} required>
          <option value="">{t('hr.choose')}</option>
          {rubrics.map((r) => <option key={r.id} value={r.id}>{r.name} ({t(`hr.payItems.kinds.${r.kind}`)})</option>)}
        </Select>
        <Field name="amount" inputMode="decimal" pattern="[0-9\s]+([.,][0-9]{1,2})?" label={t('hr.payItems.amount')} required />
        <Select name="currency" label={t('hr.payItems.currency')} defaultValue={currency}>
          {currencies.map((c) => <option key={c} value={c}>{c}</option>)}
        </Select>
        <Field name="starts_on" type="date" label={t(repeats ? 'hr.payItems.from' : 'hr.payItems.on')} required />
        <label className="flex gap-2"><input type="checkbox" checked={repeats} onChange={(e) => setRepeats(e.target.checked)} /> {t('hr.payItems.repeats')}</label>
        {repeats && <Field name="ends_on" type="date" label={t('hr.payItems.until')} />}
        <Field name="note" label={t('hr.payItems.note')} maxLength={300} required />
        <Field name="file" type="file" accept={PAPERS} label={t(cut ? 'hr.payItems.file' : 'hr.payItems.fileOptional')} required={cut} />
        {cut && <p className="text-sm text-neutral-600">{t('hr.payItems.deductionHelp')}</p>}
        <ErrorMessage error={send.error} />
        <Button type="submit" variant="primary" disabled={send.isPending}>{t('hr.payItems.send')}</Button>
      </form>
    </section>
  )
}

function Entry({ row }: { row: PayrollEntry }) {
  const { t } = useTranslation()
  const { organisationId, establishmentId } = useOrganisation()
  const [step, setStep] = useState<'' | 'refuse' | 'stop' | 'cancel'>('')
  const act = useOrgMutation<PayrollEntry, { what: string; body: Record<string, unknown> }>(({ what, body }) => ({ path: `hr/payroll-items/${row.id}/${what}`, here: true, body: { version: row.version, ...body } }), () => setStep(''))
  const file = useMutation({ mutationFn: () => download(`hr/payroll-items/${row.id}/file`, { organisationId, establishmentId }) })
  const go = (next: typeof step) => { act.reset(); setStep(step === next ? '' : next) }
  const what = { rubric: row.rubric, name: row.employee }
  const when = !row.repeats ? row.starts_on : row.ends_on ? t('hr.payItems.eachUntil', { start: row.starts_on, end: row.ends_on }) : t('hr.payItems.each', { start: row.starts_on })
  return (
    <li className="space-y-2 py-3">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div>
          <p><strong>{row.employee}</strong> <span className="text-sm text-neutral-600">{row.number}</span></p>
          <p>{row.rubric} ({t(`hr.payItems.kinds.${row.kind}`)}) · <strong>{amount(row.amount, row.currency)}</strong></p>
          <p className="text-sm text-neutral-600">{showDates(when)} · {row.note}</p>
          <p className="text-sm text-neutral-600">{t('hr.payItems.by', { name: row.author })}{row.decider && ` · ${t(row.status === 'refusee' ? 'hr.payItems.refusedBy' : 'hr.payItems.agreedBy', { name: row.decider })}`}{row.answer && ` · ${row.answer}`}</p>
        </div>
        <Badge tone={ENTRY_TONES[row.status!]}>{t(`hr.payItems.statuses.${row.status!}`)}</Badge>
      </div>
      <div className="flex flex-wrap gap-2">
        {row.can_decide && <Button variant="primary" disabled={act.isPending} aria-label={t('hr.payItems.agreeNamed', what)} onClick={() => act.mutate({ what: 'decide', body: { accepted: true } })}>{t('hr.payItems.agree')}</Button>}
        {row.can_decide && <Button aria-label={t('hr.payItems.refuseNamed', what)} onClick={() => go('refuse')}>{t('hr.payItems.refuse')}</Button>}
        {row.can_change && row.status === 'approuvee' && row.repeats && <Button aria-label={t('hr.payItems.stopNamed', what)} onClick={() => go('stop')}>{t('hr.payItems.stop')}</Button>}
        {row.can_change && <Button aria-label={t('hr.payItems.cancelNamed', what)} onClick={() => go('cancel')}>{t('hr.payItems.cancel')}</Button>}
        {row.has_file && <Button disabled={file.isPending} aria-label={t('hr.payItems.openFileNamed', what)} onClick={() => file.mutate()}>{t('hr.payItems.openFile')}</Button>}
      </div>
      <ErrorMessage error={file.error ?? (step === '' ? act.error : null)} />
      {step !== '' && (
        <div className="card">
          <Form submit={t(`hr.payItems.${step}`)} pending={act.isPending} error={act.error} onSubmit={(v) => act.mutate(step === 'refuse' ? { what: 'decide', body: { accepted: false, answer: v.reason } } : { what: step, body: v })}>
            {step === 'stop'
              ? <Field name="ends_on" type="date" label={t('hr.payItems.lastDay')} min={row.starts_on} max={row.ends_on ?? undefined} required />
              : <Field name="reason" label={t('hr.payItems.reason')} maxLength={300} required />}
            {step === 'cancel' && row.status === 'approuvee' && <p className="text-sm text-neutral-600">{t('hr.payItems.cancelHelp')}</p>}
          </Form>
        </div>
      )}
    </li>
  )
}
