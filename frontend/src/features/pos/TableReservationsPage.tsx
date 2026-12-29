import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { ApiError } from '@/api/client'
import type { components } from '@/api/schema'
import { Badge, Button, Field, type Tone } from '@/components/ui'
import { useHereQuery, useOrganisation, useOrgMutation } from '@/features/admin/api'
import { AdminPage, Select } from '@/features/admin/shared'
import { GuestSummary } from '@/features/crm/GuestSummary'
import { CustomerPicker } from './CustomerPicker'
import { addDays, dayName, monday } from './days'
import { REFRESH } from './orders'
import type { PlanTable } from './plan'
import { SeatSheet, type Reservation } from './SeatSheet'
import { useAllowed } from './server'
import { CurrentServer, ServerGate } from './ServerGate'
import { ErrorMessage } from './shared'
import { Sheet } from './Sheet'

type Setup = components['schemas']['TableReservationSetup']
type Counts = components['schemas']['TableReservationDay'][]
type Asking = { what: 'form' | 'seat' | 'cancel'; row?: Reservation }

const TONES: Record<Reservation['status'], Tone> = { a_venir: 'info', installee: 'good', annulee: 'neutral', non_venue: 'critical' }
const DURATIONS = [60, 90, 120, 150, 180, 240]
/** Refus qu'un responsable peut lever en connaissance de cause (4.2). */
const WARNINGS = ['TABLE_RESERVEE', 'TABLE_TROP_PETITE']

/** E96 Réservations de tables : la semaine, puis la journée heure par heure (4.2). */
export function TableReservationsPage() {
  return <ServerGate><ReservationsScreen /></ServerGate>
}

function ReservationsScreen() {
  const { t } = useTranslation()
  const { establishmentId } = useOrganisation()
  const allowed = useAllowed()
  const manages = allowed('table_reservation.manage')
  const setup = useHereQuery<Setup>('pos/table-reservations/setup', manages)
  const title = t('menu.pos.tableReservations')
  if (!establishmentId) return <AdminPage title={title}><p>{t('context.chooseEstablishment')}</p></AdminPage>
  if (!manages) return <AdminPage title={title} actions={<CurrentServer />}><p>{t('pos.reservations.denied')}</p></AdminPage>
  if (!setup.data) return <AdminPage title={title} loading={setup.isPending} error={setup.error}>{null}</AdminPage>
  return <Agenda setup={setup.data} />
}

