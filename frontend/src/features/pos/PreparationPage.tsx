import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import type { components } from '@/api/schema'
import { Badge, Button, ErrorMessage } from '@/components/ui'
import { useHereQuery, useOrganisation, useOrgMutation } from '@/features/admin/api'
import { AdminPage } from '@/features/admin/shared'
import { cn } from '@/lib/utils'
import type { Station } from './model'
import { minutesSince, useMinute } from './orders'
import { usePlaceName } from './place'

type Ticket = components['schemas']['PreparationTicket']
const REFRESH = 10_000

/** E99 Écran de préparation : les envois d'un poste, du plus ancien au plus récent (5.2). */
export function PreparationPage() {
  const { t } = useTranslation()
  const { organisationId, establishmentId } = useOrganisation()
  const slot = `nodinno.station.${organisationId}.${establishmentId}`
  const [chosen, setChosen] = useState(() => localStorage.getItem(slot) ?? '')
  const stations = useHereQuery<Station[]>('pos/preparation-stations')
  const station = stations.data?.some((s) => s.id === chosen) ? chosen : ''
  const tickets = useHereQuery<Ticket[]>(`pos/preparation-tickets${station ? `?station=${station}` : ''}`, stations.isSuccess, REFRESH)
  const now = useMinute()
  if (!establishmentId) return <AdminPage title={t('menu.pos.preparation')}><p>{t('context.chooseEstablishment')}</p></AdminPage>
  const choose = (id: string) => { localStorage.setItem(slot, id); setChosen(id) }
  const rows = tickets.data ?? []
  const waiting = rows.filter((row) => row.status !== 'pret')
  const ready = rows.filter((row) => row.status === 'pret')
  return (
    <AdminPage wide title={t('menu.pos.preparation')} loading={stations.isPending || (stations.isSuccess && tickets.isPending)} error={stations.error}>
      {/* Une cuisine qui ne reçoit plus rien doit le savoir : les envois déjà là restent affichés. */}
      {tickets.isError && <p role="alert" className="rounded border border-red-200 bg-red-50 px-3 py-2.5 font-semibold text-red-800">{t('pos.board.offline')}</p>}
      <div role="tablist" aria-label={t('pos.board.station')} className="tabs">
        {[{ id: '', name: t('pos.board.all') }, ...(stations.data ?? [])].map((s) => (
          <button key={s.id} type="button" role="tab" aria-selected={s.id === station} className="tab min-h-11" onClick={() => choose(s.id)}>{s.name}</button>
        ))}
      </div>
      {tickets.isSuccess && waiting.length === 0 && <p>{t('pos.board.empty')}</p>}
      <Cards label={t('pos.board.waiting')} rows={waiting} now={now} stationShown={!station} />
      {ready.length > 0 && (
        <section className="space-y-3">
          <h2 className="text-lg font-semibold">{t('pos.board.ready')}</h2>
          <Cards label={t('pos.board.ready')} rows={ready} now={now} stationShown={!station} />
        </section>
      )}
    </AdminPage>
  )
}

function Cards({ label, rows, now, stationShown }: { label: string; rows: Ticket[]; now: number; stationShown: boolean }) {
  if (!rows.length) return null
  return (
    <ul aria-label={label} className="grid items-start gap-4 sm:grid-cols-2 xl:grid-cols-3">
      {rows.map((row) => <li key={row.id}><Card ticket={row} now={now} stationShown={stationShown} /></li>)}
    </ul>
  )
}

