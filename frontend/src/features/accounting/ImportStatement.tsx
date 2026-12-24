import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useQueryClient } from '@tanstack/react-query'
import { Button, ErrorMessage, Field } from '@/components/ui'
import { useOrganisation } from '@/features/admin/api'
import { Select } from '@/features/admin/shared'
import { upload } from '@/features/socle/billing'
import { firstColumns, type Columns } from './bank'
import { read } from './draft'
import { BANK_FIELDS, type BankStatement, type StatementRead, type TreasuryAccount } from './model'

/** Chaque banque a ses colonnes : on les associe une fois, puis elles sont proposées (9.2). */
export function ImportStatement({ account, onDone }: { account: TreasuryAccount; onDone: (id: string) => void }) {
  const { t } = useTranslation()
  const { organisationId, establishmentId } = useOrganisation()
  const queryClient = useQueryClient()
  const [file, setFile] = useState<File | null>(null)
  const [found, setFound] = useState<StatementRead | null>(null)
  const [columns, setColumns] = useState<Columns>({})
  const [monthFirst, setMonthFirst] = useState(false)
  const [head, setHead] = useState({ name: '', starts_on: '', ends_on: '', opening: '', closing: '' })
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<unknown>(null)
  const context = { organisationId, establishmentId }
  async function run(work: () => Promise<void>) {
    setBusy(true)
    setError(null)
    try {
      await work()
    } catch (failure) {
      setError(failure)
    } finally {
      setBusy(false)
    }
  }
  const preview = (chosen: File, row?: string) => run(async () => {
    const form = new FormData()
    form.append('file', chosen)
    if (row) form.append('header_row', row)
    const data = await upload<StatementRead>(`accounting/treasury/accounts/${account.journal_id}/read`, context, form)
    setFound(data)
    setColumns(firstColumns(data))
    if (data.template) setMonthFirst(data.template.month_first ?? false)
  })
  const send = () => run(async () => {
    const form = new FormData()
    form.append('file', file!)
    form.append('journal_id', account.journal_id)
    form.append('template', JSON.stringify({ columns, header_row: found!.header_row, month_first: monthFirst }))
    for (const [name, value] of Object.entries(head)) {
      if (value.trim()) form.append(name, name === 'opening' || name === 'closing' ? String(read(value)) : value)
    }
    const made = await upload<BankStatement>('accounting/bank-statements', context, form)
    await queryClient.invalidateQueries({ queryKey: ['org', organisationId] })
    onDone(made.id)
  })
  const ready = !!columns.date && (!!columns.amount || !!columns.debit || !!columns.credit)
  const text = (name: keyof typeof head) => ({ value: head[name], onChange: (e: { target: { value: string } }) => setHead({ ...head, [name]: e.target.value }) })
  return (
    <form className="space-y-4 rounded border border-neutral-200 p-4" onSubmit={(e) => { e.preventDefault(); void send() }}>
      <Field type="file" accept=".csv,text/csv,text/plain" label={t('accounting.bank.file')} disabled={busy} onChange={(e) => {
        const chosen = e.target.files?.[0] ?? null
        setFile(chosen)
        setFound(null)
        if (chosen) void preview(chosen)
      }} />
      <p className="text-sm text-neutral-600">{t('accounting.bank.fileHelp')}</p>
      {file && found && (
        <>
          <div className="overflow-x-auto">
            <table className="text-sm">
              <caption className="pb-2 text-left font-semibold">{t('accounting.bank.sample')}</caption>
              <thead><tr>{found.header.map((h, i) => <th key={i} className="whitespace-nowrap px-2 py-1 text-left">{h}</th>)}</tr></thead>
              <tbody>{found.sample.map((row, i) => <tr key={i} className="border-t">{row.map((cell, j) => <td key={j} className="whitespace-nowrap px-2 py-1">{cell}</td>)}</tr>)}</tbody>
            </table>
          </div>
          <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
            <Field key={found.header_row} type="number" min={1} max={30} label={t('accounting.bank.headerRow')} defaultValue={found.header_row} onBlur={(e) => { if (e.target.value && Number(e.target.value) !== found.header_row) void preview(file, e.target.value) }} />
            {BANK_FIELDS.map((name) => (
              <Select key={name} label={t(`accounting.bank.fields.${name}`)} required={name === 'date'} value={columns[name] ?? ''} onChange={(e) => setColumns({ ...columns, [name]: e.target.value })}>
                <option value="">{t('accounting.bank.noColumn')}</option>
                {found.header.map((h) => <option key={h} value={h}>{h}</option>)}
              </Select>
            ))}
          </div>
          <label className="flex gap-2 text-sm"><input type="checkbox" checked={monthFirst} onChange={(e) => setMonthFirst(e.target.checked)} /> {t('accounting.bank.monthFirst')}</label>
          <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
            <Field label={t('accounting.bank.opening', { currency: account.currency })} inputMode="decimal" {...text('opening')} />
            <Field label={t('accounting.bank.closing', { currency: account.currency })} inputMode="decimal" {...text('closing')} />
            <Field label={t('accounting.bank.name')} maxLength={200} {...text('name')} />
            <Field type="date" label={t('accounting.bank.startsOn')} {...text('starts_on')} />
            <Field type="date" label={t('accounting.bank.endsOn')} {...text('ends_on')} />
          </div>
          <p className="text-sm text-neutral-600">{t(columns.balance ? 'accounting.bank.balanceRead' : 'accounting.bank.balanceTyped')}</p>
        </>
      )}
      <ErrorMessage error={error} />
      {file && found && <Button type="submit" disabled={busy || !ready}>{t('accounting.bank.importSubmit')}</Button>}
    </form>
  )
}
