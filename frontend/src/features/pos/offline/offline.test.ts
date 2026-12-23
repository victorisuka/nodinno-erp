// @vitest-environment jsdom
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { ApiError, request } from '@/api/client'
import type { Order } from '../orders'
import { useServer } from '../server'
import { settle } from './engine'
import { goOffline, reconnect, refresh } from './link'
import { useOffline } from './store'

const here = { organisationId: 'a', establishmentId: 'e1' }
const KEY = 'nodinno.terminal.a.e1'
const item = (id: string, name: string, price: string | null, more = {}) => ({
  id, name, current_price: price, group_ids: [], steps: [], is_menu: false, prepared: true, effective_station: 'Cuisine', sold_out: false, ...more,
})
const cash = { session_id: 's1', register_name: 'Caisse 1', change_currencies: ['USD', 'CDF'], methods: [
  { id: 'm1', name: 'Espèces', currency: 'USD', rate: '1', decimals: 2 }, { id: 'm2', name: 'Espèces', currency: 'CDF', rate: '0.0004', decimals: 0 },
] }
const bootstrap = {
  person_id: 'u1', person_name: 'Jean Martin', terminal_name: 'Tablette 1', reference_prefix: 'P-AB12', max_hours: 12, currency: 'USD', prices_include_tax: true, cash,
  service: {
    outlet_id: 'o1', columns: 24, areas: [{ id: 'z1', name: 'Salle', tables: [{ id: 't1', number: '1' }, { id: 't2', number: '2' }] }],
    sessions: [{ id: 's1', register_name: 'Caisse 1', mine: true }], reservations: [], room_service: true, now: '12:00',
    orders: [{ id: 'c9', number: 9, table_id: 't2', covers: 2, server_name: 'Léa', opened_at: new Date().toISOString(), accessible: true, mode: 'sur_place' }],
  },
  menu: {
    categories: [], popular: [], groups: [{ id: 'g1', kind: 'choix', options: [{ id: 'p1', name: 'Fromage', price: '1.50' }] }],
    items: [item('i1', 'Poulet', '12.50', { group_ids: ['g1'] }), item('i2', 'Bière', '3', { prepared: false }), item('i3', 'Midi', '15', {
      is_menu: true, steps: [
        { id: 'e1', course: 'plat', choices: [{ item_id: 'i1', name: 'Poulet', supplement: '0' }] },
        { id: 'e2', course: 'dessert', choices: [{ item_id: 'i4', name: 'Glace', supplement: '2' }] },
      ],
    })],
  },
}
const known = (id: string, more = {}) => ({
  id, number: 4, outlet_id: 'o1', table_number: '1', status: 'ouverte', currency: 'USD', prices_include_tax: true, contact_phone: '+243', bills: [], tickets: [], lines: [],
  total: '0', version: 3, pay_first: false, mode: 'sur_place', ...more,
})

let down = false
let answers: Record<string, (body: unknown) => [number, unknown]> = {}
const calls: [string, unknown, Record<string, string>][] = []
const sync = () => calls.filter(([route]) => route.endsWith('sync/operations')).map(([, body]) => body as { remaining: number; operations: { operation_id: string; kind: string; order_ref: string; payload: Record<string, unknown> }[] })

