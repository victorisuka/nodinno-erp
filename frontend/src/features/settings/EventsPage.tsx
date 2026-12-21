import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import type { components } from '@/api/schema'
import { Button, Field } from '@/components/ui'
import { useOrgQuery } from '@/features/admin/api'
import { AdminPage } from '@/features/admin/shared'

type Event = components['schemas']['DomainEvent']
type Page = { count: number; next: string | null; results: Event[] }

/** Événements métier publiés (Socle, 11.3) et état de leur livraison aux lecteurs. */
export function EventsPage() {
  const { t } = useTranslation()
  const [kind, setKind] = useState('')
  const [pending, setPending] = useState(false)
  const [page, setPage] = useState(1)
  const [open, setOpen] = useState<string | null>(null)
  const query = new URLSearchParams({ kind, page: String(page), ...(pending ? { pending: '1' } : {}) })
  const list = useOrgQuery<Page>(`events?${query}`)
  return (
    <AdminPage title={t('menu.events')} loading={list.isPending} error={list.error}>
      <p className="text-sm text-neutral-600">{t('events.intro')}</p>
      <Field label={t('events.kind')} value={kind} placeholder="invoice" onChange={(e) => { setKind(e.target.value); setPage(1) }} />
      <label className="flex gap-2">
        <input type="checkbox" checked={pending} onChange={(e) => setPending(e.target.checked)} /> {t('events.onlyPending')}
      </label>
      {list.data?.results.length === 0 && <p>{t('events.none')}</p>}
      <ul className="divide-y text-sm">
        {list.data?.results.map((event) => {
          const waiting = event.deliveries.filter((d) => !d.acknowledged_at)
          return (
            <li key={event.id} className="py-2">
              <button type="button" className="font-mono underline" onClick={() => setOpen(open === event.id ? null : event.id)}>
                {event.kind}
              </button>{' '}
              · {new Date(event.occurred_at).toLocaleString('fr-FR')} · v{event.schema_version} · {event.producer}
              {' '}· {event.deliveries.length === 0
                ? t('events.noReader')
                : waiting.length === 0
                  ? t('events.delivered', { count: event.deliveries.length })
                  : <strong className="text-amber-700">{t('events.waiting', { count: waiting.length })}</strong>}
              {open === event.id && (
                <div className="mt-1 space-y-1">
                  <p className="font-mono text-xs">{event.id}</p>
                  {event.deliveries.map((d) => (
                    <p key={d.reader}>
                      {d.reader} · {d.acknowledged_at
                        ? t('events.ackAt', { date: new Date(d.acknowledged_at).toLocaleString('fr-FR') })
                        : t('events.retry', { attempts: d.attempts, date: new Date(d.next_attempt_at).toLocaleString('fr-FR') })}
                      {d.last_error && ` · ${d.last_error}`}
                    </p>
                  ))}
                  <pre className="overflow-x-auto rounded bg-neutral-100 p-2 text-xs">{JSON.stringify(event.payload, null, 2)}</pre>
                </div>
              )}
            </li>
          )
        })}
      </ul>
      {list.data && (page > 1 || list.data.next) && (
        <div className="flex gap-2">
          <Button disabled={page === 1} onClick={() => setPage(page - 1)}>{t('common.previous')}</Button>
          <Button disabled={!list.data.next} onClick={() => setPage(page + 1)}>{t('common.next')}</Button>
        </div>
      )}
    </AdminPage>
  )
}
