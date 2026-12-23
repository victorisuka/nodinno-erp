import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useNavigate, useParams } from 'react-router'
import { Badge, Button, Field, type Tone } from '@/components/ui'
import { useHereQuery } from '@/features/admin/api'
import { AdminPage, Select } from '@/features/admin/shared'
import { amount } from '@/features/socle/billing'
import { cn } from '@/lib/utils'
import type { Item, OptionGroup } from './model'
import { COURSES, REFRESH, useOrderAction, useTaps, type Details, type Line, type Order, type SaleMenu, type Service } from './orders'
import { Bills } from './OrderBills'
import type { Part } from './bills'
import { CancelSheet } from './CancelSheet'
import { PaymentSheet } from './PaymentSheet'
import { RoomChargeSheet } from './RoomSheets'
import { Sending, Tickets } from './Sending'
import { useAllowed } from './server'
import { CurrentServer, ServerGate } from './ServerGate'
import { ErrorMessage } from './shared'
import { Sheet } from './Sheet'
import { TransferSheet } from './PendingOrders'

const POPULAR = 'popular'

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
  const allowed = useAllowed()
  // Tout est réglé : la table est libre, retour au plan. Sinon, les autres parts attendent ici.
  const leave = () => { if (order.data?.status === 'cloturee') void navigate('/salle') }
  const title = order.data
    ? `${order.data.table_number ? t('pos.floor.table', { number: order.data.table_number }) : t('pos.order.counter')} · ${t('pos.order.number', { number: order.data.number })}`
    : t('pos.order.title')
  return (
    <AdminPage wide back="/salle" actions={<CurrentServer />} title={title} loading={order.isPending} error={order.error}
      subtitle={order.data && `${order.data.outlet_name} · ${order.data.server_name} · ${order.data.register_name}`}>
      {order.data && (order.data.status === 'ouverte'
        ? <Taking key={order.data.id} order={order.data} onPay={setPaying} onRoom={setToRoom} />
        : (
          <section className="space-y-3">
            <p>{order.data.status === 'cloturee' ? <Badge tone="good">{t('pos.order.closed')}</Badge>
              : <><Badge tone="critical">{t('pos.order.cancelled')}</Badge> {order.data.cancel_reason}</>}</p>
            <Lines order={order.data} />
            <Totals order={order.data} />
            <Bills order={order.data} busy={false} onPay={setPaying} onRoom={setToRoom} />
            <Tickets order={order.data} serves={allowed('order.create')} />
          </section>
        ))}
      {paying && <PaymentSheet part={paying} onClose={() => { setPaying(null); leave() }} />}
      {toRoom && <RoomChargeSheet part={toRoom} hotel={order.data?.hotel_name ?? null} onClose={() => { setToRoom(null); leave() }} />}
    </AdminPage>
  )
}

type Editing = { item?: Item; line?: Line }

