import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useNavigate, useParams } from 'react-router'
import { Badge, Button, CardTitle, ErrorMessage, Field } from '@/components/ui'
import { useHereQuery, useOrganisation, useOrgMutation } from '@/features/admin/api'
import { AdminPage, Select } from '@/features/admin/shared'
import { amount, upload } from '@/features/socle/billing'
import { showDates } from '@/lib/dates'
import { read } from './draft'
import { BUDGET_TONES, decimalsOf, monthName, type Budget, type BudgetList } from './model'
import { DownloadButton } from './shared'

type Row = { key: number; department: string; prefix: string; amounts: string[] }
let last = 0
const typed = (value: string) => (Number(value) ? String(Number(value)).replace('.', ',') : '')

/** Une version : la grille mois par mois, puis l'accord d'une autre personne. */
export function BudgetPage() {
  const { t } = useTranslation()
  const { id } = useParams()
  const found = useHereQuery<Budget>(`accounting/budgets/${id}`)
  const setup = useHereQuery<BudgetList>('accounting/budgets')
  const row = found.data
  return (
    <AdminPage title={row ? t('accounting.budget.named', { year: row.months.at(-1)!.slice(0, 4), number: row.number }) : t('menu.accounting.budgets')} subtitle={row?.establishment} back="/budgets?view=versions"
      loading={found.isPending || setup.isPending} error={found.error ?? setup.error}>
      {row && setup.data && <Grid key={`${row.id}-${row.version}`} budget={row} departments={setup.data.departments} />}
    </AdminPage>
  )
}