beforeEach(async () => {
  document.cookie = 'csrftoken=x'
  localStorage.setItem(KEY, 'cle')
  down = false
  calls.length = 0
  answers = {
    'GET pos/sync/bootstrap': () => [200, bootstrap],
    'GET pos/terminals/current': () => [200, { id: 'T1' }],
    'GET pos/outlets': () => [200, [{ id: 'o1', name: 'Restaurant', pay_first: true }]],
    'POST pos/sync/operations': (body) => [200, (body as { operations: { operation_id: string; order_ref: string }[] }).operations.map((op) => ({
      operation_id: op.operation_id, order_ref: op.order_ref, order_id: `serveur-${op.order_ref}`, status: 'appliquee', invoice_number: null,
    }))],
  }
  vi.stubGlobal('fetch', vi.fn(async (url: string, init?: RequestInit) => {
    const route = `${init?.method ?? 'GET'} ${url.replace('/api/v1/', '')}`
    if (down) throw new TypeError('Failed to fetch')
    const body = init?.body ? JSON.parse(String(init.body)) : undefined
    calls.push([route, body, init?.headers as Record<string, string>])
    const [status, data] = answers[route]?.(body) ?? [404, { code: 'INTROUVABLE' }]
    return Response.json(data, { status })
  }))
  await request('pos/outlets', here)
  await refresh('a', 'e1')
})
afterEach(async () => {
  // Remise à zéro par le chemin réel : terminal révoqué.
  down = false
  answers['GET pos/terminals/current'] = () => [409, { code: 'TERMINAL_REVOQUE' }]
  if (useOffline.getState().mode === 'online') useOffline.setState({ mode: 'offline' })
  localStorage.setItem(KEY, 'cle')
  await reconnect('a', 'e1')
  useServer.setState({ server: null, last: null })
  useOffline.setState({ place: null })
  localStorage.clear()
  sessionStorage.clear()
  vi.unstubAllGlobals()
  vi.useRealTimers()
})

const post = <T = Order>(path: string, body: unknown = {}, headers = {}) => request<T>(path, { ...here, method: 'POST', body, extraHeaders: headers })
const opening = (key = 'k1', more = {}) => post('pos/orders', { outlet_id: 'o1', table_id: 't1', covers: 2, session_id: 's1', share: false, ...more }, { 'Idempotency-Key': key })
const tap = (id: string, item_id: string, quantity = 1, more = {}) => ({ operation_id: id, item_id, quantity, guest: null, course: '', note: '', allergy: '', ...more })
const code = (promise: Promise<unknown>) => promise.then(() => 'accepté', (error: ApiError) => `${error.status} ${error.code}`)

test('une commande prise, envoyée et encaissée sans réseau part au retour, une seule fois', async () => {
  down = true
  const order = await opening()
  expect(useOffline.getState().mode).toBe('offline')
  expect(order).toMatchObject({ id: 'k1', number: 0, table_number: '1', server_name: 'Jean Martin', total: '0.0000' })
  // Une lecture sans rapport échoue aussitôt, sans nouvel essai : elle ne retarde pas le geste.
  calls.length = 0
  expect(await code(request('me/notifications', { organisationId: 'a' }))).toBe('409 HORS_LIGNE')
  // Renvoyée : la même commande.
  expect((await opening()).id).toBe('k1')
  await post('pos/orders/k1/lines', tap('l1', 'i1', 2, { option_ids: ['p1'] }))
  expect((await post('pos/orders/k1/lines', tap('l1', 'i1', 2))).lines).toHaveLength(1)
  expect((await post('pos/orders/k1/lines', tap('l2', 'i2'))).total).toBe('31.0000')
  expect(() => settle('k1', { method_id: 'm1', tip: '', tendered: '', change_currency: 'USD' })).toThrow(/envoyées/)
  await post('pos/orders/k1/send', { operation_id: 'e1' })
  // Le bon ne porte que ce qui se prépare.
  expect(useOffline.getState().orders.k1.slips[0].lines).toMatchObject([{ station: 'Cuisine', quantity: 2, name: 'Poulet', details: ['Fromage'] }])
  expect(() => settle('k1', { method_id: 'm1', tip: '', tendered: '30', change_currency: 'USD' })).toThrow(/ne couvre pas/)
  const receipt = settle('k1', { method_id: 'm1', tip: '1', tendered: '40', change_currency: 'CDF' })
  expect(receipt.reference).toMatch(/^P-AB12-\d{4}-01$/)
  expect(receipt.change).toBe('20000 CDF')
  expect(await code(post('pos/orders/k1/lines', tap('l3', 'i2')))).toBe('409 HORS_LIGNE')

  down = false
  expect(await reconnect('a', 'e1')).toBe(true)
  const [sent] = sync()
  expect(sent.remaining).toBe(0)
  expect(sent.operations.map((op) => op.kind)).toEqual(['ouvrir', 'ligne', 'ligne', 'envoyer', 'encaisser'])
  expect(Object.keys(sent.operations[0]).sort()).toEqual(['entered_at', 'kind', 'operation_id', 'order_ref', 'payload', 'user_id'])
  expect(sent.operations[1].payload).toMatchObject({ unit_price: '12.50', options: { p1: '1.50' }, quantity: 2 })
  expect(sent.operations[4].payload).toMatchObject({ total: '31.0000', amount: '31.00', tip: '1', tendered: '40', change_currency: 'CDF', reference: receipt.reference })
  expect(calls.find(([route]) => route.endsWith('operations'))![2]).toMatchObject({ 'X-Terminal-Key': 'cle', 'X-Server-Token': '' })
  expect(useOffline.getState()).toMatchObject({ mode: 'online', queue: [], orders: {}, since: null, aliases: { k1: 'serveur-k1' } })
  await reconnect('a', 'e1')
  expect(sync()).toHaveLength(1)
})