function Agenda({ setup }: { setup: Setup }) {
  const { t } = useTranslation()
  const [day, setDay] = useState(setup.today)
  const [outletId, setOutletId] = useState('')
  const [asking, setAsking] = useState<Asking | null>(null)
  const only = outletId ? `&outlet=${outletId}` : ''
  const first = monday(day)
  const week = Array.from({ length: 7 }, (_, i) => addDays(first, i))
  const list = useHereQuery<Reservation[]>(`pos/table-reservations?day=${day}${only}`, true, REFRESH)
  const counts = useHereQuery<Counts>(`pos/table-reservations/calendar?from=${first}&to=${week[6]}${only}`)
  const close = () => setAsking(null)
  const outletOf = (row: Reservation) => setup.outlets.find((o) => o.id === row.outlet_id)
  const seated = asking?.what === 'seat' && asking.row
  return (
    <AdminPage title={t('menu.pos.tableReservations')} error={list.error ?? counts.error}
      actions={<><CurrentServer />{setup.outlets.length > 0 && <Button variant="primary" className="min-h-11" onClick={() => setAsking({ what: 'form' })}>{t('pos.reservations.new')}</Button>}</>}>
      {setup.outlets.length === 0 && <p>{t('pos.outletFirst')}</p>}
      {setup.outlets.length > 1 && (
        <div role="group" aria-label={t('pos.outlet')} className="tabs">
          {[{ id: '', name: t('pos.reservations.everywhere') }, ...setup.outlets].map((o) => (
            <button key={o.id} type="button" aria-pressed={o.id === outletId} className="tab min-h-11" onClick={() => setOutletId(o.id)}>{o.name}</button>
          ))}
        </div>
      )}
      <div className="flex flex-wrap items-end gap-2">
        <Button className="min-h-11" onClick={() => setDay(addDays(day, -7))}>{t('pos.reservations.previous')}</Button>
        <Button className="min-h-11" disabled={day === setup.today} onClick={() => setDay(setup.today)}>{t('pos.reservations.today')}</Button>
        <Button className="min-h-11" onClick={() => setDay(addDays(day, 7))}>{t('pos.reservations.next')}</Button>
        <Field label={t('pos.reservations.day')} type="date" value={day} onChange={(e) => { if (e.target.value) setDay(e.target.value) }} />
      </div>
      <div className="relative overflow-x-auto">
        <ul aria-label={t('pos.reservations.week')} className="grid min-w-[42rem] grid-cols-7 gap-2">
          {week.map((d) => {
            const found = counts.data?.find((c) => c.day === d)
            return (
              <li key={d}>
                <button type="button" aria-pressed={d === day} onClick={() => setDay(d)}
                  className={`min-h-20 w-full rounded-lg border-2 px-2 py-1.5 text-left ${d === day ? 'border-brand-700 bg-brand-100 text-brand-900' : 'border-neutral-300 bg-white hover:bg-neutral-50'}`}>
                  <strong className="block">{dayName(d, { weekday: 'short', day: 'numeric' })}</strong>
                  <span className="block text-sm">{found ? t('pos.reservations.count', { count: found.count }) : '–'}</span>
                  {found && <span className="block text-sm">{t('pos.floor.covers', { count: found.covers })}</span>}
                </button>
              </li>
            )
          })}
        </ul>
      </div>
      <section className="space-y-2">
        <h2 className="text-lg font-semibold first-letter:uppercase">{dayName(day, { weekday: 'long', day: 'numeric', month: 'long', year: 'numeric' })}</h2>
        {list.data?.length === 0 && <p>{t('pos.reservations.none')}</p>}
        <ul className="divide-y divide-neutral-200">
          {list.data?.map((row) => <Row key={row.id} row={row} outletShown={!outletId && setup.outlets.length > 1} onAsk={(what) => setAsking({ what, row })} />)}
        </ul>
      </section>
      {asking?.what === 'form' && <ReservationForm setup={setup} day={day} outletId={outletId} row={asking.row} onClose={close} onDone={(saved) => { setDay(saved.day); close() }} />}
      {asking?.what === 'cancel' && asking.row && <CancelForm row={asking.row} onClose={close} />}
      {seated && (
        <SeatSheet reservation={seated} tables={(outletOf(seated)?.tables ?? []) as PlanTable[]} sessions={outletOf(seated)?.sessions ?? []}
          servers={setup.servers} mayServe={setup.may_serve} onClose={close} onDone={close} />
      )}
    </AdminPage>
  )
}

