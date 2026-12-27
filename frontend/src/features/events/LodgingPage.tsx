import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useParams } from 'react-router'
import type { components } from '@/api/schema'
import { Badge, Button, CardTitle, ErrorMessage, Field, type Tone } from '@/components/ui'
import { useHereQuery, useOrganisation, useOrgMutation } from '@/features/admin/api'
import { AdminPage, Select } from '@/features/admin/shared'
import { amount } from '@/features/socle/billing'
import { showDates } from '@/lib/dates'
import { OPEN, STATUS_TONES, addDays, type Booking } from './model'

type Schemas = components['schemas']
type Lodging = Schemas['Lodging']
type Demand = Schemas['LodgingRequest']
type Line = Schemas['LodgingLine']
type Act = { path?: string; method?: string; body: Record<string, unknown> }
type Draft = { key: string; room_type_id: string; plan_id: string; arrival: string; departure: string; rooms: string; adults: string; price: string; granted: number }

const TONES: Record<Demand['status'], Tone> = { prevu: 'neutral', accorde: 'good', partiel: 'warning', refuse: 'critical' }
const BILLINGS: Demand['billing'][] = ['responsable', 'occupant', 'mixte']
const useAct = (id: string, onDone?: () => void) => useOrgMutation<Lodging, Act>(({ path = '', method, body }) => ({ path: `events/bookings/${id}/lodging${path}`, here: true, method, body }), onDone)
const nights = (row: { arrival: string; departure: string }) => `${showDates(row.arrival)} → ${showDates(row.departure)}`

/** E206 : chambres demandées, accordées, prises et restantes. L'hôtel seul tient les réservations. */
export function LodgingPage() {
  const { t } = useTranslation()
  const { id = '' } = useParams()
  const { establishmentId, canHere } = useOrganisation()
  const booking = useHereQuery<Booking>(`events/bookings/${id}`)
  const found = useHereQuery<Lodging>(`events/bookings/${id}/lodging`)
  const [editing, setEditing] = useState(false)
  if (!establishmentId) return <AdminPage title={t('banquets.lodging.title')}><p>{t('context.chooseEstablishment')}</p></AdminPage>
  const row = booking.data
  const data = found.data
  const editable = row !== undefined && data !== undefined && data.available && canHere('event.edit') && (OPEN.includes(row.status) || row.status === 'en_cours')
  const form = editable && (editing || !data.lodging)
  return (
    <AdminPage title={row ? t('banquets.lodging.named', { title: row.title }) : t('banquets.lodging.title')} back={`/banquets/dossiers/${id}`} loading={booking.isPending || found.isPending} error={booking.error ?? found.error}
      actions={editable && data.lodging && <Button onClick={() => setEditing(!editing)}>{t(editing ? 'common.cancel' : 'banquets.edit')}</Button>}>
      {row && data && (
        <>
          <p className="flex flex-wrap items-center gap-2">
            <span>{row.number}</span> <Badge tone={STATUS_TONES[row.status]}>{t(`banquets.statuses.${row.status}`)}</Badge>
          </p>
          {!data.available && <p>{t('banquets.lodging.unavailable')}</p>}
          {data.quoted.length > 0 && <p className="text-sm text-neutral-600">{t('banquets.lodging.quoted', { lines: data.quoted.map((q) => `${q.quantity.replace('.', ',')} × ${q.label}`).join(', ') })}</p>}
          {form ? <DemandForm key={data.lodging?.version ?? 0} booking={row} data={data} onDone={() => setEditing(false)} /> : data.lodging && <DemandCard booking={row} data={data} demand={data.lodging} editable={editable} />}
          {!data.lodging && !form && <p>{t('banquets.lodging.none')}</p>}
          {data.situation.length > 0 && <SituationCard booking={row} data={data} editable={editable} />}
        </>
      )}
    </AdminPage>
  )
}

