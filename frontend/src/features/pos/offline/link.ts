import { ApiError, request, send, throughGateway, type Call } from '@/api/client'
import type { Order } from '../orders'
import { GONE, useServer, type ServerSession } from '../server'
import { slot } from '../terminal'
import { answer, follow, isRemembered, wait } from './engine'
import { check, learn } from './pin'
import {
  enterPlace, erase, keep, prepare, ready, recall, remember, rename, signOut, useOffline, type Bootstrap, type Operation, type Result,
} from './store'

/**
 * Lien avec le serveur. En ligne, tout passe et l'appareil retient de quoi continuer ; coupé, il
 * répond lui-même ; au retour, il envoie sa file avant toute autre chose (9.3).
 */
const get = useOffline.getState
const PATIENCE = 12_000
const BATCH = 20
const PIN = 'pos/terminals/current/pin-login'

/** Pas de réponse, ou un intermédiaire qui répond à la place du serveur. */
const isOutage = (error: unknown) => (error instanceof ApiError ? [502, 503, 504].includes(error.status) && error.code !== 'HORS_LIGNE' : true)
const patience = () => AbortSignal.timeout(PATIENCE)
const terminal = ({ organisationId, establishmentId }: Call) => !!organisationId && !!establishmentId && !!localStorage.getItem(slot(organisationId, establishmentId))
const at = ({ organisationId, establishmentId }: Call) => `${organisationId ?? ''}.${establishmentId ?? ''}`

/** Ce que le serveur attend : ni libellé d'écran, ni suivi d'envoi. */
const wire = ({ operation_id, kind, user_id, entered_at, order_ref, payload }: Operation) => ({ operation_id, kind, user_id, entered_at, order_ref, payload })

export function goOffline() {
  if (get().mode !== 'online' || !ready()) return
  keep({ since: Date.now() })
  useOffline.setState({ mode: 'offline' })
}

function retain({ path, method, organisationId, establishmentId, body }: Call, data: unknown) {
  const [route] = path.split('?')
  if (method === 'GET' && isRemembered(route)) remember(at({ organisationId, establishmentId } as Call), route, data)
  if (path === PIN) void learn((body as { pin: string }).pin, data as ServerSession)
  const order = data as Partial<Order> & { order_id?: string }
  const opened = method === 'POST' && (route === 'pos/orders' ? order.id : /^pos\/table-reservations\/[^/]+\/seat$/.test(route) ? order.order_id : undefined)
  if (opened) keep({ opened: [...get().opened, opened].slice(-200) })
  if (order?.id && order.lines && order.tickets && order.outlet_id) follow(order as Order)
}

async function reply(call: Call, tried = false) {
  if (call.path === PIN) {
    const { pin_id, pin } = call.body as { pin_id: string; pin: string }
    const found = await check(pin_id, pin)
    if (typeof found === 'string') throw new ApiError(409, found === 'faux' ? 'PIN_INCORRECT' : 'HORS_LIGNE', wait(found === 'faux' ? 'wrongPin' : 'unknownPin').message)
    return found
  }
  if (call.path === 'pos/terminals/current/lock') return null
  return answer(call, tried)
}

/** Encaissement resté sans réponse : repris en espèces ici, il gardera la même clé. */
function unanswered({ path, headers }: Call) {
  const bill = /^pos\/bills\/([^/]+)\/settle$/.exec(path)?.[1]
  const [id, local] = Object.entries(get().orders).find(([, l]) => l.order.bills.some((b) => b.id === bill)) ?? []
  if (!bill || !id || !local) return
  keep({ orders: { ...get().orders, [id]: { ...local, paymentKey: headers['Idempotency-Key'] } } })
  throw wait('paymentCut')
}

