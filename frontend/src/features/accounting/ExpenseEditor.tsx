import { useId, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Button, ErrorMessage, Field } from '@/components/ui'
import { useHereQuery } from '@/features/admin/api'
import { Select } from '@/features/admin/shared'
import { amount } from '@/features/socle/billing'
import { CreditorField } from './CreditorField'
import { findAccount, needsDepartment, read } from './draft'
import { postable, useAccounts, useDepartments, type Creditor, type Expense, type ExpenseSetup } from './model'

type Line = { key: number; account: string; department: string; label: string; net: string; tax: string; taxAmount: string; recoverable: boolean }
let last = 0
const blank = (): Line => ({ key: ++last, account: '', department: '', label: '', net: '', tax: '', taxAmount: '', recoverable: false })
const typed = (value: string) => String(Number(value)).replace('.', ',')
const fromExpense = (row: Expense): Line[] => row.lines.map((l) => ({
  key: ++last, account: `${l.account_number} ${l.account_label}`, department: l.department_id ?? '', label: l.label, net: typed(l.net), tax: l.tax, taxAmount: l.tax ? typed(l.tax_amount) : '', recoverable: l.recoverable,
}))
const round = (value: number) => Math.round(value * 100) / 100

export type ExpenseBody = Record<string, unknown>

/** Saisie d'une facture de frais : le total du document sert de contrôle. */
export function ExpenseEditor({ initial, pending, error, submit, onSubmit }: {
  initial?: Expense; pending: boolean; error: unknown; submit: string; onSubmit: (body: ExpenseBody) => void
}) {
  const setup = useHereQuery<ExpenseSetup>('accounting/expense-invoices/setup')
  const accounts = useAccounts()
  const departments = useDepartments()
  const failed = setup.error ?? accounts.error ?? departments.error
  if (failed) return <ErrorMessage error={failed} />
  if (!setup.data || !accounts.data || !departments.data) return null
  return <Editor {...{ initial, pending, error, submit, onSubmit }} setup={setup.data} accounts={accounts.data} departments={departments.data} />
}

