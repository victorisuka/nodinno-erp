import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import type { components } from '@/api/schema'
import { Button, ErrorMessage } from '@/components/ui'
import { useHereQuery, useOrganisation, useOrgMutation } from '@/features/admin/api'
import { Select } from '@/features/admin/shared'
import { amount } from '@/features/socle/billing'
import { useOrderAction, type Order } from './orders'
import { ErrorMessage as SaleError } from './shared'
import { Sheet } from './Sheet'

type Pending = components['schemas']['PendingOrders']
type Target = { id: string; register_name: string; cashier?: string }

function Targets({ targets, value, onChange }: { targets: Target[]; value: string; onChange: (id: string) => void }) {
  const { t } = useTranslation()
  return (
    <Select label={t('pos.shift.to')} value={value} onChange={(e) => onChange(e.target.value)}>
      {targets.map((s) => <option key={s.id} value={s.id}>{[s.register_name, s.cashier].filter(Boolean).join(' · ')}</option>)}
    </Select>
  )
}

/** E106 Fin de service : ce qui empêche de fermer cette caisse, à encaisser ou à passer (8.3). */
export function PendingOrders({ sessionId }: { sessionId: string }) {
  const { t } = useTranslation()
  const { canHere } = useOrganisation()
  const list = useHereQuery<Pending>(`pos/cash-sessions/${sessionId}/orders`)
  const [chosen, setChosen] = useState('')
  const target = chosen || (list.data?.targets[0]?.id ?? '')
  const transfer = useOrgMutation<{ count: number }, void>(() => ({
    path: `pos/cash-sessions/${sessionId}/transfer`, here: true, body: { session_id: target },
  }))
  if (list.error) return <ErrorMessage error={list.error} />
  if (!list.data?.orders.length) return null
  const { orders, targets } = list.data
  return (
    <section className="card space-y-3" aria-label={t('pos.shift.title', { count: orders.length })}>
      <h2 className="text-lg font-medium">{t('pos.shift.title', { count: orders.length })}</h2>
      <p className="text-sm">{t('pos.shift.help')}</p>
      <ul className="divide-y divide-neutral-200">
        {orders.map((o) => (
          <li key={o.id}>
            <Link to={`/salle/${o.id}`} className="flex min-h-12 flex-wrap items-center justify-between gap-x-4 py-2 hover:bg-neutral-50">
              <span>
                <strong>{o.place ? o.place : o.table_number ? t('pos.floor.table', { number: o.table_number }) : t('pos.order.counter')}</strong>
                {' · '}{t('pos.order.number', { number: o.number })}
                <span className="block text-sm text-neutral-600">{o.outlet_name} · {o.server_name}</span>
              </span>
              <span className="tabular-nums">{amount(o.total, o.currency)}</span>
            </Link>
          </li>
        ))}
      </ul>
      {canHere('order.transfer') && (targets.length > 0 ? (
        <div className="flex flex-wrap items-end gap-3">
          <Targets targets={targets} value={target} onChange={setChosen} />
          <Button className="min-h-11" disabled={transfer.isPending} onClick={() => transfer.mutate()}>{t('pos.shift.moveAll')}</Button>
        </div>
      ) : <p className="text-sm">{t('pos.shift.noTarget')}</p>)}
      <ErrorMessage error={transfer.error} />
    </section>
  )
}

/** Une seule commande, depuis son écran. */
export function TransferSheet({ order, targets, onClose }: { order: Order; targets: Target[]; onClose: () => void }) {
  const { t } = useTranslation()
  const [target, setTarget] = useState(targets[0].id)
  const transfer = useOrderAction<string>((session_id) => ({
    path: `pos/orders/${order.id}/transfer`, method: 'POST', body: { version: order.version, session_id },
  }), onClose)
  return (
    <Sheet title={t('pos.shift.move')} onClose={onClose}>
      <p>{t('pos.shift.from', { name: order.register_name })}</p>
      <Targets targets={targets} value={target} onChange={setTarget} />
      <SaleError error={transfer.error} />
      <Button variant="primary" className="min-h-12 w-full" disabled={transfer.isPending} onClick={() => transfer.mutate(target)}>{t('pos.shift.confirm')}</Button>
    </Sheet>
  )
}
