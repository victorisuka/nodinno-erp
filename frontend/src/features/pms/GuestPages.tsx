import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import type { components } from '@/api/schema'
import { Button, ErrorMessage, Field, Form } from '@/components/ui'
import { useHereQuery, useOrganisation, useOrgMutation } from '@/features/admin/api'
import { AdminPage, Select } from '@/features/admin/shared'
import { DOCUMENTS } from './documents'
import { CustomerChooser, type Chosen } from './ReservationsPages'

type Schemas = components['schemas']
type WatchEntry = Schemas['WatchEntry']
type LostItem = Schemas['LostItem']
type Room = Schemas['Room']
const KINDS = ['interdit', 'impaye', 'autre']

/** E82 Vigilance : chaque ouverture de cette page est journalisée. */
export function WatchlistPage() {
  const { t } = useTranslation()
  const { establishmentId, canHere } = useOrganisation()
  const [lifted, setLifted] = useState(false)
  const [customer, setCustomer] = useState<Chosen>(null)
  const list = useHereQuery<WatchEntry[]>(`pms/watchlist?lifted=${lifted}`)
  const add = useOrgMutation<WatchEntry, Record<string, string>>((v) => ({
    path: 'pms/watchlist', here: true, body: { customer_id: customer?.id, kind: v.kind, reason: v.reason },
  }), () => setCustomer(null))
  const lift = useOrgMutation<WatchEntry, { id: string; reason: string }>(({ id, reason }) => ({
    path: `pms/watchlist/${id}/lift`, here: true, body: { reason },
  }))
  const title = t('menu.pms.watchlist')
  if (!establishmentId) return <AdminPage title={title}><p>{t('context.chooseEstablishment')}</p></AdminPage>
  return (
    <AdminPage title={title} loading={list.isPending} error={list.error}>
      <p className="text-sm text-neutral-600">{t('watchlist.help')}</p>
      <label className="flex gap-2"><input type="checkbox" checked={lifted} onChange={(e) => setLifted(e.target.checked)} /> {t('watchlist.withLifted')}</label>
      {list.data?.length === 0 && <p>{t('watchlist.none')}</p>}
      <ul className="divide-y">
        {list.data?.map((e) => (
          <li key={e.id} className={`space-y-1 py-2 ${e.active ? '' : 'text-neutral-500'}`}>
            <p><Link className="underline" to={`/clients/${e.customer_id}`}>{e.customer_name}</Link> · {t(`watchlist.kinds.${e.kind}`)}</p>
            <p>{e.reason}</p>
            <p className="text-sm">{t('watchlist.addedBy', { name: e.added_by, date: new Date(e.created_at).toLocaleDateString() })}
              {e.lifted_at && ` · ${t('watchlist.lifted', { reason: e.lift_reason })}`}</p>
            {e.active && canHere('watchlist.manage') && (
              <button type="button" className="underline" onClick={() => {
                const reason = window.prompt(t('watchlist.liftReason'))
                if (reason?.trim()) lift.mutate({ id: e.id, reason })
              }}>{t('watchlist.lift')}</button>
            )}
          </li>
        ))}
      </ul>
      <ErrorMessage error={lift.error} />
      {canHere('watchlist.manage') && (
        <section className="space-y-2">
          <h2 className="font-medium">{t('watchlist.add')}</h2>
          <CustomerChooser label={t('booking.customer')} chosen={customer} onChoose={setCustomer} />
          {customer && (
            <Form onSubmit={add.mutate} pending={add.isPending} error={add.error} submit={t('watchlist.add')}>
              <Select name="kind" label={t('watchlist.kind')}>{KINDS.map((k) => <option key={k} value={k}>{t(`watchlist.kinds.${k}`)}</option>)}</Select>
              <Field name="reason" label={t('watchlist.reason')} required maxLength={500} />
            </Form>
          )}
        </section>
      )}
    </AdminPage>
  )
}

