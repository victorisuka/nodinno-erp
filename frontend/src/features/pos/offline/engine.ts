import { ApiError, type Call } from '@/api/client'
import i18n from '@/i18n'
import { inMethod } from '../bills'
import type { Item, OptionGroup, Outlet } from '../model'
import type { Line, MenuChoice, OpenOrder, Order, Service, Tap } from '../orders'
import {
  deadline, keep, keepOrder, person, recall, useOffline, who, type Kind, type Local, type Operation, type Receipt, type Slip,
} from './store'

/**
 * Ce que l'appareil sait faire sans réseau (9.2) : les mêmes gestes que le serveur, sur les
 * commandes ouvertes ici, avec les prix gardés. Chaque geste entre dans la file ; le serveur
 * refait tout au retour et a le dernier mot.
 */

/** 503 : le geste n'est pas refusé, il attend le réseau. */
export const wait = (reason = 'needsNetwork') => new ApiError(503, 'HORS_LIGNE', i18n.t(`pos.offline.errors.${reason}`))
const refuse = (reason: string) => new ApiError(409, 'HORS_LIGNE', i18n.t(`pos.offline.errors.${reason}`))

const get = useOffline.getState
const known = (id: string): Local | undefined => get().orders[id]
/** Ouverte depuis cet appareil : lui seul peut la changer sans réseau. */
export const isMine = (id: string) => !!known(id)?.born || get().opened.includes(id)
const LEFT = (line: Line) => line.quantity - line.cancelled_quantity
const units = (value: string | number) => Math.round(Number(value) * 10_000)
const text = (value: number) => (value / 10_000).toFixed(4)

function readable(id: string) {
  const local = known(id)
  if (!local) throw new ApiError(409, 'HORS_LIGNE', i18n.t('pos.offline.errors.elsewhere'))
  if (local.owner !== who()) throw refuse('someoneElse')
  return local
}

function writable(id: string) {
  const local = readable(id)
  if (!isMine(id)) throw refuse('readOnly')
  if (local.order.status !== 'ouverte') throw refuse('closed')
  return local
}

/** Au-delà de la durée permise, l'appareil ne prend plus rien (RG-HLI-03). */
function author() {
  const until = deadline()
  if (until && Date.now() > until) throw refuse('tooLong')
  const found = person()
  if (!found) throw refuse('unknownPerson')
  return found
}

function push(kind: Kind, ref: string, id: string, payload: Operation['payload'], label: string, orders: Record<string, Local>, tried = false) {
  const operation: Operation = {
    operation_id: id, kind, user_id: author().person_id, entered_at: new Date().toISOString(), order_ref: ref, payload, label, ...(tried ? { tried } : {}),
  }
  keep({ queue: [...get().queue, operation], orders: { ...get().orders, ...orders } })
}

/** Même commande, montants suivis : le total change d'autant que les lignes. */
function withLines(order: Order, lines: Line[]): Order {
  const sum = (rows: Line[]) => rows.reduce((total, line) => total + units(line.amount), 0)
  return { ...order, lines, subtotal: null, tax: null, total: text(units(order.total) + sum(lines) - sum(order.lines)), version: order.version + 1 }
}

function options(ids: string[] = []) {
  const all = ((get().shared?.menu.groups ?? []) as OptionGroup[]).flatMap((g) => g.options.map((o) => ({ ...o, kind: g.kind })))
  return ids.map((id) => all.find((o) => o.id === id)).filter((o) => o !== undefined)
}
const priced = (ids?: string[]) => Object.fromEntries(options(ids).map((o) => [o.id, String(o.price ?? '0')]))
const extras = (ids?: string[]) => options(ids).reduce((sum, o) => sum + units(o.price ?? '0'), 0)
const itemOf = (id: string) => (get().shared?.menu.items as Item[] | undefined)?.find((i) => i.id === id)

