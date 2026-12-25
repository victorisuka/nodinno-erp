import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useNavigate, useSearchParams } from 'react-router'
import { Badge, Button, ErrorMessage, Field, LinkButton } from '@/components/ui'
import { useHereQuery, useOrganisation, useOrgMutation } from '@/features/admin/api'
import { AdminPage, Select } from '@/features/admin/shared'
import { Area, Pager, Tick } from '@/features/maintenance/shared'
import { CustomerChooser } from '@/features/pms/ReservationsPages'
import { STATUSES, STATUS_TONES, TYPES, dayOf, emptySlot, period, ready, shown, slotBody, type Booking, type BookingPage, type BookingRow, type Options, type SlotDraft } from './model'
import { SlotFields } from './SlotFields'

/** E201 : tous les dossiers ; E208 : les options, la plus proche de son échéance d'abord. */
export function BookingsPage() {
  const { t } = useTranslation()
  const { establishmentId, canHere } = useOrganisation()
  const [params, setParams] = useSearchParams()
  const [search, setSearch] = useState('')
  const [owner, setOwner] = useState('')
  const [from, setFrom] = useState('')
  const [page, setPage] = useState(1)
  const status = (STATUSES as string[]).includes(params.get('statut') ?? '') ? params.get('statut')! : ''
  const asked = new URLSearchParams(Object.entries({ status, search: search.trim(), owner, start: from, page: String(page) }).filter(([, v]) => v))
  const options = useHereQuery<Options>('events/options')
  const list = useHereQuery<BookingPage>(`events/bookings?${asked}`)
  const title = t('menu.banquets.bookings')
  if (!establishmentId) return <AdminPage title={title}><p>{t('context.chooseEstablishment')}</p></AdminPage>
  const reset = (change: () => void) => { setPage(1); change() }
  return (
    <AdminPage title={title} loading={options.isPending} error={options.error} actions={canHere('event.create') && <LinkButton variant="primary" to="/banquets/dossiers/nouveau">{t('banquets.new')}</LinkButton>}>
      <div role="tablist" className="tabs">
        {['', ...STATUSES].map((name) => <button key={name} type="button" role="tab" className="tab" aria-selected={status === name} onClick={() => reset(() => setParams(name ? { statut: name } : {}, { replace: true }))}>{name ? t(`banquets.tabs.${name}`) : t('common.all')}</button>)}
      </div>
      <div className="flex flex-wrap items-end gap-3">
        <Field type="search" label={t('banquets.search')} value={search} onChange={(e) => reset(() => setSearch(e.target.value))} />
        <Field type="date" label={t('banquets.from')} value={from} onChange={(e) => reset(() => setFrom(e.target.value))} />
        <Select label={t('banquets.owner')} value={owner} onChange={(e) => reset(() => setOwner(e.target.value))}>
          <option value="">{t('common.all')}</option>
          {options.data?.owners.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
        </Select>
      </div>
      <ErrorMessage error={list.error} />
      {list.data?.results.length === 0 && <p>{t('banquets.none')}</p>}
      {list.data && list.data.results.length > 0 && <ul className="divide-y">{list.data.results.map((row) => <BookingLine key={row.id} row={row} />)}</ul>}
      <Pager page={page} next={list.data?.next} onPage={setPage} />
    </AdminPage>
  )
}

function BookingLine({ row }: { row: BookingRow }) {
  const { t } = useTranslation()
  return (
    <li className="space-y-1 py-3">
      <p className="flex flex-wrap items-center gap-2">
        <Link className="font-semibold underline" to={`/banquets/dossiers/${row.id}`}>{row.title}</Link>
        <Badge tone={STATUS_TONES[row.status]}>{t(`banquets.statuses.${row.status}`)}</Badge>
        {row.second_rank && <Badge tone="warning">{t('banquets.states.second_rang')}</Badge>}
      </p>
      <p className="text-sm text-neutral-600">
        {[row.number, row.customer, period(row), row.spaces.join(', '), t('banquets.people', { count: row.expected }), row.owner].filter(Boolean).join(' · ')}
      </p>
      {row.option_until && <p className="text-sm">{t('banquets.optionUntil', { date: shown(row.option_until) })}</p>}
    </li>
  )
}

export type Fields = {
  title: string; type: BookingRow['type']; contact_name: string; contact_phone: string; starts_on: string; ends_on: string
  expected: string; owner_id: string; source: string; notes: string
}

export function BookingFields({ value, onChange, customer, onCustomer, options, dates = true }: {
  value: Fields; onChange: (value: Fields) => void
  customer: { id: string; name: string } | null; onCustomer: (customer: { id: string; name: string } | null) => void
  options: Options; /** Faux quand le créneau donne la date. */ dates?: boolean
}) {
  const { t } = useTranslation()
  const { canHere } = useOrganisation()
  const bind = (name: keyof Fields) => ({ value: value[name], onChange: (e: { target: { value: string } }) => onChange({ ...value, [name]: e.target.value }) })
  // Une personne qui ne suit plus de dossier reste montrée sur les siens.
  const gone = value.owner_id && !options.owners.some((p) => p.id === value.owner_id)
  return (
    <>
      <div className="space-y-1">
        <CustomerChooser label={t('banquets.customer')} chosen={customer} onChoose={onCustomer} />
        {!customer && canHere('customer.create') && <Link className="text-sm underline" to="/clients">{t('banquets.newCustomer')}</Link>}
      </div>
      <Field label={t('banquets.title')} maxLength={150} required {...bind('title')} />
      <Select label={t('banquets.type')} {...bind('type')}>{TYPES.map((name) => <option key={name} value={name}>{t(`banquets.types.${name}`)}</option>)}</Select>
      <Field type="number" min={1} label={t('banquets.expected')} required {...bind('expected')} />
      {dates && <Field type="date" label={t('banquets.startsOn')} required {...bind('starts_on')} />}
      {dates && <Field type="date" label={t('banquets.endsOn')} min={value.starts_on} required {...bind('ends_on')} />}
      <Field label={t('banquets.contactName')} maxLength={150} {...bind('contact_name')} />
      <Field type="tel" label={t('banquets.contactPhone')} maxLength={30} {...bind('contact_phone')} />
      <Select label={t('banquets.owner')} {...bind('owner_id')}>
        <option value="">{t('banquets.noOwner')}</option>
        {gone && <option value={value.owner_id}>{t('banquets.formerOwner')}</option>}
        {options.owners.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
      </Select>
      <Field label={t('banquets.source')} maxLength={80} {...bind('source')} />
      <Area label={t('banquets.notes')} maxLength={4000} {...bind('notes')} />
    </>
  )
}

/** Nouvelle demande, avec le créneau tracé sur le calendrier s'il y en a un. */
export function NewBookingPage() {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const [params] = useSearchParams()
  const { establishmentId } = useOrganisation()
  const options = useHereQuery<Options>('events/options')
  const [customer, setCustomer] = useState<{ id: string; name: string } | null>(null)
  const [withSlot, setWithSlot] = useState(true)
  const [slot, setSlot] = useState<SlotDraft>(() => emptySlot({ space_id: params.get('space') ?? '', starts_at: params.get('start') ?? '', ends_at: params.get('end') ?? '' }))
  const [value, setValue] = useState<Fields>({ title: '', type: 'mariage', contact_name: '', contact_phone: '', starts_on: '', ends_on: '', expected: '', owner_id: '', source: '', notes: '' })
  const draft = { ...slot, guests: value.expected }
  const create = useOrgMutation<Booking, void>(() => ({
    path: 'events/bookings',
    here: true,
    body: {
      ...value, customer_id: customer?.id, expected: Number(value.expected), owner_id: value.owner_id || null,
      ...(withSlot ? { starts_on: dayOf(draft.starts_at), ends_on: dayOf(draft.starts_at), slot: slotBody(draft) } : {}),
    },
  }), (made) => navigate(`/banquets/dossiers/${made.id}`, { replace: true }))
  const title = t('banquets.new')
  if (!establishmentId) return <AdminPage title={title}><p>{t('context.chooseEstablishment')}</p></AdminPage>
  return (
    <AdminPage title={title} back="/banquets/dossiers" loading={options.isPending} error={options.error}>
      {options.data && (
        <form className="form-grid" onSubmit={(e) => { e.preventDefault(); create.mutate() }}>
          <BookingFields value={value} onChange={setValue} customer={customer} onCustomer={setCustomer} options={options.data} dates={!withSlot} />
          <Tick label={t('banquets.withSlot')} checked={withSlot} onChange={setWithSlot} />
          {withSlot && <SlotFields draft={draft} onChange={setSlot} guestsAbove />}
          <p className="text-sm text-neutral-600">{t('banquets.requestHelp')}</p>
          <ErrorMessage error={create.error} />
          <Button type="submit" variant="primary" disabled={create.isPending || !customer || (withSlot && !ready(draft))}>{t('banquets.create')}</Button>
        </form>
      )}
    </AdminPage>
  )
}
