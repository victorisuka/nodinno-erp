import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useParams } from 'react-router'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { Badge, Button, CardTitle, ErrorMessage, Field, Form } from '@/components/ui'
import { useHereQuery, useOrganisation, useOrgMutation } from '@/features/admin/api'
import { amount, download } from '@/features/socle/billing'
import { showDates } from '@/lib/dates'
import { Fact } from './ExpensePage'
import { ORDER_TONES, isTaken, type PayableList, type PaymentOrder } from './model'
import { fromOrder, type OrderBody } from './order'
import { PaymentForm } from './PaymentForm'
import { LedgerFrame } from './shared'

const moment = (value: string) => new Date(value).toLocaleString('fr-FR', { dateStyle: 'short', timeStyle: 'short' })

export function SettlementPage() {
  const { t } = useTranslation()
  const { id } = useParams()
  const found = useHereQuery<PaymentOrder>(`accounting/payment-orders/${id}`)
  const order = found.data
  return (
    <LedgerFrame title={order ? t('accounting.payment.title', { number: order.number }) : t('menu.accounting.payments')} loading={found.isPending} error={found.error}>
      {() => order && <Detail key={order.version} order={order} />}
    </LedgerFrame>
  )
}

type Panel = 'edit' | 'cancel' | 'confirm' | 'reverse'

function Detail({ order }: { order: PaymentOrder }) {
  const { t } = useTranslation()
  const { canHere } = useOrganisation()
  const [panel, setPanel] = useState<Panel | null>(null)
  const act = useOrgMutation<PaymentOrder, { action: string } & Record<string, unknown>>(({ action, ...body }) => ({ path: `accounting/payment-orders/${order.id}/${action}`, here: true, body: { version: order.version, ...body } }))
  const mayPrepare = canHere('payment_order.create')
  const mayExecute = canHere('payment_order.execute')
  const { status } = order
  const open = ['brouillon', 'a_approuver', 'approuve'].includes(status)
  if (panel === 'edit') return <EditPanel order={order} onDone={() => setPanel(null)} />
  return (
    <>
      <section className="space-y-3">
        <p className="flex flex-wrap items-center gap-2">
          <strong className="text-lg tabular-nums">{amount(order.total, order.currency)}</strong>
          <Badge tone={ORDER_TONES[status]}>{t(`accounting.payment.statuses.${status}`)}</Badge>
        </p>
        <p className="text-sm">{t(`accounting.payment.next.${status}`)}</p>
        <dl className="grid gap-3 text-sm sm:grid-cols-2 lg:grid-cols-3">
          <Fact name={t('accounting.payment.method')}>{t(`accounting.payment.methods.${order.method}`)}, {order.journal}</Fact>
          <Fact name={t('accounting.payment.plannedOn')}>{showDates(order.planned_on)}</Fact>
          <Fact name={t('accounting.payment.preparedBy')}>{order.prepared_by}</Fact>
          {order.executed_at && <Fact name={t('accounting.payment.executedBy')}>{order.executed_by}, {moment(order.executed_at)}</Fact>}
          {order.paid_on && <Fact name={t('accounting.payment.paidOn')}>{showDates(order.paid_on)}, {order.confirmed_by}</Fact>}
          {order.reference && <Fact name={t('accounting.payment.reference')}>{order.reference}</Fact>}
          {order.note && <Fact name={t('accounting.payment.note')}>{order.note}</Fact>}
          {order.reason && <Fact name={t('accounting.expense.reason')}>{order.reason}</Fact>}
        </dl>
        <div className="flex flex-wrap gap-4 text-sm">
          {order.entry_id && <Link className="underline" to={`/ecritures/${order.entry_id}`}>{t('accounting.expense.entry')}</Link>}
          {order.cancel_entry_id && <Link className="underline" to={`/ecritures/${order.cancel_entry_id}`}>{t('accounting.expense.cancelEntry')}</Link>}
        </div>
      </section>
      <section>
        <CardTitle>{t('accounting.payment.lines')}</CardTitle>
        <ul className="divide-y">
          {order.lines.map((l) => (
            <li key={l.id} className="flex flex-wrap items-start justify-between gap-3 py-3">
              <div className="space-y-1">
                <p className="flex flex-wrap items-center gap-2">
                  <strong>{l.third_party}</strong> <span>{l.number}</span> <Badge>{t(`accounting.payment.kinds.${l.kind}`)}</Badge>
                  {l.rejected && <Badge tone="critical">{t('accounting.payment.rejected')}</Badge>}
                </p>
                <p className="text-sm text-neutral-600">{[Number(l.withheld) > 0 && t('accounting.payment.withheldOf', { amount: amount(l.withheld, order.currency) }), order.method === 'virement' && open && !isTaken(l.kind) && l.bank !== 'validees' && t(`accounting.payment.banks.${l.bank}`)].filter(Boolean).join(' · ')}</p>
              </div>
              <span className="tabular-nums">{isTaken(l.kind) && '− '}{amount(l.amount, order.currency)}</span>
            </li>
          ))}
        </ul>
      </section>
      {status === 'execute' && order.method === 'virement' && mayExecute && <TransferFile order={order} />}
      <section className="space-y-3">
        <div className="flex flex-wrap gap-2">
          {status === 'brouillon' && mayPrepare && (
            <>
              <Button variant="primary" disabled={act.isPending} onClick={() => act.mutate({ action: 'submit' })}>{t('accounting.payment.submit')}</Button>
              <Button onClick={() => setPanel('edit')}>{t('accounting.edit')}</Button>
            </>
          )}
          {status === 'approuve' && mayExecute && <Button variant="primary" disabled={act.isPending} onClick={() => { if (window.confirm(t('accounting.payment.executeConfirm', { amount: amount(order.total, order.currency) }))) act.mutate({ action: 'execute' }) }}>{t('accounting.payment.execute')}</Button>}
          {status === 'execute' && mayExecute && panel !== 'confirm' && <Button variant="primary" onClick={() => setPanel('confirm')}>{t('accounting.payment.confirm')}</Button>}
          {(open || status === 'execute') && mayPrepare && <Button onClick={() => setPanel('cancel')}>{t('accounting.payment.cancel')}</Button>}
          {status === 'confirme' && mayExecute && <Button onClick={() => setPanel('reverse')}>{t('accounting.payment.reverse')}</Button>}
        </div>
        {panel === null && <ErrorMessage error={act.error} />}
        {(panel === 'cancel' || panel === 'reverse') && (
          <Form key={panel} pending={act.isPending} error={act.error} submit={t(`accounting.payment.${panel}Submit`)} onSubmit={(v) => act.mutate({ action: panel, reason: v.reason })}>
            <Field name="reason" label={t('accounting.expense.reason')} maxLength={300} required autoFocus />
            <Button onClick={() => setPanel(null)}>{t('common.cancel')}</Button>
          </Form>
        )}
        {panel === 'confirm' && <ConfirmPanel order={order} pending={act.isPending} error={act.error} onSubmit={(body) => act.mutate({ action: 'confirm', ...body })} onCancel={() => setPanel(null)} />}
      </section>
    </>
  )
}