function line(id: string, item: { id: string; name: string }, values: Partial<Line> & { ids?: string[]; unit: number; quantity: number }): Line {
  const { ids, unit, ...rest } = values
  return {
    id, item_id: item.id, name: item.name, cancelled_quantity: 0, status: 'saisie', ticket_id: null, cancellations: [],
    unit_price: text(unit), amount: text((unit + extras(ids)) * values.quantity), reduction: '0', discount: null, menu_id: null, menu_name: '', meal: '',
    inclusions: [], guest: null, course: '', note: '', allergy: '', created_by_name: author().name,
    options: options(ids).map((o) => ({ option_id: o.id, name: o.name, kind: o.kind as Line['options'][number]['kind'], price: String(o.price ?? '0') })),
    ...rest,
  }
}

// Commande.

type Opening = {
  outlet_id: string; table_id: string | null; covers: number | null; session_id: string | null; mode?: Order['mode']
  contact_name?: string; contact_phone?: string; due_time?: string
}

function open(body: Opening, key: string, tried: boolean) {
  if (known(key)) return known(key)!.order
  const { shared, place } = get()
  const { name } = author()
  if (!shared || shared.service.outlet_id !== body.outlet_id) throw refuse('otherOutlet')
  const session = shared.service.sessions.find((s) => s.id === body.session_id)
  if (!session || body.mode === 'en_chambre') throw wait()
  const table = shared.service.areas.flatMap((a) => a.tables).find((row) => row.id === body.table_id)
  const mode = body.mode ?? (table ? 'sur_place' : 'comptoir')
  const outlet = (recall(place!, 'pos/outlets') as (Outlet & { pay_first?: boolean })[] | undefined)?.find((o) => o.id === body.outlet_id)
  const now = new Date().toISOString()
  const order: Order = {
    id: key, number: 0, business_date: now.slice(0, 10), outlet_id: body.outlet_id, outlet_name: outlet?.name ?? '', table_number: table?.number ?? null,
    session_id: session.id, register_name: session.register_name, server_name: name, mode, covers: body.covers,
    contact_name: body.contact_name ?? '', contact_phone: body.contact_phone ?? '', room: '', due_day: null, due_time: body.due_time ?? null,
    currency: shared.currency, prices_include_tax: shared.prices_include_tax, status: 'ouverte', cancel_reason: '', merged_into_id: null, merged_into_number: null,
    opened_at: now, lines: [], tickets: [], subtotal: null, tax: null, total: '0.0000', bills: [], pay_first: mode === 'comptoir' && !!outlet?.pay_first,
    hotel_name: null, serves_events: false, event_id: null, event_number: '', event_title: '', version: 1,
  }
  const { contact_name, contact_phone, due_time } = order
  push('ouvrir', key, crypto.randomUUID(), {
    session_id: session.id, table_id: body.table_id, covers: body.covers, mode, ...(mode === 'a_emporter' ? { contact_name, contact_phone, due_time } : {}),
  }, i18n.t('pos.offline.did.ouvrir'), { [key]: { owner: who(), order, born: true, slips: [] } }, tried)
  return order
}