function DemandCard({ booking, data, demand, editable }: { booking: Booking; data: Lodging; demand: Demand; editable: boolean }) {
  const { t } = useTranslation()
  const act = useAct(booking.id)
  const missing = data.lines.reduce((sum, line) => sum + line.rooms - line.granted, 0)
  const sold = booking.status === 'confirme' || booking.status === 'en_cours'
  return (
    <section className="space-y-3">
      <CardTitle action={<Badge tone={TONES[demand.status]}>{t(`banquets.lodging.statuses.${demand.status}`)}</Badge>}>{t('banquets.lodging.asked')}</CardTitle>
      {demand.answer && <p role="alert" className="text-red-700">{demand.answer}</p>}
      <ul className="divide-y">
        {data.lines.map((line) => <DemandLine key={line.id} line={line} answered={demand.asked_at !== null} />)}
      </ul>
      <p>{t('banquets.lodging.releaseOn', { date: showDates(demand.release_on) })}</p>
      <p className="text-sm text-neutral-600">{t(`banquets.lodging.billings.${demand.billing}`)}</p>
      {!sold && editable && <p className="text-sm text-neutral-600">{t('banquets.lodging.afterConfirmation')}</p>}
      {sold && editable && missing > 0 && (
        <Button variant="primary" disabled={act.isPending} onClick={() => act.mutate({ path: '/ask', body: { version: demand.version } })}>
          {t(demand.asked_at ? 'banquets.lodging.askRest' : 'banquets.lodging.ask', { count: missing })}
        </Button>
      )}
      <ErrorMessage error={act.error} />
    </section>
  )
}

function DemandLine({ line, answered }: { line: Line; answered: boolean }) {
  const { t } = useTranslation()
  return (
    <li className="space-y-1 py-2">
      <p><strong>{line.rooms} × {line.room_type}</strong> · {nights(line)}</p>
      <p className="text-sm text-neutral-600">
        {[line.plan, t('banquets.lodging.adultsShown', { count: line.adults }), t('banquets.lodging.perNight', { value: amount(line.price, line.currency) })].join(' · ')}
      </p>
      {answered && <p className={line.granted < line.rooms ? 'text-amber-800' : 'text-emerald-700'}>{t('banquets.lodging.granted', { count: line.granted, rooms: line.rooms })}</p>}
      {line.released > 0 && <p className="text-sm">{t('banquets.lodging.released', { count: line.released })}</p>}
      {line.reason && <p className="text-sm">{line.reason}</p>}
    </li>
  )
}

