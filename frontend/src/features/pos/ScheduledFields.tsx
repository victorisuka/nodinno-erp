import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Button, Field } from '@/components/ui'
import { addMinutes } from './days'
import { Choice } from './Options'
import { useOrderAction, type Order } from './orders'
import type { Mode } from './place'
import { ErrorMessage } from './shared'
import { Sheet } from './Sheet'

export type Contact = { contact_name: string; contact_phone: string; room?: string; due_time: string }
const SOON = [15, 30, 45, 60]

/** Pour qui et pour quelle heure : à l'ouverture comme à la correction (4.7). */
export function ScheduledForm({ mode, now, order, pending, submit, onSubmit }: {
  mode: Mode
  /** Heure du lieu ; absente à la correction. */
  now?: string
  order?: Order
  pending: boolean
  submit: string
  onSubmit: (values: Contact) => void
}) {
  const { t } = useTranslation()
  const [time, setTime] = useState(order?.due_time ?? '')
  const inRoom = mode === 'en_chambre'
  return (
    <form className="space-y-4" onSubmit={(event) => {
      event.preventDefault()
      const v = Object.fromEntries(new FormData(event.currentTarget)) as Record<string, string>
      onSubmit({ contact_name: v.contact_name.trim(), contact_phone: v.contact_phone.trim(), ...(inRoom ? { room: v.room.trim() } : {}), due_time: time })
    }}>
      <div className="grid gap-4 sm:grid-cols-2">
        {inRoom && <Field name="room" label={t('pos.scheduled.room')} required maxLength={20} autoComplete="off" autoFocus defaultValue={order?.room} />}
        <Field name="contact_name" label={t(inRoom ? 'pos.scheduled.guestName' : 'pos.scheduled.name')} required={!inRoom} maxLength={100} autoComplete="off" autoFocus={!inRoom} defaultValue={order?.contact_name} />
        <Field name="contact_phone" label={t('pos.scheduled.phone')} type="tel" maxLength={30} autoComplete="off" defaultValue={order?.contact_phone} />
        <Field label={t(inRoom ? 'pos.scheduled.deliveryTime' : 'pos.scheduled.pickupTime')} type="time" required value={time} onChange={(e) => setTime(e.target.value)} />
      </div>
      {now && (
        <div role="group" aria-label={t('pos.scheduled.soon')} className="flex flex-wrap gap-2">
          {SOON.map((count) => {
            const at = addMinutes(now, count)
            return <Choice key={count} active={time === at} onClick={() => setTime(at)}>{t('pos.scheduled.in', { count })}</Choice>
          })}
        </div>
      )}
      <Button type="submit" className="min-h-12 w-full" disabled={pending}>{submit}</Button>
    </form>
  )
}

export function ScheduledSheet({ order, onClose }: { order: Order; onClose: () => void }) {
  const { t } = useTranslation()
  const save = useOrderAction<Contact>((values) => ({ path: `pos/orders/${order.id}`, method: 'PATCH', body: { version: order.version, ...values } }), onClose)
  return (
    <Sheet title={t('pos.scheduled.edit')} onClose={onClose}>
      <ScheduledForm mode={order.mode} order={order} pending={save.isPending} submit={t('profile.save')} onSubmit={save.mutate} />
      <ErrorMessage error={save.error} />
    </Sheet>
  )
}
