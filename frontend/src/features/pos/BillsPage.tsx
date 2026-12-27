import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import type { components } from '@/api/schema'
import { Badge, Button, CardTitle, Field, Loading } from '@/components/ui'
import { useHereQuery, useOrganisation, useOrgMutation } from '@/features/admin/api'
import { AdminPage } from '@/features/admin/shared'
import { amount } from '@/features/socle/billing'
import { quantity, usePrint, type Bill, type BillRow } from './bills'
import { CustomerPicker } from './CustomerPicker'
import { useAllowed } from './server'
import { CurrentServer, ServerGate } from './ServerGate'
import { ErrorMessage } from './shared'
import { Sheet } from './Sheet'

const when = (value: string | null) => (value ? new Date(value).toLocaleString('fr-FR', { dateStyle: 'short', timeStyle: 'short' }) : '')

/** E100 Additions : retrouver un ticket, le réimprimer, le refaire au nom d'un client, rembourser. */
export function BillsPage() {
  return <ServerGate><BillsScreen /></ServerGate>
}

function BillsScreen() {
  const { t } = useTranslation()
  const { establishmentId } = useOrganisation()
  const [search, setSearch] = useState('')
  const [day, setDay] = useState('')
  const [open, setOpen] = useState<string | null>(null)
  const rows = useHereQuery<BillRow[]>(`pos/bills?${new URLSearchParams({ q: search.trim(), ...(day ? { day } : {}) })}`)
  if (!establishmentId) return <AdminPage title={t('menu.pos.bills')}><p>{t('context.chooseEstablishment')}</p></AdminPage>
  return (
    <AdminPage title={t('menu.pos.bills')} actions={<CurrentServer />} loading={rows.isPending && !rows.data && !search && !day} error={rows.error}>
      <div className="grid gap-3 sm:grid-cols-[1fr_12rem]">
        <Field label={t('pos.bills.search')} type="search" value={search} onChange={(e) => setSearch(e.target.value)} />
        <Field label={t('pos.bills.day')} type="date" value={day} onChange={(e) => setDay(e.target.value)} />
      </div>
      {rows.data?.length === 0 && <p>{t('pos.bills.none')}</p>}
      <ul className="divide-y divide-neutral-200">
        {rows.data?.map((row) => (
          <li key={row.id}>
            <button type="button" className="flex min-h-14 w-full flex-wrap items-center justify-between gap-x-4 gap-y-1 py-2 text-left hover:bg-neutral-50" onClick={() => setOpen(row.id)}>
              <span>
                <strong>{row.invoice_number ?? (row.room ? t('pos.room.room', { number: row.room }) : row.event_number ? t('pos.event.on', { number: row.event_number }) : t('pos.bills.noInvoice'))}</strong> {row.customer_name}
                <span className="block text-sm text-neutral-600">{when(row.settled_at)} · {t('pos.bills.orderOf', { number: row.order_number, outlet: row.outlet_name })}</span>
              </span>
              <span className="flex items-center gap-2">
                {row.left_due && <Badge tone="warning">{t('pos.bills.due')}</Badge>}
                {row.status === 'imputation_annulee' && <Badge>{t('pos.room.reversed')}</Badge>}
                {row.refunded && <Badge>{t('pos.bills.refunded')}</Badge>}
                <strong className="tabular-nums">{amount(row.total, row.currency)}</strong>
              </span>
            </button>
          </li>
        ))}
      </ul>
      {open && <Detail key={open} id={open} onClose={() => setOpen(null)} />}
    </AdminPage>
  )
}

type Asking = 'send' | 'reissue' | 'refund' | 'reverse'