function Taking({ order, onPay, onRoom }: { order: Order; onPay: (part: Part) => void; onRoom: (part: Part) => void }) {
  const { t } = useTranslation()
  const allowed = useAllowed()
  const navigate = useNavigate()
  const sells = allowed('order.create')
  const menu = useHereQuery<SaleMenu>(`pos/outlets/${order.outlet_id}/sale-menu`, sells)
  const service = useHereQuery<Service>(`pos/outlets/${order.outlet_id}/service`)
  const { taps, add, error, offline } = useTaps(order.id)
  const [tab, setTab] = useState<string | null>(null)
  const [guest, setGuest] = useState<number | null>(null)
  const [course, setCourse] = useState('')
  const [editing, setEditing] = useState<Editing | null>(null)
  const [asking, setAsking] = useState<'covers' | 'cancel' | 'transfer' | null>(null)
  const [cancelling, setCancelling] = useState<Line | null>(null)
  const change = useOrderAction<{ line: Line; values: Partial<Details> }>(({ line, values }) => (values.quantity === 0
    ? { path: `pos/order-lines/${line.id}?version=${order.version}`, method: 'DELETE' }
    : { path: `pos/order-lines/${line.id}`, method: 'PATCH', body: { version: order.version, ...values } }), () => setEditing(null))

  const withdraw = useOrderAction<string>((id) => ({ path: `pos/inclusions/${id}/withdraw`, body: { version: order.version } }))

  const items = (menu.data?.items ?? []) as Item[]
  const popular = (menu.data?.popular ?? []).map((id) => items.find((i) => i.id === id)).filter((i) => i !== undefined)
  const current = tab ?? (popular.length ? POPULAR : menu.data?.categories[0]?.id)
  const shown = current === POPULAR ? popular : items.filter((i) => i.category_id === current)
  const colours = new Map(menu.data?.categories.map((c) => [c.id, c.color]))
  const tables = service.data?.areas.flatMap((a) => a.tables) ?? []
  const table = tables.find((row) => row.number === order.table_number)

  const pick = (item: Item) => {
    // Sans option ni prix à saisir, un seul geste suffit.
    if (item.group_ids.length || (item.open_price && item.price === null)) setEditing({ item })
    else add({ item_id: item.id, name: item.name, quantity: 1, guest, course, note: '', allergy: '' })
  }
  const busy = change.isPending || withdraw.isPending || taps.length > 0
  const others = service.data?.sessions.filter((s) => s.id !== order.session_id) ?? []
  const moves = allowed('order.transfer') && others.length > 0
  return (
    <>
      {offline && <p role="status" className="rounded border border-amber-200 bg-amber-50 px-3 py-2.5 text-amber-900">{t('pos.order.offline', { count: taps.length })}</p>}
      <ErrorMessage error={error ?? (editing ? null : change.error) ?? withdraw.error ?? menu.error} />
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
                        {item.price !== null ? amount(item.price, order.currency) : t('pos.openPrice')}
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
        <section id="commande" aria-label={t('pos.order.title')} className="card space-y-4 lg:sticky lg:top-20">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h2 className="text-base font-semibold">{t('pos.order.title')}</h2>
            {!!order.covers && (sells
              ? <Button className="min-h-11" onClick={() => setAsking('covers')}>{t('pos.floor.covers', { count: order.covers })}</Button>
              : <span>{t('pos.floor.covers', { count: order.covers })}</span>)}
          </div>
          <Lines order={order} busy={busy} onEdit={sells ? (line) => setEditing({ line, item: items.find((i) => i.id === line.item_id) }) : undefined}
            onQuantity={sells ? (line, quantity) => change.mutate({ line, values: { quantity } }) : undefined}
            onCancel={sells ? setCancelling : undefined} onWithdraw={allowed('bill.charge_to_room') ? withdraw.mutate : undefined} />
          {taps.length > 0 && (
            <ul aria-label={t('pos.order.saving')} className="space-y-1 text-sm text-neutral-600">
              {taps.map((tap) => <li key={tap.operation_id}>{tap.quantity} × {tap.name} · {t('pos.order.saving')}</li>)}
            </ul>
          )}
          <Totals order={order} />
          {sells && !order.pay_first && <Sending order={order} busy={busy} />}
          <Bills order={order} busy={busy} onPay={onPay} onRoom={onRoom} />
          <Tickets order={order} serves={sells} />
          {(sells || moves) && (
            <div className="flex flex-wrap gap-2">
              {sells && <Button className="min-h-11" disabled={busy} onClick={() => setAsking('cancel')}>{t('pos.order.cancel')}</Button>}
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
      {editing && (
        <LineSheet order={order} item={editing.item} line={editing.line} guest={guest} course={course} pending={change.isPending} error={change.error}
          groups={(menu.data?.groups ?? []) as OptionGroup[]} onClose={() => { change.reset(); setEditing(null) }}
          onSave={(details, unitPrice) => {
            if (editing.line) change.mutate({ line: editing.line, values: details })
            else if (editing.item) {
              add({ ...details, item_id: editing.item.id, name: editing.item.name, ...(unitPrice ? { unit_price: unitPrice } : {}) })
              setEditing(null)
            }
          }}
          onRemove={editing.line && (() => change.mutate({ line: editing.line!, values: { quantity: 0 } }))} />
      )}
      {asking === 'covers' && <Covers order={order} onClose={() => setAsking(null)} />}
      {asking === 'cancel' && <CancelSheet order={order} onClose={() => setAsking(null)} onDone={() => void navigate('/salle')} />}
      {asking === 'transfer' && <TransferSheet order={order} targets={others} onClose={() => setAsking(null)} />}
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

const STATES: Record<Line['status'], Tone> = { saisie: 'neutral', envoyee: 'info', prete: 'good', servie: 'neutral', annulee: 'critical' }

function Lines({ order, busy, onEdit, onQuantity, onCancel, onWithdraw }: {
  order: Order
  busy?: boolean
  onEdit?: (line: Line) => void
  onQuantity?: (line: Line, quantity: number) => void
  /** Une ligne envoyée ne se corrige plus : elle s'annule, avec un motif (V3). */
  onCancel?: (line: Line) => void
  /** Rend au client un repas compris coché par erreur. */
  onWithdraw?: (inclusion: string) => void
}) {
  const { t } = useTranslation()
  if (order.lines.length === 0) return <p className="text-neutral-600">{t('pos.order.empty')}</p>
  return (
    <ul className="divide-y divide-neutral-200">
      {order.lines.map((line) => {
        const about = [line.guest ? t('pos.order.guest', { number: line.guest }) : '', line.course ? t(`pos.order.courses.${line.course}`) : '',
          ...line.options.map((o) => o.name), line.note].filter(Boolean)
        const entered = line.status === 'saisie'
        const left = line.quantity - line.cancelled_quantity
        const text = (
          <>
            <span className="flex justify-between gap-3"><strong className={cn(!left && 'line-through')}>{line.name}</strong><span className="whitespace-nowrap tabular-nums">{amount(line.amount, order.currency)}</span></span>
            {line.allergy && <span className="block font-semibold text-red-800">{t('pos.order.allergyOf', { text: line.allergy })}</span>}
            {!entered && <Badge tone={STATES[line.status]}>{t(`pos.order.states.${line.status}`)}</Badge>}
            {about.length > 0 && <span className="block text-sm text-neutral-600">{about.join(' · ')}</span>}
            {line.cancellations.map((c) => (
              <span key={c.id} className="block text-sm text-red-800">
                {t(c.prepared ? 'pos.voiding.lost' : 'pos.voiding.done', { count: c.quantity, reason: c.reason, name: c.requested_by_name })}
                {c.approved_by_name && ` ${t('pos.voiding.approvedBy', { name: c.approved_by_name })}`}
              </span>
            ))}
          </>
        )
        return (
          <li key={line.id} className="flex items-start gap-2 py-2">
            <div className="flex shrink-0 items-center">
              {onQuantity && entered && <Button className="min-h-11 min-w-11 px-0" disabled={busy} aria-label={t('pos.order.less', { name: line.name })} onClick={() => onQuantity(line, line.quantity - 1)}>−</Button>}
              <span className="w-8 text-center font-semibold tabular-nums">{entered ? line.quantity : left}</span>
              {onQuantity && entered && <Button className="min-h-11 min-w-11 px-0" disabled={busy} aria-label={t('pos.order.more', { name: line.name })} onClick={() => onQuantity(line, line.quantity + 1)}>+</Button>}
            </div>
            <div className="min-w-0 flex-1">
              {onEdit && entered
                ? <button type="button" disabled={busy} aria-label={t('pos.editNamed', { name: line.name })} className="min-h-11 w-full rounded px-1 text-left hover:bg-neutral-50" onClick={() => onEdit(line)}>{text}</button>
                : text}
              {line.inclusions.map((row) => (
                <span key={row.id} className="flex flex-wrap items-center justify-between gap-2 px-1 text-sm text-emerald-900">
                  {t('pos.included.line', { count: row.quantity, number: row.room })}
                  {onWithdraw && <Button className="min-h-11" disabled={busy} aria-label={t('pos.included.withdrawNamed', { name: line.name })} onClick={() => onWithdraw(row.id)}>{t('pos.included.withdraw')}</Button>}
                </span>
              ))}
            </div>
            {onCancel && !entered && left > 0 && (
              <Button className="min-h-11 shrink-0" disabled={busy} aria-label={t('pos.voiding.lineNamed', { name: line.name })} onClick={() => onCancel(line)}>{t('pos.voiding.line')}</Button>
            )}
          </li>
        )
      })}
    </ul>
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
  const offered = (item?.group_ids ?? []).map((id) => groups.find((g) => g.id === id)).filter((g) => g !== undefined)
  const known = new Set(offered.flatMap((g) => g.options.map((o) => o.id)))
  // Un choix retiré de la carte depuis ne peut plus être renvoyé.
  const [picked, setPicked] = useState<string[]>(() => line?.options.map((o) => o.option_id).filter((id) => known.has(id)) ?? [])
  const [quantity, setQuantity] = useState(line?.quantity ?? 1)
  const missing = offered.filter((g) => g.options.filter((o) => picked.includes(o.id)).length < g.minimum)
  const asksPrice = !line && !!item?.open_price && allowed('order.set_price')
  const toggle = (group: OptionGroup, id: string) => {
    if (picked.includes(id)) return setPicked(picked.filter((p) => p !== id))
    const inGroup = group.options.map((o) => o.id)
    if (group.maximum === 1) return setPicked([...picked.filter((p) => !inGroup.includes(p)), id])
    const count = picked.filter((p) => inGroup.includes(p)).length
    if (group.maximum === null || count < group.maximum) setPicked([...picked, id])
  }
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
        {offered.map((group) => (
          <fieldset key={group.id} className="space-y-2">
            <legend className="font-medium">{group.name} <span className="text-sm font-normal text-neutral-600"><Rule group={group} /></span></legend>
            <div className="flex flex-wrap gap-2">
              {group.options.map((o) => (
                <button key={o.id} type="button" aria-pressed={picked.includes(o.id)} onClick={() => toggle(group, o.id)}
                  className={cn('min-h-11 rounded-lg border-2 px-3', picked.includes(o.id) ? 'border-brand-700 bg-brand-100 font-semibold text-brand-900' : 'border-neutral-300 bg-white')}>
                  {o.name}{Number(o.price) > 0 && ` +${amount(o.price, order.currency)}`}
                </button>
              ))}
            </div>
          </fieldset>
        ))}
        {asksPrice && <Field name="price" inputMode="decimal" required={item?.price === null} label={t('pos.order.price', { currency: order.currency })} defaultValue={item?.price ? String(Number(item.price)) : ''} />}
        {!line && item?.open_price && item.price === null && !asksPrice && <p>{t('pos.order.priceDenied')}</p>}
        <div className="flex items-center gap-3">
          <span className="font-medium">{t('pos.quantity')}</span>
          <Button className="min-h-11 min-w-11" aria-label={t('pos.order.lessOne')} disabled={quantity <= 1} onClick={() => setQuantity(quantity - 1)}>−</Button>
          <output className="w-10 text-center text-lg font-semibold tabular-nums">{quantity}</output>
          <Button className="min-h-11 min-w-11" aria-label={t('pos.order.moreOne')} onClick={() => setQuantity(quantity + 1)}>+</Button>
        </div>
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
          <Button type="submit" className="min-h-12 grow" disabled={pending || missing.length > 0}>
            {missing.length > 0 ? t('pos.order.choose', { name: missing[0].name }) : t(line ? 'profile.save' : 'pos.order.add')}
          </Button>
          {onRemove && <Button className="min-h-12" disabled={pending} onClick={onRemove}>{t('pos.remove')}</Button>}
        </div>
      </form>
    </Sheet>
  )
}

function Rule({ group }: { group: OptionGroup }) {
  const { t } = useTranslation()
  if (group.minimum && group.minimum === group.maximum) return t('pos.order.exactly', { count: group.minimum })
  return [group.minimum ? t('pos.order.atLeast', { count: group.minimum }) : t('pos.order.optional'),
    group.maximum !== null ? t('pos.order.atMost', { count: group.maximum }) : ''].filter(Boolean).join(', ')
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