function Editor({ initial, setup, accounts, departments, pending, error, submit, onSubmit }: {
  initial?: Expense; setup: ExpenseSetup; accounts: NonNullable<ReturnType<typeof useAccounts>['data']>; departments: NonNullable<ReturnType<typeof useDepartments>['data']>
  pending: boolean; error: unknown; submit: string; onSubmit: (body: ExpenseBody) => void
}) {
  const { t } = useTranslation()
  const listId = useId()
  const [supplier, setSupplier] = useState<Pick<Creditor, 'third_party_id' | 'supplier_id'> | null>(initial ? { third_party_id: initial.third_party_id, supplier_id: null } : null)
  const [head, setHead] = useState({
    supplier_number: initial?.supplier_number ?? '', label: initial?.label ?? '', invoiced_on: initial?.invoiced_on ?? setup.today, due_on: initial?.due_on ?? setup.today,
    currency: initial?.currency ?? setup.currency,
  })
  const [total, setTotal] = useState(initial ? typed(initial.total) : '')
  const [lines, setLines] = useState(() => (initial ? fromExpense(initial) : [blank()]))
  const usable = accounts.filter((a) => postable(a) && !a.is_control && '26'.includes(a.number[0]))
  const set = (key: number, values: Partial<Line>) => setLines(lines.map((l) => (l.key === key ? { ...l, ...values } : l)))
  const sum = round(lines.reduce((s, l) => s + (read(l.net) || 0) + (l.tax ? read(l.taxAmount) || 0 : 0), 0))
  const gap = round((read(total) || 0) - sum)
  const unknown = lines.some((l) => !findAccount(l.account, usable))
  const head_ = (name: keyof typeof head) => ({ value: head[name], onChange: (e: { target: { value: string } }) => setHead({ ...head, [name]: e.target.value }) })
  function send() {
    onSubmit({
      third_party_id: supplier?.third_party_id ?? null, supplier_id: supplier?.supplier_id ?? null, ...head, total: String(read(total)),
      lines: lines.map((l) => {
        const account = findAccount(l.account, usable)!
        return {
          account_id: account.id, department_id: needsDepartment(account) ? l.department || null : null, label: l.label, net: String(read(l.net)),
          tax: l.tax, tax_amount: l.tax ? String(read(l.taxAmount)) : '0', recoverable: !!l.tax && l.recoverable,
        }
      }),
    })
  }
  return (
    <form className="space-y-5" onSubmit={(e) => { e.preventDefault(); send() }}>
      <section className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
        <CreditorField initial={initial?.third_party} onChange={setSupplier} />
        <Field label={t('accounting.expense.number')} maxLength={60} required {...head_('supplier_number')} />
        <Field label={t('accounting.expense.label')} maxLength={200} required {...head_('label')} />
        <Field type="date" label={t('accounting.expense.invoicedOn')} max={setup.today} required {...head_('invoiced_on')} />
        <Field type="date" label={t('accounting.expense.due')} min={head.invoiced_on} required {...head_('due_on')} />
        <Select label={t('accounting.entry.currency')} required {...head_('currency')}>
          {setup.currencies.map((c) => <option key={c} value={c}>{c}</option>)}
        </Select>
        <Field label={t('accounting.expense.total')} inputMode="decimal" value={total} onChange={(e) => setTotal(e.target.value)} required />
      </section>
      <section className="space-y-4">
        <datalist id={listId} className="hidden">{usable.map((a) => <option key={a.id} value={`${a.number} ${a.label}`} />)}</datalist>
        {lines.map((l, i) => {
          const account = findAccount(l.account, usable)
          return (
            <fieldset key={l.key} className="grid items-end gap-3 rounded border border-neutral-200 p-3 sm:grid-cols-2 lg:grid-cols-4">
              <legend className="px-1 text-sm font-semibold">{t('accounting.entry.line', { number: i + 1 })}</legend>
              <div className="sm:col-span-2">
                <Field label={t('accounting.expense.account')} list={listId} autoComplete="off" placeholder={t('accounting.entry.accountHint')} value={l.account} onChange={(e) => set(l.key, { account: e.target.value })} required />
                {l.account.trim() && !account && <p className="mt-1 text-xs text-red-700">{t('accounting.expense.unknownAccount')}</p>}
              </div>
              {needsDepartment(account) && (
                <Select label={t('accounting.entry.department')} value={l.department} onChange={(e) => set(l.key, { department: e.target.value })} required>
                  <option value="" disabled>{t('accounting.choose')}</option>
                  {departments.filter((d) => d.status === 'actif' || d.id === l.department).map((d) => <option key={d.id} value={d.id}>{d.label}</option>)}
                </Select>
              )}
              <Field label={t('accounting.expense.net')} inputMode="decimal" value={l.net} onChange={(e) => set(l.key, { net: e.target.value })} required />
              <Select label={t('accounting.expense.tax')} value={l.tax} onChange={(e) => set(l.key, { tax: e.target.value, ...(e.target.value ? {} : { taxAmount: '', recoverable: false }) })}>
                <option value="">{t('accounting.expense.noTax')}</option>
                {setup.taxes.map((x) => <option key={x.code} value={x.code}>{x.name}</option>)}
              </Select>
              {l.tax && (
                <>
                  <Field label={t('accounting.expense.taxAmount')} inputMode="decimal" value={l.taxAmount} onChange={(e) => set(l.key, { taxAmount: e.target.value })} required />
                  <label className="flex gap-2 text-sm"><input type="checkbox" checked={l.recoverable} onChange={(e) => set(l.key, { recoverable: e.target.checked })} /> {t('accounting.expense.recoverable')}</label>
                </>
              )}
              {lines.length > 1 && <Button aria-label={t('accounting.entry.removeLine', { number: i + 1 })} onClick={() => setLines(lines.filter((x) => x.key !== l.key))}>{t('accounting.entry.remove')}</Button>}
            </fieldset>
          )
        })}
        <div className="flex flex-wrap items-center justify-between gap-3">
          <Button onClick={() => setLines([...lines, blank()])}>{t('accounting.entry.addLine')}</Button>
          <p role="status" className="tabular-nums">{t(gap === 0 ? 'accounting.expense.sum' : 'accounting.expense.gap', { sum: amount(sum, head.currency), gap: amount(gap, head.currency) })}</p>
        </div>
      </section>
      <ErrorMessage error={error} />
      <Button type="submit" variant="primary" disabled={pending || !supplier || unknown || gap !== 0 || sum <= 0}>{submit}</Button>
    </form>
  )
}