function Row({ row, outletShown, onAsk }: { row: Reservation; outletShown: boolean; onAsk: (what: Asking['what']) => void }) {
  const { t } = useTranslation()
  const allowed = useAllowed()
  const absent = useOrgMutation(() => ({ path: `pos/table-reservations/${row.id}/no-show`, here: true, body: { version: row.version } }))
  return (
    <li className="space-y-2 py-3">
      <div className="flex flex-wrap items-start gap-x-4 gap-y-2">
        <p className="w-24 shrink-0 tabular-nums"><strong className="text-xl">{row.time}</strong><span className="block text-sm text-neutral-600">{t('pos.reservations.until', { time: row.end_time })}</span></p>
        <p className="min-w-40 flex-1">
          <strong>{row.name}</strong> · {t('pos.floor.covers', { count: row.covers })}
          <span className="block text-sm text-neutral-600">
            {[row.table_number ? t('pos.floor.table', { number: row.table_number }) : t('pos.reservations.noTable'), outletShown && row.outlet_name, row.phone, row.email].filter(Boolean).join(' · ')}
          </span>
          {row.note && <span className="block font-medium">{row.note}</span>}
          {row.cancel_reason && <span className="block text-sm">{row.cancel_reason}</span>}
        </p>
        <p className="flex flex-wrap gap-1.5">
          <Badge tone={TONES[row.status]}>{t(`pos.reservations.states.${row.status}`)}</Badge>
          {row.late && <Badge tone="warning">{t('pos.reservations.late')}</Badge>}
          {row.forced && row.status === 'a_venir' && <Badge tone="warning">{t('pos.reservations.forced')}</Badge>}
          {row.status === 'a_venir' && row.reminder && <Badge tone={row.reminder === 'echec' ? 'critical' : 'neutral'}>{t(`pos.reservations.reminders.${row.reminder}`)}</Badge>}
          {row.order_id && (allowed('order.view')
            ? <Link to={`/salle/${row.order_id}`} className="text-sm underline">{t('pos.reservations.orderOf', { number: row.order_number })}</Link>
            : <span className="text-sm">{t('pos.reservations.orderOf', { number: row.order_number })}</span>)}
        </p>
      </div>
      {row.status === 'a_venir' && row.customer_id && <GuestSummary customerId={row.customer_id} use="table" start={row.day} end={row.day} />}
      {row.status === 'a_venir' && (
        <div className="flex flex-wrap gap-2">
          <Button variant="primary" className="min-h-11" aria-label={t('pos.reservations.seatOf', { name: row.name })} onClick={() => onAsk('seat')}>{t('pos.reservations.seat')}</Button>
          <Button className="min-h-11" aria-label={t('pos.editNamed', { name: row.name })} onClick={() => onAsk('form')}>{t('pos.edit')}</Button>
          <Button className="min-h-11" aria-label={t('pos.reservations.cancelOf', { name: row.name })} onClick={() => onAsk('cancel')}>{t('pos.reservations.cancel')}</Button>
          {row.late && <Button className="min-h-11" disabled={absent.isPending} onClick={() => absent.mutate(undefined)}>{t('pos.reservations.noShow')}</Button>}
        </div>
      )}
      <ErrorMessage error={absent.error} />
    </li>
  )
}

