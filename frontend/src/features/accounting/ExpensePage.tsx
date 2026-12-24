import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useState, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useNavigate, useParams } from 'react-router'
import { Badge, Button, CardTitle, ErrorMessage, Field, Form } from '@/components/ui'
import { useHereQuery, useOrganisation, useOrgMutation } from '@/features/admin/api'
import { amount, download, upload } from '@/features/socle/billing'
import { showDates } from '@/lib/dates'
import { ExpenseEditor, type ExpenseBody } from './ExpenseEditor'
import { EXPENSE_TONES, monthName, type Expense, type ExpenseBudget } from './model'
import { LedgerFrame } from './shared'

export function NewExpensePage() {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const create = useOrgMutation<Expense, ExpenseBody>((body) => ({ path: 'accounting/expense-invoices', here: true, body }), (row) => navigate(`/factures-frais/${row.id}`))
  return (
    <LedgerFrame title={t('accounting.expense.new')} help={t('accounting.expense.newHelp')}>
      {() => <ExpenseEditor pending={create.isPending} error={create.error} submit={t('accounting.save')} onSubmit={create.mutate} />}
    </LedgerFrame>
  )
}

export function ExpenseDetailPage() {
  const { t } = useTranslation()
  const { id } = useParams()
  const found = useHereQuery<Expense>(`accounting/expense-invoices/${id}`)
  const row = found.data
  return (
    <LedgerFrame title={row ? `${row.third_party} ${row.supplier_number}` : t('menu.accounting.expenses')} loading={found.isPending} error={found.error}>
      {() => row && <Detail key={row.version} row={row} />}
    </LedgerFrame>
  )
}

function Detail({ row }: { row: Expense }) {
  const { t } = useTranslation()
  const { canHere } = useOrganisation()
  const navigate = useNavigate()
  const [panel, setPanel] = useState<'edit' | 'refuse' | 'cancel' | null>(null)
  const act = useOrgMutation<Expense, { action: string; reason?: string }>(({ action, ...body }) => ({ path: `accounting/expense-invoices/${row.id}/${action}`, here: true, body: { version: row.version, ...body } }))
  const remove = useOrgMutation(() => ({ path: `accounting/expense-invoices/${row.id}`, method: 'DELETE', here: true }), () => navigate('/factures-frais'))
  const save = useOrgMutation<Expense, ExpenseBody>((body) => ({ path: `accounting/expense-invoices/${row.id}`, method: 'PUT', here: true, body: { ...body, version: row.version } }))
  const draft = row.status === 'brouillon'
  const waiting = row.status === 'a_approuver'
  const mayEdit = canHere('expense_invoice.create')
  const mayDecide = canHere('expense_invoice.approve') && waiting && !row.mine
  const unpaid = row.status === 'a_payer' && Number(row.paid_amount) === 0
  if (panel === 'edit') {
    return (
      <div className="space-y-4">
        <Button onClick={() => setPanel(null)}>{t('accounting.entry.leave')}</Button>
        <ExpenseEditor initial={row} pending={save.isPending} error={save.error} submit={t('accounting.save')} onSubmit={save.mutate} />
      </div>
    )
  }
  return (
    <>
      <section className="space-y-3">
        <p className="flex flex-wrap items-center gap-2">
          <strong className="text-lg tabular-nums">{amount(row.total, row.currency)}</strong>
          <Badge tone={EXPENSE_TONES[row.status]}>{t(`accounting.expense.statuses.${row.status}`)}</Badge>
          {row.overdue && <Badge tone="critical">{t('accounting.expense.overdue')}</Badge>}
        </p>
        <dl className="grid gap-3 text-sm sm:grid-cols-2 lg:grid-cols-3">
          <Fact name={t('accounting.expense.label')}>{row.label}</Fact>
          <Fact name={t('accounting.expense.invoicedOn')}>{showDates(row.invoiced_on)}</Fact>
          <Fact name={t('accounting.expense.due')}>{showDates(row.due_on)}</Fact>
          {Number(row.paid_amount) > 0 && <Fact name={t('accounting.expense.paid')}>{amount(row.paid_amount, row.currency)}</Fact>}
          <Fact name={t('accounting.expense.createdBy')}>{row.created_by}</Fact>
          {row.decided_by && <Fact name={t('accounting.expense.decidedBy')}>{row.decided_by}</Fact>}
          {row.reason && <Fact name={t('accounting.expense.reason')}>{row.reason}</Fact>}
        </dl>
        <div className="flex flex-wrap gap-4 text-sm">
          {row.entry_id && <Link className="underline" to={`/ecritures/${row.entry_id}`}>{t('accounting.expense.entry')}</Link>}
          {row.cancel_entry_id && <Link className="underline" to={`/ecritures/${row.cancel_entry_id}`}>{t('accounting.expense.cancelEntry')}</Link>}
        </div>
      </section>
      <section>
        <CardTitle>{t('accounting.expense.lines')}</CardTitle>
        <ul className="divide-y">
          {row.lines.map((l, i) => (
            <li key={i} className="flex flex-wrap items-start justify-between gap-3 py-3">
              <div>
                <p><strong className="tabular-nums">{l.account_number}</strong> {l.account_label}</p>
                <p className="text-sm text-neutral-600">{[l.label, l.department, l.tax && t(l.recoverable ? 'accounting.expense.taxKept' : 'accounting.expense.taxLost', { amount: amount(l.tax_amount, row.currency) })].filter(Boolean).join(' · ')}</p>
              </div>
              <span className="tabular-nums">{amount(l.net, row.currency)}</span>
            </li>
          ))}
        </ul>
      </section>
      {(draft || waiting) && <BudgetLeft row={row} />}
      <Paper row={row} editable={draft && mayEdit} />
      <section className="space-y-3">
        {draft && !row.has_file && <p>{t('accounting.expense.needsFile')}</p>}
        {waiting && row.mine && <p>{t('accounting.expense.needsOther')}</p>}
        <div className="flex flex-wrap gap-2">
          {draft && mayEdit && (
            <>
              <Button variant="primary" disabled={act.isPending || !row.has_file} onClick={() => act.mutate({ action: 'submit' })}>{t('accounting.expense.submit')}</Button>
              <Button onClick={() => setPanel('edit')}>{t('accounting.edit')}</Button>
              <Button disabled={remove.isPending} onClick={() => { if (window.confirm(t('accounting.expense.removeConfirm'))) remove.mutate(undefined) }}>{t('accounting.expense.remove')}</Button>
            </>
          )}
          {mayDecide && (
            <>
              <Button variant="primary" disabled={act.isPending} onClick={() => act.mutate({ action: 'approve' })}>{t('accounting.expense.approve')}</Button>
              <Button onClick={() => setPanel('refuse')}>{t('accounting.expense.refuse')}</Button>
            </>
          )}
          {(waiting || unpaid) && mayEdit && <Button onClick={() => setPanel('cancel')}>{t('accounting.expense.cancel')}</Button>}
          {row.status === 'a_payer' && canHere('payment_order.view') && <Link className="self-center underline" to="/reglements">{t('accounting.expense.pay')}</Link>}
        </div>
        {(panel === 'refuse' || panel === 'cancel')
          ? (
            <Form key={panel} pending={act.isPending} error={act.error} submit={t(`accounting.expense.${panel}Submit`)} onSubmit={(v) => act.mutate({ action: panel, reason: v.reason })}>
              <Field name="reason" label={t('accounting.expense.reason')} maxLength={300} required autoFocus />
              <Button onClick={() => setPanel(null)}>{t('common.cancel')}</Button>
            </Form>
          )
          : <ErrorMessage error={act.error ?? remove.error} />}
      </section>
    </>
  )
}

