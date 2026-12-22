import { useQuery } from '@tanstack/react-query'
import { request } from '@/api/client'
import type { components } from '@/api/schema'
import { useOrganisation } from '@/features/admin/api'

/** Les notifications ont leur propre clé de cache : l'événement temps réel la recharge. */
export function useNotifications() {
  const { organisationId } = useOrganisation()
  return useQuery({
    queryKey: ['org', organisationId, 'notifications'],
    queryFn: () => request<components['schemas']['NotificationPage']>('me/notifications', { organisationId }),
  })
}
