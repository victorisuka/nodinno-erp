import { useId, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Button, CardTitle, ErrorMessage, Field } from '@/components/ui'
import { useHereQuery, useOrganisation, useOrgMutation } from '@/features/admin/api'
import { Select } from '@/features/admin/shared'
import { amount } from '@/features/socle/billing'
import { showDates } from '@/lib/dates'
import { findAccount, needsDepartment, read } from './draft'
import { postable, useAccounts, useDepartments, type Account, type BankLine, type BankStatement, type ClearingLine, type Department, type ExpenseSetup } from './model'
import { units } from './selection'

type Part = { key: number; account: string; department: string; amount: string; tax: string; taxAmount: string }
let last = 0
const typed = (value: number) => String(value / 10_000).replace('.', ',')

/** Écriture d'une ligne du relevé : frais, intérêts, ou versement qui solde des cartes (9.2, 9.3). */
export function BankEntryForm(props: { statement: BankStatement; line: BankLine; onDone: () => void; onCancel: () => void }) {
  const { canHere } = useOrganisation()
  const accounts = useAccounts()
  const departments = useDepartments()
  const clearing = useHereQuery<ClearingLine[]>(`accounting/bank-statements/${props.statement.id}/clearing`)
  const setup = useHereQuery<ExpenseSetup>('accounting/expense-invoices/setup', canHere('expense_invoice.view'))
  const failed = accounts.error ?? departments.error ?? clearing.error
  if (failed) return <ErrorMessage error={failed} />
  if (!accounts.data || !departments.data || !clearing.data) return null
  return <Editor {...props} accounts={accounts.data} departments={departments.data} clearing={clearing.data} taxes={setup.data?.taxes ?? []} />
}

