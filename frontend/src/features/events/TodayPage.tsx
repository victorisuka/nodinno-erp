import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { Badge, Button, CardTitle, ErrorMessage, Field, Form } from '@/components/ui'
import { useHereQuery, useOrganisation } from '@/features/admin/api'
import { AdminPage, Select } from '@/features/admin/shared'
import { Tick } from '@/features/maintenance/shared'
import { cn } from '@/lib/utils'
import { showDates } from '@/lib/dates'
import { STATUS_TONES, addDays, hourOf, shown, span } from './model'
import { decimal } from './quote'
import { ReturnFields } from './ReturnFields'
import { useBookingAct, type Today, type TodayEvent, type TodaySlot } from './sheet'

/** E205 : les événements du jour, sur tablette. L'écran se relit seul chaque minute. */
export function TodayPage() {
  const { t } = useTranslation()
  const { establishmentId } = useOrganisation()
  const [day, setDay] = useState('')
  const found = useHereQuery<Today>(day ? `events/today?day=${day}` : 'events/today', true, 60_000)
  const title = t('menu.banquets.today')
  if (!establishmentId) return <AdminPage title={title}><p>{t('context.chooseEstablishment')}</p></AdminPage>
  const data = found.data
  return (
    <AdminPage title={title} loading={found.isPending} error={data ? null : found.error}>
      {data && (
        <>
          <ErrorMessage error={found.error} />
          <div className="flex flex-wrap items-center gap-2">
            <Button className="min-h-11" onClick={() => setDay(addDays(data.day, -1))}>{t('common.previous')}</Button>
            <strong>{showDates(data.day)}</strong>
            <Button className="min-h-11" onClick={() => setDay(addDays(data.day, 1))}>{t('common.next')}</Button>
            {data.day !== data.today && <Button className="min-h-11" onClick={() => setDay('')}>{t('banquets.today')}</Button>}
            <span className="text-sm text-neutral-600">{t('banquets.dayJ.readAt', { time: hourOf(data.now) })}</span>
          </div>
          {data.events.length === 0 && <p>{t('banquets.dayJ.none')}</p>}
          {data.events.map((row) => <EventCard key={row.id} row={row} data={data} />)}
        </>
      )}
    </AdminPage>
  )
}

function EventCard({ row, data }: { row: TodayEvent; data: Today }) {
  const { t } = useTranslation()
  const act = useBookingAct(row.id)
  const began = data.today >= row.starts_on
  const running = row.status === 'en_cours'
  return (
    <section className="space-y-4">
      <div className="space-y-1">
        <CardTitle action={<Badge tone={STATUS_TONES[row.status]}>{t(`banquets.statuses.${row.status}`)}</Badge>}>
          <Link className="underline" to={`/banquets/fiches/${row.id}`}>{row.title}</Link>
        </CardTitle>
        <p>{t('banquets.sheet.guests', { count: row.guaranteed })} · {row.customer}</p>
        {row.contact_name && <p>{t('banquets.sheet.contact', { name: row.contact_name })} {row.contact_phone && <a className="underline" href={`tel:${row.contact_phone}`}>{row.contact_phone}</a>}</p>}
        {row.present !== null && <p>{t('banquets.account.present', { count: row.present })}</p>}
      </div>
      {row.sheet_number === null && <p className="text-sm text-red-700">{t('banquets.dayJ.noSheet')}</p>}
      {row.stale && <p className="text-sm text-amber-800">{t('banquets.sheet.staleHelp')}</p>}
      {row.waiting.length > 0 && row.status !== 'termine' && <p className="text-sm text-amber-800">{t('banquets.sheet.waiting', { teams: row.waiting.map((team) => t(`banquets.sheet.teams.${team}`)).join(', ') })}</p>}
      {row.tab.level && row.tab.level !== 'libre' && <p className="text-sm text-amber-800">{t(`banquets.dayJ.tab.${row.tab.level}`)}</p>}
      {row.status === 'termine' && row.tab.open_orders > 0 && <p className="text-sm text-amber-800">{t('banquets.dayJ.openOrders', { count: row.tab.open_orders })}</p>}
      <ul className="divide-y">{row.slots.map((slot) => <Place key={`${slot.id}-${slot.version}`} id={row.id} slot={slot} running={running} />)}</ul>
      {row.steps.length > 0 && <Steps row={row} />}
      <ErrorMessage error={act.error} />
      {row.status === 'confirme' && began && <Button variant="primary" className="min-h-11" disabled={act.isPending} onClick={() => act.mutate({ path: '/start', body: { version: row.version } })}>{t('banquets.dayJ.start')}</Button>}
      {(running || row.status === 'termine') && <Consumption row={row} services={data.services} />}
      {(running || row.status === 'termine') && <End key={row.version} row={row} />}
    </section>
  )
}