async function gateway(call: Call, through: (signal?: AbortSignal) => Promise<unknown>) {
  const { path, method } = call
  const own = path.startsWith('pos/') && terminal(call)
  if (own) enterPlace(call.organisationId!, call.establishmentId!)
  // La file part par `send` ; décider d'un conflit demande le serveur.
  if (own && get().mode !== 'online' && !path.startsWith('pos/sync/')) return reply(call)
  const starting = method === 'GET' && (path === 'me' || path === 'me/context')
  // Les autres lectures (notifications…) n'ont pas à faire attendre un geste jusqu'à leur échec.
  if (get().mode !== 'online' && method === 'GET' && !starting && !path.startsWith('auth/')) throw new ApiError(409, 'HORS_LIGNE', wait().message)
  try {
    const data = await through(own && !path.endsWith('/settle') ? patience() : starting ? patience() : undefined)
    if (own) retain(call, data)
    else if (starting) remember(at(call), path, data)
    if (path === 'auth/logout') signOut()
    return data
  } catch (error) {
    if (path === 'me' && error instanceof ApiError && error.status === 403) signOut()
    if (!isOutage(error)) throw error
    if (starting) {
      const data = recall(at(call), path)
      if (data !== undefined) return data
    }
    if (!own || path.startsWith('pos/sync/')) throw error
    goOffline()
    if (get().mode === 'online') throw error
    unanswered(call)
    return reply(call, method !== 'GET')
  }
}

/** Retour du réseau : la file part dans l'ordre, puis tout se relit. Vrai quand plus rien n'attend. */
let sending = false
export async function reconnect(organisationId: string, establishmentId: string): Promise<boolean> {
  const place = { organisationId, establishmentId }
  const key = localStorage.getItem(slot(organisationId, establishmentId))
  if (sending || !key || get().mode === 'online') return false
  sending = true
  // Le terminal envoie en son nom : le jeton du serveur a pu expirer, ou manquer (10.6).
  const extraHeaders = { 'X-Terminal-Key': key, 'X-Server-Token': '' }
  try {
    await send('pos/terminals/current', { ...place, extraHeaders }, patience())
    useOffline.setState({ mode: 'syncing', problem: null })
    let blocked = 0
    while (get().queue.length) {
      const batch = get().queue.slice(0, BATCH)
      const ids = new Set(batch.map((op) => op.operation_id))
      keep({ queue: get().queue.map((op) => (ids.has(op.operation_id) ? { ...op, tried: true } : op)) })
      const operations = batch.map(wire)
      const done = await send<Result[]>('pos/sync/operations', {
        ...place, extraHeaders, method: 'POST', body: { sent_at: new Date().toISOString(), remaining: get().queue.length - batch.length, operations },
      }, AbortSignal.timeout(60_000))
      const received = new Set(done.map((row) => row.operation_id))
      if (!received.size) throw new Error('Envoi sans réponse')
      blocked += done.filter((row) => row.status === 'bloquee').length
      const aliases = rename(done)
      keep({
        queue: get().queue.filter((op) => !received.has(op.operation_id)), aliases,
        opened: [...new Set([...get().opened, ...done.flatMap((row) => (row.order_id && get().orders[row.order_ref]?.born ? [row.order_id] : []))])].slice(-200),
      })
    }
    // Ouvert sans réseau, un serveur n'a pas de jeton : il refait son code.
    if (useServer.getState().server?.token === '') useServer.getState().leave()
    keep({ since: null, orders: {} })
    useOffline.setState((state) => ({ mode: 'online', blocked: state.blocked + blocked }))
    return true
  } catch (error) {
    if (error instanceof ApiError && GONE.includes(error.code) && error.code !== 'SERVEUR_VERROUILLE') {
      erase() // Révoqué ou inconnu : plus rien ne reste ici (14.5).
      localStorage.removeItem(slot(organisationId, establishmentId))
      useServer.getState().leave()
      return true
    }
    useOffline.setState({ mode: 'offline', problem: isOutage(error) ? null : error })
    return false
  } finally {
    sending = false
  }
}

/** Relit la carte, le plan et la caisse gardés pour la prochaine coupure. */
export async function refresh(organisationId: string, establishmentId: string) {
  prepare(await request<Bootstrap>('pos/sync/bootstrap', { organisationId, establishmentId }))
}

throughGateway(gateway)
