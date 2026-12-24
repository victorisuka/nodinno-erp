import { create } from 'zustand'
import type { components } from '@/api/schema'
import type { Order } from '../model'

type Input = components['schemas']['WorkGestureInput']
/** Geste fait sur ce téléphone, gardé jusqu'à ce que le serveur l'ait reçu. */
export type Gesture = {
  id: string
  order_id: string
  /** Heure de l'appareil : le serveur corrige l'écart entre les deux horloges. */
  at: string
  /** Raison du serveur : les gestes suivants du même ordre attendent avec lui. */
  refused?: string
} & (Pick<Input, 'kind' | 'pause' | 'finish' | 'task_id' | 'state'> | { kind: 'photo'; moment: 'avant' | 'apres' })

export type Work = components['schemas']['MyWork']
export type Copy = Work & { saved_at: string }
export type Where = { organisationId: string; establishmentId: string; userId: string }
type Kept = { gestures: Gesture[]; copy: Copy | null }
type State = Kept & {
  place: string
  /** Le serveur ne répond pas. */
  cut: boolean
  /** Envoi arrêté par la session ou les droits : la personne doit agir. */
  problem: unknown
}

const ROOT = 'nodinno.work.'
const QUEUE = '.gestes'
const COPY = '.copie'
const at = ({ organisationId, establishmentId, userId }: Where) => `${organisationId}.${establishmentId}.${userId}`

function read<T>(name: string, fallback: T): T {
  try {
    return JSON.parse(localStorage.getItem(name) ?? 'null') ?? fallback
  } catch {
    return fallback
  }
}
const load = (place: string): Kept => ({ gestures: read(ROOT + place + QUEUE, []), copy: read(ROOT + place + COPY, null) })

export const useWork = create<State>(() => ({ gestures: [], copy: null, place: '', cut: false, problem: null }))
const get = useWork.getState

/** Ce qui est gardé appartient à une personne, dans un établissement. */
export function enter(where: Where) {
  const place = at(where)
  if (get().place !== place) useWork.setState({ ...load(place), place, cut: false, problem: null })
}
export const isHere = (where: Where) => get().place === at(where)

/** Écrit d'abord sur l'appareil, à partir de ce qu'il garde : un autre onglet a pu y ajouter. */
export function change(act: (gestures: Gesture[]) => Gesture[]) {
  const { place } = get()
  if (!place) return
  const gestures = act(load(place).gestures)
  localStorage.setItem(ROOT + place + QUEUE, JSON.stringify(gestures))
  useWork.setState({ gestures })
}

export function keepCopy(work: Work) {
  const { place } = get()
  if (!place) return
  const copy = { ...work, saved_at: new Date().toISOString() }
  // Une copie trop lourde ne se garde pas, mais l'écran en ligne n'en souffre pas.
  try { localStorage.setItem(ROOT + place + COPY, JSON.stringify(copy)) } catch { localStorage.removeItem(ROOT + place + COPY) }
  useWork.setState({ copy })
}
export function replaceOrder(order: Order) {
  const { copy } = get()
  if (copy) keepCopy({ today: copy.today, orders: copy.orders.map((o) => (o.id === order.id ? order : o)) })
}

/** Session fermée : les ordres quittent l'appareil. Ce qui reste à envoyer, lui, reste. */
export function forgetCopies() {
  for (const name of Object.keys(localStorage)) if (name.startsWith(ROOT) && name.endsWith(COPY)) localStorage.removeItem(name)
  useWork.setState({ gestures: [], copy: null, place: '', cut: false, problem: null })
}

globalThis.addEventListener?.('storage', (event) => {
  const { place } = get()
  if (place && event.key?.startsWith(ROOT + place)) useWork.setState(load(place))
})

/** Un geste refusé bloque son ordre, pas les autres. */
export const stuck = (gestures: Gesture[]) => new Set(gestures.filter((g) => g.refused).map((g) => g.order_id))

const minutes = (from: string, to: string) => Math.max(0, Math.round((Date.parse(to) - Date.parse(from)) / 60_000))

/** L'ordre tel que la personne l'a laissé : la copie du serveur, plus ses gestes en attente. */
export function played(order: Order, gestures: Gesture[], userId: string): Order {
  const own = gestures.filter((g) => g.order_id === order.id)
  if (own.some((g) => g.refused)) return order
  return own.reduce((row, gesture) => {
    const running = row.times.find((x) => x.user_id === userId && !x.ended_at)
    const stopped = {
      working: false,
      minutes: row.minutes + (running ? minutes(running.started_at, gesture.at) : 0),
      times: row.times.map((x) => (x.ended_at ? x : { ...x, ended_at: gesture.at })),
    }
    switch (gesture.kind) {
      case 'commencer':
        return {
          ...row, status: 'en_cours', working: true, started_at: row.started_at ?? gesture.at, wait_reason: '', wait_note: '', resume_on: null, late: false,
          times: running ? row.times : [...row.times, { id: gesture.id, user_id: userId, name: '', started_at: gesture.at, ended_at: null, entered_later: false, offline: true, note: '' }],
        }
      case 'suspendre':
        return { ...row, ...stopped, status: 'en_attente', wait_reason: gesture.pause?.reason ?? 'pause', wait_note: gesture.pause?.note ?? '', resume_on: gesture.pause?.resume_on ?? null }
      case 'point':
        return { ...row, tasks: row.tasks.map((x) => (x.id === gesture.task_id ? { ...x, state: gesture.state ?? x.state } : x)) }
      case 'terminer':
        return { ...row, ...stopped, status: 'termine', finished_at: gesture.at, cause: gesture.finish?.cause ?? '', solution: gesture.finish?.solution ?? '' }
      default:
        return row
    }
  }, order)
}

export type Group = 'running' | 'today' | 'waiting' | 'later' | 'done'
export const GROUPS: Group[] = ['running', 'today', 'waiting', 'later', 'done']
export function groupOf(order: Order, today: string): Group {
  if (order.status === 'termine' || order.status === 'cloture') return 'done'
  if (order.status === 'en_cours') return 'running'
  // Une simple pause, ou une reprise prévue aujourd'hui : le travail attend la personne.
  if (order.status === 'en_attente') return order.resume_on && order.resume_on > today ? 'waiting' : 'today'
  return order.planned_on && order.planned_on > today && order.priority !== 'urgente' ? 'later' : 'today'
}