function Grid({ budget, departments }: { budget: Budget; departments: BudgetList['departments'] }) {
  const { t } = useTranslation()
  const { canHere, organisationId, establishmentId } = useOrganisation()
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  const empty = budget.months.map(() => '')
  const [rows, setRows] = useState<Row[]>(() => budget.rows.map((r) => ({ key: ++last, department: r.department_id ?? '', prefix: r.prefix, amounts: r.amounts.map(typed) })))
  const [note, setNote] = useState(budget.note)
  const [touched, setTouched] = useState(false)
  const path = `accounting/budgets/${budget.id}`
  const draft = budget.status === 'brouillon'
  const editable = draft && canHere('budget.edit')
  const save = useOrgMutation<Budget>(() => ({
    path, method: 'PUT', here: true,
    body: { version: budget.version, note, rows: rows.map((r) => ({ department_id: r.department || null, prefix: r.prefix.trim(), amounts: r.amounts.map((a) => String(read(a))) })) },
  }))
  const approve = useOrgMutation<Budget>(() => ({ path: `${path}/approve`, here: true, body: { version: budget.version } }))
  const discard = useOrgMutation(() => ({ path, method: 'DELETE', here: true }), () => navigate('/budgets?view=versions'))
  const send = useMutation({
    mutationFn: (form: FormData) => upload<Budget>(`${path}/file`, { organisationId, establishmentId }, form),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ['org', organisationId] }),
  })
  const decimals = decimalsOf(budget.rows[0]?.amounts[0] ?? '0.00')
  const change = (key: number, part: Partial<Row>) => { setRows(rows.map((r) => (r.key === key ? { ...r, ...part } : r))); setTouched(true) }
  const sum = (list: string[]) => list.reduce((total, a) => total + Math.round((read(a) || 0) * 10 ** decimals), 0) / 10 ** decimals
  const wrong = rows.some((r) => r.amounts.some((a) => Number.isNaN(read(a))))
  const side = (first: (prefix: string) => boolean) => sum(rows.filter((r) => first(r.prefix)).flatMap((r) => r.amounts))
  const gains = (prefix: string) => prefix.startsWith('7') || /^8[2468]/.test(prefix)
  const nameOf = (r: Row) => departments.find((d) => d.id === r.department)?.name ?? budget.rows.find((b) => b.department_id === r.department)?.department ?? t('accounting.budget.outside')
  return (
    <>
      <section className="space-y-2">
        <p className="flex flex-wrap items-center gap-2">
          <Badge tone={BUDGET_TONES[budget.status]}>{t(`accounting.budget.statuses.${budget.status}`)}</Badge>
          {budget.approved_at && showDates(t('accounting.budget.approvedBy', { name: budget.approved_by, day: budget.approved_at.slice(0, 10) }))}
        </p>
        {rows.length > 0 && <p className="text-sm">{t('accounting.budget.sums', { gains: amount(side(gains), budget.currency), charges: amount(side((p) => !gains(p)), budget.currency) })}</p>}
        <p className="text-sm text-neutral-600">{t(editable ? 'accounting.budget.gridHelp' : 'accounting.budget.frozen')}</p>
      </section>
      <section className="space-y-4">
        <CardTitle action={<DownloadButton path={`${path}/file`} label={t('accounting.budget.download')} />}>{t('accounting.budget.grid', { currency: budget.currency })}</CardTitle>
        {rows.length === 0 && <p>{t('accounting.budget.empty')}</p>}
        {editable
          ? rows.map((r, i) => (
            <fieldset key={r.key} className="space-y-3 border-t border-neutral-200 pt-3">
              <legend className="sr-only">{t('accounting.budget.lineNamed', { rank: i + 1 })}</legend>
              <div className="grid items-end gap-3 sm:grid-cols-4">
                <Select label={t('accounting.budget.department')} value={r.department} onChange={(e) => change(r.key, { department: e.target.value })}>
                  <option value="">{t('accounting.budget.outside')}</option>
                  {departments.map((d) => <option key={d.id} value={d.id}>{d.name}</option>)}
                </Select>
                <Field label={t('accounting.budget.prefix')} inputMode="numeric" maxLength={12} value={r.prefix} onChange={(e) => change(r.key, { prefix: e.target.value })} required />
                <p className="self-center text-sm font-semibold tabular-nums">{t('accounting.budget.lineTotal', { total: amount(sum(r.amounts), budget.currency) })}</p>
                <div className="flex flex-wrap gap-2">
                  <Button onClick={() => change(r.key, { amounts: r.amounts.map(() => r.amounts[0]) })}>{t('accounting.budget.repeat')}</Button>
                  <Button aria-label={t('accounting.budget.removeLine', { rank: i + 1 })} onClick={() => { setRows(rows.filter((k) => k.key !== r.key)); setTouched(true) }}>{t('accounting.entry.remove')}</Button>
                </div>
              </div>
              <div className="grid grid-cols-3 gap-2 sm:grid-cols-4 lg:grid-cols-6">
                {budget.months.map((m, k) => <Field key={m} label={monthName(m)} inputMode="decimal" value={r.amounts[k]} onChange={(e) => change(r.key, { amounts: r.amounts.map((a, n) => (n === k ? e.target.value : a)) })} />)}
              </div>
            </fieldset>
          ))
          : rows.length > 0 && (
            <div className="overflow-x-auto">
              <table className="w-full text-sm">
                <thead><tr><th className="py-2 pr-3 text-left">{t('accounting.budget.columns.line')}</th>{budget.months.map((m) => <th key={m} className="px-2 py-2 text-right">{monthName(m)}</th>)}<th className="px-2 py-2 text-right">{t('accounting.budget.yearTotal')}</th></tr></thead>
                <tbody>
                  {rows.map((r) => (
                    <tr key={r.key} className="border-t">
                      <td className="whitespace-nowrap py-2 pr-3"><span className="tabular-nums">{r.prefix}</span> · {nameOf(r)}</td>
                      {r.amounts.map((a, k) => <td key={k} className="whitespace-nowrap px-2 py-2 text-right tabular-nums">{read(a).toLocaleString('fr-FR', { maximumFractionDigits: decimals })}</td>)}
                      <td className="whitespace-nowrap px-2 py-2 text-right font-semibold tabular-nums">{sum(r.amounts).toLocaleString('fr-FR', { maximumFractionDigits: decimals })}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        {editable && (
          <>
            <Button onClick={() => { setRows([...rows, { key: ++last, department: rows.at(-1)?.department ?? '', prefix: '', amounts: empty }]); setTouched(true) }}>{t('accounting.budget.addLine')}</Button>
            <Field label={t('accounting.budget.note')} value={note} maxLength={300} onChange={(e) => { setNote(e.target.value); setTouched(true) }} />
            <ErrorMessage error={save.error} />
            <Button variant="primary" disabled={save.isPending || !touched || wrong} onClick={() => save.mutate(undefined)}>{t('accounting.save')}</Button>
          </>
        )}
      </section>
      {editable && (
        <section className="space-y-3">
          <CardTitle>{t('accounting.budget.importTitle')}</CardTitle>
          <p className="text-sm text-neutral-600">{t('accounting.budget.importHelp')}</p>
          <Field type="file" accept=".csv,text/csv" label={t('accounting.budget.file')} disabled={send.isPending} onChange={(e) => {
            const file = e.target.files?.[0]
            if (!file || !window.confirm(t('accounting.budget.importConfirm'))) { e.target.value = ''; return }
            const form = new FormData()
            form.append('file', file)
            form.append('version', String(budget.version))
            send.mutate(form)
          }} />
          <ErrorMessage error={send.error} />
        </section>
      )}
      {draft && (editable || canHere('budget.approve')) && (
        <section className="space-y-3">
          {budget.mine && <p>{t('accounting.budget.needsOther')}</p>}
          <div className="flex flex-wrap gap-2">
            {canHere('budget.approve') && !budget.mine && <Button variant="primary" disabled={approve.isPending || touched} onClick={() => { if (window.confirm(t('accounting.budget.approveConfirm'))) approve.mutate(undefined) }}>{t('accounting.budget.approve')}</Button>}
            {editable && <Button disabled={discard.isPending} onClick={() => { if (window.confirm(t('accounting.budget.discardConfirm'))) discard.mutate(undefined) }}>{t('accounting.budget.discard')}</Button>}
          </div>
          <ErrorMessage error={approve.error ?? discard.error} />
        </section>
      )}
    </>
  )
}
