import { useRef, useState, type PointerEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { useNavigate, useSearchParams } from 'react-router'
import { Badge, Button, CardTitle, ErrorMessage, Field, Form, LinkButton } from '@/components/ui'
import { useHereQuery, useOrganisation, useOrgMutation } from '@/features/admin/api'
import { AdminPage, Select } from '@/features/admin/shared'
import { dayOf as localDay } from '@/features/maintenance/model'
import { showDates } from '@/lib/dates'
import { cn } from '@/lib/utils'
import { DAY_LENGTH, DAY_START, addDays, dayOf, hourOf, minutesOf, momentOf, monday, onRow, shown, span, type Calendar, type CalendarSlot, type SlotState } from './model'

type Row = Calendar['spaces'][number]
const VIEWS = { jour: 1, semaine: 7, mois: 28 } as const
type View = keyof typeof VIEWS
const LABEL = 144
const STEP = 15
const COLORS: Record<SlotState, string> = {
  demande: 'border-dashed border-neutral-500 bg-white',
  option: 'border-amber-500 bg-amber-200',
  second_rang: 'border-dashed border-amber-600 bg-amber-50',
  confirme: 'border-emerald-700 bg-emerald-200',
  en_cours: 'border-brand-700 bg-brand-100',
  termine: 'border-emerald-700 bg-emerald-50',
  clos: 'border-neutral-400 bg-neutral-100',
  interne: 'border-sky-600 bg-sky-200',
  travaux: 'border-neutral-500 bg-neutral-300',
}
const HATCH = 'bg-[repeating-linear-gradient(45deg,#a3a3a3_0,#a3a3a3_3px,transparent_3px,transparent_7px)]'

/** E200 : espaces et temps. En vue du jour, on trace un créneau pour ouvrir un dossier. */
export function CalendarPage() {
  const { t, i18n } = useTranslation()
  const { establishmentId, canHere } = useOrganisation()
  const [params, setParams] = useSearchParams()
  const [device] = useState(() => localDay(new Date()))
  const view: View = (params.get('vue') as View) in VIEWS ? (params.get('vue') as View) : 'semaine'
  const day = params.get('jour') ?? device
  const start = view === 'jour' ? day : monday(day)
  const count = VIEWS[view]
  // La vue du jour finit le lendemain à 6 h.
  const found = useHereQuery<Calendar>(`events/calendar?start=${start}&end=${addDays(start, view === 'jour' ? 1 : count - 1)}`)
  const [picked, setPicked] = useState<CalendarSlot | null>(null)
  const [blocking, setBlocking] = useState(false)
  const title = t('menu.banquets.calendar')
  if (!establishmentId) return <AdminPage title={title}><p>{t('context.chooseEstablishment')}</p></AdminPage>
  const go = (values: { vue?: View; jour?: string }) => { setPicked(null); setParams({ vue: view, jour: day, ...values }, { replace: true }) }
  const data = found.data
  // Le jour de l'établissement, dès qu'on le connaît.
  const today = data ? dayOf(data.now) : device
  const weekday = new Intl.DateTimeFormat(i18n.language, { weekday: view === 'jour' ? 'long' : 'short', timeZone: 'UTC' })
  const dayName = (date: string) => weekday.format(new Date(`${date}T00:00:00Z`))
  const shownPick = picked && data?.slots.find((s) => s.id === picked.id)
  return (
    <AdminPage wide title={title} loading={found.isPending} error={found.error} actions={(
      <>
        {canHere('event.edit') && <Button onClick={() => setBlocking(!blocking)}>{t('banquets.block')}</Button>}
        {canHere('event.create') && <LinkButton variant="primary" to="/banquets/dossiers/nouveau">{t('banquets.new')}</LinkButton>}
      </>
    )}>
      <div className="flex flex-wrap items-end gap-2">
        <Button onClick={() => go({ jour: addDays(start, -count) })}>{t('common.previous')}</Button>
        <Button onClick={() => go({ jour: today })}>{t('banquets.today')}</Button>
        <Button onClick={() => go({ jour: addDays(start, count) })}>{t('common.next')}</Button>
        <Field type="date" label={t('banquets.goTo')} value={day} onChange={(e) => e.target.value && go({ jour: e.target.value })} />
        <Select label={t('banquets.view')} value={view} onChange={(e) => go({ vue: e.target.value as View })}>
          {(Object.keys(VIEWS) as View[]).map((name) => <option key={name} value={name}>{t(`banquets.views.${name}`)}</option>)}
        </Select>
      </div>
      <p className="flex flex-wrap items-center gap-3 text-xs">
        {(Object.keys(COLORS) as SlotState[]).map((state) => <span key={state} className={cn('rounded border px-1', COLORS[state])}>{t(`banquets.states.${state}`)}</span>)}
        {view === 'jour' && <span className={cn('rounded border border-neutral-400 px-1', HATCH)}>{t('banquets.setupLegend')}</span>}
      </p>
      {blocking && data && <BlockForm spaces={data.spaces} day={day} onDone={() => setBlocking(false)} />}
      {shownPick && <Picked slot={shownPick} onClose={() => setPicked(null)} />}
      {data && data.spaces.length === 0 && <p>{t('banquets.noSpace')}</p>}
      {data && data.spaces.length > 0 && (
        <section className="card p-3">
          {view === 'jour' && <h2 className="mb-2 font-semibold first-letter:uppercase">{dayName(day)} {showDates(day)}</h2>}
          {view === 'jour'
            ? <DayGrid data={data} day={day} onPick={setPicked} />
            : <DaysGrid data={data} days={Array.from({ length: count }, (_, i) => addDays(start, i))} today={today} dayName={dayName} onPick={setPicked} onDay={(jour) => go({ vue: 'jour', jour })} />}
        </section>
      )}
    </AdminPage>
  )
}

function SpaceName({ space }: { space: Row }) {
  const { t } = useTranslation()
  return (
    <span className="block text-sm break-words">
      <strong className="font-medium">{space.name}</strong>
      {!space.sellable && <span className="block text-xs text-neutral-600">{t('banquets.spaceStatuses.indisponible')}</span>}
    </span>
  )
}

function useSlotName() {
  const { t } = useTranslation()
  return (s: CalendarSlot) => t('banquets.slotTitle', { title: s.title, state: t(`banquets.states.${s.state}`), span: span(s.starts_at, s.ends_at) })
}

/** Une frise de 6 h à 6 h. Montage et démontage se voient en hachures. */
function DayGrid({ data, day, onPick }: { data: Calendar; day: string; onPick: (slot: CalendarSlot) => void }) {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const { canHere } = useOrganisation()
  const slotName = useSlotName()
  const [trace, setTrace] = useState<{ space: string; from: number; to: number } | null>(null)
  const anchor = useRef(0)
  const origin = minutesOf(day) + DAY_START
  const percent = (minutes: number) => `${(Math.min(Math.max(minutes, 0), DAY_LENGTH) / DAY_LENGTH) * 100}%`
  const at = (e: PointerEvent<HTMLDivElement>) => {
    const box = e.currentTarget.getBoundingClientRect()
    const share = Math.min(Math.max((e.clientX - box.left) / box.width, 0), 1)
    return Math.round((share * DAY_LENGTH) / STEP) * STEP
  }
  const box = (from: number, to: number) => ({ left: percent(from), width: `calc(${percent(to)} - ${percent(from)})` })
  const mayTrace = canHere('event.create')
  return (
    <>
      {mayTrace && <p className="mb-2 text-sm text-neutral-600">{t('banquets.traceHelp')}</p>}
      <div className="overflow-x-auto">
        <div style={{ minWidth: 900 }}>
          <div className="flex border-b text-xs text-neutral-600">
            <span style={{ width: LABEL }} className="shrink-0" />
            <div className="relative h-5 grow">
              {Array.from({ length: 12 }, (_, i) => i * 120).map((m) => <span key={m} className="absolute" style={{ left: percent(m) }}>{hourOf(momentOf(origin + m))}</span>)}
            </div>
          </div>
          {data.spaces.map((space) => {
            const open = mayTrace && space.sellable
            // Les demandes et le second rang se chevauchent : chacun sa ligne.
            const lanes: number[] = []
            const placed = data.slots.filter((s) => onRow(s, space) && minutesOf(s.held_to) > origin && minutesOf(s.held_from) < origin + DAY_LENGTH).map((slot) => {
              const from = minutesOf(slot.held_from)
              let lane = lanes.findIndex((end) => end <= from)
              if (lane < 0) lane = lanes.length
              lanes[lane] = minutesOf(slot.held_to)
              return { slot, lane }
            })
            return (
              <div key={space.id} className="flex border-b border-neutral-200" role="group" aria-label={space.name}>
                <div style={{ width: LABEL }} className="shrink-0 py-2 pr-2"><SpaceName space={space} /></div>
                <div className={cn('relative grow touch-pan-x select-none', open && 'cursor-crosshair')} style={{ height: 16 + 32 * Math.max(lanes.length, 1) }}
                  onPointerDown={(e) => {
                    if (!open || e.button !== 0 || e.pointerType === 'touch' || (e.target as HTMLElement).closest('button')) return
                    anchor.current = at(e)
                    e.currentTarget.setPointerCapture(e.pointerId)
                    setTrace({ space: space.id, from: anchor.current, to: anchor.current })
                  }}
                  onPointerMove={(e) => {
                    if (trace?.space !== space.id) return
                    const now = at(e)
                    setTrace({ space: space.id, from: Math.min(anchor.current, now), to: Math.max(anchor.current, now) })
                  }}
                  onPointerCancel={() => setTrace(null)}
                  onPointerUp={() => {
                    if (trace?.space !== space.id) return
                    setTrace(null)
                    if (trace.to - trace.from < 2 * STEP) return
                    navigate(`/banquets/dossiers/nouveau?${new URLSearchParams({ space: space.id, start: momentOf(origin + trace.from), end: momentOf(origin + trace.to) })}`)
                  }}>
                  {Array.from({ length: 24 }, (_, i) => <span key={i} className="absolute inset-y-0 border-l border-neutral-100" style={{ left: percent(i * 60) }} />)}
                  {trace?.space === space.id && (
                    <span className="absolute inset-y-1 z-20 overflow-hidden rounded border border-brand-600 bg-brand-100 px-1 text-xs" style={box(trace.from, trace.to)}>
                      {hourOf(momentOf(origin + trace.from))} – {hourOf(momentOf(origin + trace.to))}
                    </span>
                  )}
                  {placed.map(({ slot, lane }) => (
                    <span key={slot.id}>
                      <span className={cn('absolute h-7 rounded border border-neutral-300', HATCH)} style={{ top: 8 + lane * 32, ...box(minutesOf(slot.held_from) - origin, minutesOf(slot.held_to) - origin) }} />
                      <button type="button" aria-label={slotName(slot)} title={slotName(slot)} onClick={() => onPick(slot)}
                        className={cn('absolute z-10 h-7 truncate rounded border px-1 text-left text-xs', COLORS[slot.state])}
                        style={{ top: 8 + lane * 32, ...box(minutesOf(slot.starts_at) - origin, minutesOf(slot.ends_at) - origin) }}>
                        {slot.title}
                      </button>
                    </span>
                  ))}
                </div>
              </div>
            )
          })}
        </div>
      </div>
    </>
  )
}

function DaysGrid({ data, days, today, dayName, onPick, onDay }: { data: Calendar; days: string[]; today: string; dayName: (day: string) => string; onPick: (slot: CalendarSlot) => void; onDay: (day: string) => void }) {
  const { t } = useTranslation()
  const slotName = useSlotName()
  const wide = days.length <= 7
  return (
    <div className="overflow-x-auto">
      <table className="w-full table-fixed border-collapse text-sm" style={{ minWidth: LABEL + days.length * (wide ? 110 : 64) }}>
        <thead>
          <tr>
            <th style={{ width: LABEL }}><span className="sr-only">{t('banquets.space')}</span></th>
            {days.map((day) => (
              <th key={day} className={cn('border-l border-neutral-200 p-1 text-xs font-normal', day === today && 'bg-yellow-50 font-bold')}>
                <button type="button" className="underline" aria-label={t('banquets.openDay', { day: showDates(day) })} onClick={() => onDay(day)}>{dayName(day)} {day.slice(8)}/{day.slice(5, 7)}</button>
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {data.spaces.map((space) => (
            <tr key={space.id} className="border-t border-neutral-200 align-top">
              <th className="p-2 text-left"><SpaceName space={space} /></th>
              {days.map((day) => (
                <td key={day} className={cn('border-l border-neutral-200 p-1', day === today && 'bg-yellow-50')}>
                  {data.slots.filter((s) => onRow(s, space) && dayOf(s.starts_at) <= day && dayOf(momentOf(minutesOf(s.ends_at) - 1)) >= day).map((s) => (
                    <button key={s.id} type="button" title={slotName(s)} aria-label={slotName(s)} onClick={() => onPick(s)}
                      className={cn('mb-1 block w-full truncate rounded border px-1 text-left text-xs', COLORS[s.state])}>
                      {wide && dayOf(s.starts_at) === day && `${hourOf(s.starts_at)} `}{s.title}
                    </button>
                  ))}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

function Picked({ slot, onClose }: { slot: CalendarSlot; onClose: () => void }) {
  const { t } = useTranslation()
  const { canHere } = useOrganisation()
  const free = useOrgMutation<void, void>(() => ({ path: `events/blocks/${slot.id}?version=${slot.version}`, method: 'DELETE', here: true }), onClose)
  return (
    <section className="space-y-2" aria-label={slot.title}>
      <CardTitle action={<Button onClick={onClose}>{t('common.close')}</Button>}>{slot.title}</CardTitle>
      <p className="flex flex-wrap items-center gap-2"><Badge>{t(`banquets.states.${slot.state}`)}</Badge> {[slot.number, slot.customer, slot.guests > 0 && t('banquets.people', { count: slot.guests })].filter(Boolean).join(' · ')}</p>
      <p>{span(slot.starts_at, slot.ends_at)}</p>
      {(slot.held_from !== slot.starts_at || slot.held_to !== slot.ends_at) && <p className="text-sm text-neutral-600">{t('banquets.heldWith', { span: span(slot.held_from, slot.held_to) })}</p>}
      {slot.option_until && <p className="text-sm">{t('banquets.optionUntil', { date: shown(slot.option_until) })}</p>}
      <ErrorMessage error={free.error} />
      {slot.booking_id
        ? <LinkButton variant="primary" to={`/banquets/dossiers/${slot.booking_id}`}>{t('banquets.open')}</LinkButton>
        : canHere('event.edit') && <Button disabled={free.isPending} onClick={() => free.mutate()}>{t('banquets.unblock')}</Button>}
    </section>
  )
}

function BlockForm({ spaces, day, onDone }: { spaces: Row[]; day: string; onDone: () => void }) {
  const { t } = useTranslation()
  const add = useOrgMutation<CalendarSlot, Record<string, string>>((body) => ({ path: 'events/blocks', here: true, body }), onDone)
  return (
    <Form pending={add.isPending} error={add.error} submit={t('banquets.block')} onSubmit={(v) => add.mutate(v)}>
      <p className="text-sm text-neutral-600">{t('banquets.blockHelp')}</p>
      <Select name="space_id" label={t('banquets.space')}>{spaces.filter((s) => s.sellable).map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}</Select>
      <Select name="kind" label={t('banquets.blockKind')}>{(['interne', 'travaux'] as const).map((k) => <option key={k} value={k}>{t(`banquets.states.${k}`)}</option>)}</Select>
      <Field name="label" label={t('banquets.blockLabel')} maxLength={150} required />
      <Field name="starts_at" type="datetime-local" label={t('banquets.startsAt')} defaultValue={`${day}T08:00`} required />
      <Field name="ends_at" type="datetime-local" label={t('banquets.endsAt')} defaultValue={`${day}T18:00`} required />
    </Form>
  )
}
