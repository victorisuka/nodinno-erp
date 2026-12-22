import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import type { components } from '@/api/schema'
import { ApiError } from '@/api/client'
import { Button, ErrorMessage, Field } from '@/components/ui'
import { useHereQuery, useOrganisation, useOrgMutation } from '@/features/admin/api'
import { Select } from '@/features/admin/shared'
import { amount } from '@/features/socle/billing'
import { OverLimit } from './OverLimit'

type Schemas = components['schemas']
type Reservation = Schemas['Reservation']
type FreeRoom = Schemas['FreeRoom']
type Preview = Schemas['ReservationPreview']
type RoomType = Schemas['RoomType']
type DayLists = Schemas['DayLists']

/** Ce que l'arrivée doit connaître d'une réservation (liste du jour ou fiche). */
export type Arriving = {
  id: string
  customer_id: string
  room_type_id: string
  room_id?: string | null
  arrival: string
  departure: string
}

function freeRooms(type: string, arrival: string, departure: string, exclude: string) {
  return `pms/free-rooms?${new URLSearchParams({ type, arrival, departure, exclude })}`
}

/**
 * Arrivée (7.1) : chambres libres du type, propres d'abord ; une chambre sale demande une
 * confirmation, une chambre encore occupée n'est pas proposée.
 */
export function CheckInPanel({ reservation: r, onDone }: { reservation: Arriving; onDone?: () => void }) {
  const { t } = useTranslation()
  const free = useHereQuery<FreeRoom[]>(freeRooms(r.room_type_id, r.arrival, r.departure, r.id))
  const [roomId, setRoomId] = useState(r.room_id ?? '')
  const checkIn = useOrgMutation<Reservation, { roomId: string; acceptDirty: boolean; creditReason?: string }>(
    ({ roomId, acceptDirty, creditReason }) => ({
      path: `pms/reservations/${r.id}/check-in`,
      here: true,
      body: { room_id: roomId || null, accept_dirty: acceptDirty, accept_over_limit: !!creditReason, credit_reason: creditReason ?? '' },
    }),
    onDone,
  )
  const chosen = roomId || free.data?.find((room) => !room.occupied)?.id || ''
  const room = free.data?.find((x) => x.id === chosen)
  const missingIdentity = checkIn.error instanceof ApiError && checkIn.error.code === 'IDENTITE_MANQUANTE'
  return (
    <div className="space-y-2">
      {free.data?.length === 0 && <p>{t('booking.noFreeRoom')}</p>}
      {free.data && free.data.length > 0 && (
        <Select label={t('stay.room')} value={chosen} onChange={(e) => setRoomId(e.target.value)}>
          {free.data.map((x) => (
            <option key={x.id} value={x.id} disabled={x.occupied}>
              {x.number} · {t(`pms.cleanliness.${x.cleanliness}`)}{x.occupied ? ` · ${t('stay.occupied')}` : ''}
            </option>
          ))}
        </Select>
      )}
      {room?.cleanliness === 'sale' && <p className="text-sm text-amber-700">{t('stay.dirtyWarning')}</p>}
      <ErrorMessage error={checkIn.error} />
      <OverLimit error={checkIn.error} onAccept={(creditReason) => checkIn.variables && checkIn.mutate({ ...checkIn.variables, creditReason })} />
      {missingIdentity && (
        <Link className="underline" to={`/clients/${r.customer_id}`}>{t('stay.recordIdentity')}</Link>
      )}
      <Button
        disabled={!chosen || checkIn.isPending}
        onClick={() => {
          const dirty = room?.cleanliness === 'sale'
          if (dirty && !window.confirm(t('stay.dirtyConfirm', { room: room?.number }))) return
          checkIn.mutate({ roomId: chosen, acceptDirty: dirty })
        }}
      >
        {t('stay.checkIn')}
      </Button>
    </div>
  )
}

/** Historique des chambres et occupants d'un séjour. */
export function StaySummary({ reservation: r }: { reservation: Reservation }) {
  const { t } = useTranslation()
  if (!r.stay) return null
  return (
    <section className="space-y-1">
      <h2 className="font-medium">{t('stay.title')}</h2>
      <p>
        {t('stay.checkedInAt', { date: new Date(r.stay.checked_in_at).toLocaleString() })}
        {r.stay.checked_out_at && ` · ${t('stay.checkedOutAt', { date: new Date(r.stay.checked_out_at).toLocaleString() })}`}
      </p>
      <ul className="text-sm">
        {r.stay.rooms.map((room) => (
          <li key={`${room.room_id}-${room.start}`}>
            {t('stay.roomLine', { room: room.room_number, start: room.start, end: room.end })}
            {room.reason && ` · ${room.reason}`}
          </li>
        ))}
      </ul>
      <p className="text-sm">
        {t('stay.occupants')} :{' '}
        {r.stay.occupants.map((o, i) => (
          <span key={o.customer_id}>
            {i > 0 && ', '}
            <Link className="underline" to={`/clients/${o.customer_id}`}>{o.name}</Link>
          </span>
        ))}
      </p>
    </section>
  )
}

