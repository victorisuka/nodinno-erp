import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Badge, Button } from '@/components/ui'
import { count } from '@/features/crm/loyalty'
import { amount } from '@/features/socle/billing'
import { quantity, unpaid, usePrint, type Part } from './bills'
import { useOrderAction, type Order } from './orders'
import { PointsPanel } from '@/features/crm/PointsPanel'
import { DiscountSheet } from './DiscountSheet'
import { useAllowed } from './server'
import { InclusionSheet } from './RoomSheets'
import { ErrorMessage } from './shared'
import { Sheet } from './Sheet'

type Split = { mode: 'complete' | 'egale' | 'convive' | 'article'; count?: number; parts?: { line_id: string; quantity: string }[][] }

const useSplit = (order: Order, onDone?: (order: Order) => void) =>
  useOrderAction<Split>((body) => ({ path: `pos/orders/${order.id}/bills`, body: { version: order.version, ...body } }), onDone)

/** Addition demandée, ses parts et leur règlement (6.1 à 6.4). */
export function Bills({ order, busy, onPay, onRoom, onEvent }: { order: Order; busy: boolean; onPay: (part: Part) => void; onRoom: (part: Part) => void; onEvent: (part: Part) => void }) {
  const { t } = useTranslation()
  const allowed = useAllowed()
  const print = usePrint()
  const [splitting, setSplitting] = useState(false)
  const [including, setIncluding] = useState(false)
  const [reducing, setReducing] = useState<Part | null>(null)
  const [using, setUsing] = useState<Part | null>(null)
  const ask = useSplit(order)
  const collect = useSplit(order, (now) => {
    const part = now.bills.find((b) => b.status === 'ouverte')
    if (part) onPay(part)
  })
  const toRoom = useSplit(order, (now) => {
    const part = now.bills.find((b) => b.status === 'ouverte')
    if (part) onRoom(part)
  })
  const toEvent = useSplit(order, (now) => {
    const part = now.bills.find((b) => b.status === 'ouverte')
    if (part) onEvent(part)
  })
  const finish = useOrderAction<void>(() => ({ path: `pos/orders/${order.id}/finish`, body: { version: order.version } }))
  const open = order.status === 'ouverte'
  const waiting = order.lines.some((l) => l.status === 'saisie') && !order.pay_first
  const rows = unpaid(order)
  const left = rows.length > 0
  const rooms = !!order.hotel_name && allowed('bill.charge_to_room')
  const event = !!order.event_id && allowed('bill.charge_to_event')
  // Tout est compris dans un séjour, ou offert : rien à encaisser, la commande se termine d'un geste.
  const allIncluded = open && !left && !waiting && order.bills.every((b) => b.status !== 'ouverte') && order.lines.some((l) => l.inclusions.length > 0 || l.discount?.kind === 'offert')
  const asked = order.bills.some((b) => b.status === 'ouverte')
  if (!left && !order.bills.length && !allIncluded) return null
  const settles = allowed('bill.settle')
  const pending = busy || ask.isPending || collect.isPending || toRoom.isPending || toEvent.isPending || finish.isPending
  return (
    <section aria-label={t('pos.bills.title')} className="space-y-3 border-t border-neutral-200 pt-3">
      <ErrorMessage error={ask.error ?? collect.error ?? toRoom.error ?? toEvent.error ?? finish.error ?? print.error} />
      {order.bills.length > 0 && (
        <ul className="space-y-2">
          {order.bills.map((bill) => (
            <li key={bill.id} className="flex flex-wrap items-center justify-between gap-2">
              <span>
                {t(bill.guest ? 'pos.bills.partGuest' : order.bills.length > 1 ? 'pos.bills.part' : 'pos.bills.title', { rank: bill.rank, guest: bill.guest })}{' '}
                <strong className="tabular-nums">{amount(bill.total, bill.currency)}</strong>{' '}
                <Badge tone={bill.status === 'ouverte' ? 'info' : bill.left_due ? 'warning' : 'good'}>
                  {bill.room ? t('pos.room.room', { number: bill.room }) : bill.event_number ? t('pos.event.on', { number: bill.event_number }) : t(bill.status === 'ouverte' ? 'pos.bills.toPay' : bill.left_due ? 'pos.bills.due' : 'pos.bills.settled')}
                </Badge>
                {Number(bill.discount) > 0 && <span className="block text-sm text-emerald-900">{t('pos.discount.done', { value: amount(bill.discount, bill.currency), reason: bill.discount_reason })}</span>}
                {bill.loyalty_points > 0 && <span className="block text-sm text-emerald-900">{t('points.onBill', { value: amount(bill.loyalty_discount, bill.currency), points: count(bill.loyalty_points), member: bill.loyalty_member })}</span>}
              </span>
              <span className="flex flex-wrap gap-2">
                {bill.status === 'ouverte' && !bill.loyalty_points && allowed('bill.create') && (Number(bill.total) > 0 || Number(bill.discount) > 0) && (
                  <Button className="min-h-11" disabled={busy} aria-label={t('pos.discount.part', { rank: bill.rank })} onClick={() => setReducing(bill)}>{t('pos.discount.button')}</Button>
                )}
                {bill.status === 'ouverte' && allowed('loyalty_account.redeem') && Number(bill.total) > 0 && <Button className="min-h-11" disabled={busy} aria-label={t('points.part', { rank: bill.rank })} onClick={() => setUsing(bill)}>{t('points.button')}</Button>}
                {bill.status === 'ouverte'
                  ? <Button className="min-h-11" disabled={print.isPending} aria-label={t('pos.bills.notePart', { rank: bill.rank })} onClick={() => print.mutate({ id: bill.id, document: 'note' })}>{t('pos.bills.note')}</Button>
                  : (bill.invoice_number || bill.room || bill.event_number) && <Button className="min-h-11" disabled={print.isPending} onClick={() => print.mutate({ id: bill.id, document: 'ticket' })}>{t(bill.room || bill.event_number ? 'pos.room.slip' : 'pos.bills.ticket')}</Button>}
                {bill.status === 'ouverte' && rooms && !bill.loyalty_points && Number(bill.total) > 0 && <Button className="min-h-11" disabled={busy} aria-label={t('pos.room.part', { rank: bill.rank })} onClick={() => onRoom(bill)}>{t('pos.room.button')}</Button>}
                {bill.status === 'ouverte' && event && !bill.loyalty_points && Number(bill.total) > 0 && <Button className="min-h-11" disabled={busy} aria-label={t('pos.event.part', { rank: bill.rank })} onClick={() => onEvent(bill)}>{t('pos.event.button')}</Button>}
                {bill.status === 'ouverte' && settles && (
                  <Button variant="primary" className="min-h-11" disabled={busy} aria-label={t('pos.bills.collectPart', { rank: bill.rank })} onClick={() => onPay(bill)}>{t('pos.bills.payTitle')}</Button>
                )}
              </span>
            </li>
          ))}
        </ul>
      )}
      {open && left && allowed('bill.create') && (waiting ? <p className="text-sm text-neutral-600">{t('pos.bills.sendFirst')}</p> : (
        <div className="flex flex-wrap gap-2">
          {!asked && settles && <Button variant="primary" className="min-h-12 grow" disabled={pending} onClick={() => collect.mutate({ mode: 'complete' })}>{t('pos.bills.payTitle')}</Button>}
          {!asked && <Button className="min-h-12 grow" disabled={pending} onClick={() => ask.mutate({ mode: 'complete' })}>{t('pos.bills.ask')}</Button>}
          {!asked && rooms && <Button className="min-h-12 grow" disabled={pending} onClick={() => toRoom.mutate({ mode: 'complete' })}>{t('pos.room.button')}</Button>}
          {!asked && event && <Button className="min-h-12 grow" disabled={pending} onClick={() => toEvent.mutate({ mode: 'complete' })}>{t('pos.event.button')}</Button>}
          <Button className="min-h-12" disabled={pending} onClick={() => setSplitting(true)}>{t('pos.bills.split')}</Button>
        </div>
      ))}
      {open && !waiting && rooms && rows.some((r) => r.line.meal && r.left >= 1) && <Button className="min-h-12 w-full" disabled={pending} onClick={() => setIncluding(true)}>{t('pos.included.title')}</Button>}
      {allIncluded && allowed('bill.create') && (
        <div className="space-y-2">
          <p>{t('pos.included.all')}</p>
          <Button variant="primary" className="min-h-12 w-full" disabled={pending} onClick={() => finish.mutate()}>{t('pos.included.finish')}</Button>
        </div>
      )}
      {reducing && <DiscountSheet order={order} part={reducing} onClose={() => setReducing(null)} />}
      {using && <Sheet title={t('points.title')} onClose={() => setUsing(null)}><PointsPanel context="addition" target={using.id} onDone={() => setUsing(null)} /></Sheet>}
      {including && <InclusionSheet order={order} onClose={() => setIncluding(false)} />}
      {splitting && <SplitSheet order={order} onClose={() => setSplitting(false)} />}
    </section>
  )
}

