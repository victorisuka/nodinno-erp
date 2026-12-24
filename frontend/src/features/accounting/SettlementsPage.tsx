import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useNavigate, useSearchParams } from 'react-router'
import { Badge, Button, CardTitle } from '@/components/ui'
import { useHereQuery, useOrganisation, useOrgMutation } from '@/features/admin/api'
import { Select } from '@/features/admin/shared'
import { amount } from '@/features/socle/billing'
import { showDates } from '@/lib/dates'
import { ORDER_TONES, isTaken, type Payable, type PayableList, type PaymentOrder, type PaymentOrderPage } from './model'
import { fromPayable, type OrderBody, type OrderLine } from './order'
import { PaymentForm } from './PaymentForm'
import { LedgerFrame } from './shared'

/** E164 : ce qu'il y a à payer, puis les ordres de règlement (Comptabilité, 8.4). */
export function SettlementsPage() {
  const { t } = useTranslation()
  const { canHere, establishmentId } = useOrganisation()
  const navigate = useNavigate()
  const [params, setParams] = useSearchParams()
  const page = Number(params.get('page') ?? 1)
  const status = params.get('status') ?? ''
  const due = useHereQuery<PayableList>('accounting/payables')
  const orders = useHereQuery<PaymentOrderPage>(`accounting/payment-orders?${new URLSearchParams({ page: String(page), ...(status ? { status } : {}) })}`)
  const [picked, setPicked] = useState<string[]>([])
  const [start, setStart] = useState<OrderLine[] | null>(null)
  const create = useOrgMutation<PaymentOrder, OrderBody>((body) => ({ path: 'accounting/payment-orders', here: true, body }), (row) => navigate(`/reglements/${row.id}`))
  const go = (values: Record<string, string>) => setParams(Object.fromEntries(Object.entries(values).filter(([, v]) => v)), { replace: true })
  const may = canHere('payment_order.create')
  const rows = due.data?.payables ?? []
  const free = rows.filter((r) => !r.problem)
  const chosen = free.filter((r) => picked.includes(r.object_id))
  // Un ordre n'a qu'une devise : la première pièce cochée la fixe.
  const currency = chosen[0]?.currency
  return (
    <LedgerFrame title={t('menu.accounting.payments')} help={t('accounting.payment.help')} loading={!!establishmentId && (due.isPending || orders.isPending)} error={due.error ?? orders.error}
      actions={may && due.data?.active && !start && <Button onClick={() => { create.reset(); setStart([]) }}>{t('accounting.payment.advance')}</Button>}>
      {() => due.data && (
        <>
          {start
            ? (
              <section className="space-y-4">
                <CardTitle action={<Button onClick={() => setStart(null)}>{t('common.cancel')}</Button>}>{t('accounting.payment.prepare')}</CardTitle>
                <PaymentForm initial={start} currency={currency} journals={due.data.journals} today={due.data.today} pending={create.isPending} error={create.error} submit={t('accounting.payment.save')} onSubmit={create.mutate} />
              </section>
            )
            : (
              <section className="space-y-3">
                <CardTitle action={may && chosen.length > 0 && <Button variant="primary" onClick={() => { create.reset(); setStart(chosen.map(fromPayable)) }}>{t('accounting.payment.prepareCount', { count: chosen.length })}</Button>}>{t('accounting.payment.toPay')}</CardTitle>
                {!due.data.active && <p>{t('accounting.entry.inactive')}</p>}
                {due.data.active && rows.length === 0 && <p>{t('accounting.payment.nothing')}</p>}
                <ul className="divide-y">
                  {rows.map((r) => (
                    <Due key={`${r.kind}-${r.object_id}`} row={r} checked={picked.includes(r.object_id)} disabled={!may || !!r.problem || (!!currency && r.currency !== currency)}
                      onCheck={(on) => setPicked(on ? [...picked, r.object_id] : picked.filter((id) => id !== r.object_id))} />
                  ))}
                </ul>
              </section>
            )}
          <section className="space-y-3">
            <CardTitle>{t('accounting.payment.orders')}</CardTitle>
            <Select label={t('accounting.expense.status')} value={status} onChange={(e) => go({ status: e.target.value })}>
              <option value="">{t('accounting.expense.all')}</option>
              {Object.keys(ORDER_TONES).map((s) => <option key={s} value={s}>{t(`accounting.payment.statuses.${s}`)}</option>)}
            </Select>
            {orders.data?.results.length === 0 && <p>{t('accounting.payment.noOrder')}</p>}
            <ul className="divide-y">
              {orders.data?.results.map((o) => (
                <li key={o.id} className="flex flex-wrap items-start justify-between gap-3 py-3">
                  <div className="min-w-0 space-y-1">
                    <p className="flex flex-wrap items-center gap-2">
                      <Link className="font-semibold underline" to={`/reglements/${o.id}`}>{o.number}</Link>
                      <Badge tone={ORDER_TONES[o.status]}>{t(`accounting.payment.statuses.${o.status}`)}</Badge>
                    </p>
                    <p className="text-sm text-neutral-600">{[t(`accounting.payment.methods.${o.method}`), showDates(o.paid_on ?? o.planned_on), o.suppliers.join(', ')].join(' · ')}</p>
                  </div>
                  <strong className="tabular-nums">{amount(o.total, o.currency)}</strong>
                </li>
              ))}
            </ul>
            {(page > 1 || orders.data?.next) && (
              <div className="flex gap-2">
                <Button disabled={page === 1} onClick={() => go({ status, page: String(page - 1) })}>{t('common.previous')}</Button>
                <Button disabled={!orders.data?.next} onClick={() => go({ status, page: String(page + 1) })}>{t('common.next')}</Button>
              </div>
            )}
          </section>
        </>
      )}
    </LedgerFrame>
  )
}

function Due({ row, checked, disabled, onCheck }: { row: Payable; checked: boolean; disabled: boolean; onCheck: (on: boolean) => void }) {
  const { t } = useTranslation()
  const name = [row.name, row.number].filter(Boolean).join(' ')
  return (
    <li className="flex items-start gap-3 py-3">
      <input type="checkbox" className="mt-1" aria-label={t('accounting.payment.pick', { name })} checked={checked} disabled={disabled} onChange={(e) => onCheck(e.target.checked)} />
      <div className="flex min-w-0 flex-1 flex-wrap items-start justify-between gap-3">
        <div className="min-w-0 space-y-1">
          <p className="flex flex-wrap items-center gap-2">
            <strong>{row.name}</strong> <span>{row.number}</span>
            <Badge tone={isTaken(row.kind) ? 'good' : 'neutral'}>{t(`accounting.payment.kinds.${row.kind}`)}</Badge>
            {row.overdue && <Badge tone="critical">{t('accounting.expense.overdue')}</Badge>}
            {row.problem && <Badge tone="warning">{t(`accounting.payment.problems.${row.problem}`, { order: row.order })}</Badge>}
          </p>
          <p className="text-sm text-neutral-600">{[row.due_on && showDates(t('accounting.expense.dueOn', { date: row.due_on })), row.bank !== 'validees' && !isTaken(row.kind) && t(`accounting.payment.banks.${row.bank}`)].filter(Boolean).join(' · ')}</p>
        </div>
        <strong className="tabular-nums">{isTaken(row.kind) && '− '}{amount(row.amount, row.currency)}</strong>
      </div>
    </li>
  )
}