test('une longue file part par paquets et reprend où elle s\'est arrêtée', async () => {
  down = true
  await opening()
  for (let i = 0; i < 30; i++) await post('pos/orders/k1/lines', tap(`l${i}`, 'i2'))
  down = false
  const accept = answers['POST pos/sync/operations']
  answers['POST pos/sync/operations'] = (body) => (sync().length > 1 ? [503, {}] : accept(body))
  expect(await reconnect('a', 'e1')).toBe(false)
  expect(useOffline.getState()).toMatchObject({ mode: 'offline', problem: null })
  expect(useOffline.getState().queue).toHaveLength(11)
  // Partie sans réponse : le serveur l'a peut-être, elle ne se corrige plus.
  expect(await code(request('pos/order-lines/l29', { ...here, method: 'PATCH', body: { quantity: 4 } }))).toBe('503 HORS_LIGNE')
  answers['POST pos/sync/operations'] = accept
  expect(await reconnect('a', 'e1')).toBe(true)
  const ids = sync().map((batch) => batch.operations.map((op) => op.operation_id))
  expect(ids.map((b) => b.length)).toEqual([20, 11, 11])
  expect(ids[1]).toEqual(ids[2])
  expect(sync().map((b) => b.remaining)).toEqual([11, 0, 0])
})

test('avant l\'envoi, une saisie se corrige, se retire, et la commande s\'annule sans trace', async () => {
  down = true
  await opening()
  await post('pos/orders/k1/lines', tap('l1', 'i1'))
  const changed = await request<Order>('pos/order-lines/l1', { ...here, method: 'PATCH', body: { version: 2, quantity: 3 } })
  expect(changed.total).toBe('37.5000')
  expect(useOffline.getState().queue[1].payload.quantity).toBe(3)
  const menu = tap('f1', 'i3', 2, { choices: [
    { step_id: 'e1', item_id: 'i1', option_ids: ['p1'], note: '', allergy: '' }, { step_id: 'e2', item_id: 'i4', option_ids: [], note: '', allergy: '' },
  ] })
  // (15 + 1,50 + 2) × 2.
  expect((await post('pos/orders/k1/menus', menu)).total).toBe('74.5000')
  expect(useOffline.getState().queue[2].payload).toMatchObject({ price: '15', choices: [{ options: { p1: '1.50' }, supplement: '0' }, { course: 'dessert', supplement: '2' }] })
  expect((await request<Order>('pos/order-menus/f1?version=4', { ...here, method: 'DELETE' })).total).toBe('37.5000')
  await request('pos/order-lines/l1?version=5', { ...here, method: 'DELETE' })
  // L'ouverture est partie juste avant la coupure : elle, le serveur l'a peut-être.
  expect(await code(post('pos/orders/k1/cancel', { reason: 'Erreur' }))).toBe('503 HORS_LIGNE')
  await opening('k2', { table_id: null, covers: null })
  expect((await post('pos/orders/k2/cancel', { reason: 'Erreur' })).status).toBe('annulee')
  expect(useOffline.getState().queue.map((op) => op.order_ref)).toEqual(['k1'])
})

