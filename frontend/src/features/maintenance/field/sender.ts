import { ApiError, request, send } from '@/api/client'
import { upload } from '@/features/socle/billing'
import i18n from '@/i18n'
import type { Order } from '../model'
import { shrink } from '../shrink'
import { dropPhoto, keepPhoto, keptPhoto } from './photos'
import { change, isHere, keepCopy, replaceOrder, stuck, useWork, type Gesture, type Where, type Work } from './store'

const PATIENCE = 15_000
const PHOTO_PATIENCE = 90_000
const get = useWork.getState

type Fate = 'cut' | 'halt' | 'refused'
/** Pas de réponse : on réessaiera. Session ou droits : la personne agit. Sinon, ce geste est refusé. */
function fateOf(error: unknown): Fate {
  if (!(error instanceof ApiError) || [429, 502, 503, 504].includes(error.status)) return 'cut'
  if (error.status === 401 || (error.status === 403 && error.code !== 'PERMISSION_REFUSEE')) return 'halt'
  return 'refused'
}

let applied = 0

async function sendOne({ organisationId, establishmentId }: Where, gesture: Gesture): Promise<Order> {
  const path = `maintenance/work-orders/${gesture.order_id}`
  const sent_at = new Date().toISOString()
  if (gesture.kind !== 'photo') {
    const { id, order_id: _, refused: __, ...content } = gesture
    return send<Order>(`${path}/gestures`, { method: 'POST', organisationId, establishmentId, body: { ...content, gesture_id: id, sent_at } }, AbortSignal.timeout(PATIENCE))
  }
  const photo = await keptPhoto(gesture.id)
  if (!photo) throw new ApiError(409, 'PHOTO_PERDUE', i18n.t('maintenance.field.photoLost'))
  const form = new FormData()
  form.append('file', photo, photo.type === 'image/png' ? 'photo.png' : 'photo.jpg')
  for (const [name, value] of Object.entries({ moment: gesture.moment, gesture_id: gesture.id, at: gesture.at, sent_at })) form.append(name, value)
  return upload<Order>(`${path}/photos`, { organisationId, establishmentId }, form, AbortSignal.timeout(PHOTO_PATIENCE))
}

const next = () => {
  const blocked = stuck(get().gestures)
  return get().gestures.find((g) => !blocked.has(g.order_id))
}

let sending = false
/** Vide la file dans l'ordre des gestes. Vrai si le serveur en a reçu au moins un. */
export async function flush(where: Where): Promise<boolean> {
  if (sending || !isHere(where) || !next()) return false
  sending = true
  const before = applied
  try {
    // Un autre compte a pu se connecter dans un autre onglet : ses gestes ne sont pas les nôtres.
    const { id } = await send<{ id: string }>('me', {}, AbortSignal.timeout(PATIENCE))
    if (id !== where.userId) return false
    for (let gesture = next(); gesture && isHere(where); gesture = next()) {
      const { id: done, kind } = gesture
      try {
        const order = await sendOne(where, gesture)
        applied += 1
        if (!isHere(where)) break
        // D'abord la réponse, ensuite le geste : l'écran ne revient jamais en arrière.
        replaceOrder(order)
        change((all) => all.filter((g) => g.id !== done))
        if (kind === 'photo') void dropPhoto(done).catch(() => undefined)
      } catch (error) {
        if (fateOf(error) !== 'refused') throw error
        const refused = error instanceof Error && error.message ? error.message : i18n.t('errors.unknown')
        change((all) => all.map((g) => (g.id === done ? { ...g, refused } : g)))
      }
    }
    useWork.setState({ cut: false, problem: null })
  } catch (error) {
    if (isHere(where)) useWork.setState(fateOf(error) === 'cut' ? { cut: true, problem: null } : { cut: false, problem: error })
  } finally {
    sending = false
  }
  return applied > before
}

type Move = Gesture extends infer G ? (G extends Gesture ? Omit<G, 'id' | 'at' | 'refused'> : never) : never
/** Garde le geste sur l'appareil. L'envoi suit, tout de suite ou au retour du réseau. */
export function act(move: Move) {
  change((all) => [...all, { ...move, id: crypto.randomUUID(), at: new Date().toISOString() } as Gesture])
}
export async function takePhoto(order_id: string, moment: 'avant' | 'apres', file: File) {
  const id = crypto.randomUUID()
  const at = new Date().toISOString()
  await keepPhoto(id, await shrink(file))
  change((all) => [...all, { id, at, order_id, kind: 'photo', moment }])
}

export const retry = (order: string) => change((all) => all.map(({ refused, ...g }) => ({ ...g, ...(g.order_id !== order && refused ? { refused } : {}) }) as Gesture))
/** Renonce à ce que le serveur a refusé, et à ce qui suivait sur le même ordre. */
export function abandon(order: string) {
  for (const g of get().gestures) if (g.order_id === order && g.kind === 'photo') void dropPhoto(g.id).catch(() => undefined)
  change((all) => all.filter((g) => g.order_id !== order))
}

/** Relit ses ordres et les garde. Une lecture partie avant un envoi ne dit plus vrai : on relit. */
export async function refresh({ organisationId, establishmentId, userId }: Where): Promise<Work> {
  const read = () => request<Work>('maintenance/my-work-orders', { organisationId, establishmentId })
  let start = applied
  let work = await read()
  while (applied !== start) {
    start = applied
    work = await read()
  }
  if (isHere({ organisationId, establishmentId, userId })) {
    keepCopy(work)
    useWork.setState({ cut: false })
  }
  return work
}
