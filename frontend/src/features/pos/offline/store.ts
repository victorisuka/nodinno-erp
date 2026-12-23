import { create } from 'zustand'
import type { components } from '@/api/schema'
import type { Order, SaleMenu, Service } from '../orders'
import { useServer } from '../server'

export type Bootstrap = components['schemas']['Bootstrap']
export type Kind = components['schemas']['SyncOperationKindEnum']
export type Result = components['schemas']['OperationResult']
export type Drawer = NonNullable<Bootstrap['cash']>

/** Geste fait sans réseau, gardé jusqu'à ce que le serveur l'ait reçu (9.3). */
export type Operation = {
  operation_id: string
  kind: Kind
  user_id: string
  entered_at: string
  order_ref: string
  payload: Record<string, unknown>
  /** Déjà parti une fois sans réponse : le serveur l'a peut-être, il ne se corrige plus. */
  tried?: boolean
  /** Pour l'écran seulement. */
  label: string
}

export type Slip = { at: string; lines: { station: string; quantity: number; name: string; details: string[] }[] }
export type Receipt = { reference: string; at: string; amount: string; currency: string; tendered: string; change: string; tip: string }
/** Commande travaillée sur cet appareil : la seule qu'il puisse changer sans réseau (V8). */
export type Local = {
  owner: string
  order: Order
  /** Ouverte sans réseau : le serveur ne la connaît pas encore. */
  born: boolean
  slips: Slip[]
  receipt?: Receipt
  /** Encaissement commencé en ligne et resté sans réponse. */
  paymentKey?: string
}

export type Person = { person_id: string; name: string; cash: Drawer | null; saved_at: number }
type Shared = Pick<Bootstrap, 'terminal_name' | 'reference_prefix' | 'max_hours' | 'currency' | 'prices_include_tax'>
  & { service: Service; menu: SaleMenu; saved_at: number }

type Kept = {
  since: number | null
  counter: number
  queue: Operation[]
  orders: Record<string, Local>
  /** Clé donnée hors ligne → identifiant du serveur. */
  aliases: Record<string, string>
  /** Commandes ouvertes depuis cet appareil, côté serveur. */
  opened: string[]
}
type Prepared = { shared: Shared | null; people: Record<string, Person> }

export type Mode = 'online' | 'offline' | 'syncing'
type State = Kept & Prepared & {
  place: string | null
  mode: Mode
  /** Le dernier envoi a été refusé en entier : session expirée, terminal inconnu… */
  problem: unknown
  /** Opérations que le serveur a mises en attente d'un responsable au dernier envoi. */
  blocked: number
}

const EMPTY: Kept = { since: null, counter: 0, queue: [], orders: {}, aliases: {}, opened: [] }
const DAY = 24 * 3600_000
const MAX_ALIASES = 100
const root = (place: string, part: string) => `nodinno.offline.${place}.${part}`

function read<T>(name: string, fallback: T): T {
  try {
    return { ...fallback, ...JSON.parse(localStorage.getItem(name) ?? '{}') } as T
  } catch {
    return fallback
  }
}

export const useOffline = create<State>(() => ({ ...EMPTY, shared: null, people: {}, place: null, mode: 'online', problem: null, blocked: 0 }))
const get = useOffline.getState

/** Un terminal sert un seul établissement ; en changer recharge ce qui a été gardé là. */
export function enterPlace(organisationId: string, establishmentId: string) {
  const place = `${organisationId}.${establishmentId}`
  if (get().place === place) return
  const kept = read(root(place, 'file'), EMPTY)
  useOffline.setState({
    ...kept, ...read<Prepared>(root(place, 'carte'), { shared: null, people: {} }), place, problem: null,
    // Rechargé en pleine coupure, ou fermé avant d'avoir tout envoyé : la file reste à vider.
    mode: kept.since || kept.queue.length ? 'offline' : 'online',
  })
}

