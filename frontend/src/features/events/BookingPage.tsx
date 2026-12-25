import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useNavigate, useParams } from 'react-router'
import { Badge, Button, CardTitle, ErrorMessage, Field, Form } from '@/components/ui'
import { useHereQuery, useOrganisation, useOrgMutation } from '@/features/admin/api'
import { AdminPage } from '@/features/admin/shared'
import { Tick } from '@/features/maintenance/shared'
import { amount } from '@/features/socle/billing'
import { BookingFields, type Fields } from './BookingsPages'
import { STATUS_TONES, draftOf, emptySlot, period, ready, shown, slotBody, span, type Booking, type Options, type Slot, type SlotDraft } from './model'
import { QUOTE_TONES, type Quote } from './quote'
import { SlotFields, Warnings } from './SlotFields'

type Act = { path?: string; method?: string; body?: Record<string, unknown> }
const useAct = (id: string, onDone?: () => void) => useOrgMutation<Booking, Act>(({ path = '', method, body }) => ({ path: `events/bookings/${id}${path}`, here: true, method, body }), onDone)

/** E202 : le dossier. Ses acomptes et fiches viendront avec leurs lots. */
export function BookingPage() {
  const { t } = useTranslation()
  const { id = '' } = useParams()
  const { establishmentId, canHere } = useOrganisation()
  const found = useHereQuery<Booking>(`events/bookings/${id}`)
  const [editing, setEditing] = useState(false)
  if (!establishmentId) return <AdminPage title={t('menu.banquets.bookings')}><p>{t('context.chooseEstablishment')}</p></AdminPage>
  const row = found.data
  const editable = canHere('event.edit') && row !== undefined
  return (
    <AdminPage title={row?.title ?? t('menu.banquets.bookings')} back="/banquets/dossiers" loading={found.isPending} error={found.error}
      actions={editable && row.status !== 'perdu' && <Button onClick={() => setEditing(!editing)}>{t(editing ? 'common.cancel' : 'banquets.edit')}</Button>}>
      {row && (
        <>
          {editing ? <EditForm row={row} onDone={() => setEditing(false)} /> : <Summary row={row} />}
          <SlotsCard row={row} editable={editable && row.status !== 'perdu'} />
          <QuotesCard row={row} />
          {editable && row.status !== 'perdu' && <OptionCard row={row} />}
          {editable && <OutcomeCard row={row} />}
        </>
      )}
    </AdminPage>
  )
}

function Summary({ row }: { row: Booking }) {
  const { t } = useTranslation()
  const { canHere } = useOrganisation()
  const lines: [string, React.ReactNode][] = [
    [t('banquets.customer'), canHere('customer.view') ? <Link className="underline" to={`/clients/${row.customer_id}`}>{row.customer}</Link> : row.customer],
    [t('banquets.contactName'), [row.contact_name, row.contact_phone].filter(Boolean).join(' · ')],
    [t('banquets.type'), t(`banquets.types.${row.type}`)],
    [t('banquets.dates'), period(row)],
    [t('banquets.expected'), row.expected],
    [t('banquets.owner'), row.owner || t('banquets.noOwner')],
    [t('banquets.source'), row.source],
    [t('banquets.notes'), row.notes && <span className="whitespace-pre-line">{row.notes}</span>],
  ]
  return (
    <section className="space-y-3">
      <p className="flex flex-wrap items-center gap-2">
        <span>{row.number}</span>
        <Badge tone={STATUS_TONES[row.status]}>{t(`banquets.statuses.${row.status}`)}</Badge>
        {row.second_rank && <Badge tone="warning">{t('banquets.states.second_rang')}</Badge>}
      </p>
      {row.option_until && <p>{t('banquets.optionUntil', { date: shown(row.option_until) })}</p>}
      {row.lost_reason && <p>{t('banquets.lostBecause', { reason: row.lost_reason })}</p>}
      <dl className="grid gap-x-6 gap-y-2 sm:grid-cols-2">
        {lines.filter(([, value]) => value).map(([name, value]) => <div key={name}><dt className="text-sm text-neutral-600">{name}</dt><dd>{value}</dd></div>)}
      </dl>
      <p className="text-sm text-neutral-600">{t('banquets.createdBy', { date: shown(row.created_at), name: row.created_by })}</p>
    </section>
  )
}

