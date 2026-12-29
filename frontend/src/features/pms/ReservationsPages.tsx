import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useNavigate, useParams, useSearchParams } from 'react-router'
import type { components } from '@/api/schema'
import { Badge, Button, ErrorMessage, Field, Form, LinkButton, type Tone } from '@/components/ui'
import { useHereQuery, useOrganisation, useOrgMutation } from '@/features/admin/api'
import { AdminPage, Select } from '@/features/admin/shared'
import { showDates } from '@/lib/dates'
import { amount } from '@/features/socle/billing'
import { PaymentForm } from '@/features/socle/PaymentForm'
import { ConfirmationPanel } from './ConfirmationPanel'
import { StayTickets } from '@/features/laundry/TicketsPage'
import { FolioPanel } from './FolioPanel'
import { ConsentPanel } from '@/features/crm/ConsentPanel'
import { CampaignOffer } from '@/features/crm/CampaignOffer'
import { GuestSummary } from '@/features/crm/GuestSummary'
import { LoyaltyCard } from '@/features/crm/LoyaltyCard'
import { UpgradeHint } from '@/features/crm/UpgradeHint'
import { KnowledgePanel } from '@/features/crm/KnowledgePanel'
import { HealthNotes } from './HealthNotes'
import { LostItemsReminder, PreRegistrationPanel, WatchPanel } from './GuestPanels'
import { OverLimit } from './OverLimit'
import { RegistrationCardButton } from './RegistrationCardButton'
import { ChangeRoomPanel, CheckInPanel, CheckOutButton, DeparturePanel, StaySummary } from './StayPanels'

type Schemas = components['schemas']
type Availability = Schemas['Availability']
type Row = Schemas['ReservationRow']
type Reservation = Schemas['Reservation']
type Plan = Schemas['RatePlan']
type RoomType = Schemas['RoomType']
type Source = Schemas['Source']
type FreeRoom = Schemas['FreeRoom']
type Preview = Schemas['ReservationPreview']
type CustomerRow = Schemas['CustomerRow']
type Page = { count: number; next: string | null; results: Row[] }

const STATUSES = ['option', 'confirmee', 'arrivee', 'depart', 'annulee', 'non_presentee']
const TONES: Record<string, Tone> = { option: 'warning', confirmee: 'info', arrivee: 'good', non_presentee: 'critical' }
const OPEN = ['option', 'confirmee']
const newKey = () => crypto.randomUUID()
const ages = (text: string) => text.split(',').map((s) => s.trim()).filter(Boolean).map(Number)

function NeedEstablishment({ title }: { title: string }) {
  const { t } = useTranslation()
  return <AdminPage title={title}><p>{t('context.chooseEstablishment')}</p></AdminPage>
}

