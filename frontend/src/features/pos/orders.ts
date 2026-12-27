import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useCallback, useEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { ApiError, request } from '@/api/client'
import type { components } from '@/api/schema'
import { useOrganisation } from '@/features/admin/api'
import type { PlanTable } from './plan'
import { useServer } from './server'

export type Order = Required<components['schemas']['PosOrder']>
export type Line = components['schemas']['PosOrderLine']
export type SaleMenu = components['schemas']['SaleMenu']
export type Service = Omit<components['schemas']['Service'], 'areas'> & { areas: { id: string; name: string; tables: PlanTable[] }[] }
export type OpenOrder = components['schemas']['OpenOrder']
export type Course = Line['course'] & string
export const COURSES: Course[] = ['entree', 'plat', 'dessert']

export type Details = { quantity: number; option_ids?: string[]; guest: number | null; course: string; note: string; allergy: string }
export type MenuChoice = { step_id: string; item_id: string; option_ids: string[]; note: string; allergy: string }
/** Saisie faite sur l'appareil, pas encore confirmée par le serveur ; `choices` : un menu composé. */
export type Tap = Details & { choices?: MenuChoice[];  operation_id: string; item_id: string; name: string; unit_price?: string }

/** Les saisies d'un serveur identifié par PIN ne partent jamais au nom d'un autre. */
const slot = (orderId: string) => {
  const server = useServer.getState().server
  return `nodinno.order.${orderId}${server ? `.${server.id}` : ''}`
}

export function waiting(orderId: string): Tap[] {
  try {
    return JSON.parse(localStorage.getItem(slot(orderId)) ?? '[]') as Tap[]
  } catch {
    return []
  }
}

function keep(orderId: string, taps: Tap[]) {
  if (taps.length) localStorage.setItem(slot(orderId), JSON.stringify(taps))
  else localStorage.removeItem(slot(orderId))
}

const RETRY = 5000
/** Le direct prévient aussitôt ; s'il tombe (Wi-Fi de salle), l'écran se relit quand même. */
export const REFRESH = 20_000
/** Le serveur a répondu non : renvoyer la même saisie ne changerait rien. */
const isRefusal = (error: unknown) => error instanceof ApiError
  && [400, 403, 404, 409].includes(error.status) && error.code !== 'SERVEUR_VERROUILLE'

/** Commande en cache : une réponse arrivée en retard ne remplace pas une version plus récente. */
export function useKeepOrder() {
  const { organisationId, establishmentId } = useOrganisation()
  const queryClient = useQueryClient()
  return useCallback((order: Order) => {
    const here = ['org', organisationId, 'here', establishmentId]
    queryClient.setQueryData<Order>([...here, `pos/orders/${order.id}`], (old) => (old && old.version > order.version ? old : order))
    // Chaque ligne change ce qui reste au compte et au forfait de l'événement servi.
    if (order.event_id) void queryClient.invalidateQueries({ queryKey: [...here, `pos/orders/${order.id}/event`] })
  }, [queryClient, organisationId, establishmentId])
}

/**
 * File des saisies d'une commande. Chaque geste est d'abord gardé sur l'appareil, puis envoyé dans
 * l'ordre avec son identifiant : une coupure ou un rechargement ne perd rien, un renvoi ne compte
 * pas deux fois (4.4).
 */
export function useTaps(orderId: string) {
  const { organisationId, establishmentId } = useOrganisation()
  const keepOrder = useKeepOrder()
  const [taps, setTaps] = useState(() => waiting(orderId))
  const [error, setError] = useState<unknown>(null)
  const [offline, setOffline] = useState(false)
  const busy = useRef(false)

  const flush = useCallback(async () => {
    if (busy.current) return
    busy.current = true
    const author = useServer.getState().server?.id
    try {
      for (let [tap] = waiting(orderId); tap; [tap] = waiting(orderId)) {
        const { name: _, ...body } = tap
        try {
          keepOrder(await request<Order>(`pos/orders/${orderId}/${tap.choices ? 'menus' : 'lines'}`, { method: 'POST', body, organisationId, establishmentId }))
          if (useServer.getState().server?.id !== author) return
          setOffline(false)
        } catch (failure) {
          if (useServer.getState().server?.id !== author) return
          if (!isRefusal(failure)) {
            setOffline(true)
            return
          }
          setOffline(false)
          setError(failure)
        }
        const left = waiting(orderId).filter((t) => t.operation_id !== tap.operation_id)
        keep(orderId, left)
        setTaps(left)
      }
    } finally {
      busy.current = false
    }
  }, [orderId, organisationId, establishmentId, keepOrder])

  useEffect(() => {
    const timer = setTimeout(() => void flush())
    return () => clearTimeout(timer)
  }, [flush])
  useEffect(() => {
    if (!offline) return
    const timer = setInterval(() => void flush(), RETRY)
    return () => clearInterval(timer)
  }, [offline, flush])

  const add = (tap: Omit<Tap, 'operation_id'>) => {
    const next = [...waiting(orderId), { ...tap, operation_id: crypto.randomUUID() }]
    keep(orderId, next)
    setTaps(next)
    setError(null)
    void flush()
  }
  return { taps, add, error, offline }
}

/** Correction d'une commande : si un autre terminal l'a changée, l'écran montre sa version à jour. */
export function useOrderAction<V>(
  call: (values: V) => { path: string; method?: string; body?: unknown }, onDone?: (order: Order) => void,
) {
  const { organisationId, establishmentId } = useOrganisation()
  const queryClient = useQueryClient()
  const keepOrder = useKeepOrder()
  return useMutation({
    mutationFn: (values: V) => {
      const { path, method = 'POST', body } = call(values)
      return request<Order>(path, { method, body, organisationId, establishmentId })
    },
    onSuccess: (order) => { keepOrder(order); onDone?.(order) },
    onError: () => void queryClient.invalidateQueries({ queryKey: ['org', organisationId, 'here', establishmentId] }),
  })
}

/** Dernier point de vente choisi sur cet appareil. */
export function useOutletChoice() {
  const { organisationId, establishmentId } = useOrganisation()
  const name = `nodinno.outlet.${organisationId}.${establishmentId}`
  const [chosen, setChosen] = useState(() => localStorage.getItem(name))
  return [chosen, (id: string) => { localStorage.setItem(name, id); setChosen(id) }] as const
}

/** Heure courante, rafraîchie chaque minute : temps écoulé sur les tables. */
export function useMinute() {
  const [now, setNow] = useState(() => Date.now())
  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now()), 30_000)
    return () => clearInterval(timer)
  }, [])
  return now
}

/** Ouverte sans réseau, une commande reçoit son numéro au retour. */
export const useNumber = () => {
  const { t } = useTranslation()
  return (number: number) => (number ? t('pos.order.number', { number }) : t('pos.offline.noNumber'))
}

export const minutesSince = (from: string, now: number) => Math.max(0, Math.floor((now - Date.parse(from)) / 60_000))
