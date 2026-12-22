import { useEffect, useRef, useState, type DragEvent, type KeyboardEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { useNavigate } from 'react-router'
import type { components } from '@/api/schema'
import { Button, ErrorMessage, Field } from '@/components/ui'
import { useHereQuery, useOrganisation, useOrgMutation } from '@/features/admin/api'
import { AdminPage, Select } from '@/features/admin/shared'
import { amount } from '@/features/socle/billing'

type Planning = components['schemas']['Planning']
type Bar = components['schemas']['PlanningReservation']
type Preview = components['schemas']['ReservationPreview']

const MIN_CELL = 40 // Largeur minimale d'une nuit, en pixels.
const LABEL = 120
const MOVABLE = ['option', 'confirmee']
const COLORS: Record<string, string> = {
  option: 'bg-amber-200 border-amber-500',
  confirmee: 'bg-sky-200 border-sky-600',
  arrivee: 'bg-emerald-200 border-emerald-600',
  depart: 'bg-neutral-200 border-neutral-400',
}

/** Dates ISO (AAAA-MM-JJ) calculées en UTC : pas de décalage d'heure d'été. */
function addDays(iso: string, days: number) {
  const [y, m, d] = iso.split('-').map(Number)
  return new Date(Date.UTC(y, m - 1, d + days)).toISOString().slice(0, 10)
}
function between(from: string, to: string) {
  const [a, b] = [from, to].map((iso) => Date.parse(`${iso}T00:00:00Z`))
  return Math.round((b - a) / 86_400_000)
}

/** Les nuits se partagent la largeur disponible ; en dessous du minimum, la grille défile. */
function useCell(days: number) {
  const [board, setBoard] = useState<HTMLDivElement | null>(null)
  const [width, setWidth] = useState(0)
  useEffect(() => {
    if (!board || typeof ResizeObserver === 'undefined') return
    const observer = new ResizeObserver(([entry]) => setWidth(entry.contentRect.width))
    observer.observe(board)
    return () => observer.disconnect()
  }, [board])
  return [setBoard, Math.max(MIN_CELL, Math.floor((width - LABEL) / days))] as const
}

/**
 * E67 Planning (5.3). Glisser une réservation vers une autre chambre ou d'autres dates passe
 * par les mêmes contrôles qu'une modification ; refusé, rien ne bouge et le motif s'affiche.
 * Au clavier : Alt + flèches gauche/droite change les dates, Alt + haut/bas la chambre.
 */
export function PlanningPage() {
  const { t, i18n } = useTranslation()
  const navigate = useNavigate()
  const { establishmentId, canHere } = useOrganisation()
  const [today] = useState(() => new Date().toISOString().slice(0, 10))
  const [start, setStart] = useState(() => addDays(new Date().toISOString().slice(0, 10), -1))
  const [days, setDays] = useState(14)
  const [grid, cell] = useCell(days)
  const board = useHereQuery<Planning>(`pms/planning?start=${start}&days=${days}`)
  const grab = useRef(0)
  const [message, setMessage] = useState('')
  const move = useOrgMutation<Preview, { bar: Bar; roomId: string | null; arrival: string }>(
    ({ bar, roomId, arrival }) => ({
      path: `pms/reservations/${bar.id}/move`,
      here: true,
      body: { version: bar.version, room_id: roomId, arrival },
    }),
    (result) =>
      setMessage(t('planning.moved', {
        total: amount(result.new_total, result.currency),
        diff: amount(result.difference, result.currency),
      })),
  )
  if (!establishmentId) {
    return <AdminPage title={t('menu.pms.planning')}><p>{t('context.chooseEstablishment')}</p></AdminPage>
  }
  const data = board.data
  const dates = Array.from({ length: days }, (_, i) => addDays(start, i))
  const weekday = new Intl.DateTimeFormat(i18n.language, { weekday: 'short', timeZone: 'UTC' })
  const editable = canHere('reservation.edit')
  const rooms = data?.rooms ?? []

  function request(bar: Bar, roomId: string | null, arrival: string) {
    if (roomId === bar.room_id && arrival === bar.arrival) return
    setMessage('')
    // Refusé ou modifié ailleurs (409) : on recharge la vérité du serveur.
    move.mutate({ bar, roomId, arrival }, { onError: () => void board.refetch() })
  }
  /** Dépôt n'importe où sur la ligne, même sur une autre réservation : le serveur tranche. */
  const target = {
    onDragOver: (e: DragEvent) => editable && e.preventDefault(),
    onDrop: (e: DragEvent<HTMLDivElement>) => {
      e.preventDefault()
      const row = e.currentTarget
      const index = Math.floor((e.clientX - row.getBoundingClientRect().left - LABEL) / cell)
      const bar = data?.reservations.find((r) => r.id === e.dataTransfer.getData('text/plain'))
      if (bar && index >= 0 && index < days) {
        request(bar, row.dataset.room || null, addDays(start, index - grab.current))
      }
    },
  }
  function onKey(event: KeyboardEvent, bar: Bar) {
    if (!event.altKey || !MOVABLE.includes(bar.status)) return
    const index = rooms.findIndex((r) => r.id === bar.room_id)
    const shifts: Record<string, () => void> = {
      ArrowLeft: () => request(bar, bar.room_id, addDays(bar.arrival, -1)),
      ArrowRight: () => request(bar, bar.room_id, addDays(bar.arrival, 1)),
      ArrowUp: () => index > 0 && request(bar, rooms[index - 1].id, bar.arrival),
      ArrowDown: () => index < rooms.length - 1 && request(bar, rooms[index + 1].id, bar.arrival),
    }
    if (shifts[event.key]) {
      event.preventDefault()
      shifts[event.key]()
    }
  }
  function cells() {
    return dates.map((date, i) => (
      <div
        key={date}
        className={`absolute top-0 h-full border-l border-neutral-200 ${date === today ? 'bg-yellow-50' : ''}`}
        style={{ left: LABEL + i * cell, width: cell }}
      />
    ))
  }
  function bar(r: Bar, top = 4) {
    const from = Math.max(between(start, r.arrival), 0)
    const to = Math.min(between(start, r.departure), days)
    const movable = editable && MOVABLE.includes(r.status)
    // Une arrivée commence à la mi-journée, un départ finit à la mi-journée.
    const left = LABEL + from * cell + (r.arrival >= start ? cell / 2 : 0)
    const right = LABEL + to * cell + (r.departure <= addDays(start, days) ? cell / 2 : 0)
    return (
      <button
        key={r.id}
        type="button"
        draggable={movable}
        title={t('planning.barTitle', {
          number: r.number, name: r.customer_name, arrival: r.arrival, departure: r.departure,
          status: t(`booking.statuses.${r.status}`),
        })}
        aria-label={t('planning.barTitle', {
          number: r.number, name: r.customer_name, arrival: r.arrival, departure: r.departure,
          status: t(`booking.statuses.${r.status}`),
        })}
        className={`absolute z-10 truncate rounded border px-1 text-left text-xs ${COLORS[r.status] ?? ''} ${r.overbooked ? 'ring-2 ring-red-600' : ''}`}
        style={{ left, width: Math.max(right - left - 2, 12), top, height: 24 }}
        onDragStart={(e) => {
          e.dataTransfer.setData('text/plain', r.id)
          const rect = e.currentTarget.getBoundingClientRect()
          grab.current = Math.max(Math.floor((e.clientX - rect.left + (r.arrival >= start ? cell / 2 : 0)) / cell), 0)
            + Math.max(between(r.arrival, start), 0)
        }}
        onClick={() => navigate(`/reservations/${r.id}`)}
        onKeyDown={(e) => onKey(e, r)}
      >
        {r.customer_name}
      </button>
    )
  }
  /** Réservations sans chambre, rangées en couloirs sans chevauchement. */
  function lanes(bars: Bar[]) {
    const ends: string[] = []
    return bars.map((r) => {
      let lane = ends.findIndex((end) => end <= r.arrival)
      if (lane === -1) lane = ends.length
      ends[lane] = r.departure
      return { bar: r, lane }
    })
  }

  return (
    <AdminPage title={t('menu.pms.planning')} loading={board.isPending} error={board.error} wide>
      <div className="flex flex-wrap items-end gap-2">
        <Button onClick={() => setStart(addDays(start, -7))}>{t('planning.previous')}</Button>
        <Button onClick={() => setStart(addDays(today, -1))}>{t('planning.today')}</Button>
        <Button onClick={() => setStart(addDays(start, 7))}>{t('planning.next')}</Button>
        <Field label={t('planning.from')} type="date" value={start} onChange={(e) => e.target.value && setStart(e.target.value)} />
        <Select label={t('planning.length')} value={String(days)} onChange={(e) => setDays(Number(e.target.value))}>
          <option value="7">{t('planning.weeks', { count: 1 })}</option>
          <option value="14">{t('planning.weeks', { count: 2 })}</option>
          <option value="28">{t('planning.weeks', { count: 4 })}</option>
        </Select>
      </div>
      <p className="flex flex-wrap gap-3 text-xs">
        {Object.keys(COLORS).map((status) => (
          <span key={status} className={`rounded border px-1 ${COLORS[status]}`}>{t(`booking.statuses.${status}`)}</span>
        ))}
        <span className="rounded border border-neutral-400 bg-[repeating-linear-gradient(45deg,#d4d4d4_0,#d4d4d4_4px,transparent_4px,transparent_8px)] px-1">{t('planning.blocked')}</span>
        {editable && <span>{t('planning.help')}</span>}
      </p>
      <ErrorMessage error={move.error} />
      {message && <p role="status">{message}</p>}
      {data && (
        <section className="card p-3">
        <div ref={grid} className="overflow-x-auto" role="grid" aria-label={t('menu.pms.planning')}>
          <div style={{ width: LABEL + days * cell }} className="text-sm">
            <div className="relative h-10 border-b" role="row">
              {dates.map((date, i) => (
                <div key={date} role="columnheader" className={`absolute text-center text-xs ${date === today ? 'font-bold' : ''}`}
                  style={{ left: LABEL + i * cell, width: cell }}>
                  <div>{weekday.format(new Date(`${date}T00:00:00Z`))}</div>
                  <div>{date.slice(8)}/{date.slice(5, 7)}</div>
                </div>
              ))}
            </div>
            {data.types.map((type) => {
              const typeRooms = rooms.filter((r) => r.room_type_id === type.id)
              const floating = lanes(data.reservations.filter((r) => r.room_type_id === type.id && !r.room_id))
              return (
                <section key={type.id} aria-label={type.name}>
                  <div className="relative h-7 bg-neutral-100 font-medium" role="row">
                    <span className="absolute left-1 top-1">{type.code}</span>
                    {type.free.map((free, i) => (
                      <span key={i} title={t('planning.freeTitle', { count: free })}
                        className={`absolute top-1 text-center text-xs ${free < 0 ? 'text-red-700' : free === 0 ? 'text-amber-700' : 'text-neutral-600'}`}
                        style={{ left: LABEL + i * cell, width: cell }}>
                        {free}
                      </span>
                    ))}
                  </div>
                  {typeRooms.map((room) => (
                    <div key={room.id} className="relative h-8 border-b border-neutral-200" role="row" data-room={room.id} {...target}>
                      <span className="absolute left-1 top-1">
                        {room.number}{' '}
                        <span className="text-xs text-neutral-500">{t(`pms.cleanliness.${room.cleanliness}`)}</span>
                      </span>
                      {cells()}
                      {data.blocks.filter((b) => b.room_id === room.id).map((b) => {
                        const from = Math.max(between(start, b.start), 0)
                        const to = b.end ? Math.min(between(start, b.end), days) : days
                        return (
                          <div key={b.id} title={b.reason}
                            className="absolute top-1 h-6 rounded border border-neutral-400 bg-[repeating-linear-gradient(45deg,#d4d4d4_0,#d4d4d4_4px,transparent_4px,transparent_8px)]"
                            style={{ left: LABEL + from * cell, width: (to - from) * cell }} />
                        )
                      })}
                      {data.reservations.filter((r) => r.room_id === room.id).map((r) => bar(r))}
                    </div>
                  ))}
                  {floating.length > 0 && (
                    <div className="relative border-b border-dashed border-neutral-400" role="row" data-room="" {...target}
                      style={{ height: 8 + 28 * (Math.max(...floating.map((f) => f.lane)) + 1) }}>
                      <span className="absolute left-1 top-1 text-xs italic">{t('planning.toPlace')}</span>
                      {cells()}
                      {floating.map(({ bar: r, lane }) => bar(r, 4 + lane * 28))}
                    </div>
                  )}
                </section>
              )
            })}
          </div>
        </div>
        </section>
      )}
      {data && data.rooms.length === 0 && <p>{t('planning.noRoom')}</p>}
      {move.isPending && <p role="status">{t('common.loading')}</p>}
    </AdminPage>
  )
}
