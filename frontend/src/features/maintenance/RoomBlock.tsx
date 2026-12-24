import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Badge, Button, CardTitle, ErrorMessage, Field, Form } from '@/components/ui'
import { useOrganisation, useOrgMutation } from '@/features/admin/api'
import { showDates } from '@/lib/dates'
import { roomFlags, type Order, type OrderRow } from './model'

/** Lieu indisponible, ou état de la chambre : « hors service » seulement quand l'hébergement l'a accepté. */
export function PlaceBadges({ row }: { row: OrderRow }) {
  const { t } = useTranslation()
  if (!row.room) return row.is_blocking ? <Badge tone="critical">{t('maintenance.placeClosed')}</Badge> : null
  return roomFlags(row).map(({ name, tone }) => <Badge key={name} tone={tone}>{t(`maintenance.room.${name}`)}</Badge>)
}

/** Avant d'entrer : occupée ou non, jamais par qui. */
export function RoomWarning({ row }: { row: OrderRow }) {
  const { t } = useTranslation()
  if (!row.room?.occupied) return null
  return <p role="note" className="rounded border border-amber-300 bg-amber-50 p-3">{t(row.room.do_not_disturb ? 'maintenance.room.occupiedDnd' : 'maintenance.room.occupiedNow')}</p>
}

/** Chambre d'un ordre : son état dans l'hébergement, et le blocage demandé par l'ordre (4.6). */
export function RoomSection({ order }: { order: Order }) {
  const { t } = useTranslation()
  const { canHere } = useOrganisation()
  const [open, setOpen] = useState(false)
  const send = useOrgMutation<Order, { method: string; body?: Record<string, string | null> }>(({ method, body }) => ({ path: `maintenance/work-orders/${order.id}/block-room`, here: true, method, body: body ?? {} }), () => setOpen(false))
  const { room, room_block: block } = order
  if (!room) return null
  const waits = block && ['demande', 'conflit', 'occupee'].includes(block.status)
  const holds = block?.status === 'bloquee'
  const may = canHere('work_order.block_room') && !['cloture', 'annule'].includes(order.status)
  return (
    <section className="space-y-3">
      <CardTitle>{t('maintenance.room.title', { number: room.number })}</CardTitle>
      <p>
        {!room.out_of_service ? t('maintenance.room.on') : room.back_on ? t('maintenance.room.outUntil', { date: showDates(room.back_on) }) : t('maintenance.room.outOpen')}
        {!room.occupied && ` ${t('maintenance.room.free')}`}
      </p>
      <RoomWarning row={order} />
      {block && (
        <div role={waits ? 'status' : undefined} className={waits ? 'space-y-1 rounded border border-amber-300 bg-amber-50 p-3' : undefined}>
          <p>{t(`maintenance.room.states.${block.status}`)}</p>
          {block.answer && <p>{block.answer}</p>}
          {waits && <p className="text-sm">{t('maintenance.room.retried')}</p>}
        </div>
      )}
      {may && (
        <div className="flex flex-wrap gap-2">
          <Button onClick={() => { send.reset(); setOpen(!open) }}>{t(holds || waits ? 'maintenance.room.change' : block ? 'maintenance.room.again' : 'maintenance.room.block')}</Button>
          {(holds || waits) && <Button disabled={send.isPending} onClick={() => { if (window.confirm(t('maintenance.room.withdrawConfirm'))) send.mutate({ method: 'DELETE' }) }}>{t('maintenance.room.withdraw')}</Button>}
        </div>
      )}
      {may && open && <Dates key={block?.asked_at} order={order} holds={holds} pending={send.isPending} onSubmit={(body) => send.mutate({ method: 'POST', body })} />}
      <ErrorMessage error={send.error} />
    </section>
  )
}

function Dates({ order, holds, pending, onSubmit }: { order: Order; holds: boolean; pending: boolean; onSubmit: (body: Record<string, string | null>) => void }) {
  const { t } = useTranslation()
  const today = order.room?.today
  const block = order.room_block?.status === 'levee' || order.room_block?.status === 'echue' ? null : order.room_block
  return (
    <Form pending={pending} error={null} submit={t(holds ? 'maintenance.room.saveDates' : 'maintenance.room.send')} onSubmit={(v) => onSubmit({ start_date: v.from || block?.start_date || null, end_date: v.until || null })}>
      {!holds && <Field name="from" type="date" label={t('maintenance.room.from')} defaultValue={block?.start_date ?? today} min={today} required />}
      <Field name="until" type="date" label={t('maintenance.room.until')} defaultValue={block?.end_date ?? ''} min={today} />
    </Form>
  )
}
