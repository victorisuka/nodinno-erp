import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { request } from '@/api/client'
import type { components } from '@/api/schema'
import { ErrorMessage } from '@/components/ui'

type Session = components['schemas']['Session']

/** E08 : appareils connectés, déconnexion à distance. */
export function SessionsSection() {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const list = useQuery({ queryKey: ['me', 'sessions'], queryFn: () => request<Session[]>('me/sessions') })
  const close = useMutation({
    mutationFn: (id: string) => request(`me/sessions/${id}`, { method: 'DELETE' }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ['me'] }),
  })
  return (
    <div className="space-y-2">
      <ErrorMessage error={list.error ?? close.error} />
      <ul className="divide-y text-sm">
        {list.data?.map((session) => (
          <li key={session.id} className="flex items-center justify-between gap-2 py-2">
            <span>
              {session.user_agent || t('sessions.unknownDevice')}
              <span className="block text-neutral-600">
                {session.ip_address ?? '—'} · {t('sessions.lastSeen', { date: new Date(session.last_seen_at).toLocaleString() })}
              </span>
            </span>
            {session.current ? (
              <strong>{t('sessions.current')}</strong>
            ) : (
              <button type="button" className="underline" disabled={close.isPending}
                onClick={() => { if (window.confirm(t('sessions.confirm'))) close.mutate(session.id) }}>
                {t('sessions.close')}
              </button>
            )}
          </li>
        ))}
      </ul>
    </div>
  )
}
