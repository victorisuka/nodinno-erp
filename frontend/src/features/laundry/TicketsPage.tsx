import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useNavigate } from 'react-router'
import { Badge, Button, Field } from '@/components/ui'
import { useHereQuery, useOrganisation } from '@/features/admin/api'
import { TicketForm } from './TicketForm'
import { TICKET_TONES, moment, type LaundryTicketRow, type Page } from './model'
import { LinenPage, Pager } from './shared'

export function TicketMarks({ row }: { row: LaundryTicketRow }) {
  const { t } = useTranslation()
  return (
    <>
      <Badge tone={TICKET_TONES[row.status]}>{t(`laundry.tickets.statuses.${row.status}`)}</Badge>
      {row.express && <Badge tone="warning">{t('laundry.tickets.express')}</Badge>}
      {row.late && <Badge tone="critical">{t('laundry.tickets.late')}</Badge>}
      {row.unclaimed && <Badge tone="warning">{t('laundry.tickets.unclaimed')}</Badge>}
    </>
  )
}

export function TicketRow({ row }: { row: LaundryTicketRow }) {
  const { t } = useTranslation()
  return (
    <li className="space-y-1 py-2">
      <p className="flex flex-wrap items-center gap-2"><Link className="font-semibold underline" to={`/linge/tickets/${row.id}`}>{row.number}</Link>{row.room && <strong>{t('laundry.tickets.room', { room: row.room })}</strong>} {row.guest && <span>{row.guest}</span>} <TicketMarks row={row} /></p>
      <p className="text-sm text-neutral-600">{[t('laundry.batches.pieces', { count: row.pieces }), t('laundry.tickets.promisedFor', { date: moment(row.promised_at) }), row.storage && t('laundry.tickets.storedAt', { place: row.storage })].filter(Boolean).join(' · ')}</p>
    </li>
  )
}

/** Tickets du linge des clients, par heure promise (E195). */
export function LaundryTicketsPage() {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const { canHere } = useOrganisation()
  const [page, setPage] = useState(1)
  const [all, setAll] = useState(false)
  const [search, setSearch] = useState('')
  const [adding, setAdding] = useState(false)
  const list = useHereQuery<Page<LaundryTicketRow>>(`laundry/tickets?page=${page}${all ? '' : '&ongoing=true'}${search.trim() ? `&q=${encodeURIComponent(search.trim())}` : ''}`)
  return (
    <LinenPage title={t('menu.laundry.tickets')} subtitle={t('laundry.tickets.help')} loading={list.isPending} error={list.error}
      actions={canHere('laundry_ticket.create') && !adding && <Button variant="primary" onClick={() => setAdding(true)}>{t('laundry.tickets.new')}</Button>}>
      {adding && <TicketForm onDone={(ticket) => navigate(`/linge/tickets/${ticket.id}`)} onCancel={() => setAdding(false)} />}
      <div className="flex flex-wrap items-end gap-4">
        <Field label={t('laundry.tickets.search')} value={search} onChange={(e) => { setSearch(e.target.value); setPage(1) }} />
        <label className="flex min-h-11 items-center gap-2"><input type="checkbox" checked={all} onChange={(e) => { setAll(e.target.checked); setPage(1) }} /> {t('laundry.tickets.showAll')}</label>
      </div>
      {list.data?.results.length === 0 && <p>{t(all || search.trim() ? 'laundry.tickets.none' : 'laundry.tickets.noneOngoing')}</p>}
      <ul className="divide-y">{list.data?.results.map((row) => <TicketRow key={row.id} row={row} />)}</ul>
      {list.data && <Pager page={page} next={list.data.next} onChange={setPage} />}
    </LinenPage>
  )
}

/** Sur la réservation : le linge que la blanchisserie n'a pas encore rendu. */
export function StayTickets({ reservationId }: { reservationId: string }) {
  const { t } = useTranslation()
  const list = useHereQuery<Page<LaundryTicketRow>>(`laundry/tickets?ongoing=true&reservation=${reservationId}`)
  if (!list.data?.results.length) return null
  return (
    <section className="space-y-1">
      <h2 className="font-medium">{t('laundry.tickets.ofStay')}</h2>
      <ul className="divide-y">{list.data.results.map((row) => <TicketRow key={row.id} row={row} />)}</ul>
    </section>
  )
}
