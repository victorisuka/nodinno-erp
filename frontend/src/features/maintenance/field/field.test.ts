// @vitest-environment jsdom
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import type { Order } from '../model'
import { abandon, act, flush, refresh, retry, takePhoto } from './sender'
import { enter, forgetCopies, groupOf, played, useWork } from './store'

// jsdom n'a pas d'IndexedDB : une table en mémoire la remplace.
const { shelf } = vi.hoisted(() => ({ shelf: new Map<string, Blob>() }))
vi.mock('./photos', () => ({
  keepPhoto: async (id: string, file: Blob) => void shelf.set(id, file),
  keptPhoto: async (id: string) => shelf.get(id) ?? null,
  dropPhoto: async (id: string) => void shelf.delete(id),
}))

const where = { organisationId: 'a', establishmentId: 'e1', userId: 'u1' }
const base = {
  id: 'o1', title: 'Fuite', status: 'planifie', priority: 'normale', planned_on: '2026-03-10', resume_on: null, started_at: null, working: false, minutes: 0, late: true,
  tasks: [{ id: 't1', label: 'Eau', state: 'a_faire' }], times: [], photos: [], requests: [],
} as unknown as Order
const get = useWork.getState
const shown = () => played(get().copy!.orders[0], get().gestures, 'u1')

type Answer = [number, unknown] | 'cut'
let answers: Record<string, Answer | (() => Answer)>
let calls: { route: string; body: unknown }[]
const sent = () => calls.filter((c) => /gestures|photos/.test(c.route))

beforeEach(() => {
  document.cookie = 'csrftoken=x'
  localStorage.clear()
  shelf.clear()
  calls = []
  answers = {
    'GET me': [200, { id: 'u1' }],
    'GET maintenance/my-work-orders': [200, { today: '2026-03-10', orders: [base] }],
    'POST maintenance/work-orders/o1/gestures': [200, { ...base, status: 'en_cours', working: true }],
    'POST maintenance/work-orders/o1/photos': [201, base],
  }
  vi.stubGlobal('fetch', vi.fn(async (url: string, init?: RequestInit) => {
    const route = `${init?.method ?? 'GET'} ${url.replace('/api/v1/', '')}`
    calls.push({ route, body: typeof init?.body === 'string' ? JSON.parse(init.body) : init?.body })
    const found = answers[route]
    const answer = typeof found === 'function' ? found() : found
    if (!answer || answer === 'cut') throw new TypeError('Failed to fetch')
    return Response.json(answer[1], { status: answer[0] })
  }))
  forgetCopies()
  enter(where)
})
afterEach(() => vi.unstubAllGlobals())

test('sans réseau, le travail avance sur le téléphone et part dans l’ordre au retour', async () => {
  await refresh(where)
  answers['GET me'] = 'cut'
  act({ order_id: 'o1', kind: 'commencer' })
  act({ order_id: 'o1', kind: 'point', task_id: 't1', state: 'faite' })
  await takePhoto('o1', 'apres', new File(['x'], 'p.jpg', { type: 'image/jpeg' }))
  act({ order_id: 'o1', kind: 'terminer', finish: { cause: '', solution: 'Joint' } })
  expect(await flush(where)).toBe(false)
  expect(get().cut).toBe(true)
  expect(shown()).toMatchObject({ status: 'termine', working: false, solution: 'Joint', tasks: [{ state: 'faite' }] })

  // L'application est fermée puis rouverte : rien n'est perdu.
  useWork.setState({ place: '', gestures: [], copy: null })
  enter(where)
  expect(get().gestures.length).toBe(4)
  const ids = get().gestures.map((g) => g.id)

  answers['GET me'] = [200, { id: 'u1' }]
  expect(await flush(where)).toBe(true)
  expect(sent().map((c) => (c.body instanceof FormData ? 'photo' : (c.body as { kind: string }).kind))).toEqual(['commencer', 'point', 'photo', 'terminer'])
  expect(sent().map((c) => (c.body instanceof FormData ? c.body.get('gesture_id') : (c.body as { gesture_id: string }).gesture_id))).toEqual(ids)
  expect(get().gestures).toEqual([])
  expect(shelf.size).toBe(0)
  expect(get().cut).toBe(false)
})

test('une réponse perdue fait renvoyer le même geste, avec le même identifiant', async () => {
  answers['POST maintenance/work-orders/o1/gestures'] = 'cut'
  act({ order_id: 'o1', kind: 'commencer' })
  await flush(where)
  answers['POST maintenance/work-orders/o1/gestures'] = [200, base]
  await flush(where)
  const [first, second] = sent().map((c) => c.body as { gesture_id: string; at: string })
  expect(second.gesture_id).toBe(first.gesture_id)
  expect(second.at).toBe(first.at)
  expect(get().gestures).toEqual([])
})