/** Changement de chambre (7.3) : motif, chambre libre sur les nuits restantes, aperçu du prix. */
export function ChangeRoomPanel({ reservation: r, onDone }: { reservation: Reservation; onDone: () => void }) {
  const { t } = useTranslation()
  const lists = useHereQuery<DayLists>('pms/today')
  const types = useHereQuery<RoomType[]>('pms/room-types')
  const [typeId, setTypeId] = useState(r.room_type_id)
  const [values, setValues] = useState({ room_id: '', reason: '', charge: false })
  const since = lists.data && lists.data.date > r.arrival ? lists.data.date : r.arrival
  const free = useHereQuery<FreeRoom[]>(freeRooms(typeId, since, r.departure, r.id), !!lists.data)
  const body = (preview: boolean) => ({
    room_id: values.room_id, reason: values.reason, charge_difference: values.charge, preview,
  })
  const preview = useOrgMutation<Preview, void>(() => ({
    path: `pms/reservations/${r.id}/change-room`, here: true, body: body(true),
  }))
  const apply = useOrgMutation<Preview, void>(() => ({
    path: `pms/reservations/${r.id}/change-room`, here: true, body: body(false),
  }), onDone)
  const choices = free.data?.filter((x) => x.id !== r.room_id && !x.occupied) ?? []
  return (
    <section className="space-y-2 rounded border border-neutral-300 p-3">
      <Select label={t('pms.type')} value={typeId} onChange={(e) => { setTypeId(e.target.value); setValues({ ...values, room_id: '' }) }}>
        {types.data?.filter((x) => x.status === 'actif').map((x) => <option key={x.id} value={x.id}>{x.code} · {x.name}</option>)}
      </Select>
      {free.data && choices.length === 0 && <p>{t('booking.noFreeRoom')}</p>}
      {choices.length > 0 && (
        <Select label={t('stay.newRoom')} value={values.room_id} onChange={(e) => setValues({ ...values, room_id: e.target.value })}>
          <option value="">{t('stay.chooseRoom')}</option>
          {choices.map((x) => <option key={x.id} value={x.id}>{x.number} · {t(`pms.cleanliness.${x.cleanliness}`)}</option>)}
        </Select>
      )}
      <Field label={t('stay.reason')} value={values.reason} onChange={(e) => setValues({ ...values, reason: e.target.value })} required />
      {typeId !== r.room_type_id && (
        <label className="flex gap-2">
          <input type="checkbox" checked={values.charge} onChange={(e) => setValues({ ...values, charge: e.target.checked })} />
          {t('stay.chargeDifference')}
        </label>
      )}
      <div className="flex gap-2">
        <Button disabled={!values.room_id || preview.isPending} onClick={() => preview.mutate()}>{t('booking.previewChange')}</Button>
        <Button disabled={!values.room_id || !values.reason.trim() || apply.isPending} onClick={() => apply.mutate()}>{t('stay.changeRoom')}</Button>
      </div>
      {preview.data && <Totals preview={preview.data} />}
      <ErrorMessage error={preview.error ?? apply.error} />
    </section>
  )
}

/** Prolongation ou départ anticipé (7.4). */
export function DeparturePanel({ reservation: r, onDone }: { reservation: Reservation; onDone: () => void }) {
  const { t } = useTranslation()
  const [departure, setDeparture] = useState(r.departure)
  const call = (preview: boolean) => () => ({
    path: `pms/reservations/${r.id}/change-departure`, here: true, body: { departure, preview },
  })
  const preview = useOrgMutation<Preview, void>(call(true))
  const apply = useOrgMutation<Preview, void>(call(false), onDone)
  return (
    <section className="space-y-2 rounded border border-neutral-300 p-3">
      <Field label={t('stay.newDeparture')} type="date" value={departure} onChange={(e) => setDeparture(e.target.value)} />
      <div className="flex gap-2">
        <Button disabled={departure === r.departure || preview.isPending} onClick={() => preview.mutate()}>{t('booking.previewChange')}</Button>
        <Button variant="primary" disabled={departure === r.departure || apply.isPending} onClick={() => apply.mutate()}>{t('booking.applyChange')}</Button>
      </div>
      {preview.data && <Totals preview={preview.data} />}
      <ErrorMessage error={preview.error ?? apply.error} />
    </section>
  )
}

function Totals({ preview }: { preview: Preview }) {
  const { t } = useTranslation()
  return (
    <p role="status">
      {t('booking.previewTotals', {
        old: amount(preview.old_total, preview.currency),
        new: amount(preview.new_total, preview.currency),
        diff: amount(preview.difference, preview.currency),
      })}
    </p>
  )
}

/**
 * Départ (7.5) : nuitées postées, solde nul, folios facturés par le Socle, chambre sale.
 * Avec un solde dû, un responsable peut autoriser un départ non soldé, avec motif (RG-PMS-03).
 */
export function CheckOutButton({ reservation, onDone }: { reservation: { id: string; number: string }; onDone?: () => void }) {
  const { t } = useTranslation()
  const { canHere } = useOrganisation()
  const out = useOrgMutation<Reservation, { unpaid: boolean; reason: string }>(({ unpaid, reason }) => ({
    path: `pms/reservations/${reservation.id}/check-out`, here: true,
    body: { allow_unpaid: unpaid, reason },
  }), onDone)
  const owing = out.error instanceof ApiError && out.error.code === 'SOLDE_NON_NUL'
  return (
    <>
      <Button variant="primary" disabled={out.isPending} onClick={() => window.confirm(t('stay.checkOutConfirm', { number: reservation.number })) && out.mutate({ unpaid: false, reason: '' })}>
        {t('stay.checkOut')}
      </Button>
      <ErrorMessage error={out.error} />
      {owing && canHere('stay.unpaid_departure') && (
        <Button disabled={out.isPending} onClick={() => {
          const reason = window.prompt(t('stay.unpaidReason'))
          if (reason?.trim()) out.mutate({ unpaid: true, reason })
        }}>
          {t('stay.unpaidDeparture')}
        </Button>
      )}
    </>
  )
}