/** E66 Recherche de disponibilité : types libres sur toute la période, prix par plan (5.2). */
export function AvailabilityPage() {
  const { t } = useTranslation()
  const { establishmentId, canHere } = useOrganisation()
  const [criteria, setCriteria] = useState<Record<string, string> | null>(null)
  const query = criteria
    ? new URLSearchParams({
        arrival: criteria.arrival, departure: criteria.departure,
        adults: criteria.adults || '1', children: criteria.children ?? '',
      })
    : null
  const found = useHereQuery<Availability[]>(`pms/availability?${query}`, !!query)
  if (!establishmentId) return <NeedEstablishment title={t('menu.pms.search')} />
  return (
    <AdminPage title={t('menu.pms.search')}>
      <Form onSubmit={setCriteria} pending={found.isFetching} error={found.error} submit={t('booking.search')}>
        <div className="grid grid-cols-2 gap-3">
          <Field name="arrival" type="date" label={t('quote.arrival')} required />
          <Field name="departure" type="date" label={t('quote.departure')} required />
          <Field name="adults" type="number" min="1" defaultValue="2" label={t('quote.adults')} />
          <Field name="children" label={t('quote.childrenAges')} placeholder="4, 9" />
        </div>
      </Form>
      {found.data?.length === 0 && <p>{t('booking.noType')}</p>}
      <ul className="divide-y">
        {found.data?.map((row) => (
          <li key={row.room_type_id} className="space-y-1 py-3">
            <p className="font-medium">
              {row.room_type_code} · {row.room_type_name} ·{' '}
              {row.free > 0
                ? t('booking.free', { count: row.free })
                : <span className="text-red-700">{t('booking.full', { date: row.blocking_night })}</span>}
              {row.free <= 0 && criteria && canHere('reservation.create') && (
                <>
                  {' '}
                  <Link className="underline" to={`/liste-attente?${new URLSearchParams({
                    type: row.room_type_id, arrival: criteria.arrival, departure: criteria.departure, adults: criteria.adults || '1',
                  })}`}>{t('waitlist.add')}</Link>
                </>
              )}
            </p>
            <ul className="text-sm">
              {row.offers.map((offer) => (
                <li key={offer.plan_id} className="flex flex-wrap items-center gap-2">
                  <span>{offer.plan_code} · {offer.plan_name} :</span>
                  {offer.total ? <strong>{offer.total}</strong> : <span className="text-neutral-600">{offer.error}</span>}
                  {offer.violations.length > 0 && (
                    <span className="text-amber-700">{t('booking.restricted', { list: offer.violations.join(' ; ') })}</span>
                  )}
                  {offer.total && row.free > 0 && canHere('reservation.create') && criteria && (
                    <Link
                      className="underline"
                      to={`/reservations/nouvelle?${new URLSearchParams({
                        type: row.room_type_id, plan: offer.plan_id, arrival: criteria.arrival,
                        departure: criteria.departure, adults: criteria.adults || '1', children: criteria.children ?? '',
                      })}`}
                    >
                      {t('booking.book')}
                    </Link>
                  )}
                </li>
              ))}
            </ul>
          </li>
        ))}
      </ul>
    </AdminPage>
  )
}

