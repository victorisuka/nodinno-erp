import { useQuery } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { request } from '@/api/client'
import type { components } from '@/api/schema'
import { Button } from '@/components/ui'
import { useOrganisation, useOrgMutation } from '@/features/admin/api'
import { AdminPage } from '@/features/admin/shared'

type Page = components['schemas']['NotificationPage']

/** Les notifications ont leur propre clé de cache : l'événement temps réel la recharge. */
function useNotifications() {
  const { organisationId } = useOrganisation()
  return useQuery({
    queryKey: ['org', organisationId, 'notifications'],
    queryFn: () => request<Page>('me/notifications', { organisationId }),
  })
}

export function NotificationsLink() {
  const { t } = useTranslation()
  const page = useNotifications()
  return (
    <Link to="/notifications" className="block underline">
      {t('notifications.link', { count: page.data?.unread ?? 0 })}
    </Link>
  )
}

/** E11 : liste, lu et non lu. */
export function NotificationsPage() {
  const { t } = useTranslation()
  const page = useNotifications()
  const read = useOrgMutation(() => ({ path: 'me/notifications/read', body: {} }))
  return (
    <AdminPage title={t('notifications.title')} loading={page.isPending} error={page.error}>
      {page.data?.results.length === 0 && <p>{t('notifications.none')}</p>}
      <ul className="divide-y">
        {page.data?.results.map((note) => (
          <li key={note.id} className={note.read_at ? 'py-2 text-neutral-600' : 'py-2 font-medium'}>
            {t(`notifications.kinds.${note.kind}`, note.params as Record<string, string>)}
            <span className="block text-sm font-normal text-neutral-600">
              {new Date(note.created_at).toLocaleString()}
            </span>
          </li>
        ))}
      </ul>
      {!!page.data?.unread && (
        <Button disabled={read.isPending} onClick={() => read.mutate(undefined)}>
          {t('notifications.markRead')}
        </Button>
      )}
    </AdminPage>
  )
}