function ConfirmPanel({ order, pending, error, onSubmit, onCancel }: { order: PaymentOrder; pending: boolean; error: unknown; onSubmit: (body: Record<string, unknown>) => void; onCancel: () => void }) {
  const { t } = useTranslation()
  const [rejected, setRejected] = useState<string[]>([])
  const several = order.lines.length > 1
  return (
    <Form pending={pending} error={error} submit={t('accounting.payment.confirmSubmit')} onSubmit={(v) => onSubmit({ paid_on: v.paid_on, reference: v.reference, rejected })}>
      <Field name="paid_on" type="date" label={t('accounting.payment.paidOn')} required />
      <Field name="reference" label={t('accounting.payment.reference')} maxLength={100} required />
      {several && (
        <fieldset className="space-y-2 text-sm">
          <legend className="font-semibold">{t('accounting.payment.anyRejected')}</legend>
          {order.lines.map((l) => (
            <label key={l.id} className="flex gap-2"><input type="checkbox" checked={rejected.includes(l.id)} onChange={(e) => setRejected(e.target.checked ? [...rejected, l.id] : rejected.filter((x) => x !== l.id))} /> {l.third_party} {l.number}</label>
          ))}
        </fieldset>
      )}
      <Button onClick={onCancel}>{t('common.cancel')}</Button>
    </Form>
  )
}

/** Le fichier ne se télécharge qu'une fois : son empreinte reste sur l'ordre. */
function TransferFile({ order }: { order: PaymentOrder }) {
  const { t } = useTranslation()
  const { organisationId, establishmentId } = useOrganisation()
  const queryClient = useQueryClient()
  const take = useMutation({
    mutationFn: () => download(`accounting/payment-orders/${order.id}/file`, { organisationId, establishmentId }, {}),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ['org', organisationId] }),
  })
  return (
    <section className="space-y-3">
      <CardTitle>{t('accounting.payment.file')}</CardTitle>
      {order.file_taken_at
        ? <p className="break-all text-sm">{t('accounting.payment.fileTaken', { date: moment(order.file_taken_at), hash: order.file_hash })}</p>
        : <><p className="text-sm">{t('accounting.payment.fileOnce')}</p><Button disabled={take.isPending} onClick={() => take.mutate()}>{t('accounting.payment.takeFile')}</Button></>}
      <ErrorMessage error={take.error} />
    </section>
  )
}

function EditPanel({ order, onDone }: { order: PaymentOrder; onDone: () => void }) {
  const { t } = useTranslation()
  const due = useHereQuery<PayableList>('accounting/payables')
  const save = useOrgMutation<PaymentOrder, OrderBody>((body) => ({ path: `accounting/payment-orders/${order.id}`, method: 'PUT', here: true, body: { ...body, version: order.version } }), onDone)
  return (
    <div className="space-y-4">
      <Button onClick={onDone}>{t('accounting.entry.leave')}</Button>
      <ErrorMessage error={due.error} />
      {due.data && <PaymentForm initial={fromOrder(order)} order={order} journals={due.data.journals} today={due.data.today} pending={save.isPending} error={save.error} submit={t('accounting.save')} onSubmit={save.mutate} />}
    </div>
  )
}
