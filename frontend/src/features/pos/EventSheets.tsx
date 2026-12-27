import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { ApiError } from '@/api/client'
import type { components } from '@/api/schema'
import { Badge, Button, Field, type Tone } from '@/components/ui'
import { useHereQuery, useOrgMutation } from '@/features/admin/api'
import { amount } from '@/features/socle/billing'
import { Approval } from './Approval'
import { quantity, unpaid, usePrint, type Bill, type Part } from './bills'
import { REFRESH, useOrderAction, type Order } from './orders'
import { useAllowed, useServer } from './server'
import { ErrorMessage } from './shared'
import { Sheet } from './Sheet'

type Schemas = components['schemas']
type Served = Schemas['ServedEvent']
type Situation = Schemas['OrderEvent']
type Consent = { accept?: boolean; agreed_name?: string; approval?: { pin_id: string; pin: string } }

const TONES: Record<Situation['level'], Tone> = { libre: 'good', proche: 'warning', atteinte: 'critical' }

const useSituation = (order: Order) => useHereQuery<Situation | null>(`pos/orders/${order.id}/event`, !!order.event_id, REFRESH)

function Limit({ data }: { data: Situation }) {
  const { t } = useTranslation()
  if (data.limit === null) return <Badge>{t('pos.event.noAccount')}</Badge>
  return <Badge tone={TONES[data.level]}>{t(data.level === 'atteinte' ? 'pos.event.reached' : 'pos.event.left', { left: amount(data.left, data.currency), limit: amount(data.limit, data.currency) })}</Badge>
}

/** Événement servi par la commande : sa limite, son forfait ; rien du client (10.4). */
export function EventPanel({ order, busy }: { order: Order; busy: boolean }) {
  const { t } = useTranslation()
  const allowed = useAllowed()
  const [sheet, setSheet] = useState<'pick' | 'include' | null>(null)
  const may = order.serves_events && order.status === 'ouverte' && allowed('bill.charge_to_event')
  const events = useHereQuery<Served[]>('pos/events', may && !order.event_id)
  const found = useSituation(order)
  const link = useOrderAction<string | null>((booking_id) => ({ path: `pos/orders/${order.id}/event`, method: 'PUT', body: { version: order.version, booking_id } }), () => setSheet(null))
  if (!order.event_id && (!may || !events.data?.length)) return null
  const data = found.data
  const covered = data?.items.filter((item) => item.left > 0).map((item) => item.item_id) ?? []
  const includes = may && unpaid(order).some((row) => row.left >= 1 && covered.includes(row.line.item_id))
  return (
    <section aria-label={t('pos.event.title')} className="space-y-2 border-t border-neutral-200 pt-3">
      {order.event_id ? (
        <>
          <p><strong>{order.event_title}</strong> <span className="text-sm text-neutral-600">{order.event_number}</span></p>
          {data && (
            <p className="flex flex-wrap gap-2">
              <Limit data={data} />
              {data.items.map((item) => <Badge key={item.item_id} tone={item.left ? 'good' : 'neutral'}>{t('pos.event.itemLeft', { name: item.name, left: item.left, planned: item.planned })}</Badge>)}
            </p>
          )}
          {data && !data.open && <p className="text-sm text-amber-800">{t('pos.event.closed')}</p>}
          <ErrorMessage error={found.error ?? link.error} />
          {may && (
            <div className="flex flex-wrap gap-2">
              {includes && <Button className="min-h-12 grow" disabled={busy} onClick={() => setSheet('include')}>{t('pos.event.include')}</Button>}
              <Button className="min-h-11" disabled={busy || link.isPending} onClick={() => link.mutate(null)}>{t('pos.event.detach')}</Button>
            </div>
          )}
        </>
      ) : <Button className="min-h-11" disabled={busy} onClick={() => setSheet('pick')}>{t('pos.event.pick')}</Button>}
      {sheet === 'pick' && (
        <Sheet title={t('pos.event.pick')} onClose={() => setSheet(null)}>
          <ul className="space-y-2">
            {events.data?.map((event) => (
              <li key={event.booking_id}>
                <button type="button" disabled={link.isPending} className="min-h-14 w-full rounded-lg border border-neutral-300 bg-white px-3 py-2 text-left hover:bg-neutral-50" onClick={() => link.mutate(event.booking_id)}>
                  <strong>{event.title}</strong><span className="block text-sm text-neutral-600">{event.number}</span>
                </button>
              </li>
            ))}
          </ul>
          <ErrorMessage error={link.error} />
        </Sheet>
      )}
      {sheet === 'include' && data && <PackageSheet order={order} data={data} onClose={() => setSheet(null)} />}
    </section>
  )
}

