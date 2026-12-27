import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, Navigate, useNavigate, useParams } from 'react-router'
import { Badge, Button, Field } from '@/components/ui'
import { useHereQuery } from '@/features/admin/api'
import { AdminPage, Select } from '@/features/admin/shared'
import { amount } from '@/features/socle/billing'
import { cn } from '@/lib/utils'
import { groupsOf, missing, type Item, type OptionGroup } from './model'
import { COURSES, REFRESH, useNumber, useOrderAction, useTaps, type Details, type Line, type Order, type SaleMenu, type Service } from './orders'
import { Bills } from './OrderBills'
import type { Part } from './bills'
import { isMine } from './offline/engine'
import { OfflineBill } from './offline/OfflineCash'
import { useIsOffline } from './offline/hooks'
import { useOffline } from './offline/store'
import { CancelSheet } from './CancelSheet'
import { DiscountSheet } from './DiscountSheet'
import { EventChargeSheet, EventPanel } from './EventSheets'
import { MenuSheet } from './MenuSheet'
import { MoveSheet } from './MoveSheet'
import { Options } from './Options'
import { Lines } from './OrderLines'
import { Stepper } from './Reason'
import { dayName } from './days'
import { usePlaceName } from './place'
import { ScheduledSheet } from './ScheduledFields'
import { PaymentSheet } from './PaymentSheet'
import { RoomChargeSheet } from './RoomSheets'
import { Sending, Tickets } from './Sending'
import { useAllowed } from './server'
import { CurrentServer, ServerGate } from './ServerGate'
import { ErrorMessage } from './shared'
import { Sheet } from './Sheet'
import { TransferSheet } from './PendingOrders'

const POPULAR = 'popular'
/** Un prix peut changer avec l'heure (3.5) : la carte se relit. */
const MINUTE = 60_000

/** E92 Prise de commande : familles à gauche, articles au centre, commande à droite (4.4). */
export function OrderPage() {
  return <ServerGate><OrderScreen /></ServerGate>
}

function OrderScreen() {
  const { t } = useTranslation()
  const { id = '' } = useParams()
  const navigate = useNavigate()
  const order = useHereQuery<Order>(`pos/orders/${id}`, true, REFRESH)
  // Ici et non dans la saisie : la commande se clôt au dernier paiement, la monnaie reste affichée.
  const [paying, setPaying] = useState<Part | null>(null)
  const [toRoom, setToRoom] = useState<Part | null>(null)
  const [toEvent, setToEvent] = useState<Part | null>(null)
  const allowed = useAllowed()
  const placeName = usePlaceName()
  const numbered = useNumber()
  const offline = useIsOffline()
  const alias = useOffline((state) => (state.mode === 'online' ? state.aliases[id] : undefined))
  // Tout est réglé : la table est libre, retour au plan. Sinon, les autres parts attendent ici.
  const leave = () => { if (order.data?.status === 'cloturee') void navigate('/salle') }
  // Ouverte sans réseau, elle a maintenant son identifiant du serveur.
  if (alias) return <Navigate to={`/salle/${alias}`} replace />
  const title = order.data
    ? `${placeName(order.data)} · ${numbered(order.data.number)}`
    : t('pos.order.title')
  return (
    <AdminPage wide back="/salle" actions={<CurrentServer />} title={title} loading={order.isPending} error={order.error}
      subtitle={order.data && `${order.data.outlet_name} · ${order.data.server_name} · ${order.data.register_name}`}>
      {order.data && (order.data.status === 'ouverte'
        ? <Taking key={order.data.id} order={order.data} onPay={setPaying} onRoom={setToRoom} onEvent={setToEvent} />
        : (
          <section className="space-y-3">
            <p>{order.data.status === 'cloturee' ? <Badge tone="good">{t('pos.order.closed')}</Badge>
              : order.data.status === 'fusionnee'
                ? <Link to={`/salle/${order.data.merged_into_id}`} className="underline">{t('pos.move.mergedInto', { number: order.data.merged_into_number })}</Link>
                : <><Badge tone="critical">{t('pos.order.cancelled')}</Badge> {order.data.cancel_reason}</>}</p>
            {/* Fusionnée, elle n'a plus rien : tout est dans l'autre. */}
            {order.data.status !== 'fusionnee' && <><Lines order={order.data} /><Totals order={order.data} /></>}
            {offline ? <OfflineBill order={order.data} busy={false} /> : <Bills order={order.data} busy={false} onPay={setPaying} onRoom={setToRoom} onEvent={setToEvent} />}
            <Tickets order={order.data} serves={allowed('order.create') && !offline} />
          </section>
        ))}
      {paying && <PaymentSheet part={paying} onClose={() => { setPaying(null); leave() }} />}
      {toRoom && <RoomChargeSheet part={toRoom} hotel={order.data?.hotel_name ?? null} room={order.data?.room} onClose={() => { setToRoom(null); leave() }} />}
      {toEvent && order.data && <EventChargeSheet order={order.data} part={toEvent} onClose={() => { setToEvent(null); leave() }} />}
    </AdminPage>
  )
}