function EditForm({ row, onDone }: { row: Booking; onDone: () => void }) {
  const { t } = useTranslation()
  const options = useHereQuery<Options>('events/options')
  const [customer, setCustomer] = useState<{ id: string; name: string } | null>({ id: row.customer_id, name: row.customer })
  const [value, setValue] = useState<Fields>({
    title: row.title, type: row.type, contact_name: row.contact_name, contact_phone: row.contact_phone, starts_on: row.starts_on, ends_on: row.ends_on,
    expected: String(row.expected), owner_id: row.owner_id ?? '', source: row.source, notes: row.notes,
  })
  const save = useAct(row.id, onDone)
  if (!options.data) return <ErrorMessage error={options.error} />
  return (
    <form className="form-grid" onSubmit={(e) => {
      e.preventDefault()
      save.mutate({ method: 'PUT', body: { ...value, version: row.version, customer_id: customer?.id, expected: Number(value.expected), owner_id: value.owner_id || null } })
    }}>
      <BookingFields value={value} onChange={setValue} customer={customer} onCustomer={setCustomer} options={options.data} />
      {row.slots.length > 0 && <p className="text-sm text-neutral-600">{t('banquets.expectedHelp')}</p>}
      <ErrorMessage error={save.error} />
      <Button type="submit" variant="primary" disabled={save.isPending || !customer}>{t('banquets.save')}</Button>
    </form>
  )
}

function SlotsCard({ row, editable }: { row: Booking; editable: boolean }) {
  const { t } = useTranslation()
  const [open, setOpen] = useState('')
  return (
    <section className="space-y-3">
      <CardTitle action={editable && <Button onClick={() => setOpen(open === 'new' ? '' : 'new')}>{t('banquets.addSlot')}</Button>}>{t('banquets.slots')}</CardTitle>
      {open === 'new' && <SlotForm row={row} onDone={() => setOpen('')} />}
      {row.slots.length === 0 && <p>{t('banquets.noSlot')}</p>}
      <ul className="divide-y">
        {row.slots.map((slot) => <SlotLine key={slot.id} row={row} slot={slot} editable={editable} open={open === slot.id} onToggle={() => setOpen(open === slot.id ? '' : slot.id)} />)}
      </ul>
    </section>
  )
}

function SlotLine({ row, slot, editable, open, onToggle }: { row: Booking; slot: Slot; editable: boolean; open: boolean; onToggle: () => void }) {
  const { t } = useTranslation()
  const act = useAct(row.id)
  const name = `${slot.space}, ${span(slot.starts_at, slot.ends_at)}`
  return (
    <li className="space-y-1 py-3">
      <p className="flex flex-wrap items-center gap-2"><strong>{slot.space}</strong> {span(slot.starts_at, slot.ends_at)} {slot.state === 'second_rang' && <Badge tone="warning">{t('banquets.states.second_rang')}</Badge>}</p>
      <p className="text-sm text-neutral-600">
        {[t(`banquets.layouts.${slot.layout}`), t('banquets.people', { count: slot.guests }), t('banquets.setupAndTeardown', { setup: slot.setup_minutes, teardown: slot.teardown_minutes }), ...slot.resources.map((r) => `${r.quantity} × ${r.name}`)].join(' · ')}
      </p>
      <Warnings names={slot.warnings} />
      {editable && (
        <p className="flex flex-wrap gap-2">
          <Button aria-label={t('banquets.moveNamed', { name })} onClick={onToggle}>{t(open ? 'common.cancel' : 'banquets.edit')}</Button>
          <Button aria-label={t('banquets.removeNamed', { name })} disabled={act.isPending} onClick={() => act.mutate({ path: `/slots/${slot.id}?version=${slot.version}`, method: 'DELETE' })}>{t('banquets.remove')}</Button>
        </p>
      )}
      <ErrorMessage error={act.error} />
      {open && <SlotForm row={row} slot={slot} onDone={onToggle} />}
    </li>
  )
}