function Detail({ id, onClose }: { id: string; onClose: () => void }) {
  const { t } = useTranslation()
  const allowed = useAllowed()
  const print = usePrint()
  const bill = useHereQuery<Bill>(`pos/bills/${id}`)
  const [asking, setAsking] = useState<Asking | null>(null)
  const [message, setMessage] = useState('')
  const finished = (text: string) => { setAsking(null); setMessage(text) }
  const data = bill.data
  if (!data) return <Sheet title={t('pos.bills.title')} onClose={onClose}>{bill.error ? <ErrorMessage error={bill.error} /> : <Loading />}</Sheet>
  const room = data.room_charge
  const event = data.event_charge
  const onAccount = room ?? event
  const left = data.lines.some((l) => Number(l.quantity) > Number(l.credited))
  const toggle = (what: Asking) => { setMessage(''); setAsking(asking === what ? null : what) }
  return (
    <Sheet title={data.invoice_number ?? (room ? t('pos.room.room', { number: room.room }) : event ? t('pos.event.on', { number: event.event_number }) : t('pos.bills.noInvoice'))} onClose={onClose}>
      <p>
        {t('pos.bills.orderOf', { number: data.order_number, outlet: data.outlet_name })}{data.place ? ` · ${data.place}` : data.table_number && ` · ${t('pos.bills.table', { number: data.table_number })}`}
        <span className="block text-neutral-600">{when(data.settled_at)} · {data.customer_name || room?.guest || event?.event_title || t('pos.bills.walkIn')}</span>
        {data.reason && <span className="block">{data.reason}</span>}
        {onAccount && <span className="block">{onAccount.reversed_at ? t('pos.room.reversedOn', { date: when(onAccount.reversed_at), reason: onAccount.reversal_reason }) : t(room ? 'pos.room.onFolio' : 'pos.event.onAccount')}</span>}
      </p>
      <ul className="space-y-1">
        {data.lines.map((l) => (
          <li key={l.id} className="flex justify-between gap-3">
            <span>{quantity(l.quantity)} × {l.label} {Number(l.credited) > 0 && <Badge>{t('pos.bills.credited', { value: quantity(l.credited) })}</Badge>}</span>
            <span className="whitespace-nowrap tabular-nums">{amount(l.total, data.currency)}</span>
          </li>
        ))}
        <li className="flex justify-between border-t border-neutral-200 pt-1 font-semibold"><span>{t('pos.order.total')}</span><span className="tabular-nums">{amount(data.total, data.currency)}</span></li>
      </ul>
      {data.payments.length > 0 && (
        <section>
          <CardTitle>{t('pos.bills.payments')}</CardTitle>
          <ul>{data.payments.map((p, i) => <li key={i} className="flex justify-between gap-3"><span>{p.method_name} {p.reference}</span><span className="tabular-nums">{amount(p.amount, p.currency)}{Number(p.tip) > 0 && ` + ${t('pos.bills.withTip', { amount: amount(p.tip, p.currency) })}`}</span></li>)}</ul>
        </section>
      )}
      {data.refunds.length > 0 && (
        <section>
          <CardTitle>{t('pos.bills.refunds')}</CardTitle>
          <ul>{data.refunds.map((r) => <li key={r.id} className="flex justify-between gap-3"><span>{r.number} · {r.reason}</span><span className="tabular-nums">{amount(r.total, data.currency)}</span></li>)}</ul>
        </section>
      )}
      {message && <p role="status" className="rounded border border-emerald-200 bg-emerald-50 px-3 py-2.5 text-emerald-900">{message}</p>}
      <ErrorMessage error={print.error} />
      {data.invoice_number && (
        <div className="flex flex-wrap gap-2">
          <Button className="min-h-11" disabled={print.isPending} onClick={() => print.mutate({ id, document: 'ticket' })}>{t('pos.bills.ticket')}</Button>
          <Button className="min-h-11" aria-expanded={asking === 'send'} onClick={() => toggle('send')}>{t('pos.bills.send')}</Button>
          {allowed('bill.settle') && !data.customer_name && !data.refunds.length && <Button className="min-h-11" aria-expanded={asking === 'reissue'} onClick={() => toggle('reissue')}>{t('pos.bills.reissue')}</Button>}
          {allowed('bill.refund') && left && <Button className="min-h-11" aria-expanded={asking === 'refund'} onClick={() => toggle('refund')}>{t('pos.bills.refund')}</Button>}
        </div>
      )}
      {onAccount && !onAccount.reversed_at && (
        <div className="flex flex-wrap gap-2">
          <Button className="min-h-11" disabled={print.isPending} onClick={() => print.mutate({ id, document: 'ticket' })}>{t('pos.room.slip')}</Button>
          {allowed('bill.refund') && <Button className="min-h-11" aria-expanded={asking === 'reverse'} onClick={() => toggle('reverse')}>{t('pos.room.reverse')}</Button>}
        </div>
      )}
      {asking === 'reverse' && <ReverseForm id={id} event={!!event} onDone={finished} />}
      {asking === 'send' && <SendForm id={id} onDone={finished} />}
      {asking === 'reissue' && <ReissueForm id={id} onDone={() => finished('')} />}
      {asking === 'refund' && <RefundForm bill={data} onDone={finished} />}
    </Sheet>
  )
}

function SendForm({ id, onDone }: { id: string; onDone: (message: string) => void }) {
  const { t } = useTranslation()
  const [email, setEmail] = useState('')
  const send = useOrgMutation<components['schemas']['BillSending']>(() => ({ path: `pos/bills/${id}/send`, here: true, body: { email } }),
    (row) => onDone(t('pos.bills.sent', { email: row.email })))
  return (
    <form className="space-y-3" onSubmit={(e) => { e.preventDefault(); send.mutate(undefined) }}>
      <Field label={t('pos.bills.email')} type="email" value={email} onChange={(e) => setEmail(e.target.value)} />
      <p className="text-sm text-neutral-600">{t('pos.bills.emailHelp')}</p>
      <ErrorMessage error={send.error} />
      <Button type="submit" variant="primary" className="min-h-11" disabled={send.isPending}>{t('pos.bills.send')}</Button>
    </form>
  )
}

