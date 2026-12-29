import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useNavigate, useParams } from 'react-router'
import { Badge, Button, CardTitle, ErrorMessage, Field, Form, LinkButton } from '@/components/ui'
import { GuestSummary } from '@/features/crm/GuestSummary'
import { useHereQuery, useOrganisation, useOrgMutation } from '@/features/admin/api'
import { AdminPage } from '@/features/admin/shared'
import { Tick } from '@/features/maintenance/shared'
import { amount } from '@/features/socle/billing'
import { showDates } from '@/lib/dates'
import { BookingFields, type Fields } from './BookingsPages'
import { InvoiceLink } from './AccountPage'
import { DepositsCard } from './DepositsCard'
import { OPEN, SERVED, STATUS_TONES, draftOf, emptySlot, period, ready, shown, slotBody, span, type Booking, type Contract, type Options, type Slot, type SlotDraft } from './model'
import { QUOTE_TONES, type Quote } from './quote'
import { SlotFields, Warnings } from './SlotFields'

type Act = { path?: string; method?: string; body?: Record<string, unknown> }
const useAct = (id: string, onDone?: () => void) => useOrgMutation<Booking, Act>(({ path = '', method, body }) => ({ path: `events/bookings/${id}${path}`, here: true, method, body }), onDone)

/** E202 : le dossier, de la demande à la facture. */
export function BookingPage() {
  const { t } = useTranslation()
  const { id = '' } = useParams()
  const { establishmentId, canHere } = useOrganisation()
  const found = useHereQuery<Booking>(`events/bookings/${id}`)
  const [editing, setEditing] = useState(false)
  if (!establishmentId) return <AdminPage title={t('menu.banquets.bookings')}><p>{t('context.chooseEstablishment')}</p></AdminPage>
  const row = found.data
  const open = row !== undefined && OPEN.includes(row.status)
  const editable = canHere('event.edit') && open
  return (
    <AdminPage title={row?.title ?? t('menu.banquets.bookings')} back="/banquets/dossiers" loading={found.isPending} error={found.error}
      actions={(
        <>
          {row?.contract && row.status !== 'annule' && row.status !== 'perdu' && (canHere('event_sheet.edit') || canHere('event_sheet.execute')) && <LinkButton to={`/banquets/fiches/${id}`}>{t('banquets.sheet.title')}</LinkButton>}
          {row && row.status !== 'perdu' && <LinkButton to={`/banquets/dossiers/${id}/chambres`}>{t('banquets.lodging.title')}</LinkButton>}
          {row?.contract && row.status !== 'annule' && row.status !== 'perdu' && canHere('event.bill') && <LinkButton to={`/banquets/dossiers/${id}/compte`}>{t('banquets.account.title')}</LinkButton>}
          {row && SERVED.includes(row.status) && <LinkButton to={`/banquets/dossiers/${id}/consommations`}>{t('banquets.tab.title')}</LinkButton>}
          {row?.contract && SERVED.includes(row.status) && canHere('event.bill') && <LinkButton to={`/banquets/dossiers/${id}/bilan`}>{t('banquets.review.title')}</LinkButton>}
          {editable && <Button onClick={() => setEditing(!editing)}>{t(editing ? 'common.cancel' : 'banquets.edit')}</Button>}
        </>
      )}>
      {row && (
        <>
          {editing && editable ? <EditForm row={row} onDone={() => setEditing(false)} /> : <Summary row={row} />}
          <SlotsCard row={row} editable={editable} />
          <QuotesCard row={row} />
          {row.contract && <DepositsCard row={row} contract={row.contract} />}
          {row.status === 'confirme' && editable && <GuaranteeCard key={`g${row.version}`} row={row} />}
          {(row.status === 'demande' || row.status === 'option') && row.contract && canHere('event.confirm') && <ConfirmCard row={row} contract={row.contract} />}
          {editable && row.status !== 'confirme' && <OptionCard row={row} />}
          {open && row.contract?.penalty && canHere('event.cancel') && <CancelCard row={row} contract={row.contract} />}
          {editable && row.status !== 'confirme' && <LoseCard row={row} />}
          {canHere('event.edit') && (row.status === 'perdu' || (row.status === 'clos' && row.invoice?.status === 'annulee')) && <ReopenCard row={row} />}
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
      <GuestSummary customerId={row.customer_id} use="evenement" />
      {row.option_until && <p>{t('banquets.optionUntil', { date: shown(row.option_until) })}</p>}
      {row.confirmed_at && <p>{t('banquets.confirmed.by', { date: shown(row.confirmed_at), name: row.confirmed_by })} {t('banquets.confirmed.guests', { count: row.guaranteed ?? 0 })}</p>}
      {row.unpaid_reason && <p>{t('banquets.confirmed.unpaid', { reason: row.unpaid_reason })}</p>}
      {row.cancelled_at && <p>{t('banquets.cancelled.because', { date: shown(row.cancelled_at), reason: row.cancel_reason })}</p>}
      {row.penalty_invoice && <InvoiceLink invoice={row.penalty_invoice} label={t('banquets.cancelled.penalty')} />}
      {row.invoice && <InvoiceLink invoice={row.invoice} label={t('banquets.account.finalInvoice')} />}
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
      {first && OPEN.includes(row.status) && canHere('event_quote.create') && <Button variant="primary" disabled={create.isPending} onClick={() => create.mutate(undefined)}>{t('banquets.quote.prepare')}</Button>}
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

function ConfirmCard({ row, contract }: { row: Booking; contract: Contract }) {
  const { t } = useTranslation()
  const { canHere } = useOrganisation()
  const act = useAct(row.id)
  const missing = Number(contract.missing) > 0
  const allowed = !missing || canHere('event.override')
  return (
    <section className="space-y-3">
      <CardTitle>{t('banquets.confirmed.title')}</CardTitle>
      <p>{missing ? t('banquets.confirmed.missing', { value: amount(contract.missing, contract.currency) }) : t('banquets.confirmed.ready')}</p>
      {missing && !allowed && <p className="text-sm text-neutral-600">{t('banquets.confirmed.askManager')}</p>}
      {allowed && (
        <Form pending={act.isPending} error={act.error} submit={t(missing ? 'banquets.confirmed.withoutDeposit' : 'banquets.confirmed.confirm')} onSubmit={(v) => act.mutate({ path: '/confirm', body: { version: row.version, reason: v.reason ?? '' } })}>
          {missing && <Field name="reason" label={t('banquets.confirmed.reason')} maxLength={300} required />}
        </Form>
      )}
    </section>
  )
}

function GuaranteeCard({ row }: { row: Booking }) {
  const { t } = useTranslation()
  const act = useAct(row.id)
  return (
    <section className="space-y-3">
      <CardTitle>{t('banquets.confirmed.guaranteed')}</CardTitle>
      <p className="text-sm text-neutral-600">{t('banquets.confirmed.guaranteedHelp', { date: showDates(row.guaranteed_until) })}</p>
      <Form pending={act.isPending} error={act.error} submit={t('banquets.save')} onSubmit={(v) => act.mutate({ path: '/guaranteed', body: { version: row.version, guests: Number(v.guests) } })}>
        <Field name="guests" type="number" min={1} label={t('banquets.guests')} defaultValue={row.guaranteed ?? ''} required />
      </Form>
    </section>
  )
}

function CancelCard({ row, contract }: { row: Booking; contract: Contract }) {
  const { t } = useTranslation()
  const { canHere } = useOrganisation()
  const [waive, setWaive] = useState(false)
  const act = useAct(row.id)
  const penalty = contract.penalty!
  const due = Number(penalty.amount) > 0
  const value = amount(penalty.amount, contract.currency)
  return (
    <section className="space-y-3">
      <CardTitle>{t('banquets.cancelled.title')}</CardTitle>
      <p>{due ? t('banquets.cancelled.cost', { count: penalty.days, value }) : t('banquets.cancelled.free', { count: penalty.days })}</p>
      <p className="text-sm text-neutral-600">{t('banquets.cancelled.help')}</p>
      <Form pending={act.isPending} error={act.error} submit={t(due && !waive ? 'banquets.cancelled.withPenalty' : 'banquets.cancelled.cancel', { value })} onSubmit={(v) => act.mutate({ path: '/cancel', body: { version: row.version, reason: v.reason, waive: due && waive } })}>
        <Field name="reason" label={t('banquets.cancelled.reason')} maxLength={300} required />
        {due && canHere('event.override') && <Tick label={t('banquets.cancelled.waive')} checked={waive} onChange={setWaive} />}
      </Form>
    </section>
  )
}

function LoseCard({ row }: { row: Booking }) {
  const { t } = useTranslation()
  const act = useAct(row.id)
  return (
    <section className="space-y-3">
      <CardTitle>{t('banquets.outcome')}</CardTitle>
      <Form pending={act.isPending} error={act.error} submit={t('banquets.lose')} onSubmit={(v) => act.mutate({ path: '/lose', body: { version: row.version, reason: v.reason } })}>
        <p className="text-sm text-neutral-600">{t('banquets.loseHelp')}</p>
        <Field name="reason" label={t('banquets.loseReason')} maxLength={300} required />
      </Form>
    </section>
  )
}

function ReopenCard({ row }: { row: Booking }) {
  const { t } = useTranslation()
  const act = useAct(row.id)
  const lost = row.status === 'perdu'
  return (
    <section className="space-y-3">
      <CardTitle>{t('banquets.outcome')}</CardTitle>
      <p className="text-sm text-neutral-600">{t(lost ? 'banquets.reopenHelp' : 'banquets.account.reopenHelp')}</p>
      <ErrorMessage error={act.error} />
      <Button disabled={act.isPending} onClick={() => act.mutate({ path: '/reopen', body: { version: row.version } })}>{t(lost ? 'banquets.reopen' : 'banquets.account.reopen')}</Button>
    </section>
  )
}
