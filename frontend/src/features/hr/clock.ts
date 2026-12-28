import { ApiError, send } from '@/api/client'
import type { ClockPerson, ClockPlace, EntryKind } from './model'

/**
 * Tablette de pointage, sans session. Elle garde sa clé et, pendant une coupure, des pointages
 * chiffrés avec la clé publique du serveur : elle-même ne peut plus les relire.
 */
const KEY = 'nodinno.clock.key'
const PLACE = 'nodinno.clock.place'
const QUEUE = 'nodinno.clock.queue'
const BATCH = 10
const TIMEOUT = 8000

export type Waiting = { id: string; sealed: string }
type Synced = { id: string; status: 'recu' | 'refuse' | 'attend' }

export const deviceKey = () => localStorage.getItem(KEY)
export const keepDevice = (key: string) => localStorage.setItem(KEY, key)
export const waiting = (): Waiting[] => JSON.parse(localStorage.getItem(QUEUE) ?? '[]')
const keepQueue = (rows: Waiting[]) => localStorage.setItem(QUEUE, JSON.stringify(rows))
export const lastPlace = (): ClockPlace | null => JSON.parse(localStorage.getItem(PLACE) ?? 'null')
export const keepPlace = (place: ClockPlace) => localStorage.setItem(PLACE, JSON.stringify(place))

/** Oublie la clé, pas les pointages en attente : eux appartiennent aux salariés. */
export const forgetDevice = () => { localStorage.removeItem(KEY); localStorage.removeItem(PLACE) }

/** Ni réponse, ni serveur : tout le reste est un refus, à montrer. */
export const isOffline = (error: unknown) => !(error instanceof ApiError) || error.status >= 500
/** La clé ne vaut plus rien : la tablette doit être déclarée de nouveau. */
export const isUndeclared = (error: unknown) => error instanceof ApiError && ['TERMINAL_REVOQUE', 'TERMINAL_INCONNU'].includes(error.code)

function call<T>(path: string, body?: unknown) {
  return send<T>(`hr/clock${path}`, {
    method: body === undefined ? 'GET' : 'POST', body, extraHeaders: { 'X-Clock-Key': deviceKey() ?? '' },
  }, AbortSignal.timeout(TIMEOUT))
}

export const pairDevice = (code: string) => send<ClockPlace & { key: string }>('hr/clock/pair', { method: 'POST', body: { code } })
export const readPlace = () => call<ClockPlace>(`?pending=${waiting().length}`)
export const identify = (number: string, code: string) => call<ClockPerson>('/person', { number, code })
export const chooseCode = (number: string, code: string, new_code: string) => call<null>('/code', { number, code, new_code })
export const punch = (ticket: string, kind: EntryKind, id: string) => call<{ name: string; kind: EntryKind; at: string }>('/entries', { ticket, kind, id })

const bytes = (text: string) => Uint8Array.from(atob(text), (c) => c.charCodeAt(0))

/** Garde un pointage pour plus tard. Refuse plutôt que d'écrire un code en clair. */
export async function keepForLater(publicKey: string, entry: { number: string; code: string; kind: EntryKind; id: string; at: Date }) {
  const algorithm = { name: 'RSA-OAEP', hash: 'SHA-256' }
  const key = await crypto.subtle.importKey('spki', bytes(publicKey), algorithm, false, ['encrypt'])
  const text = JSON.stringify({ n: entry.number, c: entry.code, k: entry.kind, t: entry.at.toISOString(), i: entry.id })
  const sealed = new Uint8Array(await crypto.subtle.encrypt(algorithm, key, new TextEncoder().encode(text)))
  keepQueue([...waiting(), { id: entry.id, sealed: btoa(String.fromCharCode(...sealed)) }])
}

let sending: Promise<number> | undefined

async function sendAll() {
  let refused = 0
  const all = waiting()
  for (let i = 0; i < all.length; i += BATCH) {
    const done = await call<Synced[]>('/sync', { sent_at: new Date().toISOString(), entries: all.slice(i, i + BATCH) })
    // Relue à chaque lot : quelqu'un a pu pointer pendant l'envoi.
    const over = new Set(done.filter((d) => d.status !== 'attend').map((d) => d.id))
    keepQueue(waiting().filter((w) => !over.has(w.id)))
    refused += done.filter((d) => d.status === 'refuse').length
  }
  return refused
}

/** Envoie ce qui attend ; renvoie le nombre de refus. Un seul envoi à la fois. */
export function sync() {
  sending ??= sendAll().finally(() => { sending = undefined })
  return sending
}