test('seules les commandes ouvertes ici se complètent ; les autres se consultent', async () => {
  answers['POST pos/orders'] = () => [201, known('c1')]
  answers['GET pos/orders/c1'] = () => [200, known('c1')]
  answers['GET pos/orders/c9'] = () => [200, known('c9')]
  await opening()
  await request('pos/orders/c9', here)
  // Le téléphone d'un client ne reste pas sur l'appareil.
  expect(localStorage.getItem('nodinno.offline.a.e1.file')).not.toContain('+243')
  down = true
  expect((await post('pos/orders/c1/lines', tap('l1', 'i2'))).total).toBe('3.0000')
  expect((await request<Order>('pos/orders/c9', here)).number).toBe(4)
  expect(await code(post('pos/orders/c9/lines', tap('l2', 'i2')))).toBe('409 HORS_LIGNE')
  expect(await code(request('pos/orders/c5', here))).toBe('409 HORS_LIGNE')
  // Une remise, une chambre, une carte : le geste attend le réseau.
  expect(await code(post('pos/orders/c1/bills', { mode: 'complete' }))).toBe('503 HORS_LIGNE')
  const plan = await request<typeof bootstrap.service>('pos/outlets/o1/service', here)
  expect(plan).toMatchObject({ reservations: [], room_service: false })
  expect(plan.orders.map((o) => [o.id, o.table_id])).toEqual([['c1', 't1'], ['c9', 't1']])
  // Une autre personne n'ouvre pas ces commandes.
  useServer.setState({ server: { id: 'p2', name: 'Max', token: '', permissions: ['order.create'] } as never })
  expect(await code(request('pos/orders/c1', here))).toBe('409 HORS_LIGNE')
  expect(await code(opening('k7'))).toBe('409 HORS_LIGNE')
})