function add(id: string, tap: Tap, tried: boolean) {
  const local = writable(id)
  const { order } = local
  if (get().queue.some((op) => op.operation_id === tap.operation_id) || order.lines.some((l) => [l.id, l.menu_id].includes(tap.operation_id))) return order
  const item = itemOf(tap.item_id)
  const price = tap.unit_price ?? item?.current_price
  if (!item || price === null || price === undefined) throw refuse('noPrice')
  const { quantity, guest, course, note, allergy } = tap
  const label = `${quantity} × ${item.name}`
  if (!tap.choices) {
    const added = line(tap.operation_id, item, { ids: tap.option_ids, unit: units(price), quantity, guest, course: course as Line['course'], note, allergy })
    const next = withLines(order, [...order.lines, added])
    push('ligne', id, tap.operation_id, { item_id: item.id, unit_price: price, quantity, options: priced(tap.option_ids), guest, course, note, allergy },
      label, { [id]: { ...local, order: next } }, tried)
    return next
  }
  const picked = tap.choices.map((choice: MenuChoice) => {
    const step = item.steps.find((s) => s.id === choice.step_id)
    const dish = step?.choices.find((c) => c.item_id === choice.item_id)
    if (!step || !dish) throw refuse('noPrice')
    return { choice, dish, course: step.course }
  })
  // Le prix du menu se lit sur son premier plat ; le serveur le répartit entre les plats.
  const lines = picked.map(({ choice, dish, course: at }, i) => line(`${tap.operation_id}.${i}`, { id: dish.item_id, name: dish.name }, {
    ids: choice.option_ids, unit: units(dish.supplement) + (i ? 0 : units(price)), quantity, guest, course: at, note: choice.note, allergy: choice.allergy,
    menu_id: tap.operation_id, menu_name: item.name,
  }))
  const next = withLines(order, [...order.lines, ...lines])
  push('menu', id, tap.operation_id, {
    item_id: item.id, price, quantity, guest,
    choices: picked.map(({ choice, dish, course: at }) => ({
      item_id: dish.item_id, course: at, supplement: dish.supplement, options: priced(choice.option_ids), note: choice.note, allergy: choice.allergy,
    })),
  }, label, { [id]: { ...local, order: next } }, tried)
  return next
}

/** Une saisie encore dans la file se corrige là ; déjà partie, elle attend le réseau. */
function pending(lineId: string) {
  const op = get().queue.find((o) => o.operation_id === lineId && !o.tried)
  if (!op) throw wait('alreadyGone')
  author()
  return { op, local: writable(op.order_ref) }
}

function correct(lineId: string, values: Partial<Tap>) {
  const { op, local } = pending(lineId)
  const old = local.order.lines.find((l) => l.id === lineId)
  if (old?.status !== 'saisie') throw refuse('closed')
  const ids = values.option_ids ?? old.options.map((o) => o.option_id)
  const { quantity = old.quantity, guest = old.guest, course = old.course, note = old.note, allergy = old.allergy } = values
  const changed = line(lineId, { id: old.item_id, name: old.name }, { ids, unit: units(old.unit_price), quantity, guest, course: course as Line['course'], note, allergy })
  const order = withLines(local.order, local.order.lines.map((l) => (l.id === lineId ? changed : l)))
  const payload = { ...op.payload, quantity, guest, course, note, allergy, options: priced(ids) }
  keep({
    queue: get().queue.map((o) => (o === op ? { ...op, payload, label: `${quantity} × ${old.name}` } : o)),
    orders: { ...get().orders, [op.order_ref]: { ...local, order } },
  })
  return order
}

function remove(id: string) {
  const { op, local } = pending(id)
  const gone = local.order.lines.filter((l) => l.id === id || l.menu_id === id)
  if (gone.some((l) => l.status !== 'saisie')) throw refuse('closed')
  const order = withLines(local.order, local.order.lines.filter((l) => !gone.includes(l)))
  keep({ queue: get().queue.filter((o) => o !== op), orders: { ...get().orders, [op.order_ref]: { ...local, order } } })
  return order
}

/** Rien n'est parti nulle part : la commande s'efface sans laisser de trace à envoyer. */
function cancel(id: string) {
  const local = writable(id)
  const ops = get().queue.filter((op) => op.order_ref === id)
  if (!local.born || local.slips.length || ops.some((op) => op.tried)) throw wait('alreadyGone')
  keep({
    queue: get().queue.filter((op) => op.order_ref !== id),
    orders: Object.fromEntries(Object.entries(get().orders).filter(([key]) => key !== id)),
  })
  return { ...local.order, status: 'annulee' as const, version: local.order.version + 1 }
}