function SituationCard({ booking, data, editable }: { booking: Booking; data: Lodging; editable: boolean }) {
  const { t } = useTranslation()
  const { canHere } = useOrganisation()
  const act = useAct(booking.id)
  const columns = ['held', 'named', 'unnamed', 'arrived', 'freed'] as const
  return (
    <section className="space-y-3">
      <CardTitle>{t('banquets.lodging.situation')}</CardTitle>
      <p className="text-sm text-neutral-600">{t('banquets.lodging.situationHelp')}</p>
      <div className="overflow-x-auto">
        <table className="w-full text-left">
          <thead><tr><th>{t('pms.type')}</th><th>{t('banquets.lodging.nights')}</th>{columns.map((c) => <th key={c} className="text-right">{t(`banquets.lodging.columns.${c}`)}</th>)}</tr></thead>
          <tbody>
            {data.situation.map((line) => (
              <tr key={`${line.room_type}${line.arrival}${line.departure}`} className="border-t">
                <td className="py-2">{line.room_type}</td><td>{nights(line)}</td>
                {columns.map((c) => <td key={c} className="text-right tabular-nums">{line[c]}</td>)}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {data.groups.map((group) => (
        <p key={group.id}>{t('banquets.lodging.group')} {canHere('reservation.view') ? <Link className="underline" to={`/groupes/${group.id}`}>{group.number}</Link> : group.number}</p>
      ))}
      {editable && data.lodging && data.unnamed > 0 && (
        <Button disabled={act.isPending} onClick={() => {
          if (window.confirm(t('banquets.lodging.giveBackConfirm', { count: data.unnamed }))) act.mutate({ path: '/release', body: { version: data.lodging?.version } })
        }}>{t('banquets.lodging.giveBack', { count: data.unnamed })}</Button>
      )}
      <ErrorMessage error={act.error} />
    </section>
  )
}

const draftOf = (line: Line): Draft => ({
  key: line.id, room_type_id: line.room_type_id, plan_id: line.plan_id, arrival: line.arrival, departure: line.departure,
  rooms: String(line.rooms), adults: String(line.adults), price: line.price, granted: line.granted,
})

function DemandForm({ booking, data, onDone }: { booking: Booking; data: Lodging; onDone: () => void }) {
  const { t } = useTranslation()
  const blank = (): Draft => ({
    key: crypto.randomUUID(), room_type_id: data.types[0]?.id ?? '', plan_id: data.plans[0]?.id ?? '', arrival: booking.starts_on, departure: addDays(booking.ends_on, 1),
    rooms: '', adults: '2', price: '', granted: 0,
  })
  const [lines, setLines] = useState<Draft[]>(() => (data.lines.length ? data.lines.map(draftOf) : [blank()]))
  const [release, setRelease] = useState(data.lodging?.release_on ?? '')
  const [billing, setBilling] = useState<Demand['billing']>(data.lodging?.billing ?? 'responsable')
  const save = useAct(booking.id, onDone)
  const begun = lines.some((line) => line.granted > 0)
  const change = (key: string, patch: Partial<Draft>) => setLines(lines.map((line) => (line.key === key ? { ...line, ...patch } : line)))
  if (!data.types.length || !data.plans.length) return <p>{t('banquets.lodging.nothingToSell')}</p>
  return (
    <form className="space-y-4" onSubmit={(e) => {
      e.preventDefault()
      save.mutate({
        method: 'PUT',
        body: {
          version: data.lodging?.version ?? null, billing, release_on: release,
          lines: lines.map((l) => ({ room_type_id: l.room_type_id, plan_id: l.plan_id, arrival: l.arrival, departure: l.departure, rooms: Number(l.rooms), adults: Number(l.adults), price: l.price.replace(',', '.') })),
        },
      })
    }}>
      <p className="text-sm text-neutral-600">{t('banquets.lodging.help')}</p>
      {lines.map((line, i) => {
        const fixed = line.granted > 0
        const known = data.types.some((x) => x.id === line.room_type_id)
        const planned = data.plans.some((x) => x.id === line.plan_id)
        const old = data.lines.find((x) => x.id === line.key)
        return (
          <fieldset key={line.key} className="form-grid rounded border border-neutral-300 p-3">
            <legend className="px-1 text-sm font-medium">{t('banquets.lodging.line', { number: i + 1 })}</legend>
            <Select label={t('pms.type')} value={line.room_type_id} disabled={fixed} onChange={(e) => change(line.key, { room_type_id: e.target.value })}>
              {!known && <option value={line.room_type_id}>{old?.room_type}</option>}
              {data.types.map((x) => <option key={x.id} value={x.id}>{x.name}</option>)}
            </Select>
            <Select label={t('tariffs.plan')} value={line.plan_id} disabled={fixed} onChange={(e) => change(line.key, { plan_id: e.target.value })}>
              {!planned && <option value={line.plan_id}>{old?.plan}</option>}
              {data.plans.map((x) => <option key={x.id} value={x.id}>{x.name}</option>)}
            </Select>
            <Field type="date" label={t('quote.arrival')} required disabled={fixed} value={line.arrival} onChange={(e) => change(line.key, { arrival: e.target.value })} />
            <Field type="date" label={t('quote.departure')} required disabled={fixed} min={addDays(line.arrival || booking.starts_on, 1)} value={line.departure} onChange={(e) => change(line.key, { departure: e.target.value })} />
            <Field type="number" label={t('groups.roomCount')} required min={Math.max(line.granted, 1)} max={100} value={line.rooms} onChange={(e) => change(line.key, { rooms: e.target.value })} />
            <Field type="number" label={t('groups.adultsPerRoom')} required min={1} max={data.types.find((x) => x.id === line.room_type_id)?.max_adults} disabled={fixed} value={line.adults} onChange={(e) => change(line.key, { adults: e.target.value })} />
            <Field inputMode="decimal" pattern="[0-9]+([.,][0-9]{1,4})?" label={t('banquets.lodging.price', { currency: data.currency })} required disabled={fixed} value={line.price} onChange={(e) => change(line.key, { price: e.target.value })} />
            {fixed ? <p className="text-sm text-neutral-600">{t('banquets.lodging.fixed', { count: line.granted })}</p> : lines.length > 1 && <Button onClick={() => setLines(lines.filter((x) => x.key !== line.key))}>{t('banquets.lodging.removeLine', { number: i + 1 })}</Button>}
          </fieldset>
        )
      })}
      <Button onClick={() => setLines([...lines, blank()])}>{t('banquets.lodging.addLine')}</Button>
      <div className="form-grid">
        <Field type="date" label={t('banquets.lodging.release')} required value={release} onChange={(e) => setRelease(e.target.value)} />
        <Select label={t('groups.billing')} value={billing} disabled={begun} onChange={(e) => setBilling(e.target.value as Demand['billing'])}>
          {BILLINGS.map((name) => <option key={name} value={name}>{t(`banquets.lodging.billings.${name}`)}</option>)}
        </Select>
      </div>
      <p className="text-sm text-neutral-600">{t('banquets.lodging.releaseHelp')}</p>
      <ErrorMessage error={save.error} />
      <Button type="submit" variant="primary" disabled={save.isPending}>{t('banquets.save')}</Button>
    </form>
  )
}