function Editor({ statement, line, accounts, departments, clearing, taxes, onDone, onCancel }: {
  statement: BankStatement; line: BankLine; accounts: Account[]; departments: Department[]; clearing: ClearingLine[]; taxes: ExpenseSetup['taxes']; onDone: () => void; onCancel: () => void
}) {
  const { t } = useTranslation()
  const listId = useId()
  const usable = accounts.filter((a) => postable(a) && !a.is_control)
  const whole = units(line.amount)
  // Une commission retenue ou un frais : le compte de la règle est déjà proposé.
  const suggested = (rest: number): Part => {
    const fee = rest < 0 ? accounts.find((a) => a.id === statement.fee?.account_id) : undefined
    return { key: ++last, account: fee ? `${fee.number} ${fee.label}` : '', department: fee ? statement.fee!.department_id ?? '' : '', amount: rest ? typed(rest) : '', tax: '', taxAmount: '' }
  }
  const [label, setLabel] = useState(line.label)
  const [picked, setPicked] = useState<Set<string>>(new Set())
  const [parts, setParts] = useState<Part[]>(() => [suggested(whole)])
  const settled = clearing.filter((c) => picked.has(c.id))
  const settledTotal = settled.reduce((sum, c) => sum + units(c.amount), 0)
  const typedTotal = parts.reduce((sum, p) => sum + Math.round((read(p.amount) || 0) * 10_000), 0)
  const gap = whole - settledTotal - typedTotal
  const create = useOrgMutation<BankStatement, unknown>((body) => ({ path: `accounting/bank-statements/${statement.id}/entries`, here: true, body }), onDone)
  // Seuls des encaissements du même sens que la ligne peuvent s'y solder.
  const offered = clearing.filter((c) => units(c.amount) > 0 === whole > 0)
  function toggle(id: string) {
    const next = new Set(picked)
    if (!next.delete(id)) next.add(id)
    setPicked(next)
    const rest = whole - clearing.filter((c) => next.has(c.id)).reduce((sum, c) => sum + units(c.amount), 0)
    setParts(rest ? [suggested(rest)] : [])
  }
  const set = (key: number, values: Partial<Part>) => setParts(parts.map((p) => (p.key === key ? { ...p, ...values } : p)))
  const unknown = parts.some((p) => !findAccount(p.account, usable) || !read(p.amount))
  function send() {
    const byAccount = new Map<string, ClearingLine[]>()
    for (const c of settled) byAccount.set(c.account_id, [...(byAccount.get(c.account_id) ?? []), c])
    create.mutate({
      line_id: line.id, label,
      parts: [
        ...[...byAccount].map(([account_id, rows]) => ({ account_id, amount: String(rows.reduce((sum, c) => sum + units(c.amount), 0) / 10_000), line_ids: rows.map((c) => c.id) })),
        ...parts.map((p) => {
          const account = findAccount(p.account, usable)!
          return { account_id: account.id, department_id: needsDepartment(account) ? p.department || null : null, amount: String(read(p.amount)), ...(p.tax ? { tax: p.tax, tax_amount: String(read(p.taxAmount)) } : {}) }
        }),
      ],
    })
  }
  return (
    <form onSubmit={(e) => { e.preventDefault(); send() }}>
      <section className="space-y-4 border-brand-300">
        <CardTitle>{showDates(t('accounting.bank.entryTitle', { date: line.date, amount: amount(line.amount, statement.currency) }))}</CardTitle>
        <p className="text-sm text-neutral-600">{t('accounting.bank.entryHelp')}</p>
        <Field label={t('accounting.entry.label')} maxLength={200} value={label} onChange={(e) => setLabel(e.target.value)} />
        {offered.length > 0 && (
          <fieldset className="space-y-2">
            <legend className="text-sm font-semibold">{t('accounting.bank.settles')}</legend>
            <ul className="max-h-60 divide-y overflow-auto text-sm">
              {offered.map((c) => (
                <li key={c.id}>
                  <label className="flex items-start gap-3 py-2">
                    <input type="checkbox" className="mt-1" checked={picked.has(c.id)} onChange={() => toggle(c.id)} />
                    <span className="min-w-0 flex-1">{showDates(c.date)} · {c.account_number} {c.account_label} · {c.reference} {c.label}</span>
                    <strong className="whitespace-nowrap tabular-nums">{amount(c.amount, statement.currency)}</strong>
                  </label>
                </li>
              ))}
            </ul>
          </fieldset>
        )}
        <datalist id={listId} className="hidden">{usable.map((a) => <option key={a.id} value={`${a.number} ${a.label}`} />)}</datalist>
        {parts.map((p, i) => {
          const account = findAccount(p.account, usable)
          return (
            <fieldset key={p.key} className="grid items-end gap-3 rounded border border-neutral-200 p-3 sm:grid-cols-2 lg:grid-cols-4">
              <legend className="px-1 text-sm font-semibold">{t('accounting.bank.counterpart', { number: i + 1 })}</legend>
              <div className="sm:col-span-2">
                <Field label={t('accounting.entry.account')} list={listId} autoComplete="off" placeholder={t('accounting.entry.accountHint')} value={p.account} onChange={(e) => set(p.key, { account: e.target.value })} required />
                {p.account.trim() && !account && <p className="mt-1 text-xs text-red-700">{t('accounting.expense.unknownAccount')}</p>}
              </div>
              {needsDepartment(account) && (
                <Select label={t('accounting.entry.department')} value={p.department} onChange={(e) => set(p.key, { department: e.target.value })} required>
                  <option value="" disabled>{t('accounting.choose')}</option>
                  {departments.filter((d) => d.status === 'actif' || d.id === p.department).map((d) => <option key={d.id} value={d.id}>{d.label}</option>)}
                </Select>
              )}
              <Field label={t('accounting.bank.partAmount')} inputMode="text" value={p.amount} onChange={(e) => set(p.key, { amount: e.target.value })} required />
              {taxes.length > 0 && read(p.amount) < 0 && (
                <Select label={t('accounting.bank.partTax')} value={p.tax} onChange={(e) => set(p.key, { tax: e.target.value, ...(e.target.value ? {} : { taxAmount: '' }) })}>
                  <option value="">{t('accounting.expense.noTax')}</option>
                  {taxes.map((x) => <option key={x.code} value={x.code}>{x.name}</option>)}
                </Select>
              )}
              {p.tax && <Field label={t('accounting.expense.taxAmount')} inputMode="decimal" value={p.taxAmount} onChange={(e) => set(p.key, { taxAmount: e.target.value })} required />}
              {(parts.length > 1 || settled.length > 0) && <Button aria-label={t('accounting.entry.removeLine', { number: i + 1 })} onClick={() => setParts(parts.filter((x) => x.key !== p.key))}>{t('accounting.entry.remove')}</Button>}
            </fieldset>
          )
        })}
        <div className="flex flex-wrap items-center justify-between gap-3">
          <Button onClick={() => setParts([...parts, suggested(gap)])}>{t('accounting.bank.addPart')}</Button>
          <p role="status" className="tabular-nums">{gap === 0 ? t('accounting.bank.partsAgree') : t('accounting.bank.partsGap', { gap: amount(gap / 10_000, statement.currency) })}</p>
        </div>
        <ErrorMessage error={create.error} />
        <div className="flex flex-wrap gap-2">
          <Button type="submit" disabled={create.isPending || unknown || gap !== 0 || parts.length + settled.length === 0}>{t('accounting.bank.createSubmit')}</Button>
          <Button onClick={onCancel}>{t('common.cancel')}</Button>
        </div>
      </section>
    </form>
  )
}