function Card({ ticket, now, stationShown }: { ticket: Ticket; now: number; stationShown: boolean }) {
  const { t } = useTranslation()
  const placeName = usePlaceName()
  const act = useOrgMutation<null, { action: string; body?: unknown }>(({ action, body }) => ({ path: `pos/preparation-tickets/${ticket.id}/${action}`, here: true, body }))
  const unread = ticket.lines.flatMap((l) => l.unread.map((c) => ({ ...c, name: l.name })))
  const lines = ticket.lines.filter((l) => l.quantity > 0)
  const allergies = lines.filter((l) => l.allergy)
  const status = ticket.status ?? 'envoye'
  return (
    <article className={cn('space-y-3 rounded-xl border-2 bg-white p-4 shadow-card', status === 'commence' ? 'border-amber-500' : status === 'pret' ? 'border-emerald-600' : 'border-neutral-300')}>
      <header className="space-y-1">
        <div className="flex items-start justify-between gap-3">
          <h3 className="text-2xl font-bold">{placeName(ticket)}</h3>
          <span className="text-xl font-semibold tabular-nums">{t('pos.floor.minutes', { count: minutesSince(ticket.sent_at, now) })}</span>
        </div>
        {ticket.due_time && <p className="text-lg font-semibold">{t(ticket.mode === 'en_chambre' ? 'pos.scheduled.deliverAt' : 'pos.scheduled.pickupAt', { time: ticket.due_time })}</p>}
        <p className="text-sm text-neutral-600">
          {[stationShown && ticket.station_name, t('pos.board.order', { order: ticket.order_number, number: ticket.number }), ticket.server_name, ticket.outlet_name].filter(Boolean).join(' · ')}
        </p>
        <Badge tone={status === 'commence' ? 'warning' : status === 'pret' ? 'good' : status === 'annule' ? 'critical' : 'info'}>{t(`pos.send.states.${status}`)}</Badge>
        {ticket.offline && <p className="font-semibold text-amber-900">{t('pos.offline.late', { time: new Date(ticket.sent_at).toLocaleTimeString('fr-FR', { timeStyle: 'short' }) })}</p>}
      </header>
      {ticket.moved_from && (
        <div role="alert" className="space-y-2 rounded border-2 border-amber-600 bg-amber-50 p-3 text-amber-900">
          <p className="font-semibold">{t('pos.board.movedFrom', { place: ticket.moved_from })}</p>
          <Button className="min-h-12 w-full" disabled={act.isPending} onClick={() => act.mutate({ action: 'acknowledge', body: { moved_from: ticket.moved_from } })}>{t('pos.board.seen')}</Button>
        </div>
      )}
      {unread.length > 0 && (
        <div role="alert" className="space-y-2 rounded border-2 border-red-700 bg-red-50 p-3 text-red-900">
          {unread.map((c) => (
            <p key={c.id}><strong>{t('pos.board.cancelled')} <s>{c.quantity} × {c.name}</s></strong><br />{c.reason}</p>
          ))}
          <Button className="min-h-12 w-full" disabled={act.isPending} onClick={() => act.mutate({ action: 'acknowledge', body: { cancellation_ids: unread.map((c) => c.id) } })}>{t('pos.board.seen')}</Button>
        </div>
      )}
      {allergies.length > 0 && (
        <p className="rounded bg-red-700 px-3 py-2 text-lg font-bold text-white">
          {allergies.map((l) => t('pos.board.allergy', { text: l.allergy, name: l.name })).join(' · ')}
        </p>
      )}
      <ul className="divide-y divide-neutral-200">
        {lines.map((l) => (
          <li key={l.id} className="py-2">
            <p className="text-lg"><strong className="tabular-nums">{l.quantity} ×</strong> <strong>{l.name}</strong></p>
            {l.options.length > 0 && (
              <p>{l.options.map((o, i) => (
                <span key={o.name}>{i > 0 && ' · '}{o.kind === 'retrait' ? <strong className="text-red-800 uppercase">{o.name}</strong> : o.name}</span>
              ))}</p>
            )}
            {l.note && <p className="font-semibold">{l.note}</p>}
            {(l.course || l.guest) && (
              <p className="text-sm text-neutral-600">{[l.course && t(`pos.order.courses.${l.course}`), l.guest && t('pos.order.guest', { number: l.guest })].filter(Boolean).join(' · ')}</p>
            )}
          </li>
        ))}
      </ul>
      <ErrorMessage error={act.error} />
      {lines.length > 0 && !['annule', 'servi'].includes(status) && (
        <div className="flex gap-2">
          {status !== 'commence' && <Button className="min-h-14 flex-1" disabled={act.isPending} onClick={() => act.mutate({ action: 'start' })}>{t(status === 'pret' ? 'pos.board.resume' : 'pos.board.start')}</Button>}
          {status !== 'pret' && <Button variant="primary" className="min-h-14 flex-1" disabled={act.isPending} onClick={() => act.mutate({ action: 'ready' })}>{t('pos.board.done')}</Button>}
        </div>
      )}
    </article>
  )
}