function SlotForm({ row, slot, onDone }: { row: Booking; slot?: Slot; onDone: () => void }) {
  const { t } = useTranslation()
  const [draft, setDraft] = useState<SlotDraft>(() => (slot ? draftOf(slot) : emptySlot({ guests: String(row.expected), starts_at: `${row.starts_on}T18:00`, ends_at: `${row.starts_on}T23:00` })))
  const [second, setSecond] = useState(false)
  const save = useAct(row.id, onDone)
  return (
    <form className="form-grid" onSubmit={(e) => {
      e.preventDefault()
      const body = { ...slotBody(draft), second_rank: second }
      save.mutate(slot ? { path: `/slots/${slot.id}`, method: 'PUT', body: { ...body, version: slot.version } } : { path: '/slots', body })
    }}>
      <SlotFields draft={draft} onChange={setDraft} slotId={slot?.id} />
      {row.status === 'option' && <Tick label={t('banquets.acceptSecond')} checked={second} onChange={setSecond} />}
      <ErrorMessage error={save.error} />
      <Button type="submit" variant="primary" disabled={save.isPending || !ready(draft)}>{t('banquets.save')}</Button>
    </form>
  )
}

function QuotesCard({ row }: { row: Booking }) {
  const { t } = useTranslation()
  const { canHere } = useOrganisation()
  const navigate = useNavigate()
  const create = useOrgMutation<Quote>(() => ({ path: `events/bookings/${row.id}/quotes`, here: true }), (made) => navigate(`/banquets/devis/${made.id}`))
  const first = row.quotes.length === 0
  return (
    <section className="space-y-3">
      <CardTitle>{t('banquets.quote.all')}</CardTitle>
      {first && <p>{t('banquets.quote.none')}</p>}
      <ul className="divide-y">
        {row.quotes.map((q) => (
          <li key={q.id} className="py-2">
            <Link className="flex min-h-11 flex-wrap items-center gap-2 underline" to={`/banquets/devis/${q.id}`}>
              {t('banquets.quote.version', { number: q.number })} · {amount(q.total, q.currency)} <Badge tone={QUOTE_TONES[q.status]}>{t(`banquets.quote.statuses.${q.status}`)}</Badge>
            </Link>
          </li>
        ))}
      </ul>
      <ErrorMessage error={create.error} />
      {first && row.status !== 'perdu' && canHere('event_quote.create') && <Button variant="primary" disabled={create.isPending} onClick={() => create.mutate(undefined)}>{t('banquets.quote.prepare')}</Button>}
    </section>
  )
}

function OptionCard({ row }: { row: Booking }) {
  const { t } = useTranslation()
  const [second, setSecond] = useState(false)
  const act = useAct(row.id)
  const held = row.status === 'option'
  return (
    <section className="space-y-3">
      <CardTitle>{t('banquets.option')}</CardTitle>
      <p className="text-sm text-neutral-600">{t(held ? 'banquets.optionRunning' : row.slots.length ? 'banquets.optionHelp' : 'banquets.optionNeedsSlot')}</p>
      {row.slots.length > 0 && (
        <Form key={`${row.version}`} pending={act.isPending} error={act.error} submit={t(held ? 'banquets.extend' : 'banquets.takeOption')} onSubmit={(v) => act.mutate({ path: '/option', method: held ? 'PUT' : 'POST', body: { version: row.version, until: v.until, ...(held ? {} : { second_rank: second }) } })}>
          <Field name="until" type="datetime-local" label={t('banquets.until')} defaultValue={row.option_until ?? row.default_until} required />
          {!held && <Tick label={t('banquets.acceptSecond')} checked={second} onChange={setSecond} />}
        </Form>
      )}
      {held && <Button disabled={act.isPending} onClick={() => act.mutate({ path: `/option?version=${row.version}`, method: 'DELETE' })}>{t('banquets.release')}</Button>}
    </section>
  )
}

function OutcomeCard({ row }: { row: Booking }) {
  const { t } = useTranslation()
  const act = useAct(row.id)
  return (
    <section className="space-y-3">
      <CardTitle>{t('banquets.outcome')}</CardTitle>
      {row.status === 'perdu' ? (
        <>
          <p className="text-sm text-neutral-600">{t('banquets.reopenHelp')}</p>
          <ErrorMessage error={act.error} />
          <Button disabled={act.isPending} onClick={() => act.mutate({ path: '/reopen', body: { version: row.version } })}>{t('banquets.reopen')}</Button>
        </>
      ) : (
        <Form pending={act.isPending} error={act.error} submit={t('banquets.lose')} onSubmit={(v) => act.mutate({ path: '/lose', body: { version: row.version, reason: v.reason } })}>
          <p className="text-sm text-neutral-600">{t('banquets.loseHelp')}</p>
          <Field name="reason" label={t('banquets.loseReason')} maxLength={300} required />
        </Form>
      )}
    </section>
  )
}