test('un refus garde la saisie, arrête cet ordre et laisse passer les autres', async () => {
  await refresh(where)
  answers['POST maintenance/work-orders/o1/gestures'] = [409, { code: 'ORDRE_FERME', message: 'Cet ordre est clos.' }]
  answers['POST maintenance/work-orders/o2/gestures'] = [200, { ...base, id: 'o2' }]
  act({ order_id: 'o1', kind: 'commencer' })
  act({ order_id: 'o1', kind: 'terminer', finish: { solution: 'Joint' } })
  act({ order_id: 'o2', kind: 'commencer' })
  expect(await flush(where)).toBe(true)
  expect(get().gestures.map((g) => [g.kind, g.refused])).toEqual([['commencer', 'Cet ordre est clos.'], ['terminer', undefined]])
  // L'écran montre l'ordre du serveur, pas un travail qu'il n'a pas.
  expect(shown().status).toBe('planifie')
  const before = calls.length
  await flush(where)
  expect(calls.length).toBe(before)

  answers['POST maintenance/work-orders/o1/gestures'] = [200, base]
  retry('o1')
  await flush(where)
  expect(get().gestures).toEqual([])
  answers['POST maintenance/work-orders/o1/gestures'] = [500, {}]
  act({ order_id: 'o1', kind: 'commencer' })
  await flush(where)
  expect(get().gestures[0].refused).toBeTruthy()
  abandon('o1')
  expect(get().gestures).toEqual([])
})

test('une session expirée ou un autre compte n’envoie ni ne perd rien', async () => {
  act({ order_id: 'o1', kind: 'commencer' })
  answers['GET me'] = [403, { code: 'NON_AUTHENTIFIE', message: 'Connectez-vous.' }]
  await flush(where)
  expect(get().problem).toMatchObject({ code: 'NON_AUTHENTIFIE' })
  answers['GET me'] = [200, { id: 'u2' }]
  await flush(where)
  expect(sent()).toEqual([])
  expect(get().gestures.length).toBe(1)
  // Déconnecté, les ordres quittent l'appareil ; les gestes attendent la même personne.
  await refresh(where)
  forgetCopies()
  enter({ ...where, userId: 'u2' })
  expect(get()).toMatchObject({ gestures: [], copy: null })
  enter(where)
  expect(get().copy).toBeNull()
  expect(get().gestures.length).toBe(1)
})

test('une photo effacée du téléphone se dit, sans bloquer pour toujours', async () => {
  await takePhoto('o1', 'avant', new File(['x'], 'p.png', { type: 'image/png' }))
  shelf.clear()
  await flush(where)
  expect(get().gestures[0].refused).toContain('reprenez-la')
})

test('une lecture dépassée par un envoi est refaite', async () => {
  let reads = 0
  act({ order_id: 'o1', kind: 'commencer' })
  answers['GET maintenance/my-work-orders'] = () => {
    reads += 1
    return [200, { today: '2026-03-10', orders: [reads === 1 ? base : { ...base, status: 'en_cours' }] }]
  }
  const reading = refresh(where)
  const flushing = flush(where)
  await Promise.all([reading, flushing])
  await refresh(where)
  expect(shown().status).toBe('en_cours')
})

test('le temps passé compte ce que le téléphone sait', () => {
  const gesture = (kind: 'commencer' | 'suspendre', at: string) => ({ id: at, order_id: 'o1', kind, at, ...(kind === 'suspendre' ? { pause: { reason: 'pause' as const } } : {}) })
  const done = played(base, [gesture('commencer', '2026-03-10T08:00:00Z'), gesture('suspendre', '2026-03-10T08:45:00Z'), gesture('commencer', '2026-03-10T09:00:00Z')], 'u1')
  expect(done).toMatchObject({ minutes: 45, working: true, status: 'en_cours', started_at: '2026-03-10T08:00:00Z' })
  expect(done.times.length).toBe(2)
})

test('chaque ordre a sa place dans la journée', () => {
  const of = (more: object) => groupOf({ ...base, ...more } as Order, '2026-03-10')
  expect(of({})).toBe('today')
  expect(of({ planned_on: '2026-03-12' })).toBe('later')
  expect(of({ planned_on: '2026-03-12', priority: 'urgente' })).toBe('today')
  expect(of({ status: 'en_attente', resume_on: null })).toBe('today')
  expect(of({ status: 'en_attente', resume_on: '2026-03-15' })).toBe('waiting')
  expect(of({ status: 'cloture' })).toBe('done')
})