// Un autre onglet du même appareil a changé la file.
globalThis.addEventListener?.('storage', (event) => {
  const { place } = get()
  if (place && event.key === root(place, 'file')) useOffline.setState(read(root(place, 'file'), EMPTY))
})

/** Écrit d'abord sur l'appareil : une page fermée aussitôt après ne perd rien. */
export function keep(change: Partial<Kept>) {
  const state = get()
  if (!state.place) return
  const { since, counter, queue, orders, aliases, opened } = { ...state, ...change }
  localStorage.setItem(root(state.place, 'file'), JSON.stringify({ since, counter, queue, orders, aliases, opened }))
  useOffline.setState(change)
}

export const keepOrder = (id: string, local: Local) => keep({ orders: { ...get().orders, [id]: local } })

/** Serveur identifié, sinon le compte connecté. */
export const who = () => useServer.getState().server?.id ?? 'compte'
export const person = (): Person | undefined => {
  const found = get().people[who()]
  return found && Date.now() - found.saved_at < DAY ? found : undefined
}

export function prepare({ person_id, person_name, cash, ...shared }: Bootstrap) {
  const { place, people } = get()
  if (!place) return
  const now = Date.now()
  const known = Object.fromEntries(Object.entries(people).filter(([, row]) => now - row.saved_at < DAY))
  const next = {
    shared: { ...shared, service: shared.service as Service, saved_at: now },
    people: { ...known, [who()]: { person_id, name: person_name, cash, saved_at: now } },
  }
  localStorage.setItem(root(place, 'carte'), JSON.stringify(next))
  useOffline.setState(next)
}

/** Réponses utiles au démarrage sans réseau, gardées telles quelles, un jour au plus. */
const memo = (place: string, path: string) => root(place, `memo.${path}`)
export const remember = (place: string, path: string, data: unknown) => localStorage.setItem(memo(place, path), JSON.stringify({ at: Date.now(), data }))
export function recall(place: string, path: string): unknown {
  const { at, data } = JSON.parse(localStorage.getItem(memo(place, path)) ?? '{"at":0}') as { at: number; data?: unknown }
  return Date.now() - at < DAY ? data : undefined
}
/** Session fermée : l'appareil ne se rouvre plus sans réseau. Ce qui reste à envoyer, lui, reste. */
export function signOut() {
  for (const name of Object.keys(localStorage)) if (/^nodinno\.offline\..*\.memo\.me(\/context)?$/.test(name)) localStorage.removeItem(name)
}

/** Prêt à travailler sans réseau : la carte est là, et moins d'un jour a passé. */
export const ready = () => {
  const { shared, since } = get()
  return !!shared && (since ?? Date.now()) - shared.saved_at < DAY
}

/** Fin de la durée permise : ensuite, l'appareil ne fait plus qu'envoyer (RG-HLI-03). */
export const deadline = () => {
  const { since, shared } = get()
  return since && shared ? since + shared.max_hours * 3600_000 : null
}

/** Terminal révoqué : rien ne reste sur l'appareil (14.5). */
export function erase() {
  const { place } = get()
  if (!place) return
  for (const name of Object.keys(localStorage)) {
    if (name.startsWith(`nodinno.offline.${place}.`) || name.startsWith('nodinno.order.')) localStorage.removeItem(name)
  }
  sessionStorage.removeItem(root(place, 'pin'))
  useOffline.setState({ ...EMPTY, shared: null, people: {}, mode: 'online', problem: null })
}

/** Identifiants reçus du serveur : la commande change de nom, pas de contenu. */
export function rename(results: Result[]) {
  const aliases = { ...get().aliases }
  for (const row of results) if (row.order_id && row.order_id !== row.order_ref) aliases[row.order_ref] = row.order_id
  return Object.fromEntries(Object.entries(aliases).slice(-MAX_ALIASES))
}

export const pinSlot = () => root(get().place ?? '', 'pin')