function Place({ id, slot, running }: { id: string; slot: TodaySlot; running: boolean }) {
  const { t } = useTranslation()
  const [open, setOpen] = useState(false)
  const act = useBookingAct(id, () => setOpen(false))
  return (
    <li className="space-y-2 py-2">
      <p className="flex flex-wrap items-center gap-2">
        <strong>{slot.space}</strong> {span(slot.starts_at, slot.ends_at)}
        {slot.over && <Badge tone="critical">{t('banquets.dayJ.over')}</Badge>}
        {running && <Button className="min-h-11" aria-label={t('banquets.dayJ.extendNamed', { name: slot.space })} onClick={() => setOpen(!open)}>{t(open ? 'common.cancel' : 'banquets.dayJ.extend')}</Button>}
      </p>
      {slot.next_at && <p className={cn('text-sm', slot.threatened ? 'font-semibold text-red-700' : 'text-neutral-600')}>{t(slot.threatened ? 'banquets.dayJ.threatened' : 'banquets.dayJ.next', { date: shown(slot.next_at) })}</p>}
      {open && (
        <Form pending={act.isPending} error={act.error} submit={t('banquets.dayJ.extend')} onSubmit={(v) => act.mutate({ path: '/extend', body: { slot_id: slot.id, version: slot.version, ends_at: v.ends_at } })}>
          <Field type="datetime-local" name="ends_at" label={t('banquets.dayJ.newEnd')} defaultValue={slot.ends_at} min={slot.ends_at} required />
        </Form>
      )}
    </li>
  )
}

function Steps({ row }: { row: TodayEvent }) {
  const { t } = useTranslation()
  const act = useBookingAct(row.id)
  const live = row.status !== 'termine'
  return (
    <div className="space-y-1">
      <h3 className="text-sm font-semibold">{t('banquets.sheet.kinds.etape')}</h3>
      <ErrorMessage error={act.error} />
      <ul className="divide-y">
        {row.steps.map((step) => (
          <li key={step.key} className="flex flex-wrap items-center gap-2">
            <fieldset disabled={!live}><Tick label={`${shown(step.starts_at)} ${step.label}`} checked={!!step.done} onChange={(done) => act.mutate({ path: '/sheet/steps', body: { key: step.key, done } })} /></fieldset>
            {step.team && <span className="text-sm text-neutral-600">{t(`banquets.sheet.teams.${step.team as 'salle'}`)}</span>}
            {step.late && live && <Badge tone="critical">{t('banquets.dayJ.late')}</Badge>}
            {step.done && <span className="text-sm text-neutral-600">{t('banquets.sheet.doneBy', { name: step.done.by, date: shown(step.done.at) })}</span>}
          </li>
        ))}
      </ul>
    </div>
  )
}

function Consumption({ row, services }: { row: TodayEvent; services: Today['services'] }) {
  const { t } = useTranslation()
  const [round, setRound] = useState(0)
  const act = useBookingAct(row.id, () => setRound((n) => n + 1))
  return (
    <div className="space-y-2">
      <h3 className="text-sm font-semibold">{t('banquets.dayJ.extras')}</h3>
      {row.extras.length > 0 && <ul>{row.extras.map((x) => <li key={x.id}>{x.quantity.replace('.', ',')} × {x.label}</li>)}</ul>}
      {services.length === 0 ? <p className="text-sm">{t('banquets.dayJ.noService')}</p> : (
        <Form key={round} pending={act.isPending} error={act.error} submit={t('banquets.dayJ.consume')} onSubmit={(v) => act.mutate({ path: '/consumptions', body: { service_id: v.service_id, quantity: decimal(v.quantity) } })}>
          <p className="text-sm text-neutral-600">{t('banquets.dayJ.extrasHelp')}</p>
          <Select name="service_id" label={t('banquets.dayJ.service')} required defaultValue="">
            <option value="" disabled>{t('banquets.choose')}</option>
            {services.map((s) => <option key={s.id} value={s.id}>{s.label}</option>)}
          </Select>
          <Field name="quantity" label={t('banquets.quote.quantity')} inputMode="decimal" defaultValue="1" required />
        </Form>
      )}
    </div>
  )
}

function End({ row }: { row: TodayEvent }) {
  const { t } = useTranslation()
  const act = useBookingAct(row.id)
  const [back, setBack] = useState({ returned: row.returned, note: row.return_note })
  const asks = row.needs_return || row.returned
  return (
    <div className="space-y-2">
      <h3 className="text-sm font-semibold">{t('banquets.account.end')}</h3>
      <Form pending={act.isPending} error={act.error} submit={t(row.status === 'termine' ? 'banquets.account.correct' : 'banquets.account.finish')}
        onSubmit={(v) => act.mutate({ path: '/end', body: { version: row.version, present: Number(v.present), ...(asks && { returned: back.returned, return_note: back.note }) } })}>
        <Field name="present" type="number" min={0} label={t('banquets.account.presentLabel')} defaultValue={row.present ?? ''} required />
        {asks && <ReturnFields value={back} onChange={setBack} />}
      </Form>
    </div>
  )
}
