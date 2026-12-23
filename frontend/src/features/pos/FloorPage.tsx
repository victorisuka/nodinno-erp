import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useNavigate, useSearchParams } from 'react-router'
import { Badge, Button, ErrorMessage, Field } from '@/components/ui'
import { useHereQuery, useOrganisation, useOrgMutation } from '@/features/admin/api'
import { AdminPage, Select } from '@/features/admin/shared'
import { cn } from '@/lib/utils'
import type { Outlet } from './model'
import { minutesSince, useMinute, useOutletChoice, REFRESH, useNumber, waiting, type OpenOrder, type Order, type Service } from './orders'
import { CELL, extent, place, type PlanTable } from './plan'
import { usePlaceName } from './place'
import { ScheduledForm, type Contact } from './ScheduledFields'
import { SeatSheet } from './SeatSheet'
import { useAllowed } from './server'
import { CurrentServer, ServerGate } from './ServerGate'
import { Sheet } from './Sheet'
import { useCurrentTerminal } from './terminal'

type Announced = Service['reservations'][number]

/** E91 Plan de salle : l'état de chaque table, et l'ouverture d'une commande (4.1 et 4.3). */
export function FloorPage() {
  return <ServerGate><FloorScreen /></ServerGate>
}

function FloorScreen() {
  const { t } = useTranslation()
  const { establishmentId } = useOrganisation()
  const [chosen, choose] = useOutletChoice()
  const outlets = useHereQuery<Outlet[]>('pos/outlets')
  const terminal = useCurrentTerminal()
  const list = outlets.data ?? []
  const outlet = list.find((o) => o.id === chosen) ?? list.find((o) => o.id === terminal.data?.outlet_id) ?? list[0]
  if (!establishmentId) return <AdminPage title={t('menu.pos.floor')}><p>{t('context.chooseEstablishment')}</p></AdminPage>
  return (
    <AdminPage wide title={t('menu.pos.floor')} actions={<CurrentServer />} loading={outlets.isPending} error={outlets.error}>
      {outlets.data?.length === 0 && <p>{t('pos.outletFirst')}</p>}
      {list.length > 1 && (
        <div role="tablist" aria-label={t('pos.outlet')} className="tabs">
          {list.map((o) => (
            <button key={o.id} type="button" role="tab" aria-selected={o.id === outlet?.id} className="tab min-h-11" onClick={() => choose(o.id)}>{o.name}</button>
          ))}
        </div>
      )}
      {outlet && <Floor key={outlet.id} outlet={outlet} />}
    </AdminPage>
  )
}

/** Table à ouvrir ; `null` : au comptoir, à emporter ou en chambre. */
type Target = { table: PlanTable | null; share: boolean; mode?: 'a_emporter' | 'en_chambre' }

