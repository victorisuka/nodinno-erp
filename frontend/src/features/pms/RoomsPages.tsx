import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useParams } from 'react-router'
import type { components } from '@/api/schema'
import { Button, ErrorMessage, Field, Form } from '@/components/ui'
import { useHereQuery, useOrganisation, useOrgMutation } from '@/features/admin/api'
import { AdminPage, Select } from '@/features/admin/shared'

type RoomRow = components['schemas']['RoomRow']
type Room = components['schemas']['Room']
type RoomType = components['schemas']['RoomType']

/** E62 Chambres : regroupées par bâtiment puis étage (section 3.4). */
export function RoomsPage() {
  const { t } = useTranslation()
  const { establishmentId, canHere } = useOrganisation()
  const [typeId, setTypeId] = useState('')
  const [archived, setArchived] = useState(false)
  const types = useHereQuery<RoomType[]>('pms/room-types')
  const query = new URLSearchParams({ type: typeId, ...(archived ? { archived: '1' } : {}) })
  const list = useHereQuery<RoomRow[]>(`pms/rooms?${query}`)
  const create = useOrgMutation<Room, Record<string, string>>((v) => ({
    path: 'pms/rooms',
    here: true,
    body: { number: v.number, room_type_id: v.room_type_id, floor: v.floor ?? '', building: v.building ?? '' },
  }))
  if (!establishmentId) return <AdminPage title={t('menu.pms.rooms')}><p>{t('context.chooseEstablishment')}</p></AdminPage>
  const groups = new Map<string, RoomRow[]>()
  for (const row of list.data ?? []) {
    const key = [row.building, row.floor && t('pms.floorN', { floor: row.floor })].filter(Boolean).join(' · ') || t('pms.noGroup')
    groups.set(key, [...(groups.get(key) ?? []), row])
  }
  return (
    <AdminPage title={t('menu.pms.rooms')} loading={list.isPending} error={list.error}>
      <div className="flex flex-wrap items-end gap-3">
        <Select label={t('pms.type')} value={typeId} onChange={(e) => setTypeId(e.target.value)}>
          <option value="">{t('common.all')}</option>
          {types.data?.map((rt) => <option key={rt.id} value={rt.id}>{rt.code} · {rt.name}</option>)}
        </Select>
        <label className="flex gap-2"><input type="checkbox" checked={archived} onChange={(e) => setArchived(e.target.checked)} /> {t('pms.showArchived')}</label>
      </div>
      {list.data?.length === 0 && <p>{t('pms.noRoom')}</p>}
      {[...groups.entries()].map(([group, rows]) => (
        <section key={group}>
          <h2 className="font-medium">{group}</h2>
          <ul className="flex flex-wrap gap-2">
            {rows.map((row) => (
              <li key={row.id}>
                <Link to={`/chambres/${row.id}`}
                  className={`block rounded border px-3 py-2 text-sm ${row.out_of_service ? 'border-red-400 bg-red-50' : 'border-neutral-300'}`}>
                  <strong>{row.number}</strong> · {row.room_type_code}
                  <span className="block text-xs text-neutral-600">
                    {t(`pms.cleanliness.${row.cleanliness}`)}
                    {row.out_of_service && ` · ${t('pms.outOfService')}`}
                    {row.status === 'archivee' && ` · ${t('pms.archived')}`}
                  </span>
                </Link>
              </li>
            ))}
          </ul>
        </section>
      ))}
      {canHere('room.create') && (types.data?.length ?? 0) > 0 && (
        <section className="space-y-2">
          <h2 className="text-lg font-medium">{t('pms.newRoom')}</h2>
          <Form onSubmit={create.mutate} pending={create.isPending} error={create.error} submit={t('pms.create')}>
            <Field name="number" label={t('pms.number')} placeholder="101" required />
            <Select name="room_type_id" label={t('pms.type')}>
              {types.data?.map((rt) => <option key={rt.id} value={rt.id}>{rt.code} · {rt.name}</option>)}
            </Select>
            <Field name="building" label={t('pms.building')} />
            <Field name="floor" label={t('pms.floor')} />
          </Form>
        </section>
      )}
    </AdminPage>
  )
}