/** Ce qu'il faut annoncer à chaque poste : sans réseau, aucun écran ne le reçoit. */
function slip(lines: Line[]): Slip {
  return {
    at: new Date().toISOString(),
    lines: lines.filter((l) => itemOf(l.item_id)?.prepared !== false).map((l) => ({
      station: itemOf(l.item_id)?.effective_station ?? '', quantity: LEFT(l), name: l.name,
      details: [l.course ? i18n.t(`pos.order.courses.${l.course}`) : '', ...l.options.map((o) => o.name), l.note, l.allergy ? i18n.t('pos.order.allergyOf', { text: l.allergy }) : ''].filter(Boolean),
    })),
  }
}

function sendAway(id: string, courses: string[] | undefined, operation: string, tried: boolean) {
  const local = writable(id)
  const going = local.order.lines.filter((l) => l.status === 'saisie' && (!courses || courses.includes(l.course)))
  if (!going.length) return local.order
  const lines = local.order.lines.map((l) => (going.includes(l) ? { ...l, status: 'envoyee' as const } : l))
  const order = { ...local.order, lines, version: local.order.version + 1 }
  push('envoyer', id, operation, { courses: courses ?? null }, i18n.t('pos.offline.did.envoyer'),
    { [id]: { ...local, order, slips: [...local.slips, slip(going)] } }, tried)
  return order
}

// Encaissement en espèces (9.2) et reçu provisoire (RG-HLI-04).

/** Ce qui reste à payer ; null si cette addition ne se règle pas sans réseau. */
export function due(order: Order): number | null {
  if (!order.prices_include_tax || order.bills.some((b) => b.status === 'ouverte' && (Number(b.discount) > 0 || b.loyalty_points > 0))) return null
  const paid = order.bills.filter((b) => b.status !== 'ouverte').reduce((sum, b) => sum + units(b.total) + units(b.discount ?? '0') + units(b.loyalty_discount ?? '0'), 0)
  return (units(order.total) - paid) / 10_000
}

export type Cash = { method_id: string; tip: string; tendered: string; change_currency: string }

export function settle(id: string, { method_id, tip, tendered, change_currency }: Cash): Receipt {
  const local = writable(id)
  const { order } = local
  const { cash } = author()
  const { shared, counter } = get()
  const method = cash?.methods.find((m) => m.id === method_id)
  const rest = due(order)
  if (!cash || !method || rest === null || !(rest > 0)) throw wait()
  const entered = order.lines.filter((l) => l.status === 'saisie')
  if (entered.length && !order.pay_first) throw refuse('sendFirst')
  const amount = inMethod(rest, method)
  const given = Number(tendered) || 0
  const taken = Number(amount) + (Number(tip) || 0)
  if (given && given < taken) throw refuse('notEnough')
  const target = cash.methods.find((m) => m.currency === change_currency) ?? method
  const back = given ? (given - taken) * Number(method.rate) / Number(target.rate) : 0
  const at = new Date()
  const stamp = `${String(at.getMonth() + 1).padStart(2, '0')}${String(at.getDate()).padStart(2, '0')}`
  const receipt: Receipt = {
    reference: `${shared!.reference_prefix}-${stamp}-${String(counter + 1).padStart(2, '0')}`, at: at.toISOString(),
    amount, currency: method.currency, tip: tip || '0', tendered: given ? tendered : '', change: `${back.toFixed(target.decimals)} ${target.currency}`,
  }
  push('encaisser', id, crypto.randomUUID(), {
    session_id: cash.session_id, method_id, total: rest.toFixed(4), amount, tip: tip || '0', tendered: given ? tendered : null,
    change_currency: given ? target.currency : '', reference: receipt.reference, key: local.paymentKey ?? '',
  }, i18n.t('pos.offline.did.encaisser', { amount: `${amount} ${method.currency}` }), {
    [id]: {
      ...local, receipt, slips: entered.length ? [...local.slips, slip(entered)] : local.slips,
      order: { ...order, status: 'cloturee', version: order.version + 1, lines: entered.length ? order.lines.map((l) => (l.status === 'saisie' ? { ...l, status: 'envoyee' as const } : l)) : order.lines },
    },
  })
  keep({ counter: counter + 1 })
  return receipt
}