function Floor({ outlet }: { outlet: Outlet }) {
  const { t } = useTranslation()
  const { canHere } = useOrganisation()
  const allowed = useAllowed()
  const navigate = useNavigate()
  const [params, setParams] = useSearchParams()
  const service = useHereQuery<Service>(`pos/outlets/${outlet.id}/service`, true, REFRESH)
  const [areaId, setAreaId] = useState<string | null>(null)
  const [opened, setTarget] = useState<Target | null>(null)
  const [seating, setSeating] = useState<Announced | null>(null)
  const placeName = usePlaceName()
  const numbered = useNumber()
  const now = useMinute()
  if (!service.data) return service.error ? <ErrorMessage error={service.error} /> : <p role="status">{t('common.loading')}</p>
  const { areas, orders, sessions, reservations } = service.data
  const area = areas.find((a) => a.id === areaId) ?? areas[0]
  const counter = orders.filter((o) => !o.table_id)
  const sells = allowed('order.create') && sessions.length > 0
  // Venu d'une commande : un autre groupe s'installe à la même table.
  const shared = areas.flatMap((a) => a.tables).find((row) => row.id === params.get('table'))
  const target = opened ?? (shared && sells ? { table: shared, share: true } : null)
  const close = () => { setTarget(null); if (shared) setParams({}, { replace: true }) }
  const touch = (table: PlanTable, here: OpenOrder[]) => {
    const own = here.find((o) => o.accessible)
    if (own) void navigate(`/salle/${own.id}`)
    else if (sells) setTarget({ table, share: here.length > 0 })
  }
  return (
    <>
      {sessions.length === 0 && (
        <p role="status" className="rounded border border-amber-200 bg-amber-50 px-3 py-2.5 text-amber-900">
          {t(outlet.register_ids.length ? 'pos.floor.noSession' : 'pos.floor.noRegister')}
          {canHere('cash.use') && outlet.register_ids.length > 0 && <> <Link to="/caisse" className="underline">{t('pos.floor.openRegister')}</Link></>}
        </p>
      )}
      <div className="flex flex-wrap items-center justify-between gap-3">
        {areas.length > 1 ? (
          <div role="tablist" aria-label={t('pos.plan.areas')} className="tabs">
            {areas.map((a) => (
              <button key={a.id} type="button" role="tab" aria-selected={a.id === area?.id} className="tab min-h-11" onClick={() => setAreaId(a.id)}>{a.name}</button>
            ))}
          </div>
        ) : <span />}
        <div className="flex flex-wrap items-center gap-2">
          {/* Identifiée par son code, une personne peut avoir un droit que le menu du compte ne montre pas. */}
          {allowed('table_reservation.manage') && !canHere('table_reservation.manage') && <Link to="/reservations-tables" className="flex min-h-11 items-center px-1 text-sm underline">{t('menu.pos.tableReservations')}</Link>}
          {allowed('order.create') && (
            <>
              <Button className="min-h-11" disabled={!sells} onClick={() => setTarget({ table: null, share: false, mode: 'a_emporter' })}>{t('pos.scheduled.takeaway')}</Button>
              {service.data.room_service && <Button className="min-h-11" disabled={!sells} onClick={() => setTarget({ table: null, share: false, mode: 'en_chambre' })}>{t('pos.scheduled.inRoom')}</Button>}
              <Button variant="primary" className="min-h-11" disabled={!sells} onClick={() => setTarget({ table: null, share: false })}>{t('pos.floor.counterSale')}</Button>
            </>
          )}
        </div>
      </div>
      {area ? (
        <section aria-label={area.name} className="relative overflow-x-auto">
          <Plan tables={area.tables} orders={orders} reservations={reservations} now={now} onTouch={touch} />
        </section>
      ) : (
        <p>{t('pos.floor.noPlan')} {canHere('pos_config.manage') && <Link to={`/points-de-vente/${outlet.id}/plan`} className="underline">{t('pos.plan.draw')}</Link>}</p>
      )}
      {reservations.some((r) => !r.table_id) && (
        <section className="space-y-3">
          <h2 className="text-base font-semibold">{t('pos.reservations.unplaced')}</h2>
          <ul className="flex flex-wrap gap-2">
            {reservations.filter((r) => !r.table_id).map((r) => (
              <li key={r.id}>
                <Button className="min-h-11" disabled={!sells} onClick={() => setSeating(r)}>{r.time} · {r.name} · {t('pos.floor.covers', { count: r.covers })}</Button>
              </li>
            ))}
          </ul>
        </section>
      )}
      {counter.length > 0 && (
        <section className="space-y-3">
          <h2 className="text-base font-semibold">{t('pos.floor.counterOrders')}</h2>
          <ul className="flex flex-wrap gap-2">
            {counter.map((o) => (
              <li key={o.id}>
                <Button className="min-h-11" disabled={!o.accessible} onClick={() => void navigate(`/salle/${o.id}`)}>
                  {o.mode !== 'comptoir' && `${placeName(o)} · `}{numbered(o.number)} · {o.server_name} · {t('pos.floor.minutes', { count: minutesSince(o.opened_at, now) })}
                  {o.ready ? ` · ${t('pos.floor.ready')}` : o.billed ? ` · ${t('pos.floor.billed')}` : o.unsent ? ` · ${t('pos.floor.unsent')}` : ''}
                </Button>
              </li>
            ))}
          </ul>
        </section>
      )}
      {seating && (
        <SeatSheet reservation={seating} tables={areas.flatMap((a) => a.tables)} sessions={sessions}
          onClose={() => setSeating(null)} onDone={(done) => void navigate(`/salle/${done.order_id}`)} />
      )}
      {target && <Opening outlet={outlet} target={target} sessions={sessions} now={service.data.now} expected={reservations.filter((r) => r.table_id && r.table_id === target.table?.id)}
        onSeat={(r) => { close(); setSeating(r) }} busy={orders.filter((o) => o.table_id === target.table?.id && target.table)} onClose={close} />}
    </>
  )
}

