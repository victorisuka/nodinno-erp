import { useQueryClient } from '@tanstack/react-query'
import { useEffect } from 'react'
import { useNavigate } from 'react-router'

// Codes de fermeture du serveur (apps/core/realtime.py) : l'accès n'existe plus.
const ACCESS_LOST = [4403, 4404]

// Ce que chaque événement du point de vente, du stock ou des achats rend périmé.
const NARROW: Record<string, RegExp> = {
  'order.changed': /^pos\/(orders\/|outlets\/[^/]+\/service|preparation-tickets|scheduled-orders|table-reservations|sync\/)/,
  'menu.changed': /^pos\//,
  'stock.changed': /^(inventory\/|pos\/(recipes|setup))/,
  'laundry.changed': /^laundry\//,
  'hr.changed': /^hr\//,
  'crm.changed': /^crm\//,
  'purchasing.changed': /^purchasing\//,
  'accounting.changed': /^accounting\//,
  'approval.changed': /^(approval|purchasing\/)/,
}

/**
 * Une connexion par onglet : le serveur prévient quand les droits, les modules ou les
 * notifications changent, et l'écran recharge ce qui est concerné (spécifications 12.8).
 * Le message ne porte aucune donnée : c'est l'API, revérifiée, qui la fournit.
 */
export function useLiveEvents(organisationId: string | undefined) {
  const queryClient = useQueryClient()
  const navigate = useNavigate()

  useEffect(() => {
    if (!organisationId) return
    // Hors navigateur (tests), pas de connexion.
    if (typeof WebSocket === 'undefined') return
    let socket: WebSocket | null = null
    let retry: ReturnType<typeof setTimeout> | undefined
    let attempts = 0
    let stopped = false

    function open() {
      const scheme = window.location.protocol === 'https:' ? 'wss' : 'ws'
      const query = new URLSearchParams({ organisation: organisationId! })
      socket = new WebSocket(`${scheme}://${window.location.host}/ws/v1/events?${query}`)
      socket.onopen = () => {
        attempts = 0
      }
      socket.onmessage = (message) => {
        const event = JSON.parse(message.data) as { type: string }
        if (event.type === 'session.revoked') {
          // Session fermée à distance : /me échoue et l'écran revient à la connexion.
          void queryClient.invalidateQueries({ queryKey: ['me'] })
        } else if (event.type === 'notification.created') {
          void queryClient.invalidateQueries({ queryKey: ['org', organisationId, 'notifications'] })
        } else if (event.type in NARROW) {
          // Une saisie en salle ou au stock ne recharge pas tous les écrans de l'organisation.
          void queryClient.invalidateQueries({
            queryKey: ['org', organisationId],
            predicate: ({ queryKey }) => NARROW[event.type].test(String(queryKey[queryKey.length - 1])),
          })
        } else {
          // permissions.changed, module.state_changed : contexte, menus et écrans à jour.
          void queryClient.invalidateQueries({ queryKey: ['org', organisationId] })
        }
      }
      socket.onclose = (closing) => {
        if (stopped) return
        if (ACCESS_LOST.includes(closing.code)) {
          // Rien de l'organisation ne reste affiché, même en cache.
          queryClient.removeQueries({ queryKey: ['org', organisationId] })
          void queryClient.invalidateQueries({ queryKey: ['me'] })
          navigate('/', { replace: true })
          return
        }
        // Réseau coupé : on réessaie, de plus en plus lentement, jusqu'à 30 secondes.
        attempts += 1
        retry = setTimeout(open, Math.min(30_000, 1000 * 2 ** attempts))
      }
    }

    open()
    return () => {
      stopped = true
      clearTimeout(retry)
      socket?.close()
    }
  }, [organisationId, queryClient, navigate])
}
