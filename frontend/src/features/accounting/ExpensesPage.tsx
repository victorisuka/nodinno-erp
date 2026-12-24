import { useTranslation } from 'react-i18next'
import { Link, useSearchParams } from 'react-router'
import { Badge, Button, Field, LinkButton } from '@/components/ui'
import { useHereQuery, useOrganisation } from '@/features/admin/api'
import { Select } from '@/features/admin/shared'
import { amount } from '@/features/socle/billing'
import { showDates } from '@/lib/dates'
import { EXPENSE_TONES, type ExpensePage } from './model'
import { LedgerFrame } from './shared'

/** E163 : factures de frais, sans commande (Comptabilité, 8.3). */
export function ExpensesPage() {
  const { t } = useTranslation()
  const { canHere, establishmentId } = useOrganisation()
  const [params, setParams] = useSearchParams()
  const page = Number(params.get('page') ?? 1)
  const query = new URLSearchParams(params)
  query.set('page', String(page))
  const list = useHereQuery<ExpensePage>(`accounting/expense-invoices?${query}`)
  const filter = (name: string, value: string) => {
    const next = new URLSearchParams(params)
    if (value) next.set(name, value)
    else next.delete(name)
    if (name !== 'page') next.delete('page')
    setParams(next, { replace: true })
  }
  const rows = list.data?.results ?? []
  return (
    <LedgerFrame title={t('menu.accounting.expenses')} help={t('accounting.expense.help')} loading={!!establishmentId && list.isPending} error={list.error}
      actions={canHere('expense_invoice.create') && <LinkButton variant="primary" to="/factures-frais/nouvelle">{t('accounting.expense.new')}</LinkButton>}>
      {() => (
        <>
          <section className="grid gap-3 sm:grid-cols-2">
            <Field type="search" label={t('accounting.expense.search')} value={params.get('search') ?? ''} onChange={(e) => filter('search', e.target.value)} />
            <Select label={t('accounting.expense.status')} value={params.get('status') ?? ''} onChange={(e) => filter('status', e.target.value)}>
              <option value="">{t('accounting.expense.all')}</option>
              {Object.keys(EXPENSE_TONES).map((s) => <option key={s} value={s}>{t(`accounting.expense.statuses.${s}`)}</option>)}
            </Select>
          </section>
          {rows.length === 0 && <p>{t(params.get('search') || params.get('status') ? 'accounting.expense.noMatch' : 'accounting.expense.none')}</p>}
          <ul className="divide-y">
            {rows.map((row) => (
              <li key={row.id} className="flex flex-wrap items-start justify-between gap-3 py-3">
                <div className="min-w-0 space-y-1">
                  <p className="flex flex-wrap items-center gap-2">
                    <Link className="font-semibold underline" to={`/factures-frais/${row.id}`}>{row.third_party} {row.supplier_number}</Link>
                    <Badge tone={EXPENSE_TONES[row.status]}>{t(`accounting.expense.statuses.${row.status}`)}</Badge>
                    {row.overdue && <Badge tone="critical">{t('accounting.expense.overdue')}</Badge>}
                  </p>
                  <p className="text-sm text-neutral-600">{[row.label, showDates(t('accounting.expense.dueOn', { date: row.due_on }))].join(' · ')}</p>
                </div>
                <strong className="tabular-nums">{amount(row.total, row.currency)}</strong>
              </li>
            ))}
          </ul>
          {(page > 1 || list.data?.next) && (
            <div className="flex gap-2">
              <Button disabled={page === 1} onClick={() => filter('page', String(page - 1))}>{t('common.previous')}</Button>
              <Button disabled={!list.data?.next} onClick={() => filter('page', String(page + 1))}>{t('common.next')}</Button>
            </div>
          )}
        </>
      )}
    </LedgerFrame>
  )
}