/** E97 Partage : parts égales, par convive ou par article (6.2). */
function SplitSheet({ order, onClose }: { order: Order; onClose: () => void }) {
  const { t } = useTranslation()
  const [mode, setMode] = useState<'egale' | 'convive' | 'article'>('egale')
  const [count, setCount] = useState(Math.min(Math.max(order.covers ?? 2, 2), 50))
  // Une part : quantité prise de chaque ligne.
  const [parts, setParts] = useState<Record<string, number>[]>([{}])
  const [current, setCurrent] = useState(0)
  const split = useSplit(order, onClose)
  const rows = unpaid(order)
  const taken = (id: string) => parts.reduce((sum, part) => sum + (part[id] ?? 0), 0)
  const move = (id: string, by: number) => setParts(parts.map((part, i) => (i === current ? { ...part, [id]: Math.max(0, (part[id] ?? 0) + by) } : part)))
  const chosen = parts.map((part) => Object.entries(part).filter(([, q]) => q > 0.00005).map(([line_id, q]) => ({ line_id, quantity: q.toFixed(4) }))).filter((p) => p.length)
  const run = () => split.mutate(mode === 'egale' ? { mode, count } : mode === 'convive' ? { mode } : { mode, parts: chosen })
  return (
    <Sheet title={t('pos.bills.split')} onClose={onClose}>
      <div className="tabs">
        {(['egale', 'convive', 'article'] as const).map((m) => <button key={m} type="button" aria-pressed={mode === m} className="tab min-h-11" onClick={() => setMode(m)}>{t(`pos.bills.modes.${m}`)}</button>)}
      </div>
      {mode === 'egale' && (
        <div className="flex items-center gap-3">
          <span className="font-medium">{t('pos.bills.payers')}</span>
          <Button className="min-h-11 min-w-11" aria-label={t('pos.order.lessOne')} disabled={count <= 2} onClick={() => setCount(count - 1)}>−</Button>
          <output className="w-10 text-center text-lg font-semibold tabular-nums">{count}</output>
          <Button className="min-h-11 min-w-11" aria-label={t('pos.order.moreOne')} disabled={count >= 50} onClick={() => setCount(count + 1)}>+</Button>
        </div>
      )}
      {mode === 'convive' && <p>{t('pos.bills.byGuest')}</p>}
      {mode === 'article' && (
        <div className="space-y-3">
          <p>{t('pos.bills.byItem')}</p>
          <div className="flex flex-wrap items-center gap-2">
            <div role="group" aria-label={t('pos.bills.partTabs')} className="tabs">
              {parts.map((_, i) => <button key={i} type="button" aria-pressed={current === i} className="tab min-h-11" onClick={() => setCurrent(i)}>{t('pos.bills.part', { rank: i + 1 })}</button>)}
            </div>
            <Button className="min-h-11" disabled={parts.length >= 49} onClick={() => { setParts([...parts, {}]); setCurrent(parts.length) }}>{t('pos.bills.addPart')}</Button>
          </div>
          <ul className="divide-y divide-neutral-200">
            {rows.map(({ line, left }) => {
              const free = left - taken(line.id)
              const mine = parts[current][line.id] ?? 0
              return (
                <li key={line.id} className="flex flex-wrap items-center gap-2 py-2">
                  <span className="min-w-0 flex-1">{line.name} <span className="text-sm text-neutral-600">{t('pos.bills.left', { value: quantity(Math.max(0, free)) })}</span></span>
                  <Button className="min-h-11 min-w-11 px-0" aria-label={t('pos.bills.giveOne', { name: line.name })} disabled={mine <= 0} onClick={() => move(line.id, -Math.min(1, mine))}>−</Button>
                  <output className="w-12 text-center font-semibold tabular-nums">{quantity(mine)}</output>
                  <Button className="min-h-11 min-w-11 px-0" aria-label={t('pos.bills.takeHalf', { name: line.name })} disabled={free < 0.5} onClick={() => move(line.id, 0.5)}>½</Button>
                  <Button className="min-h-11 min-w-11 px-0" aria-label={t('pos.bills.takeOne', { name: line.name })} disabled={free <= 0.00005} onClick={() => move(line.id, Math.min(1, free))}>+</Button>
                </li>
              )
            })}
          </ul>
        </div>
      )}
      <p className="text-sm text-neutral-600">{t('pos.bills.splitHelp')}</p>
      <ErrorMessage error={split.error} />
      <Button variant="primary" className="min-h-12 w-full" disabled={split.isPending || (mode === 'article' && !chosen.length)} onClick={run}>{t('pos.bills.confirmSplit')}</Button>
    </Sheet>
  )
}