type Editing = { item?: Item; line?: Line }

function Taking({ order, onPay, onRoom, onEvent }: { order: Order; onPay: (part: Part) => void; onRoom: (part: Part) => void; onEvent: (part: Part) => void }) {
  const { t } = useTranslation()
  const allowed = useAllowed()
  const navigate = useNavigate()
  const isOffline = useIsOffline()
  const sells = allowed('order.create') && (!isOffline || isMine(order.id))
  const menu = useHereQuery<SaleMenu>(`pos/outlets/${order.outlet_id}/sale-menu`, sells, MINUTE)
  const service = useHereQuery<Service>(`pos/outlets/${order.outlet_id}/service`)
  const { taps, add, error, offline } = useTaps(order.id)
  const [tab, setTab] = useState<string | null>(null)
  const [guest, setGuest] = useState<number | null>(null)
  const [course, setCourse] = useState('')
  const [editing, setEditing] = useState<Editing | null>(null)
  const [asking, setAsking] = useState<'covers' | 'scheduled' | 'cancel' | 'transfer' | 'move' | null>(null)
  const [cancelling, setCancelling] = useState<Line | null>(null)
  const [reducing, setReducing] = useState<Line | null>(null)
  const change = useOrderAction<{ line: Line; values: Partial<Details> }>(({ line, values }) => (values.quantity === 0
    ? { path: `pos/order-lines/${line.id}?version=${order.version}`, method: 'DELETE' }
    : { path: `pos/order-lines/${line.id}`, method: 'PATCH', body: { version: order.version, ...values } }), () => setEditing(null))

  const withdraw = useOrderAction<Line['inclusions'][number]>((row) => ({ path: `pos/${row.event_number ? 'event-inclusions' : 'inclusions'}/${row.id}/withdraw`, body: { version: order.version } }))

  const restore = useOrderAction<string>((id) => ({ path: `pos/discounts/${id}/withdraw`, body: { version: order.version } }))
  const removeMenu = useOrderAction<string>((id) => ({ path: `pos/order-menus/${id}?version=${order.version}`, method: 'DELETE' }))

  const items = (menu.data?.items ?? []) as Item[]
  const popular = (menu.data?.popular ?? []).map((id) => items.find((i) => i.id === id)).filter((i) => i !== undefined)
  const current = tab ?? (popular.length ? POPULAR : menu.data?.categories[0]?.id)
  const shown = current === POPULAR ? popular : items.filter((i) => i.category_id === current)
  const colours = new Map(menu.data?.categories.map((c) => [c.id, c.color]))
  const tables = service.data?.areas.flatMap((a) => a.tables) ?? []
  const table = tables.find((row) => row.number === order.table_number)

  const pick = (item: Item) => {
    // Sans option ni prix à saisir, un seul geste suffit.
    if (item.is_menu || item.group_ids.length || (item.open_price && item.current_price === null)) setEditing({ item })
    else add({ item_id: item.id, name: item.name, quantity: 1, guest, course, note: '', allergy: '' })
  }
  const busy = change.isPending || withdraw.isPending || restore.isPending || removeMenu.isPending || taps.length > 0
  const others = service.data?.sessions.filter((s) => s.id !== order.session_id) ?? []
  // Ce qui touche à la commande d'un autre, à une remise ou à une chambre attend le réseau (9.2).
  const transfers = allowed('order.transfer') && !isOffline
  const moves = transfers && others.length > 0
  const reduces = allowed('bill.create') && !isOffline
  return (
    <>
      {isOffline && !isMine(order.id) && <p role="status" className="rounded border border-amber-200 bg-amber-50 px-3 py-2.5 text-amber-900">{t('pos.offline.errors.readOnly')}</p>}
      {offline && !isOffline && <p role="status" className="rounded border border-amber-200 bg-amber-50 px-3 py-2.5 text-amber-900">{t('pos.order.offline', { count: taps.length })}</p>}
      <ErrorMessage error={error ?? (editing ? null : change.error) ?? withdraw.error ?? restore.error ?? removeMenu.error ?? menu.error} />
      <div className={cn('grid items-start gap-4', sells && 'lg:grid-cols-[10rem_minmax(0,1fr)_22rem]')}>
        {sells && menu.data && (
          <>
            <nav aria-label={t('pos.tabs.categories')} className="flex gap-2 overflow-x-auto pb-1 lg:flex-col lg:overflow-visible">
              {popular.length > 0 && <Family active={current === POPULAR} name={t('pos.order.popular')} onClick={() => setTab(POPULAR)} />}
              {menu.data.categories.map((c) => <Family key={c.id} active={current === c.id} name={c.name} color={c.color} onClick={() => setTab(c.id)} />)}
            </nav>
            <div className="min-w-0 space-y-3">
              <div className="flex flex-wrap gap-x-6 gap-y-2">
                {!!order.covers && order.covers <= 20 && (
                  <Choices label={t('pos.order.for')} value={guest} onChange={setGuest}
                    options={[[null, t('pos.order.wholeTable')], ...Array.from({ length: order.covers }, (_, i): [number, string] => [i + 1, String(i + 1)])]} />
                )}
                <Choices label={t('pos.order.course')} value={course} onChange={setCourse}
                  options={[['', t('pos.order.noCourse')], ...COURSES.map((c): [string, string] => [c, t(`pos.order.courses.${c}`)])]} />
              </div>
              {items.length === 0 && <p>{t('pos.order.emptyMenu')}</p>}
              <ul className="grid grid-cols-[repeat(auto-fill,minmax(8rem,1fr))] gap-2">
                {shown.map((item) => (
                  <li key={item.id}>
                    <button type="button" disabled={item.sold_out} onClick={() => pick(item)} style={{ borderLeftColor: colours.get(item.category_id) }}
                      className="flex min-h-20 w-full flex-col justify-between gap-1 rounded-lg border border-l-4 border-neutral-300 bg-white p-2.5 text-left shadow-card transition-colors hover:bg-neutral-50 active:bg-brand-100 disabled:bg-neutral-100 disabled:text-neutral-500">
                      <strong className="leading-tight">{item.name}</strong>
                      <span className="flex flex-wrap items-center gap-2 text-sm tabular-nums">
                        {item.current_price !== null ? amount(item.current_price, order.currency) : t('pos.openPrice')}
                        {item.sold_out && <Badge tone="warning">{t('pos.blockers.epuise')}</Badge>}
                        {!item.sold_out && item.remaining_quantity !== null && <Badge tone="info">{t('pos.remaining', { count: item.remaining_quantity })}</Badge>}
                      </span>
                    </button>
                  </li>
                ))}
              </ul>
            </div>
          </>
        )}
        {/* À sa place dès l'ouverture, même si la carte n'est pas encore arrivée. */}
        <section id="commande" aria-label={t('pos.order.title')} className={cn('card space-y-4 lg:sticky lg:top-20', sells && 'lg:col-start-3')}>
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h2 className="text-base font-semibold">{t('pos.order.title')}</h2>
            {!!order.covers && (sells && !isOffline
              ? <Button className="min-h-11" onClick={() => setAsking('covers')}>{t('pos.floor.covers', { count: order.covers })}</Button>
              : <span>{t('pos.floor.covers', { count: order.covers })}</span>)}
          </div>
          {order.due_time && (
            <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg bg-neutral-100 px-3 py-2">
              <p>
                <strong className="text-lg">{t(order.mode === 'en_chambre' ? 'pos.scheduled.deliverAt' : 'pos.scheduled.pickupAt', { time: order.due_time })}</strong>
                {order.due_day !== order.business_date && order.due_day && <span className="block">{dayName(order.due_day, { weekday: 'long', day: 'numeric', month: 'long' })}</span>}
                <span className="block text-sm text-neutral-600">{[order.contact_name, order.contact_phone].filter(Boolean).join(' · ')}</span>
              </p>
              {sells && !isOffline && <Button className="min-h-11" aria-label={t('pos.scheduled.edit')} onClick={() => setAsking('scheduled')}>{t('pos.edit')}</Button>}
            </div>
          )}
          <Lines order={order} busy={busy} onEdit={sells ? (line) => setEditing({ line, item: items.find((i) => i.id === line.item_id) }) : undefined}
            onQuantity={sells ? (line, quantity) => change.mutate({ line, values: { quantity } }) : undefined}
            onCancel={sells && !isOffline ? setCancelling : undefined} onWithdraw={isOffline ? undefined : withdraw.mutate}
            onReduce={reduces ? setReducing : undefined} onRestore={reduces ? restore.mutate : undefined} onRemoveMenu={sells ? removeMenu.mutate : undefined} />
          {taps.length > 0 && (
            <ul aria-label={t('pos.order.saving')} className="space-y-1 text-sm text-neutral-600">
              {taps.map((tap) => <li key={tap.operation_id}>{tap.quantity} × {tap.name} · {t('pos.order.saving')}</li>)}
            </ul>
          )}
          <Totals order={order} />
          {sells && !order.pay_first && <Sending order={order} busy={busy} />}
          {!isOffline && <EventPanel order={order} busy={busy} />}
          {isOffline ? <OfflineBill order={order} busy={busy} /> : <Bills order={order} busy={busy} onPay={onPay} onRoom={onRoom} onEvent={onEvent} />}
          <Tickets order={order} serves={sells && !isOffline} />
          {(sells || transfers) && (
            <div className="flex flex-wrap gap-2">
              {sells && <Button className="min-h-11" disabled={busy} onClick={() => setAsking('cancel')}>{t('pos.order.cancel')}</Button>}
              {transfers && service.data && <Button className="min-h-11" disabled={busy} onClick={() => setAsking('move')}>{t('pos.move.title')}</Button>}
              {moves && <Button className="min-h-11" disabled={busy} onClick={() => setAsking('transfer')}>{t('pos.shift.move')}</Button>}
              {sells && table && <Link to={`/salle?table=${table.id}`} className="self-center text-sm underline">{t('pos.order.share')}</Link>}
            </div>
          )}
        </section>
      </div>
      <a href="#commande" className="sticky bottom-3 flex min-h-12 items-center justify-between rounded-lg bg-brand-700 px-4 font-semibold text-white shadow-card lg:hidden">
        <span>{t('pos.order.see', { count: order.lines.reduce((sum, l) => sum + l.quantity - l.cancelled_quantity, 0) })}</span>
        <span className="tabular-nums">{amount(order.total, order.currency)}</span>
      </a>
      {editing?.item?.is_menu && !editing.line && (
        <MenuSheet menu={editing.item} groups={(menu.data?.groups ?? []) as OptionGroup[]} currency={order.currency} onClose={() => setEditing(null)}
          onSave={(choices, quantity) => {
            add({ item_id: editing.item!.id, name: editing.item!.name, quantity, guest, course: '', note: '', allergy: '', choices })
            setEditing(null)
          }} />
      )}
      {editing && (editing.line || !editing.item?.is_menu) && (
        <LineSheet order={order} item={editing.item} line={editing.line} guest={guest} course={course} pending={change.isPending} error={change.error}
          groups={(menu.data?.groups ?? []) as OptionGroup[]} onClose={() => { change.reset(); setEditing(null) }}
          onSave={(details, unitPrice) => {
            if (editing.line) change.mutate({ line: editing.line, values: details })
            else if (editing.item) {
              add({ ...details, item_id: editing.item.id, name: editing.item.name, ...(unitPrice ? { unit_price: unitPrice } : {}) })
              setEditing(null)
            }
          }}
          onRemove={editing.line && !editing.line.menu_id ? () => change.mutate({ line: editing.line!, values: { quantity: 0 } }) : undefined} />
      )}
      {asking === 'covers' && <Covers order={order} onClose={() => setAsking(null)} />}
      {asking === 'scheduled' && <ScheduledSheet order={order} onClose={() => setAsking(null)} />}
      {asking === 'cancel' && <CancelSheet order={order} onClose={() => setAsking(null)} onDone={() => void navigate('/salle')} />}
      {asking === 'transfer' && <TransferSheet order={order} targets={others} onClose={() => setAsking(null)} />}
      {asking === 'move' && service.data && <MoveSheet order={order} service={service.data} onClose={() => setAsking(null)} />}
      {reducing && <DiscountSheet order={order} line={reducing} onClose={() => setReducing(null)} />}
      {cancelling && <CancelSheet order={order} line={cancelling} onClose={() => setCancelling(null)} onDone={() => setCancelling(null)} />}
    </>
  )
}

