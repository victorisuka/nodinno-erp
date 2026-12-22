import { useRef } from 'react'
import { useTranslation } from 'react-i18next'
import { ApiError } from '@/api/client'
import { Badge, Button, type Tone } from '@/components/ui'
import { COURSES, useOrderAction, type Order } from './orders'
import { ErrorMessage } from './shared'

const time = (value: string) => new Date(value).toLocaleTimeString('fr-FR', { timeStyle: 'short' })

/** Envoi aux postes : toute la saisie, ou une seule étape (5.1). */
export function Sending({ order, busy }: { order: Order; busy: boolean }) {
  const { t } = useTranslation()
  // Le même identifiant tant que le serveur n'a pas répondu : deux gestes, un seul envoi.
  const operation = useRef(crypto.randomUUID())
  const send = useOrderAction<string[] | undefined>((courses) => ({
    path: `pos/orders/${order.id}/send`,
    body: { version: order.version, operation_id: operation.current, ...(courses ? { courses } : {}) },
  }), () => { operation.current = crypto.randomUUID() })
  const run = (courses?: string[]) => send.mutate(courses, {
    onError: (error) => { if (error instanceof ApiError && error.status < 500) operation.current = crypto.randomUUID() },
  })
  const entered = order.lines.filter((l) => l.status === 'saisie')
  const courses = [...COURSES, ''].filter((c) => entered.some((l) => l.course === c))
  if (!entered.length) return <ErrorMessage error={send.error} />
  return (
    <div className="space-y-2">
      <ErrorMessage error={send.error} />
      <Button variant="primary" className="min-h-14 w-full text-base" disabled={busy || send.isPending} onClick={() => run()}>
        {t('pos.send.all', { count: entered.reduce((sum, l) => sum + l.quantity, 0) })}
      </Button>
      {courses.length > 1 && (
        <div role="group" aria-label={t('pos.send.onlyCourse')} className="flex flex-wrap items-center gap-2">
          <span className="text-sm text-neutral-600">{t('pos.send.onlyCourse')}</span>
          {courses.map((c) => (
            <Button key={c} className="min-h-11" disabled={busy || send.isPending} onClick={() => run([c])}>{t(`pos.send.courses.${c || 'none'}`)}</Button>
          ))}
        </div>
      )}
    </div>
  )
}

const TONES: Record<Order['tickets'][number]['status'] & string, Tone> = { envoye: 'info', commence: 'warning', pret: 'good', servi: 'neutral', annule: 'critical' }

/** Ce que chaque poste a reçu, et où il en est. */
export function Tickets({ order, serves }: { order: Order; serves: boolean }) {
  const { t } = useTranslation()
  const serve = useOrderAction<string>((id) => ({ path: `pos/preparation-tickets/${id}/serve` }))
  if (!order.tickets.length) return null
  return (
    <section aria-label={t('pos.send.tickets')} className="space-y-2 border-t border-neutral-200 pt-3">
      <h3 className="font-semibold">{t('pos.send.tickets')}</h3>
      <ErrorMessage error={serve.error} />
      <ul className="space-y-2">
        {order.tickets.map((ticket) => {
          const status = ticket.status ?? 'envoye'
          return (
            <li key={ticket.id} className="flex flex-wrap items-center justify-between gap-2">
              <span>
                {t('pos.send.ticket', { number: ticket.number, station: ticket.station_name })}{' '}
                <Badge tone={TONES[status]}>{t(`pos.send.states.${status}`)}</Badge>{' '}
                <span className="text-sm text-neutral-600">{t('pos.send.at', { time: time(ticket.ready_at ?? ticket.sent_at) })}</span>
              </span>
              {serves && !['servi', 'annule'].includes(status) && (
                <Button className="min-h-11" variant={status === 'pret' ? 'primary' : undefined} disabled={serve.isPending}
                  aria-label={t('pos.send.serveNamed', { number: ticket.number })} onClick={() => serve.mutate(ticket.id)}>{t('pos.send.serve')}</Button>
              )}
            </li>
          )
        })}
      </ul>
    </section>
  )
}
