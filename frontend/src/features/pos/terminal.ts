import { useQuery } from '@tanstack/react-query'
import { request } from '@/api/client'
import { useOrganisation } from '@/features/admin/api'
import type { Terminal } from './model'

export const slot = (organisationId: string, establishmentId: string | null) => `nodinno.terminal.${organisationId}.${establishmentId}`

/**
 * Clé de l'appareil : gardée ici seulement, le serveur n'en a que l'empreinte (14.5).
 * Seule, elle n'ouvre rien : une personne connectée reste nécessaire.
 */
export function useDevice() {
  const { organisationId, establishmentId } = useOrganisation()
  const name = slot(organisationId, establishmentId)
  return {
    key: () => localStorage.getItem(name),
    keep: (key: string) => localStorage.setItem(name, key),
    forget: () => localStorage.removeItem(name),
  }
}

/** Terminal que représente cet appareil ; null s'il n'est pas déclaré dans l'établissement. */
export function useCurrentTerminal() {
  const { organisationId, establishmentId } = useOrganisation()
  const device = useDevice()
  return useQuery({
    queryKey: ['org', organisationId, 'here', establishmentId, 'pos/terminals/current'],
    queryFn: () => {
      const key = device.key()
      if (!key) return null
      return request<Terminal>('pos/terminals/current', { organisationId, establishmentId, extraHeaders: { 'X-Terminal-Key': key } })
    },
    enabled: !!establishmentId,
    retry: false,
  })
}