function Plan({ tables, orders, reservations, now, onTouch }: {
  tables: PlanTable[]
  reservations: Announced[]
  orders: OpenOrder[]
  now: number
  onTouch: (table: PlanTable, here: OpenOrder[]) => void
}) {
  const { t } = useTranslation()
  if (tables.length === 0) return <p>{t('pos.floor.emptyArea')}</p>
  const { columns, rows } = extent(tables)
  return (
    <ul className="grid" style={{ gridTemplateColumns: `repeat(${columns}, ${CELL}px)`, gridTemplateRows: `repeat(${rows}, ${CELL}px)` }}>
      {tables.map((table) => {
        const here = orders.filter((o) => o.table_id === table.id)
        const expected = reservations.find((r) => r.table_id === table.id)
        const covers = here.reduce((sum, o) => sum + (o.covers ?? 0), 0)
        return (
          <li key={table.id} style={place(table)} className="p-1">
            <button type="button" onClick={() => onTouch(table, here)}
              className={cn('flex size-full flex-col items-center justify-center border-2 text-center text-xs leading-tight transition-colors',
                table.shape === 'ronde' ? 'rounded-full px-2' : 'rounded-lg px-1',
                here.some((o) => o.ready) ? 'border-emerald-700 bg-emerald-100 text-emerald-900 hover:bg-emerald-200'
                  : here.some((o) => o.billed) ? 'border-amber-600 bg-amber-100 text-amber-900 hover:bg-amber-200'
                  : here.length ? 'border-brand-700 bg-brand-100 text-brand-900 hover:bg-brand-200'
                  : expected ? 'border-violet-700 bg-violet-100 text-violet-900 hover:bg-violet-200' : 'border-neutral-300 bg-white text-neutral-700 hover:border-neutral-500')}>
              <span className="sr-only">{t('pos.floor.table', { number: table.number })}</span>
              <strong aria-hidden="true" className="text-lg">{table.number}</strong>
              {here.length ? (
                <>
                  {here.some((o) => o.ready) ? <strong>{t('pos.floor.ready')}</strong>
                    : here.some((o) => o.billed) ? <strong>{t('pos.floor.billed')}</strong>
                    : <span>{t(here.some((o) => o.unsent) ? 'pos.floor.unsent' : 'pos.floor.busy')} · {t('pos.floor.covers', { count: covers })}</span>}
                  <span className="max-w-full truncate">{here.map((o) => o.server_name.split(' ')[0]).join(', ')}</span>
                  <span>{t('pos.floor.minutes', { count: minutesSince(here[0].opened_at, now) })}</span>
                  {here.some((o) => waiting(o.id).length > 0) && <strong>{t('pos.floor.unsaved')}</strong>}
                </>
              ) : expected ? (
                <>
                  <strong>{t('pos.reservations.reservedAt', { time: expected.time })}</strong>
                  <span className="max-w-full truncate">{expected.name}</span>
                  <span>{t('pos.floor.covers', { count: expected.covers })}</span>
                </>
              ) : <span>{t('pos.floor.free')} · {t('pos.floor.seats', { count: table.seats })}</span>}
            </button>
          </li>
        )
      })}
    </ul>
  )
}