/** Liste des réservations : statut, recherche, période d'arrivée. */
export function ReservationsPage() {
  const { t } = useTranslation()
  const { establishmentId, canHere } = useOrganisation()
  const [status, setStatus] = useState('')
  const [q, setQ] = useState('')
  const [from, setFrom] = useState('')
  const [page, setPage] = useState(1)
  const query = new URLSearchParams({ status, q, arrival_from: from, page: String(page) })
  const list = useHereQuery<Page>(`pms/reservations?${query}`)
  if (!establishmentId) return <NeedEstablishment title={t('menu.pms.reservations')} />
  return (
    <AdminPage title={t('menu.pms.reservations')} loading={list.isPending} error={list.error}
      actions={canHere('reservation.create') && (
        <>
          <LinkButton to="/disponibilite">{t('menu.pms.search')}</LinkButton>
          <LinkButton to="/reservations/nouvelle" variant="primary">{t('booking.new')}</LinkButton>
        </>
      )}>
      <div className="grid gap-3 sm:grid-cols-3">
        <Select label={t('booking.status')} value={status} onChange={(e) => { setStatus(e.target.value); setPage(1) }}>
          <option value="">{t('common.all')}</option>
          {STATUSES.map((s) => <option key={s} value={s}>{t(`booking.statuses.${s}`)}</option>)}
        </Select>
        <Field label={t('booking.find')} value={q} onChange={(e) => { setQ(e.target.value); setPage(1) }} />
        <Field label={t('booking.arrivalFrom')} type="date" value={from} onChange={(e) => { setFrom(e.target.value); setPage(1) }} />
      </div>
      {list.data?.results.length === 0 && <p>{t('booking.none')}</p>}
      <ul className="divide-y">
        {list.data?.results.map((row) => (
          <li key={row.id} className="py-2">
            <span className="float-right ml-3"><Badge tone={TONES[row.status]}>{t(`booking.statuses.${row.status}`)}</Badge></span>
            <Link className="underline" to={`/reservations/${row.id}`}>{row.number}</Link>
            {' '}· {row.customer_name} · {row.room_type_code}{row.room_number && ` (${row.room_number})`}
            {' '}· {amount(row.total, row.currency)}
            <span className="block text-sm text-neutral-600">
              {t('booking.stay', { arrival: row.arrival, departure: row.departure, count: row.nights_count })}
              {row.overbooked && <strong className="text-red-700"> · {t('booking.overbooked')}</strong>}
            </span>
          </li>
        ))}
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

export type Chosen = { id: string; name: string } | null

/** Choix d'un client par recherche (fiche du Socle partagé). */
export function CustomerChooser({
  label, chosen, onChoose,
}: {
  label: string
  chosen: { id: string; name: string } | null
  onChoose: (customer: { id: string; name: string } | null) => void
}) {
  const { t } = useTranslation()
  const [search, setSearch] = useState('')
  const found = useHereQuery<{ results: CustomerRow[] }>(`socle/customers?q=${encodeURIComponent(search)}`, search.length >= 2)
  if (chosen) {
    return (
      <p>
        {label} : <strong>{chosen.name}</strong>{' '}
        <button type="button" className="underline" onClick={() => onChoose(null)}>{t('invoices.change')}</button>
      </p>
    )
  }
  return (
    <div>
      <Field label={label} value={search} onChange={(e) => setSearch(e.target.value)} placeholder={t('booking.typeToFind')} />
      <ul className="text-sm">
        {found.data?.results.slice(0, 8).map((c) => (
          <li key={c.id}>
            <button type="button" className="underline" onClick={() => onChoose({ id: c.id, name: c.name })}>
              {c.name} ({c.number})
            </button>
          </li>
        ))}
      </ul>
    </div>
  )
}

/** E68 Nouvelle réservation (workflow 12.1). Une clé d'idempotence par saisie. */
export function NewReservationPage() {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const [params] = useSearchParams()
  const { establishmentId, canHere } = useOrganisation()
  const types = useHereQuery<RoomType[]>('pms/room-types')
  const plans = useHereQuery<Plan[]>('pms/rate-plans')
  const sources = useHereQuery<Source[]>('pms/sources')
  const [customer, setCustomer] = useState<{ id: string; name: string } | null>(null)
  const [agent, setAgent] = useState<{ id: string; name: string } | null>(null)
  const [sourceId, setSourceId] = useState('')
  const [option, setOption] = useState(false)
  const [code, setCode] = useState('')
  const [quoted, setQuoted] = useState('')
  const [key, setKey] = useState(newKey)
  const source = sources.data?.find((s) => s.id === sourceId)
  const create = useOrgMutation<Reservation, Record<string, string>>(
    (v) => ({
      path: 'pms/reservations',
      here: true,
      headers: { 'Idempotency-Key': key },
      body: {
        customer_id: customer?.id,
        room_type_id: v.room_type_id,
        plan_id: v.plan_id,
        source_id: sourceId,
        agent_id: agent?.id ?? null,
        external_reference: v.external_reference ?? '',
        campaign_code: code,
        arrival: v.arrival,
        departure: v.departure,
        adults: Number(v.adults || 1),
        children_ages: ages(v.children ?? ''),
        extra_beds: Number(v.extra_beds || 0),
        option_expires_at: option && v.option_expires_at ? new Date(v.option_expires_at).toISOString() : null,
        expected_arrival_time: v.expected_arrival_time || null,
        notes: v.notes ?? '',
        guest_requests: v.guest_requests ?? '',
        override_reason: v.credit_reason || (v.override_reason ?? ''),
        accept_over_limit: !!v.credit_reason,
      },
    }),
    (reservation) => {
      setKey(newKey())
      navigate(`/reservations/${reservation.id}`)
    },
  )
  if (!establishmentId) return <NeedEstablishment title={t('booking.new')} />
  const sellable = types.data?.filter((rt) => rt.status === 'actif')
  const needsAgent = source?.category === 'agence' || source?.category === 'societe'
  return (
    <AdminPage title={t('booking.new')} back="/reservations">
      <CustomerChooser label={t('booking.customer')} chosen={customer} onChoose={setCustomer} />
      <Form onSubmit={create.mutate} pending={create.isPending} error={create.error} submit={t('booking.create')}>
        <div className="grid grid-cols-2 gap-3">
          <Select name="room_type_id" label={t('pms.type')} defaultValue={params.get('type') ?? undefined}>
            {sellable?.map((rt) => <option key={rt.id} value={rt.id}>{rt.code} · {rt.name}</option>)}
          </Select>
          <Select name="plan_id" label={t('tariffs.plan')} defaultValue={params.get('plan') ?? undefined}>
            {plans.data?.filter((p) => p.status === 'actif').map((p) => <option key={p.id} value={p.id}>{p.code} · {p.name}</option>)}
          </Select>
          <Field name="arrival" type="date" label={t('quote.arrival')} required defaultValue={params.get('arrival') ?? ''} />
          <Field name="departure" type="date" label={t('quote.departure')} required defaultValue={params.get('departure') ?? ''} />
          <Field name="adults" type="number" min="1" label={t('quote.adults')} defaultValue={params.get('adults') ?? '2'} />
          <Field name="children" label={t('quote.childrenAges')} placeholder="4, 9" defaultValue={params.get('children') ?? ''} />
          <Field name="extra_beds" type="number" min="0" defaultValue="0" label={t('quote.extraBeds')} />
          <Field name="expected_arrival_time" type="time" label={t('booking.expectedArrival')} />
        </div>
        <Select label={t('booking.source')} value={sourceId} onChange={(e) => { setSourceId(e.target.value); setAgent(null) }} required>
          <option value="">{t('booking.chooseSource')}</option>
          {sources.data?.filter((s) => s.active !== false).map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}
        </Select>
        {needsAgent && <CustomerChooser label={t('booking.agent')} chosen={agent} onChoose={setAgent} />}
        {source?.category === 'plateforme' && <Field name="external_reference" label={t('booking.externalReference')} required />}
        <label className="flex gap-2">
          <input type="checkbox" checked={option} onChange={(e) => setOption(e.target.checked)} /> {t('booking.asOption')}
        </label>
        {option && <Field name="option_expires_at" type="datetime-local" label={t('booking.optionUntil')} required />}
        <Field label={t('booking.campaignCode')} value={code} maxLength={20} autoComplete="off" onChange={(e) => setCode(e.target.value)} onBlur={() => setQuoted(code.trim())} />
        <CampaignOffer code={quoted} />
        <Field name="guest_requests" label={t('booking.requests')} />
        <p className="text-sm text-neutral-600">{t('health.notHere')}</p>
        <Field name="notes" label={t('booking.notes')} />
        {canHere('reservation.override') && <Field name="override_reason" label={t('booking.overrideReason')} />}
        {!customer && <p className="text-sm text-amber-700">{t('booking.chooseCustomer')}</p>}
      </Form>
      <OverLimit error={create.error} onAccept={(reason) => create.mutate({ ...create.variables, credit_reason: reason } as Record<string, string>)} />
    </AdminPage>
  )
}

/** E68 Fiche d'une réservation : nuits, acompte, chambre, modification, annulation. */
export function ReservationPage() {
  const { t } = useTranslation()
  const { id } = useParams()
  const { canHere } = useOrganisation()
  const navigate = useNavigate()
  const reservation = useHereQuery<Reservation>(`pms/reservations/${id}`)
  const r = reservation.data
  const action = useOrgMutation<Reservation | null, { path: string; body?: unknown; method?: string }>(
    (v) => ({ path: `pms/reservations/${id}${v.path}`, here: true, method: v.method, body: v.body }),
  )
  const remove = useOrgMutation<null, void>(
    () => ({ path: `pms/reservations/${id}`, method: 'DELETE', here: true }),
    () => navigate('/reservations'),
  )
  const [panel, setPanel] = useState<'' | 'edit' | 'room' | 'cancel' | 'deposit' | 'checkin' | 'move' | 'departure'>('')
  return (
    <AdminPage title={r ? `${t('booking.reservation')} ${r.number}` : t('booking.reservation')} back="/reservations"
      loading={reservation.isPending} error={reservation.error}>
      {r && (
        <>
          <section className="space-y-1">
            <p>
              <Badge tone={TONES[r.status]}>{t(`booking.statuses.${r.status}`)}</Badge>
              {r.status === 'option' && r.option_expires_at && ` · ${t('booking.optionExpires', { date: new Date(r.option_expires_at).toLocaleString() })}`}
              {r.overbooked && <strong className="text-red-700"> · {t('booking.overbooked')}</strong>}
            </p>
            <p>
              {t('booking.customer')} : <Link className="underline" to={`/clients/${r.customer_id}`}>{r.customer_name}</Link>
              {r.agent_name && ` · ${t('booking.agent')} : ${r.agent_name}`}
            </p>
            <GuestSummary customerId={r.customer_id} use="chambre" start={r.arrival} end={r.departure} />
            <UpgradeHint reservationId={r.id} />
            <p>{t('booking.stay', { arrival: r.arrival, departure: r.departure, count: r.nights_count })}</p>
            <p>
              {r.room_type_code} · {r.plan_code} · {t('booking.persons', { adults: r.adults, children: r.children_ages.length })}
              {' '}· {t('booking.room')} : {r.room_number ?? t('booking.noRoom')}
            </p>
            {r.group_id && <p><Link className="underline" to={`/groupes/${r.group_id}`}>{t('groups.seeGroup')}</Link></p>}
            <p>{t('booking.source')} : {r.source_code}{r.external_reference && ` (${r.external_reference})`}</p>
            {r.campaign_code && <p>{t('booking.campaignCode')} : {r.campaign_code}</p>}
            {r.campaign_code && <CampaignOffer code={r.campaign_code} />}
            {r.override_reason && <p className="text-amber-700">{t('booking.overridden', { reason: r.override_reason })}</p>}
            {r.guest_requests && <p>{t('booking.requests')} : {r.guest_requests}</p>}
            {r.care_instructions.length > 0 && <p>{t('health.care')} : <strong>{r.care_instructions.join(' ; ')}</strong></p>}
            {r.notes && <p>{t('booking.notes')} : {r.notes}</p>}
            {r.cancel_reason && <p>{t('booking.cancelReason')} : {r.cancel_reason}</p>}
          </section>
          <table className="w-full text-sm">
            <thead>
              <tr className="text-left">
                <th>{t('quote.night')}</th><th>{t('quote.base')}</th><th>{t('quote.supplements')}</th>
                <th>{t('quote.discount')}</th><th>{t('taxes.totalHt')}</th><th>{t('taxes.total')}</th>
              </tr>
            </thead>
            <tbody>
              {r.nights.map((n) => (
                <tr key={n.date} className="border-t">
                  <td>{showDates(n.date)}</td><td>{n.base}</td><td>{n.supplements}</td><td>{n.discount}</td><td>{n.total_ht}</td><td>{n.total}</td>
                </tr>
              ))}
              <tr className="border-t font-medium">
                <td colSpan={4}>{t('quote.totalFor', { count: r.nights_count })}</td>
                <td>{amount(r.total_ht, r.currency)}</td><td>{amount(r.total, r.currency)}</td>
              </tr>
            </tbody>
          </table>
          <WatchPanel reservation={r} />
          <HealthNotes reservationId={r.id} />
          {canHere('lost_item.view') && <LostItemsReminder reservation={r} />}
          {canHere('laundry_ticket.view') && <StayTickets reservationId={r.id} />}
          <ConfirmationPanel target="reservations" id={r.id} confirmed={r.status === 'confirmee'} />
          <PreRegistrationPanel reservation={r} />
          <LoyaltyCard customerId={r.customer_id} />
          <KnowledgePanel customerId={r.customer_id} person />
          <ConsentPanel customerId={r.customer_id} visit={{ source_module: 'pms', source_ref: r.id }} />
          <StaySummary reservation={r} />
          {canHere('folio.view') && <FolioPanel reservation={r} />}
          <section className="space-y-1">
            {r.free_cancellation_until && (
              <p>{t('booking.freeUntil', { date: new Date(r.free_cancellation_until).toLocaleString() })}</p>
            )}
            {OPEN.includes(r.status) && Number(r.penalty_now) > 0 && (
              <p className="text-red-700">{t('booking.penaltyNow', { value: amount(r.penalty_now, r.currency) })}</p>
            )}
            {Number(r.deposit_due) > 0 && (
              <p>
                {t('booking.depositDue', { value: amount(r.deposit_due, r.currency), date: r.deposit_due_date })}
                {' '}· {t('booking.depositPaid', { value: amount(r.deposit_paid, r.currency) })}
              </p>
            )}
            {r.deposits.length > 0 && (
              <ul className="text-sm">
                {r.deposits.map((d) => (
                  <li key={d.payment_id}>
                    <Link className="underline" to={`/encaissements/${d.payment_id}`}>{d.number}</Link> · {d.amount}
                  </li>
                ))}
              </ul>
            )}
            {Number(r.penalty) > 0 && r.penalty_invoice_id && (
              <p>
                {t('booking.penaltyBilled', { value: amount(r.penalty, r.currency) })}{' '}
                <Link className="underline" to={`/factures/${r.penalty_invoice_id}`}>{t('booking.seeInvoice')}</Link>
              </p>
            )}
          </section>
          <ErrorMessage error={action.error ?? remove.error} />
          {OPEN.includes(r.status) && (
            <div className="flex flex-wrap gap-2">
              {r.status === 'option' && canHere('reservation.edit') && (
                <Button variant="primary" onClick={() => action.mutate({ path: '/confirm' })}>{t('booking.confirm')}</Button>
              )}
              {r.status === 'confirmee' && canHere('stay.check_in') && (
                <Button variant="primary" onClick={() => setPanel(panel === 'checkin' ? '' : 'checkin')}>{t('stay.checkIn')}</Button>
              )}
              {r.status === 'confirmee' && canHere('stay.check_in') && <RegistrationCardButton reservationId={r.id} />}
              {canHere('reservation.edit') && <Button onClick={() => setPanel(panel === 'edit' ? '' : 'edit')}>{t('booking.edit')}</Button>}
              {canHere('reservation.edit') && <Button onClick={() => setPanel(panel === 'room' ? '' : 'room')}>{t('booking.assignRoom')}</Button>}
              {canHere('payment.create') && <Button onClick={() => setPanel(panel === 'deposit' ? '' : 'deposit')}>{t('booking.recordDeposit')}</Button>}
              {canHere('reservation.cancel') && <Button onClick={() => setPanel(panel === 'cancel' ? '' : 'cancel')}>{t('booking.cancel')}</Button>}
              {r.status === 'option' && !r.policy && canHere('reservation.delete') && (
                <Button onClick={() => window.confirm(t('booking.deleteConfirm')) && remove.mutate()}>{t('booking.delete')}</Button>
              )}
            </div>
          )}
          {r.status === 'arrivee' && (
            <div className="flex flex-wrap gap-2">
              {canHere('stay.check_in') && <RegistrationCardButton reservationId={r.id} />}
              {canHere('stay.check_in') && <Button onClick={() => setPanel(panel === 'move' ? '' : 'move')}>{t('stay.changeRoom')}</Button>}
              {canHere('reservation.edit') && <Button onClick={() => setPanel(panel === 'departure' ? '' : 'departure')}>{t('stay.changeDeparture')}</Button>}
              {canHere('payment.create') && <Button onClick={() => setPanel(panel === 'deposit' ? '' : 'deposit')}>{t('booking.recordDeposit')}</Button>}
              {canHere('stay.check_out') && <CheckOutButton reservation={r} />}
            </div>
          )}
          {panel === 'checkin' && <CheckInPanel reservation={r} onDone={() => setPanel('')} />}
          {panel === 'move' && <ChangeRoomPanel reservation={r} onDone={() => setPanel('')} />}
          {panel === 'departure' && <DeparturePanel reservation={r} onDone={() => setPanel('')} />}
          {panel === 'edit' && <EditPanel reservation={r} onDone={() => setPanel('')} />}
          {panel === 'room' && <RoomPanel reservation={r} onDone={() => setPanel('')} />}
          {panel === 'cancel' && <CancelPanel reservation={r} onDone={() => setPanel('')} />}
          {panel === 'deposit' && (
            <PaymentForm
              customer={{ id: r.customer_id, name: r.customer_name }}
              originId={r.id}
              amount={Number(r.deposit_due) > Number(r.deposit_paid) ? String(Number(r.deposit_due) - Number(r.deposit_paid)) : undefined}
              onDone={() => { setPanel(''); void reservation.refetch() }}
            />
          )}
        </>
      )}
    </AdminPage>
  )
}

function EditPanel({ reservation: r, onDone }: { reservation: Reservation; onDone: () => void }) {
  const { t } = useTranslation()
  const { canHere } = useOrganisation()
  const plans = useHereQuery<Plan[]>('pms/rate-plans')
  const types = useHereQuery<RoomType[]>('pms/room-types')
  const [values, setValues] = useState<Record<string, string> | null>(null)
  const body = (v: Record<string, string>) => ({
    version: r.version,
    arrival: v.arrival,
    departure: v.departure,
    adults: Number(v.adults || 1),
    children_ages: ages(v.children ?? ''),
    room_type_id: v.room_type_id,
    plan_id: v.plan_id,
    campaign_code: v.campaign_code ?? '',
    override_reason: v.override_reason ?? '',
  })
  const preview = useOrgMutation<Preview, Record<string, string>>((v) => ({
    path: `pms/reservations/${r.id}/preview`, here: true, body: body(v),
  }), () => undefined)
  const apply = useOrgMutation<Reservation, Record<string, string>>((v) => ({
    path: `pms/reservations/${r.id}`, method: 'PATCH', here: true, body: body(v),
  }), onDone)
  return (
    <section className="space-y-2 rounded border border-neutral-300 p-3">
      <Form onSubmit={(v) => { setValues(v); preview.mutate(v) }} pending={preview.isPending} error={preview.error} submit={t('booking.previewChange')}>
        <div className="grid grid-cols-2 gap-3">
          <Field name="arrival" type="date" label={t('quote.arrival')} defaultValue={r.arrival} required />
          <Field name="departure" type="date" label={t('quote.departure')} defaultValue={r.departure} required />
          <Field name="adults" type="number" min="1" label={t('quote.adults')} defaultValue={String(r.adults)} />
          <Field name="children" label={t('quote.childrenAges')} defaultValue={r.children_ages.join(', ')} />
          <Select name="room_type_id" label={t('pms.type')} defaultValue={r.room_type_id}>
            {types.data?.filter((rt) => rt.status === 'actif').map((rt) => <option key={rt.id} value={rt.id}>{rt.code} · {rt.name}</option>)}
          </Select>
          <Select name="plan_id" label={t('tariffs.plan')} defaultValue={r.plan_id}>
            {plans.data?.filter((p) => p.status === 'actif').map((p) => <option key={p.id} value={p.id}>{p.code} · {p.name}</option>)}
          </Select>
          <Field name="campaign_code" label={t('booking.campaignCode')} defaultValue={r.campaign_code} maxLength={20} autoComplete="off" />
        </div>
        {canHere('reservation.override') && <Field name="override_reason" label={t('booking.overrideReason')} />}
      </Form>
      {preview.data && values && (
        <div className="space-y-2">
          <p role="status">
            {t('booking.previewTotals', {
              old: amount(preview.data.old_total, preview.data.currency),
              new: amount(preview.data.new_total, preview.data.currency),
              diff: amount(preview.data.difference, preview.data.currency),
            })}
          </p>
          <ErrorMessage error={apply.error} />
          <Button variant="primary" disabled={apply.isPending} onClick={() => apply.mutate(values)}>{t('booking.applyChange')}</Button>
        </div>
      )}
    </section>
  )
}

function RoomPanel({ reservation: r, onDone }: { reservation: Reservation; onDone: () => void }) {
  const { t } = useTranslation()
  const free = useHereQuery<FreeRoom[]>(
    `pms/free-rooms?${new URLSearchParams({ type: r.room_type_id, arrival: r.arrival, departure: r.departure, exclude: r.id })}`,
  )
  const assign = useOrgMutation<Reservation, string | null>((roomId) => ({
    path: `pms/reservations/${r.id}/assign-room`, here: true, body: { room_id: roomId },
  }), onDone)
  return (
    <section className="space-y-2 rounded border border-neutral-300 p-3">
      {free.data?.length === 0 && <p>{t('booking.noFreeRoom')}</p>}
      <ul className="flex flex-wrap gap-2">
        {free.data?.map((room) => (
          <li key={room.id}>
            <Button disabled={assign.isPending || room.id === r.room_id} onClick={() => assign.mutate(room.id)}>
              {room.number} · {t(`pms.cleanliness.${room.cleanliness}`)}
            </Button>
          </li>
        ))}
      </ul>
      {r.room_id && <Button onClick={() => assign.mutate(null)}>{t('booking.unassign')}</Button>}
      <ErrorMessage error={assign.error} />
    </section>
  )
}

function CancelPanel({ reservation: r, onDone }: { reservation: Reservation; onDone: () => void }) {
  const { t } = useTranslation()
  const { canHere } = useOrganisation()
  const close = useOrgMutation<Reservation, Record<string, string>>((v) => ({
    path: `pms/reservations/${r.id}/${v.kind}`, here: true, body: { reason: v.reason ?? '', waive: v.waive === 'on' },
  }), onDone)
  // Le serveur revérifie avec la date d'exploitation de l'hôtel.
  const [today] = useState(() => new Date().toISOString().slice(0, 10))
  const arrived = r.status === 'confirmee' && r.arrival <= today
  return (
    <section className="space-y-2 rounded border border-neutral-300 p-3">
      <p>{Number(r.penalty_now) > 0 ? t('booking.penaltyNow', { value: amount(r.penalty_now, r.currency) }) : t('booking.noPenalty')}</p>
      <Form onSubmit={(v) => close.mutate({ ...v, kind: 'cancel' })} pending={close.isPending} error={close.error} submit={t('booking.cancelNow')}>
        <Field name="reason" label={t('booking.cancelReason')} required />
        {Number(r.penalty_now) > 0 && canHere('reservation.override') && (
          <label className="flex gap-2"><input type="checkbox" name="waive" /> {t('booking.waive')}</label>
        )}
      </Form>
      {arrived && (
        <Button disabled={close.isPending} onClick={() => close.mutate({ kind: 'no-show', reason: '' })}>{t('booking.noShow')}</Button>
      )}
    </section>
  )
}
