import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Button, CardTitle, ErrorMessage, Field, Form, Loading } from '@/components/ui'
import { useHereQuery, useOrganisation, useOrgMutation } from '@/features/admin/api'
import { Select } from '@/features/admin/shared'
import { NUMBER, decimal, quantity } from '@/features/inventory/model'
import { amount } from '@/features/socle/billing'
import { showDates } from '@/lib/dates'
import { duration, type Costs, type Order, type ProviderInvoice } from './model'

/** Main-d'œuvre, pièces et prestataire. Ce qui n'a pas de prix se dit, il ne s'estime pas. */
export function OrderCosts({ order }: { order: Order }) {
  const { canHere } = useOrganisation()
  return canHere('maintenance_report.view') && order.status !== 'annule' ? <Section order={order} /> : null
}

function Section({ order }: { order: Order }) {
  const { t } = useTranslation()
  const { canHere } = useOrganisation()
  const [adding, setAdding] = useState(false)
  const found = useHereQuery<Costs>(`maintenance/work-orders/${order.id}/costs`)
  const act = useOrgMutation<Order, { id?: string; body?: Record<string, unknown> }>(({ id, body }) => ({ path: `maintenance/work-orders/${order.id}/expenses${id ? `/${id}` : ''}`, method: id ? 'DELETE' : 'POST', here: true, body }), () => setAdding(false))
  if (!found.data) return <section><CardTitle>{t('maintenance.costs.title')}</CardTitle>{found.error ? <ErrorMessage error={found.error} /> : <Loading />}</section>
  const costs = found.data
  const money = (value: string | null) => (value === null ? t('maintenance.costs.unpriced') : amount(value, costs.currency))
  const edits = canHere('work_order.close') && !costs.final
  const rows: [string, string, string | null, boolean][] = [
    [t('maintenance.costs.labour'), [costs.minutes > 0 && duration(costs.minutes), costs.hourly_rate !== null && t('maintenance.costs.rate', { rate: amount(costs.hourly_rate, costs.currency) })].filter(Boolean).join(' · '), costs.labour, costs.minutes > 0],
    ...costs.part_lines.filter((p) => Number(p.used) > 0).map((p): [string, string, string | null, boolean] => [p.label, `${quantity(p.used, p.unit ? t(`inventory.units.${p.unit}`, { defaultValue: p.unit }) : undefined)}${p.unit_cost === null ? '' : ` × ${amount(p.unit_cost, costs.currency)}`}`, p.total, true]),
  ]
  return (
    <section className="space-y-3">
      <CardTitle>{t('maintenance.costs.title')}</CardTitle>
      <table className="w-full max-w-2xl text-sm">
        <tbody>
          {rows.filter((r) => r[3]).map(([label, detail, value], i) => <tr key={i} className="border-t border-neutral-200"><td className="py-1.5 pr-2">{label}<span className="block text-neutral-600">{detail}</span></td><td className="py-1.5 text-right tabular-nums">{money(value)}</td></tr>)}
          {costs.expenses.map((e) => (
            <tr key={e.id} className="border-t border-neutral-200">
              <td className="py-1.5 pr-2">{e.label}<span className="block text-neutral-600">{t('maintenance.costs.provider')} {edits && <Button aria-label={t('maintenance.costs.removeNamed', { name: e.label })} disabled={act.isPending} onClick={() => act.mutate({ id: e.id })}>{t('maintenance.remove')}</Button>}</span></td>
              <td className="py-1.5 text-right tabular-nums">{money(e.amount)}</td>
            </tr>
          ))}
          <tr className="border-t border-neutral-400 font-semibold"><td className="py-1.5">{t(costs.final ? 'maintenance.costs.totalFinal' : 'maintenance.costs.total')}</td><td className="py-1.5 text-right tabular-nums">{money(costs.total)}</td></tr>
        </tbody>
      </table>
      {costs.missing.length > 0 && <p role="note" className="rounded border border-amber-300 bg-amber-50 p-3 text-sm">{t('maintenance.costs.incomplete')} {costs.missing.map((m) => t(`maintenance.costs.missing.${m}`)).join(' ')}</p>}
      {order.to_capitalise && <p className="text-sm">{t('maintenance.costs.capitalised')}</p>}
      {edits && <Button onClick={() => { act.reset(); setAdding(!adding) }}>{t('maintenance.costs.add')}</Button>}
      <ErrorMessage error={act.error} />
      {adding && edits && <Expense currency={costs.currency} pending={act.isPending} onSubmit={(body) => act.mutate({ body })} />}
    </section>
  )
}

function Expense({ currency, pending, onSubmit }: { currency: string; pending: boolean; onSubmit: (body: Record<string, unknown>) => void }) {
  const { t } = useTranslation()
  const [invoice, setInvoice] = useState('')
  const found = useHereQuery<ProviderInvoice[]>('maintenance/provider-invoices')
  const invoices = (found.data ?? []).filter((i) => Number(i.left) > 0)
  const chosen = invoices.find((i) => i.id === invoice)
  return (
    <Form pending={pending || found.isPending} error={found.error} submit={t('maintenance.save')} onSubmit={(v) => onSubmit({ amount: decimal(v.amount), label: v.label ?? '', invoice_id: invoice || null })}>
      {invoices.length > 0 && (
        <Select label={t('maintenance.costs.source')} value={invoice} onChange={(e) => setInvoice(e.target.value)}>
          <option value="">{t('maintenance.costs.typed')}</option>
          {invoices.map((i) => <option key={i.id} value={i.id}>{t('maintenance.costs.invoice', { supplier: i.supplier, number: i.number, date: showDates(i.invoiced_on), left: amount(i.left, i.currency) })}</option>)}
        </Select>
      )}
      {!chosen && <Field name="label" label={t('maintenance.costs.label')} maxLength={200} required />}
      <Field key={invoice} name="amount" inputMode="decimal" pattern={NUMBER} label={t('maintenance.costs.amount', { currency })} defaultValue={chosen?.left ?? ''} required />
    </Form>
  )
}
