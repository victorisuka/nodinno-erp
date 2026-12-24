import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useQueryClient } from '@tanstack/react-query'
import { Link } from 'react-router'
import { Badge, Button, CardTitle, ErrorMessage, Field } from '@/components/ui'
import { useHereQuery, useOrganisation } from '@/features/admin/api'
import { Select } from '@/features/admin/shared'
import { amount, upload } from '@/features/socle/billing'
import { showDates } from '@/lib/dates'
import { ENTRY_TONES, useDepartments, type OpeningReport, type OpeningSituation, type Situation } from './model'

/** Reprise des soldes de l'ancienne comptabilité : contrôlée d'abord, écrite ensuite (4.1). */
export function OpeningPanel({ situation }: { situation: Situation }) {
  const { t } = useTranslation()
  const { canHere } = useOrganisation()
  const found = useHereQuery<OpeningSituation>('accounting/opening')
  const data = found.data
  const done = data?.status === 'validee'
  return (
    <section className="space-y-4">
      <CardTitle action={data?.status && <Badge tone={ENTRY_TONES[data.status]}>{t(`accounting.entry.statuses.${data.status}`)}</Badge>}>{t('accounting.opening.title')}</CardTitle>
      <ErrorMessage error={found.error} />
      {data?.entry_id && (
        <p>{showDates(t(done ? 'accounting.opening.validated' : 'accounting.opening.waiting', { day: data.day, amount: amount(data.total, data.currency) }))} <Link className="underline" to={`/ecritures/${data.entry_id}`}>{data.reference}</Link></p>
      )}
      {data && !done && canHere('ledger.manage') && <Import situation={situation} opening={data} />}
      {data && !data.entry_id && !canHere('ledger.manage') && <p>{t('accounting.opening.none')}</p>}
    </section>
  )
}

function Import({ situation, opening }: { situation: Situation; opening: OpeningSituation }) {
  const { t } = useTranslation()
  const { organisationId, establishmentId } = useOrganisation()
  const queryClient = useQueryClient()
  const departments = useDepartments()
  const [files, setFiles] = useState<{ balance?: File; parties?: File }>({})
  const [place, setPlace] = useState(situation.places.some((p) => p.id === establishmentId) ? establishmentId! : situation.places[0]?.id ?? '')
  const [department, setDepartment] = useState('')
  const [report, setReport] = useState<OpeningReport | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<unknown>(null)
  const midYear = !opening.day.endsWith('-01-01')
  async function send(confirm: boolean) {
    setBusy(true)
    setError(null)
    const form = new FormData()
    form.append('balance', files.balance!)
    if (files.parties) form.append('parties', files.parties)
    form.append('establishment_id', place)
    if (department) form.append('department_id', department)
    form.append('confirm', String(confirm))
    try {
      const result = await upload<OpeningReport>('accounting/opening', { organisationId, establishmentId }, form)
      setReport(confirm ? null : result)
      if (confirm) {
        setFiles({})
        await queryClient.invalidateQueries({ queryKey: ['org', organisationId] })
      }
    } catch (failure) {
      if (!confirm) setReport(null)
      setError(failure)
    } finally {
      setBusy(false)
    }
  }
  const choose = (name: 'balance' | 'parties', file?: File) => { setFiles({ ...files, [name]: file }); setReport(null) }
  return (
    <div className="space-y-4">
      <p className="text-sm text-neutral-600">{showDates(t('accounting.opening.help', { day: opening.day }))}</p>
      <div className="grid gap-4 lg:grid-cols-2">
        <div className="space-y-1">
          <Field type="file" accept=".csv,text/csv" label={t('accounting.opening.balance')} onChange={(e) => choose('balance', e.target.files?.[0])} />
          <p className="text-sm text-neutral-600">{t('accounting.opening.balanceColumns')}</p>
        </div>
        <div className="space-y-1">
          <Field type="file" accept=".csv,text/csv" label={t('accounting.opening.parties')} onChange={(e) => choose('parties', e.target.files?.[0])} />
          <p className="text-sm text-neutral-600">{t('accounting.opening.partiesColumns')}</p>
        </div>
        {situation.places.length > 1 && (
          <Select label={t('accounting.opening.place')} value={place} onChange={(e) => { setPlace(e.target.value); setReport(null) }}>
            {situation.places.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
          </Select>
        )}
        {midYear && (
          <Select label={t('accounting.opening.department')} value={department} onChange={(e) => { setDepartment(e.target.value); setReport(null) }}>
            <option value="">{t('accounting.opening.noDepartment')}</option>
            {departments.data?.filter((d) => d.status === 'actif').map((d) => <option key={d.id} value={d.id}>{d.label}</option>)}
          </Select>
        )}
      </div>
      <Button variant={report?.ready ? 'secondary' : 'primary'} disabled={!files.balance || busy} onClick={() => void send(false)}>{t('accounting.opening.check')}</Button>
      <ErrorMessage error={error} />
      {report && <Report report={report} busy={busy} replaces={!!opening.entry_id} onConfirm={() => void send(true)} />}
    </div>
  )
}

function Report({ report, busy, replaces, onConfirm }: { report: OpeningReport; busy: boolean; replaces: boolean; onConfirm: () => void }) {
  const { t } = useTranslation()
  const money = (value: string) => amount(value, report.currency)
  const gaps = report.controls.filter((c) => Number(c.gap) !== 0)
  const balanced = report.debit === report.credit
  return (
    <div className="space-y-3" role="status">
      <p className="flex flex-wrap items-center gap-2">
        <Badge tone={report.ready ? 'good' : 'critical'}>{t(report.ready ? 'accounting.opening.ready' : 'accounting.opening.notReady')}</Badge>
        {t('accounting.opening.counts', { accounts: report.accounts, parties: report.parties })}
      </p>
      <p>{t('accounting.opening.totals', { debit: money(report.debit), credit: money(report.credit) })} {!balanced && <Badge tone="critical">{t('accounting.opening.unbalanced')}</Badge>}</p>
      {gaps.length > 0 && (
        <ul className="space-y-1 text-sm">
          {gaps.map((c) => <li key={c.number}>{t('accounting.opening.gap', { number: c.number, balance: money(c.balance), detail: money(c.detail), gap: money(c.gap) })}</li>)}
        </ul>
      )}
      {report.issues.length > 0 && (
        <ul className="max-h-80 divide-y overflow-auto text-sm">
          {report.issues.map((i) => <li key={`${i.file}-${i.line}`} className="py-2">{t(`accounting.opening.files.${i.file}`)}, {t('accounting.import.line', { line: i.line })} · <strong className="tabular-nums">{i.number}</strong> {i.message}</li>)}
        </ul>
      )}
      {report.ready && (
        <>
          <p className="text-sm text-neutral-600">{t(replaces ? 'accounting.opening.replaces' : 'accounting.opening.next')}</p>
          <Button variant="primary" disabled={busy} onClick={onConfirm}>{t('accounting.opening.confirm')}</Button>
        </>
      )}
    </div>
  )
}
