import { create } from 'zustand'
import { extendRequests, request } from '@/api/client'
import type { components } from '@/api/schema'
import { useHereQuery, useOrganisation } from '@/features/admin/api'
import { slot } from './terminal'

export type ServerSession = components['schemas']['ServerSession']
export type Servers = components['schemas']['TerminalServers']

/**
 * Serveur identifié par son code PIN (8.5). En mémoire seulement : recharger la page verrouille.
 * `last` retient qui était là, pour ne pas ouvrir sa commande à un autre.
 */
export const useServer = create<{
  server: ServerSession | null
  last: string | null
  enter: (server: ServerSession) => void
  leave: () => void
}>((set) => ({
  server: null,
  last: null,
  enter: (server) => set({ server, last: server.id }),
  leave: () => set({ server: null }),
}))

/** Noms proposés sur ce terminal ; aucun si l'appareil n'est pas déclaré. */
export const useServers = () => useHereQuery<Servers>('pos/terminals/current/servers')

/**
 * Écrans de salle ouverts. Le jeton du serveur n'accompagne qu'eux : ailleurs (préparation, carte),
 * c'est le compte connecté qui agit.
 */
let floorScreens = 0
export const openFloorScreen = () => { floorScreens += 1 }
/** Passer du plan à une commande ne verrouille pas, sortir de la salle si. */
export const closeFloorScreen = (left: () => void) => {
  floorScreens -= 1
  setTimeout(() => { if (!floorScreens) left() })
}

export const GONE = ['SERVEUR_VERROUILLE', 'TERMINAL_REVOQUE', 'TERMINAL_INCONNU']

/** Le serveur identifié agit dans la salle, et quand un membre utilise ses points sur l'addition. */
for (const prefix of ['pos/', 'crm/loyalty/holds']) extendRequests({
  prefix,
  headers: (organisationId, establishmentId) => {
    const key = localStorage.getItem(slot(organisationId, establishmentId))
    if (!key) return {}
    const server = useServer.getState().server
    return { 'X-Terminal-Key': key, ...(server && floorScreens ? { 'X-Server-Token': server.token } : {}) }
  },
  refused: (code) => { if (GONE.includes(code)) useServer.getState().leave() },
})

/** Le terminal attend le prochain serveur. Hors ligne, le jeton expirera de lui-même. */
export function lockTerminal(organisationId: string, establishmentId: string | null) {
  if (!useServer.getState().server) return
  useServer.getState().leave()
  request('pos/terminals/current/lock', { method: 'POST', organisationId, establishmentId }).catch(() => undefined)
}

/** Droit de la personne qui agit : le serveur identifié, sinon le compte connecté. */
export function useAllowed() {
  const { canHere } = useOrganisation()
  const server = useServer((state) => state.server)
  return (permission: string) => (server ? server.permissions.includes(permission) : canHere(permission))
}