test('un encaissement coupé garde sa clé, au comptoir payé d\'abord', async () => {
  const bill = { id: 'b1', status: 'ouverte', total: '3', discount: '0', lines: [] }
  const line = { id: 'l1', item_id: 'i1', name: 'Poulet', quantity: 1, cancelled_quantity: 0, status: 'saisie', amount: '3', options: [], course: '', note: '', allergy: '' }
  answers['POST pos/orders'] = () => [201, known('c1', { total: '3', bills: [bill], lines: [line], pay_first: true })]
  await opening()
  down = true
  const failure = await post('pos/bills/b1/settle', {}, { 'Idempotency-Key': 'panneau' }).catch((e: Error) => e) as Error
  expect(failure.message).toMatch(/ne comptera qu'une fois/)
  settle('c1', { method_id: 'm1', tip: '', tendered: '', change_currency: 'USD' })
  const local = useOffline.getState()
  expect(local.queue[0].payload).toMatchObject({ key: 'panneau', total: '3.0000', tendered: null })
  // Payée d'abord, elle part en préparation avec le paiement : le bon le dit.
  expect(local.orders.c1.slips).toHaveLength(1)
})

test('passé la durée permise, l\'appareil ne prend plus rien mais envoie toujours', async () => {
  vi.useFakeTimers({ toFake: ['Date'] })
  down = true
  await opening()
  vi.setSystemTime(Date.now() + 13 * 3600_000)
  expect(await code(post('pos/orders/k1/lines', tap('l1', 'i2')))).toBe('409 HORS_LIGNE')
  down = false
  expect(await reconnect('a', 'e1')).toBe(true)
  expect(sync()[0].operations).toHaveLength(1)
})

test('l\'appareil se rouvre pendant la coupure avec sa file, et la vide s\'il est révoqué', async () => {
  down = true
  await opening()
  useOffline.setState({ place: null, queue: [], orders: {}, shared: null, people: {}, mode: 'online' })
  expect((await request<{ name: string }[]>('pos/outlets', here))[0].name).toBe('Restaurant')
  expect(useOffline.getState()).toMatchObject({ mode: 'offline', queue: [{ order_ref: 'k1' }] })
  down = false
  answers['GET pos/terminals/current'] = () => [409, { code: 'TERMINAL_REVOQUE', message: 'Révoqué.' }]
  await reconnect('a', 'e1')
  expect(Object.keys(localStorage)).toEqual([])
  expect(useOffline.getState()).toMatchObject({ queue: [], shared: null, mode: 'online' })
})

test('sans réseau, un serveur déjà venu entre avec son code, sans que le code soit gardé', async () => {
  const lea = { id: 'p1', name: 'Léa', token: 'jeton', permissions: ['order.create'] }
  answers['POST pos/terminals/current/pin-login'] = () => [200, lea]
  await post('pos/terminals/current/pin-login', { pin_id: 'p1', pin: '2580' })
  const slot = 'nodinno.offline.a.e1.pin'
  await vi.waitFor(() => expect(sessionStorage.getItem(slot)).toBeTruthy(), 5000)
  expect(sessionStorage.getItem(slot)).not.toMatch(/2580"|jeton/)
  down = true
  goOffline()
  const enter = (pin_id: string, pin: string) => post<typeof lea>('pos/terminals/current/pin-login', { pin_id, pin })
  expect(await enter('p1', '2580')).toEqual({ ...lea, token: '' })
  expect(await code(enter('p3', '2580'))).toBe('409 HORS_LIGNE')
  for (let i = 0; i < 4; i++) expect(await code(enter('p1', '0001'))).toBe('409 PIN_INCORRECT')
  expect(await code(enter('p1', '0001'))).toBe('409 HORS_LIGNE')
  expect(await code(enter('p1', '2580'))).toBe('409 HORS_LIGNE')
  // De retour en ligne, il refait son code.
  useServer.setState({ server: { ...lea, token: '' } as never })
  down = false
  await reconnect('a', 'e1')
  expect(useServer.getState().server).toBeNull()
}, 20_000)

test('un refus du serveur n\'est pas une coupure, et sans terminal rien ne change', async () => {
  expect(await code(request('pos/orders/absente', here))).toBe('404 INTROUVABLE')
  expect(useOffline.getState().mode).toBe('online')
  localStorage.removeItem(KEY)
  down = true
  await expect(request('pos/outlets', here)).rejects.toBeInstanceOf(TypeError)
  expect(useOffline.getState().mode).toBe('online')
})

test('session expirée au retour : la file attend la reconnexion', async () => {
  down = true
  await opening()
  down = false
  answers['GET pos/terminals/current'] = () => [403, { code: 'SESSION_EXPIREE', message: 'Expirée.' }]
  expect(await reconnect('a', 'e1')).toBe(false)
  expect(useOffline.getState()).toMatchObject({ mode: 'offline', problem: { status: 403 }, queue: [{ kind: 'ouvrir' }] })
})

test('l\'application se rouvre sans réseau pour une personne connectée, plus après sa déconnexion', async () => {
  answers['GET me'] = () => [200, { id: 'u1' }]
  answers['GET me/context'] = () => [200, { establishments: [] }]
  answers['POST auth/logout'] = () => [200, null]
  const load = () => Promise.all([request('me'), request('me/context', here)])
  await load()
  down = true
  expect(await load()).toEqual([{ id: 'u1' }, { establishments: [] }])
  down = false
  await request('auth/logout', { method: 'POST' })
  down = true
  await expect(request('me')).rejects.toBeInstanceOf(TypeError)
  await expect(request('me/context', here)).rejects.toBeInstanceOf(TypeError)
})