/** Ce que la facture laisse au budget du mois : une information, jamais un blocage (RG-ANA-05). */
function BudgetLeft({ row }: { row: Expense }) {
  const { t } = useTranslation()
  const found = useHereQuery<ExpenseBudget>(`accounting/expense-invoices/${row.id}/budget`)
  const data = found.data
  if (found.error) return <ErrorMessage error={found.error} />
  if (!data || data.rows.length === 0) return null
  return (
    <section>
      <CardTitle>{t('accounting.budget.hint')}</CardTitle>
      <ul className="divide-y text-sm">
        {data.rows.map((b, i) => (
          <li key={i} className="flex flex-wrap items-center justify-between gap-3 py-2">
            <span><span className="tabular-nums">{b.prefix}</span> {[b.label, b.department, monthName(b.month)].filter(Boolean).join(' · ')}</span>
            {b.planned
              ? <span className="flex flex-wrap items-center gap-2">{t('accounting.budget.hintFacts', { budget: amount(b.budget, data.currency), spent: amount(b.spent, data.currency), amount: amount(b.amount, data.currency) })} <Badge tone={Number(b.left) < 0 ? 'warning' : 'good'}>{t(Number(b.left) < 0 ? 'accounting.budget.over' : 'accounting.budget.left', { amount: amount(Math.abs(Number(b.left)), data.currency) })}</Badge></span>
              : <Badge tone="warning">{t('accounting.budget.unplanned')}</Badge>}
          </li>
        ))}
      </ul>
    </section>
  )
}

export function Fact({ name, children }: { name: string; children: ReactNode }) {
  return <div><dt className="text-neutral-600">{name}</dt><dd>{children}</dd></div>
}

function Paper({ row, editable }: { row: Expense; editable: boolean }) {
  const { t } = useTranslation()
  const { organisationId, establishmentId } = useOrganisation()
  const context = { organisationId, establishmentId }
  const queryClient = useQueryClient()
  const [error, setError] = useState<unknown>(null)
  const path = `accounting/expense-invoices/${row.id}/file`
  const add = useMutation({
    mutationFn: (form: FormData) => upload<Expense>(path, context, form),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ['org', organisationId] }),
  })
  if (!row.has_file && !editable) return null
  return (
    <section className="space-y-3">
      <CardTitle action={row.has_file && <Button onClick={() => { setError(null); download(path, context).catch(setError) }}>{t('accounting.entry.download')}</Button>}>{t('accounting.expense.file')}</CardTitle>
      {row.has_file && <p className="text-sm">{t('accounting.expense.filePresent')}</p>}
      {editable && (
        <form className="flex flex-wrap items-end gap-3" onSubmit={(e) => { e.preventDefault(); add.mutate(new FormData(e.currentTarget)) }}>
          <Field name="file" type="file" accept="image/jpeg,image/png,application/pdf" label={t('accounting.entry.file')} required />
          <Button type="submit" variant="secondary" disabled={add.isPending}>{t(row.has_file ? 'accounting.expense.replaceFile' : 'accounting.entry.addFile')}</Button>
        </form>
      )}
      <ErrorMessage error={error ?? add.error} />
    </section>
  )
}