function Family({ active, name, color, onClick }: { active: boolean; name: string; color?: string; onClick: () => void }) {
  return (
    <button type="button" aria-pressed={active} onClick={onClick}
      className={cn('flex min-h-12 shrink-0 items-center gap-2 rounded-lg border px-3 text-left font-medium', active ? 'border-brand-700 bg-brand-100 text-brand-900' : 'border-neutral-300 bg-white hover:bg-neutral-50')}>
      {color && <span aria-hidden="true" className="size-3 shrink-0 rounded-sm" style={{ background: color }} />}
      {name}
    </button>
  )
}

function Choices<T extends string | number | null>({ label, value, options, onChange }: {
  label: string
  value: T
  options: [T, string][]
  onChange: (value: T) => void
}) {
  return (
    <div role="group" aria-label={label} className="flex flex-wrap items-center gap-1.5">
      <span className="text-sm text-neutral-600">{label}</span>
      <div className="tabs">
        {options.map(([option, text]) => (
          <button key={String(option)} type="button" aria-pressed={value === option} className="tab min-h-11 min-w-11" onClick={() => onChange(option)}>{text}</button>
        ))}
      </div>
    </div>
  )
}

function Totals({ order }: { order: Order }) {
  const { t } = useTranslation()
  const rows: [string, string][] = order.subtotal !== null && order.tax !== null
    ? [[t('pos.order.subtotal'), order.subtotal], [t('pos.order.tax'), order.tax]] : []
  return (
    <dl className="space-y-1 border-t border-neutral-200 pt-3 tabular-nums">
      {rows.map(([label, value]) => <div key={label} className="flex justify-between text-neutral-600"><dt>{label}</dt><dd>{amount(value, order.currency)}</dd></div>)}
      <div className="flex justify-between text-lg font-semibold"><dt>{t('pos.order.total')}</dt><dd>{amount(order.total, order.currency)}</dd></div>
    </dl>
  )
}