// Lecture.

const asOpen = (id: string, { order, owner }: Local, tableId: string | null): OpenOrder => ({
  id, number: order.number, table_id: tableId, mode: order.mode, room: order.room, contact_name: order.contact_name, covers: order.covers, server_name: order.server_name,
  opened_at: order.opened_at, accessible: owner === who(), ready: false, billed: order.bills.some((b) => b.status === 'ouverte'), unsent: order.lines.some((l) => l.status === 'saisie'),
})

/** Dernier plan connu, avec ce qui s'est passé ici depuis. */
function service(outletId: string): Service {
  const { shared, orders } = get()
  if (!shared || shared.service.outlet_id !== outletId) throw refuse('otherOutlet')
  const tables = shared.service.areas.flatMap((a) => a.tables)
  const seen = shared.service.orders.filter((o) => !orders[o.id])
  const local = Object.entries(orders).filter(([, l]) => l.order.outlet_id === outletId && l.order.status === 'ouverte')
  const drawer = person()?.cash
  return {
    ...shared.service, reservations: [], room_service: false, now: new Date().toTimeString().slice(0, 5),
    sessions: shared.service.sessions.map((s) => (drawer ? { ...s, mine: s.id === drawer.session_id } : s)),
    orders: [
      ...seen.map((o) => ({ ...o, accessible: false })),
      ...local.map(([id, l]) => asOpen(id, l, tables.find((row) => row.number === l.order.table_number)?.id ?? null)),
    ],
  }
}

const REMEMBERED = ['pos/outlets', 'pos/terminals/current', 'pos/terminals/current/servers']
export const isRemembered = (path: string) => REMEMBERED.includes(path) || path === 'me/context'

/** Réponse de l'appareil à une requête du point de vente. `tried` : elle était déjà partie. */
export function answer({ path, method, body, headers }: Call, tried = false): unknown {
  const [route] = path.split('?')
  const [, kind, id = '', action = ''] = route.split('/')
  const values = (body ?? {}) as Record<string, unknown>
  if (method === 'GET') {
    if (isRemembered(route)) {
      const data = recall(get().place!, route)
      if (data !== undefined) return data
    }
    if (kind === 'outlets' && action === 'service') return service(id)
    if (kind === 'outlets' && action === 'sale-menu' && get().shared?.service.outlet_id === id) return get().shared!.menu
    if (kind === 'orders' && id && !action) return readable(id).order
    throw refuse('needsNetwork') // Une lecture ne se répète pas en boucle : elle revient avec le réseau.
  }
  if (kind === 'orders') {
    if (!id) return open(values as Opening, headers['Idempotency-Key'], tried)
    if (action === 'lines' || action === 'menus') return add(id, values as Tap, tried)
    if (action === 'send') return sendAway(id, values.courses as string[] | undefined, String(values.operation_id ?? crypto.randomUUID()), tried)
    if (action === 'cancel') return cancel(id)
  }
  if (kind === 'order-lines' && method === 'PATCH') return correct(id, values as Partial<Tap>)
  if ((kind === 'order-lines' || kind === 'order-menus') && method === 'DELETE') return remove(id)
  throw wait()
}

/** Commande reçue du serveur : de quoi la continuer si le réseau tombe. Le téléphone n'est pas gardé. */
export function follow(order: Order) {
  const { orders } = get()
  if (order.status === 'ouverte') {
    const { paymentKey } = orders[order.id] ?? {}
    keepOrder(order.id, { owner: who(), order: { ...order, contact_phone: '' }, born: false, slips: [], ...(paymentKey ? { paymentKey } : {}) })
  } else if (orders[order.id]) {
    keep({ orders: Object.fromEntries(Object.entries(orders).filter(([id]) => id !== order.id)) })
  }
}