/** Objets trouvés (7.8). */
export function LostItemsPage() {
  const { t } = useTranslation()
  const { establishmentId, canHere } = useOrganisation()
  const [status, setStatus] = useState('garde')
  const [q, setQ] = useState('')
  const list = useHereQuery<LostItem[]>(`pms/lost-items?status=${status}&q=${encodeURIComponent(q)}`)
  const [adding, setAdding] = useState(false)
  const title = t('menu.pms.lostItems')
  if (!establishmentId) return <AdminPage title={title}><p>{t('context.chooseEstablishment')}</p></AdminPage>
  return (
    <AdminPage title={title} error={list.error}>
      {canHere('lost_item.report') && <Button onClick={() => setAdding(!adding)}>{t(adding ? 'common.cancel' : 'lostItems.add')}</Button>}
      {adding && <LostItemForm onDone={() => setAdding(false)} />}
      <div className="grid grid-cols-2 gap-3">
        <Select label={t('booking.status')} value={status} onChange={(e) => setStatus(e.target.value)}>
          {['garde', 'restitue', 'jete'].map((s) => <option key={s} value={s}>{t(`lostItems.statuses.${s}`)}</option>)}
        </Select>
        <Field label={t('lostItems.description')} value={q} onChange={(e) => setQ(e.target.value)} />
      </div>
      {list.isPending && <p role="status">{t('common.loading')}</p>}
      {list.data?.length === 0 && <p>{t('lostItems.none')}</p>}
      <ul className="divide-y">{list.data?.map((item) => <LostItemRow key={item.id} item={item} />)}</ul>
    </AdminPage>
  )
}

function LostItemRow({ item }: { item: LostItem }) {
  const { t } = useTranslation()
  const { canHere } = useOrganisation()
  const [returning, setReturning] = useState(false)
  const back = useOrgMutation<LostItem, Record<string, string>>((v) => ({
    path: `pms/lost-items/${item.id}/return`, here: true,
    body: { returned_to: v.returned_to, document_type: v.document_type, document_ending: v.document_ending, note: v.note },
  }))
  const discard = useOrgMutation<LostItem, string>((note) => ({ path: `pms/lost-items/${item.id}/discard`, here: true, body: { note } }))
  return (
    <li className="space-y-1 py-2">
      <p><strong>{item.description}</strong> · {item.place} · {item.found_on}{item.storage && ` · ${item.storage}`}</p>
      {item.reservation_id && (
        <p className="text-sm">{t('lostItems.lastStay')} : <Link className="underline" to={`/reservations/${item.reservation_id}`}>{item.guest_name} ({item.reservation_number})</Link></p>
      )}
      {item.returned_to && (
        <p className="text-sm">{t('lostItems.returnedTo', {
          name: item.returned_to, document: t(`preRegistration.documents.${item.document_type}`), ending: item.document_ending ? ` …${item.document_ending}` : '',
        })}</p>
      )}
      {item.closing_note && <p className="text-sm">{item.closing_note}</p>}
      {item.status === 'garde' && canHere('lost_item.manage') && (
        <div className="flex gap-3">
          <button type="button" className="underline" onClick={() => setReturning(!returning)}>{t('lostItems.return')}</button>
          <button type="button" className="underline" onClick={() => {
            const note = window.prompt(t('lostItems.discardReason'))
            if (note?.trim()) discard.mutate(note)
          }}>{t('lostItems.discard')}</button>
        </div>
      )}
      {returning && item.status === 'garde' && (
        <Form onSubmit={back.mutate} pending={back.isPending} error={back.error} submit={t('lostItems.confirmReturn')}>
          <Field name="returned_to" label={t('lostItems.person')} required maxLength={200} defaultValue={item.guest_name ?? ''} />
          <Select name="document_type" label={t('lostItems.document')}>
            {DOCUMENTS.map((d) => <option key={d} value={d}>{t(`preRegistration.documents.${d}`)}</option>)}
          </Select>
          <Field name="document_ending" label={t('lostItems.ending')} maxLength={4} />
          <Field name="note" label={t('booking.notes')} maxLength={200} />
        </Form>
      )}
      <ErrorMessage error={discard.error} />
    </li>
  )
}

function LostItemForm({ onDone }: { onDone: () => void }) {
  const { t } = useTranslation()
  const { canHere } = useOrganisation()
  const rooms = useHereQuery<Room[]>('pms/rooms', canHere('room.view'))
  const add = useOrgMutation<Schemas['LostItemReceipt'], Record<string, string>>((v) => ({
    path: 'pms/lost-items', here: true,
    body: { description: v.description, room_id: v.room_id || null, place: v.place, found_on: v.found_on || null, storage: v.storage },
  }), onDone)
  return (
    <Form onSubmit={add.mutate} pending={add.isPending} error={add.error} submit={t('lostItems.add')}>
      <Field name="description" label={t('lostItems.description')} required maxLength={500} />
      <Select name="room_id" label={t('booking.room')}>
        <option value="">{t('lostItems.elsewhere')}</option>
        {rooms.data?.map((r) => <option key={r.id} value={r.id}>{r.number}</option>)}
      </Select>
      <Field name="place" label={t('lostItems.place')} maxLength={150} />
      <Field name="found_on" type="date" label={t('lostItems.foundOn')} />
      <Field name="storage" label={t('lostItems.storage')} maxLength={150} />
    </Form>
  )
}