function ReservationForm({ setup, day, outletId, row, onClose, onDone }: {
  setup: Setup
  day: string
  outletId: string
  row?: Reservation
  onClose: () => void
  onDone: (saved: Reservation) => void
}) {
  const { t } = useTranslation()
  const allowed = useAllowed()
  const [key] = useState(() => crypto.randomUUID())
  const [outlet, setOutlet] = useState(row?.outlet_id ?? (outletId || setup.outlets[0].id))
  const [values, setValues] = useState({
    day: row?.day ?? (day < setup.today ? setup.today : day), time: row?.time ?? '', duration: row?.duration ?? 120, covers: String(row?.covers ?? 2), table_id: row?.table_id ?? '',
    customer_id: row?.customer_id ?? null, name: row?.name ?? '', phone: row?.phone ?? '', email: row?.email ?? '', note: row?.note ?? '',
  })
  const [finding, setFinding] = useState(false)
  const save = useOrgMutation<Reservation, boolean>((force) => ({
    path: row ? `pos/table-reservations/${row.id}` : 'pos/table-reservations', method: row ? 'PATCH' : 'POST', here: true,
    headers: row ? undefined : { 'Idempotency-Key': key },
    body: { ...(row ? { version: row.version } : { outlet_id: outlet }), ...values, covers: Number(values.covers), table_id: values.table_id || null, force },
  }), onDone)
  // Une correction peut lever l'avertissement : il se redemande au prochain envoi.
  const set = (change: Partial<typeof values>) => { save.reset(); setValues({ ...values, ...change }) }
  const field = (name: 'day' | 'time' | 'covers' | 'name' | 'phone' | 'email' | 'note') => ({ value: values[name], onChange: (e: { target: { value: string } }) => set({ [name]: e.target.value }) })
  const warned = save.error instanceof ApiError && WARNINGS.includes(save.error.code)
  const durations = [...new Set([...DURATIONS, values.duration])].sort((a, b) => a - b)
  return (
    <Sheet title={t(row ? 'pos.reservations.edit' : 'pos.reservations.new')} onClose={onClose}>
      <form className="space-y-4" onSubmit={(e) => { e.preventDefault(); save.mutate(false) }}>
        {!row && setup.outlets.length > 1 && (
          <Select label={t('pos.outlet')} value={outlet} onChange={(e) => { setOutlet(e.target.value); set({ table_id: '' }) }}>
            {setup.outlets.map((o) => <option key={o.id} value={o.id}>{o.name}</option>)}
          </Select>
        )}
        <div className="grid gap-4 sm:grid-cols-2">
          <Field label={t('pos.reservations.day')} type="date" required {...field('day')} />
          <Field label={t('pos.reservations.time')} type="time" required {...field('time')} />
          <Field label={t('pos.floor.coversTitle')} type="number" min="1" max="999" required {...field('covers')} />
          <Select label={t('pos.reservations.duration')} value={values.duration} onChange={(e) => set({ duration: Number(e.target.value) })}>
            {durations.map((d) => <option key={d} value={d}>{t('pos.floor.minutes', { count: d })}</option>)}
          </Select>
          <Select label={t('pos.reservations.table')} value={values.table_id} onChange={(e) => set({ table_id: e.target.value })}>
            <option value="">{t('pos.reservations.later')}</option>
            {setup.outlets.find((o) => o.id === outlet)?.tables.map((table) => (
              <option key={table.id} value={table.id}>{t('pos.reservations.tableOf', { number: table.number, seats: t('pos.floor.seats', { count: table.seats }) })}</option>
            ))}
          </Select>
        </div>
        {allowed('bill.settle') && (finding
          ? <CustomerPicker onPick={(customer) => { setFinding(false); set({ customer_id: customer.id, name: customer.name, phone: '', email: '' }) }} />
          : <Button className="min-h-11" onClick={() => setFinding(true)}>{t('pos.reservations.known')}</Button>)}
        <div className="grid gap-4 sm:grid-cols-2">
          <Field label={t('pos.reservations.name')} required maxLength={100} autoComplete="off" {...field('name')} />
          <Field label={t('pos.scheduled.phone')} type="tel" maxLength={30} autoComplete="off" {...field('phone')} />
          <Field label={t('pos.reservations.email')} type="email" autoComplete="off" {...field('email')} />
          <Field label={t('pos.reservations.note')} maxLength={300} {...field('note')} />
        </div>
        {values.customer_id && <p className="text-sm text-neutral-600">{t('pos.reservations.fromCustomer')}</p>}
        <ErrorMessage error={save.error} />
        <div className="flex flex-wrap gap-2">
          <Button type="submit" className="min-h-12 grow" disabled={save.isPending}>{t(row ? 'profile.save' : 'pos.reservations.book')}</Button>
          {warned && setup.may_override && <Button className="min-h-12 grow" disabled={save.isPending} onClick={() => save.mutate(true)}>{t('pos.reservations.force')}</Button>}
        </div>
        {warned && !setup.may_override && <p>{t('pos.reservations.askManager')}</p>}
      </form>
    </Sheet>
  )
}

function CancelForm({ row, onClose }: { row: Reservation; onClose: () => void }) {
  const { t } = useTranslation()
  const [reason, setReason] = useState('')
  const cancel = useOrgMutation(() => ({ path: `pos/table-reservations/${row.id}/cancel`, here: true, body: { version: row.version, reason } }), onClose)
  return (
    <Sheet title={t('pos.reservations.cancelOf', { name: row.name })} onClose={onClose}>
      <form className="space-y-4" onSubmit={(e) => { e.preventDefault(); cancel.mutate(undefined) }}>
        <Field label={t('pos.reservations.reason')} maxLength={300} value={reason} onChange={(e) => setReason(e.target.value)} />
        <ErrorMessage error={cancel.error} />
        <Button type="submit" variant="danger" className="min-h-12 w-full" disabled={cancel.isPending}>{t('pos.reservations.confirmCancel')}</Button>
      </form>
    </Sheet>
  )
}
