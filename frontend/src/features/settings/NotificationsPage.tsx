import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { Icon } from '@/components/Icon'
import { Button } from '@/components/ui'
import { useOrgMutation } from '@/features/admin/api'
import { AdminPage } from '@/features/admin/shared'
import { showDates } from '@/lib/dates'
import { useNotifications } from './useNotifications'

export function NotificationsBell() {
  const { t } = useTranslation()
  const unread = useNotifications().data?.unread ?? 0
  const label = t('notifications.link', { count: unread })
  return (
    <Link to="/notifications" aria-label={label} title={label}
      className="relative inline-flex size-10 shrink-0 items-center justify-center rounded text-neutral-600 hover:bg-neutral-100 hover:text-neutral-900">
      <Icon name="bell" />
      {unread > 0 && (
        <span aria-hidden="true" className="absolute right-0.5 top-0.5 min-w-4.5 rounded-full bg-brand-700 px-1 text-center text-[0.6875rem] font-semibold leading-4.5 text-white">
          {unread > 99 ? '99+' : unread}
        </span>
      )}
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
            {showDates(t(`notifications.kinds.${note.kind}`, note.params as Record<string, string>))}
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
