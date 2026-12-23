import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useNavigate } from 'react-router'
import type { components } from '@/api/schema'
import { Button } from '@/components/ui'
import { useHereQuery } from '@/features/admin/api'
import { Select } from '@/features/admin/shared'
import { useOrderAction, type Order, type Service } from './orders'
import { Choice } from './Options'
import { usePlaceName } from './place'
import { ErrorMessage } from './shared'
import { Sheet } from './Sheet'

type Server = components['schemas']['OrderServer']
const MODES = ['table', 'merge', 'lines', 'server'] as const

/** Changer de table, fusionner deux commandes, déplacer des lignes, changer de serveur (4.6). */
export function MoveSheet({ order, service, onClose }: { order: Order; service: Service; onClose: () => void }) {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const placeName = usePlaceName()
  const [mode, setMode] = useState<(typeof MODES)[number]>(order.table_number ? 'table' : 'merge')
  const [target, setTarget] = useState('')
  const [lines, setLines] = useState<string[]>([])
  const servers = useHereQuery<Server[]>(`pos/orders/${order.id}/servers`, mode === 'server')
  const move = useOrderAction<{ action: string; body: object }>(({ action, body }) => ({
    path: `pos/orders/${order.id}/${action}`, body: { version: order.version, ...body },
  }), (now) => { onClose(); if (now.id !== order.id) void navigate(`/salle/${now.id}`) })
  const others = service.orders.filter((o) => o.id !== order.id && o.accessible
    // Taxes différentes : une vente à emporter ne se mêle pas aux autres (4.7).
    && (o.mode === 'a_emporter') === (order.mode === 'a_emporter'))
  const taken = new Set(service.orders.map((o) => o.table_id))
  const free = service.areas.map((a) => ({ ...a, tables: a.tables.filter((row) => !taken.has(row.id)) })).filter((a) => a.tables.length)
  const numbers = new Map(service.areas.flatMap((a) => a.tables).map((row) => [row.id, row.number]))
  const nameOf = (o: (typeof others)[number]) =>
    `${placeName({ ...o, table_number: o.table_id && numbers.get(o.table_id) })} · ${t('pos.order.number', { number: o.number })} · ${o.server_name}`
  const movable = order.lines.filter((l) => l.status !== 'annulee')
  // Un menu se déplace entier : ses lignes se cochent ensemble.
  const toggle = (id: string) => {
    const menu = movable.find((l) => l.id === id)?.menu_id
    const all = menu ? movable.filter((l) => l.menu_id === menu).map((l) => l.id) : [id]
    setLines(lines.includes(id) ? lines.filter((l) => !all.includes(l)) : [...lines, ...all])
  }
  const pick = (next: (typeof MODES)[number]) => { setMode(next); setTarget(''); move.reset() }
  const orders = (
    <Select label={t('pos.move.to')} value={target} onChange={(e) => setTarget(e.target.value)}>
      <option value="" disabled>{t('pos.chooseFamily')}</option>
      {others.map((o) => <option key={o.id} value={o.id}>{nameOf(o)}</option>)}
    </Select>
  )
  const confirm = (action: string, body: object, enabled: boolean) => (
    <Button variant="primary" className="min-h-12 w-full" disabled={!enabled || move.isPending} onClick={() => move.mutate({ action, body })}>{t(`pos.move.confirm.${mode}`)}</Button>
  )
  return (
    <Sheet title={t('pos.move.title')} onClose={onClose}>
      <div role="group" aria-label={t('pos.move.title')} className="tabs">
        {MODES.filter((m) => m !== 'table' || order.table_number).map((m) => <button key={m} type="button" aria-pressed={mode === m} className="tab min-h-11" onClick={() => pick(m)}>{t(`pos.move.modes.${m}`)}</button>)}
      </div>
      <p>{t(`pos.move.help.${mode}`)}</p>
      {mode === 'table' && (
        <>
          {free.length === 0 && <p>{t('pos.move.noTable')}</p>}
          {free.map((area) => (
            <div key={area.id} role="group" aria-label={area.name} className="space-y-1.5">
              <p className="text-sm text-neutral-600">{area.name}</p>
              <div className="flex flex-wrap gap-2">
                {area.tables.map((row) => <Choice key={row.id} active={target === row.id} onClick={() => setTarget(row.id)}><span className="sr-only">{t('pos.floor.table', { number: row.number })}</span><span aria-hidden="true">{row.number}</span></Choice>)}
              </div>
            </div>
          ))}
          {confirm('change-table', { table_id: target }, !!target)}
        </>
      )}
      {(mode === 'merge' || mode === 'lines') && others.length === 0 && <p>{t('pos.move.noOrder')}</p>}
      {mode === 'merge' && others.length > 0 && <>{orders}{confirm('merge', { target_id: target }, !!target)}</>}
      {mode === 'lines' && others.length > 0 && (
        <>
          <ul className="divide-y divide-neutral-200">
            {movable.map((l) => (
              <li key={l.id}>
                <label className="flex min-h-11 items-center gap-3">
                  <input type="checkbox" className="size-5" checked={lines.includes(l.id)} onChange={() => toggle(l.id)} />
                  <span>{l.quantity - l.cancelled_quantity} × {l.name} {l.menu_name && <span className="text-sm text-neutral-600">{l.menu_name}</span>}</span>
                </label>
              </li>
            ))}
          </ul>
          {orders}
          {confirm('move-lines', { target_id: target, line_ids: lines }, !!target && lines.length > 0)}
        </>
      )}
      {mode === 'server' && (
        <>
          <Select label={t('pos.move.server')} value={target} onChange={(e) => setTarget(e.target.value)}>
            <option value="" disabled>{t('pos.chooseFamily')}</option>
            {servers.data?.map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}
          </Select>
          {confirm('change-server', { server_id: target }, !!target)}
        </>
      )}
      <ErrorMessage error={move.error ?? servers.error} />
    </Sheet>
  )
}