/** Ce que le forfait comprend sort à prix nul, jusqu'à épuisement (10.4). */
function PackageSheet({ order, data, onClose }: { order: Order; data: Situation; onClose: () => void }) {
  const { t } = useTranslation()
  const [taken, setTaken] = useState<Record<string, number>>({})
  const save = useOrderAction<void>(() => ({
    path: `pos/orders/${order.id}/event-inclusions`,
    body: { version: order.version, items: Object.entries(taken).filter(([, n]) => n > 0).map(([line_id, n]) => ({ line_id, quantity: n })) },
  }), onClose)
  const right = (item: string) => data.items.find((i) => i.item_id === item)?.left ?? 0
  const rows = unpaid(order).filter((row) => row.left >= 1 && right(row.line.item_id) > 0)
  const used = (item: string) => rows.filter((r) => r.line.item_id === item).reduce((sum, r) => sum + (taken[r.line.id] ?? 0), 0)
  return (
    <Sheet title={t('pos.event.include')} onClose={onClose}>
      <ul className="divide-y divide-neutral-200">
        {rows.map(({ line, left }) => {
          const mine = taken[line.id] ?? 0
          const set = (value: number) => setTaken({ ...taken, [line.id]: value })
          return (
            <li key={line.id} className="flex flex-wrap items-center gap-2 py-2">
              <span className="min-w-0 flex-1">{line.name} <span className="text-sm text-neutral-600">{t('pos.bills.left', { value: quantity(left - mine) })}</span></span>
              <Button className="min-h-11 min-w-11 px-0" aria-label={t('pos.included.less', { name: line.name })} disabled={!mine} onClick={() => set(mine - 1)}>−</Button>
              <output className="w-10 text-center font-semibold tabular-nums">{mine}</output>
              <Button className="min-h-11 min-w-11 px-0" aria-label={t('pos.included.more', { name: line.name })} disabled={mine + 1 > left || used(line.item_id) >= right(line.item_id)} onClick={() => set(mine + 1)}>+</Button>
            </li>
          )
        })}
      </ul>
      <ErrorMessage error={save.error} />
      <Button variant="primary" className="min-h-12 w-full" disabled={save.isPending || !Object.values(taken).some(Boolean)} onClick={() => save.mutate()}>{t('pos.included.confirm')}</Button>
    </Sheet>
  )
}

/** Mettre une part au compte de l'événement ; au-delà de la limite, il faut un accord. */
export function EventChargeSheet({ order, part, onClose }: { order: Order; part: Part; onClose: () => void }) {
  const { t } = useTranslation()
  const allowed = useAllowed()
  const print = usePrint()
  const server = useServer((state) => state.server)
  const found = useSituation(order)
  const [key] = useState(() => crypto.randomUUID())
  const [over, setOver] = useState('')
  const [name, setName] = useState('')
  const [done, setDone] = useState<Bill | null>(null)
  const charge = useOrgMutation<Bill, Consent>((body) => ({ path: `pos/bills/${part.id}/charge-to-event`, here: true, headers: { 'Idempotency-Key': key }, body }), setDone)
  const run = (consent: Consent = {}) => charge.mutate(consent, {
    onError: (error) => { if (error instanceof ApiError && error.code === 'LIMITE_ATTEINTE') setOver(error.message) },
  })
  if (done) {
    return (
      <Sheet title={t('pos.event.done')} onClose={onClose}>
        <p role="status" className="rounded-lg bg-emerald-100 px-4 py-3 text-center text-lg font-semibold text-emerald-900">
          {t('pos.event.doneText', { amount: amount(done.total, done.currency), title: done.event_charge?.event_title })}
        </p>
        <p>{t('pos.event.sign')}</p>
        <ErrorMessage error={print.error} />
        <div className="flex flex-wrap gap-2">
          <Button variant="primary" className="min-h-12 grow" disabled={print.isPending} onClick={() => print.mutate({ id: done.id, document: 'ticket' })}>{t('pos.room.slip')}</Button>
          <Button className="min-h-12 grow" onClick={onClose}>{t('pos.bills.finish')}</Button>
        </div>
      </Sheet>
    )
  }
  const refused = charge.error instanceof ApiError && charge.error.code === 'LIMITE_ATTEINTE'
  const decides = server ? server.cancels_alone : allowed('order.cancel')
  return (
    <Sheet title={t('pos.event.charge')} onClose={onClose}>
      <p><strong>{order.event_title}</strong> <span className="text-neutral-600">{order.event_number}</span></p>
      {found.data && <p><Limit data={found.data} /></p>}
      <ErrorMessage error={refused ? found.error : charge.error ?? found.error} />
      {!over && <Button variant="primary" className="min-h-12 w-full" disabled={charge.isPending} onClick={() => run()}>{t('pos.event.confirm', { amount: amount(part.total, part.currency) })}</Button>}
      {over && (
        <>
          <p role="alert" className="rounded border border-amber-200 bg-amber-50 px-3 py-2.5 text-amber-900">{over}</p>
          <form className="space-y-3" onSubmit={(e) => { e.preventDefault(); if (name.trim()) run({ agreed_name: name }) }}>
            <Field label={t('pos.event.agreedName')} maxLength={150} value={name} onChange={(e) => setName(e.target.value)} />
            <Button type="submit" className="min-h-12 w-full" disabled={charge.isPending || !name.trim()}>{t('pos.event.agreed')}</Button>
          </form>
          {decides
            ? <Button className="min-h-12 w-full" disabled={charge.isPending} onClick={() => run({ accept: true })}>{t('pos.event.accept')}</Button>
            : <Approval ready pending={charge.isPending} onAgree={(approval) => run({ approval })} />}
        </>
      )}
    </Sheet>
  )
}