/** Fiche chambre : informations, type daté, communications, mises hors service (3.2, 3.3). */
export function RoomPage() {
  const { t } = useTranslation()
  const { id = '' } = useParams()
  const { establishmentId } = useOrganisation()
  const room = useHereQuery<Room>(`pms/rooms/${id}`)
  if (!establishmentId) return <AdminPage title={t('menu.pms.rooms')} back="/chambres"><p>{t('context.chooseEstablishment')}</p></AdminPage>
  return (
    <AdminPage title={room.data ? t('pms.roomN', { number: room.data.number }) : t('menu.pms.rooms')} back="/chambres"
      loading={room.isPending} error={room.error}>
      {room.data && <RoomSheet key={room.data.version} room={room.data} />}
    </AdminPage>
  )
}

function RoomSheet({ room }: { room: Room }) {
  const { t } = useTranslation()
  const { canHere } = useOrganisation()
  const path = `pms/rooms/${room.id}`
  const types = useHereQuery<RoomType[]>('pms/room-types')
  const others = useHereQuery<RoomRow[]>('pms/rooms')
  const [other, setOther] = useState('')
  const save = useOrgMutation<Room, Record<string, string>>((v) => ({
    path, method: 'PATCH', here: true,
    body: { version: room.version, number: v.number, floor: v.floor ?? '', building: v.building ?? '', notes: v.notes ?? '' },
  }))
  const changeType = useOrgMutation<Room, Record<string, string>>((v) => ({
    path: `${path}/change-type`, here: true,
    body: { room_type_id: v.room_type_id, effective_from: v.effective_from, reason: v.reason ?? '' },
  }))
  const link = useOrgMutation<Room, 'connect' | 'disconnect'>((action) => ({
    path: `${path}/${action}`, here: true, body: { other_id: other },
  }))
  const block = useOrgMutation<Room, Record<string, string>>((v) => ({
    path: `${path}/blocks`, here: true,
    body: { reason: v.reason, start_date: v.start_date, end_date: v.end_date || null },
  }))
  const [ending, setEnding] = useState('')
  const extend = useOrgMutation<Room, Record<string, string>>((v) => ({
    path: `pms/blocks/${ending}`, method: 'PUT', here: true, body: { end_date: v.end_date || null },
  }), () => setEnding(''))
  const release = useOrgMutation<Room, string>((blockId) => ({ path: `pms/blocks/${blockId}/release`, here: true }))
  const archive = useOrgMutation<Room, void>(() => ({ path: `${path}/${room.status === 'active' ? 'archive' : 'reactivate'}`, here: true }))
  const [today] = useState(() => new Date().toISOString().slice(0, 10))
  return (
    <div className="space-y-5">
      <p>
        {room.room_type_code} · {room.room_type_name} · {t(`pms.cleanliness.${room.cleanliness}`)}
        {room.out_of_service && <strong className="text-red-700"> · {t('pms.outOfService')}</strong>}
        {room.status === 'archivee' && ` · ${t('pms.archived')}`}
      </p>

      {canHere('room.edit') && (
        <Form onSubmit={save.mutate} pending={save.isPending} error={save.error} submit={t('profile.save')}>
          <Field name="number" label={t('pms.number')} defaultValue={room.number} required />
          <Field name="building" label={t('pms.building')} defaultValue={room.building} />
          <Field name="floor" label={t('pms.floor')} defaultValue={room.floor} />
          <Field name="notes" label={t('pms.notes')} defaultValue={room.notes} />
        </Form>
      )}

      <section className="space-y-2">
        <h2 className="text-lg font-medium">{t('pms.typeHistory')}</h2>
        <ul className="text-sm">
          {room.type_history.map((p) => (
            <li key={p.valid_from}>{p.room_type_code} · {t('pms.fromTo', { from: p.valid_from, to: p.valid_to ?? '…' })}{p.reason && ` · ${p.reason}`}</li>
          ))}
        </ul>
        {canHere('room.edit') && (
          <Form onSubmit={changeType.mutate} pending={changeType.isPending} error={changeType.error} submit={t('pms.changeType')}>
            <Select name="room_type_id" label={t('pms.newType')}>
              {types.data?.filter((rt) => rt.id !== room.room_type_id).map((rt) => <option key={rt.id} value={rt.id}>{rt.code} · {rt.name}</option>)}
            </Select>
            <Field name="effective_from" type="date" min={today} defaultValue={today} label={t('pms.effectiveFrom')} required />
            <Field name="reason" label={t('pms.reason')} />
          </Form>
        )}
      </section>

      <section className="space-y-2">
        <h2 className="text-lg font-medium">{t('pms.connected')}</h2>
        {room.connected.length === 0 && <p className="text-sm">{t('pms.noConnection')}</p>}
        <ul className="text-sm">{room.connected.map((c) => <li key={c.id}><Link className="underline" to={`/chambres/${c.id}`}>{c.number}</Link></li>)}</ul>
        {canHere('room.edit') && (
          <div className="flex flex-wrap items-end gap-2">
            <Select label={t('pms.otherRoom')} value={other} onChange={(e) => setOther(e.target.value)}>
              <option value="">—</option>
              {others.data?.filter((r) => r.id !== room.id).map((r) => <option key={r.id} value={r.id}>{r.number}</option>)}
            </Select>
            <Button disabled={!other} onClick={() => link.mutate('connect')}>{t('pms.connect')}</Button>
            <Button disabled={!other} onClick={() => link.mutate('disconnect')}>{t('pms.disconnect')}</Button>
          </div>
        )}
        <ErrorMessage error={link.error} />
      </section>

      <section className="space-y-2">
        <h2 className="text-lg font-medium">{t('pms.blocks')}</h2>
        {room.blocks.length === 0 && <p className="text-sm">{t('pms.noBlock')}</p>}
        <ul className="text-sm">
          {room.blocks.map((b) => (
            <li key={b.id}>
              {t('pms.fromTo', { from: b.start_date, to: b.end_date ?? '…' })} · {b.reason}
              {b.released_at && ` · ${t('pms.released')}`}
              {b.held_by.length > 0 && ` · ${t('pms.heldBy', { names: b.held_by.join(', ') })}`}
              {!b.released_at && (!b.end_date || b.end_date > today) && canHere('room.block') && (
                <> · <button type="button" className="underline" onClick={() => release.mutate(b.id)}>{t('pms.release')}</button> · <button type="button" className="underline" onClick={() => { extend.reset(); setEnding(ending === b.id ? '' : b.id) }}>{t('pms.changeEnd')}</button></>
              )}
              {ending === b.id && (
                <Form onSubmit={extend.mutate} pending={extend.isPending} error={extend.error} submit={t('pms.saveEnd')}>
                  <Field name="end_date" type="date" min={today} defaultValue={b.end_date ?? ''} label={t('pms.endOptional')} />
                </Form>
              )}
            </li>
          ))}
        </ul>
        <ErrorMessage error={release.error} />
        {canHere('room.block') && room.status === 'active' && (
          <Form onSubmit={block.mutate} pending={block.isPending} error={block.error} submit={t('pms.block')}>
            <Field name="reason" label={t('pms.reason')} required />
            <Field name="start_date" type="date" min={today} defaultValue={today} label={t('pms.start')} required />
            <Field name="end_date" type="date" label={t('pms.endOptional')} />
          </Form>
        )}
      </section>

      {canHere('room.edit') && (
        <>
          <Button variant={room.status === 'active' ? 'danger' : 'secondary'}
            onClick={() => { if (room.status !== 'active' || window.confirm(t('pms.confirmArchive', { number: room.number }))) archive.mutate() }}>
            {t(room.status === 'active' ? 'pms.archive' : 'pms.reactivate')}
          </Button>
          <ErrorMessage error={archive.error} />
        </>
      )}
    </div>
  )
}