function ReissueForm({ id, onDone }: { id: string; onDone: () => void }) {
  const { t } = useTranslation()
  const reissue = useOrgMutation<Bill, string>((customer_id) => ({ path: `pos/bills/${id}/reissue-invoice`, here: true, body: { customer_id } }), onDone)
  return (
    <div className="space-y-3">
      <p>{t('pos.bills.reissueHelp')}</p>
      {!reissue.isPending && <CustomerPicker onPick={(c) => reissue.mutate(c.id)} />}
      <ErrorMessage error={reissue.error} />
    </div>
  )
}

/** Mauvaise chambre ou mauvais événement : la charge s'efface, l'addition redevient à payer (7.4). */
function ReverseForm({ id, event, onDone }: { id: string; event: boolean; onDone: (message: string) => void }) {
  const { t } = useTranslation()
  const [reason, setReason] = useState('')
  const reverse = useOrgMutation<components['schemas']['PosOrder']>(() => ({ path: `pos/bills/${id}/reverse-${event ? 'event' : 'room'}-charge`, here: true, body: { reason } }),
    (order) => onDone(t('pos.room.reverseDone', { number: order.number })))
  return (
    <form className="space-y-3 border-t border-neutral-200 pt-3" onSubmit={(e) => { e.preventDefault(); if (reason.trim()) reverse.mutate(undefined) }}>
      <p>{t(event ? 'pos.event.reverseHelp' : 'pos.room.reverseHelp')}</p>
      <Field label={t('pos.order.reason')} required maxLength={200} value={reason} onChange={(e) => setReason(e.target.value)} />
      <ErrorMessage error={reverse.error} />
      <Button type="submit" variant="danger" className="min-h-12 w-full" disabled={reverse.isPending || !reason.trim()}>{t('pos.room.reverse')}</Button>
    </form>
  )
}

function RefundForm({ bill, onDone }: { bill: Bill; onDone: (message: string) => void }) {
  const { t } = useTranslation()
  const rows = bill.lines.map((line) => ({ line, left: Number(line.quantity) - Number(line.credited) })).filter((row) => row.left > 0.00005)
  const [taken, setTaken] = useState<Record<string, number>>(() => Object.fromEntries(rows.map((r) => [r.line.id, r.left])))
  const [reason, setReason] = useState('')
  const [giveBack, setGiveBack] = useState(true)
  const [restock, setRestock] = useState(false)
  const [key] = useState(() => crypto.randomUUID())
  const refund = useOrgMutation<components['schemas']['BillRefundResult']>(() => ({
    path: `pos/bills/${bill.id}/refund`, here: true, headers: { 'Idempotency-Key': key },
    body: {
      reason, give_back: giveBack, restock,
      lines: rows.filter((r) => taken[r.line.id] > 0).map((r) => ({ line_id: r.line.id, ...(taken[r.line.id] === r.left ? {} : { quantity: taken[r.line.id].toFixed(4) }) })),
    },
  }), (result) => onDone(t(result.pending_approval ? 'pos.bills.pending' : 'pos.bills.refundDone')))
  const nothing = rows.every((r) => !taken[r.line.id])
  const set = (id: string, value: number) => setTaken({ ...taken, [id]: value })
  return (
    <form className="space-y-3 border-t border-neutral-200 pt-3" onSubmit={(e) => { e.preventDefault(); if (!nothing && reason.trim()) refund.mutate(undefined) }}>
      <p>{t('pos.bills.refundHelp')}</p>
      <ul className="space-y-1">
        {rows.map(({ line, left }) => (
          <li key={line.id} className="flex items-center gap-2">
            <span className="min-w-0 flex-1">{line.label}</span>
            <Button className="min-h-11 min-w-11 px-0" aria-label={t('pos.order.less', { name: line.label })} disabled={!taken[line.id]} onClick={() => set(line.id, Math.max(0, taken[line.id] - 1))}>−</Button>
            <output className="w-14 text-center font-semibold tabular-nums">{quantity(taken[line.id])} / {quantity(left)}</output>
            <Button className="min-h-11 min-w-11 px-0" aria-label={t('pos.order.more', { name: line.label })} disabled={taken[line.id] >= left} onClick={() => set(line.id, Math.min(left, taken[line.id] + 1))}>+</Button>
          </li>
        ))}
      </ul>
      <Field label={t('pos.order.reason')} required maxLength={300} value={reason} onChange={(e) => setReason(e.target.value)} />
      {bill.customer_name && (
        <fieldset className="space-y-1">
          {([[true, 'giveBack'], [false, 'keepCredit']] as const).map(([value, name]) => (
            <label key={name} className="flex min-h-11 items-center gap-2"><input type="radio" name="give_back" checked={giveBack === value} onChange={() => setGiveBack(value)} /> {t(`pos.bills.${name}`)}</label>
          ))}
        </fieldset>
      )}
      <label className="flex min-h-11 items-center gap-2"><input type="checkbox" className="size-5" checked={restock} onChange={(e) => setRestock(e.target.checked)} /> {t('pos.bills.restock')}</label>
      <ErrorMessage error={refund.error} />
      <Button type="submit" variant="danger" className="min-h-12 w-full" disabled={refund.isPending || nothing || !reason.trim()}>{t('pos.bills.refundConfirm')}</Button>
    </form>
  )
}