function Opening({ outlet, target: { table, share, mode }, sessions, now, expected, busy, onSeat, onClose }: {
  outlet: Outlet
  target: Target
  sessions: Service['sessions']
  now: string
  /** Réservations attendues à cette table. */
  expected: Announced[]
  onSeat: (reservation: Announced) => void
  busy: OpenOrder[]
  onClose: () => void
}) {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const numbered = useNumber()
  const own = sessions.find((s) => s.mine)
  const [sessionId, setSessionId] = useState(own?.id ?? (sessions.length === 1 ? sessions[0].id : ''))
  const [many, setMany] = useState('')
  // Une seule clé par panneau : un double geste n'ouvre pas deux commandes.
  const [key] = useState(() => crypto.randomUUID())
  const open = useOrgMutation<Order, { covers: number | null } & Partial<Contact>>(({ covers, ...contact }) => ({
    path: 'pos/orders', here: true, headers: { 'Idempotency-Key': key },
    body: { outlet_id: outlet.id, table_id: table?.id ?? null, covers, session_id: sessionId || null, share, ...(mode ? { mode, ...contact } : {}) },
  }), (order) => void navigate(`/salle/${order.id}`))
  const blocked = open.isPending || !sessionId
  return (
    <Sheet title={table ? t('pos.floor.openTable', { number: table.number }) : t(mode === 'a_emporter' ? 'pos.scheduled.takeaway' : mode ? 'pos.scheduled.inRoom' : 'pos.floor.counterSale')} onClose={onClose}>
      {busy.length > 0 && (
        <p className="flex flex-wrap items-center gap-2">
          <Badge tone="warning">{t('pos.floor.busy')}</Badge>
          {t('pos.floor.alreadyOpen', { names: busy.map((o) => `${numbered(o.number)} (${o.server_name})`).join(', ') })}
        </p>
      )}
      {expected.map((r) => (
        <div key={r.id} className="space-y-2 rounded-lg border-2 border-violet-700 bg-violet-50 p-3 text-violet-900">
          <p><strong>{t('pos.reservations.reservedAt', { time: r.time })}</strong> · {r.name} · {t('pos.floor.covers', { count: r.covers })}{r.note && <span className="block">{r.note}</span>}</p>
          <Button variant="primary" className="min-h-12 w-full" onClick={() => onSeat(r)}>{t('pos.reservations.seatOf', { name: r.name })}</Button>
        </div>
      ))}
      {sessions.length > 1 && !own && (
        <Select label={t('pos.floor.register')} value={sessionId} onChange={(e) => setSessionId(e.target.value)}>
          <option value="" disabled>{t('pos.chooseFamily')}</option>
          {sessions.map((s) => <option key={s.id} value={s.id}>{s.register_name}</option>)}
        </Select>
      )}
      {table ? (
        <form className="space-y-3" onSubmit={(e) => { e.preventDefault(); if (many) open.mutate({ covers: Number(many) }) }}>
          <p className="font-medium">{t(share ? 'pos.floor.howManyShare' : expected.length ? 'pos.reservations.others' : 'pos.floor.howMany')}</p>
          <div className="grid grid-cols-4 gap-2">
            {[1, 2, 3, 4, 5, 6, 7, 8].map((n) => (
              <Button key={n} className="min-h-14 text-lg" disabled={blocked} aria-label={t('pos.floor.covers', { count: n })} onClick={() => open.mutate({ covers: n })}>{n}</Button>
            ))}
          </div>
          <div className="flex items-end gap-3">
            <Field label={t('pos.floor.otherCount')} type="number" min="1" max="999" value={many} onChange={(e) => setMany(e.target.value)} />
            <Button type="submit" className="min-h-11" disabled={blocked || !many}>{t('pos.floor.open')}</Button>
          </div>
        </form>
      ) : mode ? (
        <ScheduledForm mode={mode} now={now} pending={blocked} submit={t('pos.floor.startCounter')} onSubmit={(contact) => open.mutate({ covers: null, ...contact })} />
      ) : <Button variant="primary" className="min-h-14 w-full" disabled={blocked} onClick={() => open.mutate({ covers: null })}>{t('pos.floor.startCounter')}</Button>}
      <ErrorMessage error={open.error} />
    </Sheet>
  )
}
