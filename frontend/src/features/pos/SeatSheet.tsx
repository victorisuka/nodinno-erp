import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import type { components } from '@/api/schema'
import { Button, Field } from '@/components/ui'
import { useOrgMutation } from '@/features/admin/api'
import { Select } from '@/features/admin/shared'
import { ErrorMessage } from './shared'
import { Sheet } from './Sheet'

export type Reservation = Required<components['schemas']['TableReservation']>

/** Les clients sont là : leur commande s'ouvre, avec le nombre de personnes venues (4.2). */
export function SeatSheet({ reservation, tables, sessions, servers, mayServe = true, onClose, onDone }: {
  reservation: Pick<Reservation, 'id' | 'name' | 'covers' | 'table_id' | 'time' | 'note' | 'version'>
  tables: { id: string; number: string; seats: number }[]
  sessions: { id: string; register_name: string }[]
  /** À l'accueil : la personne qui servira la table. */
  servers?: { id: string; name: string }[]
  mayServe?: boolean
  onClose: () => void
  onDone: (reservation: Reservation) => void
}) {
  const { t } = useTranslation()
  const [table, setTable] = useState(reservation.table_id ?? '')
  const [covers, setCovers] = useState(String(reservation.covers))
  const [session, setSession] = useState(sessions.length === 1 ? sessions[0].id : '')
  const [server, setServer] = useState('')
  const seat = useOrgMutation<Reservation>(() => ({
    path: `pos/table-reservations/${reservation.id}/seat`, here: true,
    body: { version: reservation.version, table_id: table, covers: Number(covers), session_id: session || null, server_id: server || null },
  }), onDone)
  return (
    <Sheet title={t('pos.reservations.seatTitle', { name: reservation.name })} onClose={onClose}>
      <p>{t('pos.reservations.at', { time: reservation.time })} · {t('pos.floor.covers', { count: reservation.covers })}{reservation.note && <span className="block font-medium">{reservation.note}</span>}</p>
      {sessions.length === 0 && <p role="status" className="rounded border border-amber-200 bg-amber-50 px-3 py-2.5 text-amber-900">{t('pos.floor.noSession')}</p>}
      <form className="space-y-4" onSubmit={(e) => { e.preventDefault(); seat.mutate(undefined) }}>
        <div className="grid gap-4 sm:grid-cols-2">
          <Select label={t('pos.reservations.table')} required value={table} onChange={(e) => setTable(e.target.value)}>
            <option value="" disabled>{t('pos.chooseFamily')}</option>
            {tables.map((row) => <option key={row.id} value={row.id}>{t('pos.reservations.tableOf', { number: row.number, seats: t('pos.floor.seats', { count: row.seats }) })}</option>)}
          </Select>
          <Field label={t('pos.floor.coversTitle')} type="number" min="1" max="999" required value={covers} onChange={(e) => setCovers(e.target.value)} />
          {servers && (
            <Select label={t('pos.reservations.server')} required={!mayServe} value={server} onChange={(e) => setServer(e.target.value)}>
              <option value="" disabled={!mayServe}>{t(mayServe ? 'pos.reservations.myself' : 'pos.chooseFamily')}</option>
              {servers.map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}
            </Select>
          )}
          {sessions.length > 1 && (
            <Select label={t('pos.floor.register')} required value={session} onChange={(e) => setSession(e.target.value)}>
              <option value="" disabled>{t('pos.chooseFamily')}</option>
              {sessions.map((s) => <option key={s.id} value={s.id}>{s.register_name}</option>)}
            </Select>
          )}
        </div>
        <ErrorMessage error={seat.error} />
        <Button type="submit" className="min-h-12 w-full" disabled={seat.isPending || !sessions.length}>{t('pos.reservations.seat')}</Button>
      </form>
    </Sheet>
  )
}