/** Options, convive, étape, note et allergie : à l'ajout comme à la correction. */
function LineSheet({ order, item, line, groups, guest, course, pending, error, onSave, onRemove, onClose }: {
  order: Order
  item?: Item
  line?: Line
  groups: OptionGroup[]
  guest: number | null
  course: string
  pending: boolean
  error: unknown
  onSave: (details: Details, unitPrice?: string) => void
  onRemove?: () => void
  onClose: () => void
}) {
  const { t } = useTranslation()
  const allowed = useAllowed()
  const offered = groupsOf(item?.group_ids, groups)
  const known = new Set(offered.flatMap((g) => g.options.map((o) => o.id)))
  // Un choix retiré de la carte depuis ne peut plus être renvoyé.
  const [picked, setPicked] = useState<string[]>(() => line?.options.map((o) => o.option_id).filter((id) => known.has(id)) ?? [])
  const [quantity, setQuantity] = useState(line?.quantity ?? 1)
  const todo = missing(offered, picked)
  const asksPrice = !line && !!item?.open_price && allowed('order.set_price')
  return (
    <Sheet title={line?.name ?? item?.name ?? ''} onClose={onClose}>
      <form className="space-y-4" onSubmit={(event) => {
        event.preventDefault()
        const v = Object.fromEntries(new FormData(event.currentTarget)) as Record<string, string>
        onSave({
          quantity, guest: v.guest ? Number(v.guest) : null, course: v.course, note: v.note, allergy: v.allergy,
          ...(offered.length ? { option_ids: picked } : {}),
        }, v.price ? v.price.replace(',', '.').replace(/\s/g, '') : undefined)
      }}>
        <Options groups={offered} picked={picked} currency={order.currency} onChange={setPicked} />
        {asksPrice && <Field name="price" inputMode="decimal" required={item?.current_price === null} label={t('pos.order.price', { currency: order.currency })} defaultValue={item?.current_price ? String(Number(item.current_price)) : ''} />}
        {!line && item?.open_price && item.current_price === null && !asksPrice && <p>{t('pos.order.priceDenied')}</p>}
        {!line?.menu_id && <Stepper value={quantity} onChange={setQuantity} />}
        <div className="grid gap-4 sm:grid-cols-2">
          {!!order.covers && (
            <Select name="guest" label={t('pos.order.for')} defaultValue={(line ? line.guest : guest) ?? ''}>
              <option value="">{t('pos.order.wholeTable')}</option>
              {Array.from({ length: order.covers }, (_, i) => <option key={i} value={i + 1}>{t('pos.order.guest', { number: i + 1 })}</option>)}
            </Select>
          )}
          <Select name="course" label={t('pos.order.course')} defaultValue={line ? line.course : course}>
            <option value="">{t('pos.order.noCourse')}</option>
            {COURSES.map((c) => <option key={c} value={c}>{t(`pos.order.courses.${c}`)}</option>)}
          </Select>
        </div>
        <Field name="allergy" label={t('pos.order.allergy')} maxLength={140} defaultValue={line?.allergy} placeholder={t('pos.order.allergyExample')} />
        <Field name="note" label={t('pos.order.note')} maxLength={140} defaultValue={line?.note} />
        <ErrorMessage error={error} />
        <div className="flex flex-wrap gap-2">
          <Button type="submit" className="min-h-12 grow" disabled={pending || !!todo}>
            {todo ? t('pos.order.choose', { name: todo.name }) : t(line ? 'profile.save' : 'pos.order.add')}
          </Button>
          {onRemove && <Button className="min-h-12" disabled={pending} onClick={onRemove}>{t('pos.remove')}</Button>}
        </div>
      </form>
    </Sheet>
  )
}

function Covers({ order, onClose }: { order: Order; onClose: () => void }) {
  const { t } = useTranslation()
  const [covers, setCovers] = useState(order.covers ?? 1)
  const save = useOrderAction<number>((value) => ({ path: `pos/orders/${order.id}`, method: 'PATCH', body: { version: order.version, covers: value } }), onClose)
  return (
    <Sheet title={t('pos.floor.coversTitle')} onClose={onClose}>
      <form className="flex flex-wrap items-end gap-3" onSubmit={(e) => { e.preventDefault(); save.mutate(covers) }}>
        <Field label={t('pos.floor.coversTitle')} type="number" min="1" max="999" required value={covers} onChange={(e) => setCovers(Number(e.target.value))} />
        <Button type="submit" className="min-h-11" disabled={save.isPending}>{t('profile.save')}</Button>
      </form>
      <ErrorMessage error={save.error} />
    </Sheet>
  )
}
