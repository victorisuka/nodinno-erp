import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useParams } from 'react-router'
import type { components } from '@/api/schema'
import { Badge, Button, CardTitle, ErrorMessage, Field, type Tone } from '@/components/ui'
import { useHereQuery, useOrganisation, useOrgMutation } from '@/features/admin/api'
import { AdminPage, Select } from '@/features/admin/shared'
import { Tick } from '@/features/maintenance/shared'
import { amount } from '@/features/socle/billing'
import { showDates } from '@/lib/dates'
import { STATUS_TONES, type Booking } from './model'
import { decimal } from './quote'

type Tab = components['schemas']['EventTab']
type MenuItem = components['schemas']['TabMenuItem']
type Draft = { item_id: string; name: string; quantity: string; per_person: boolean }

const TONES: Record<Tab['level'], Tone> = { libre: 'good', proche: 'warning', atteinte: 'critical' }

/** Ce que le point de vente sert pour l'événement : limite, forfait et additions (10.4). */
export function TabPage() {
  const { t } = useTranslation()
  const { id = '' } = useParams()
  const { establishmentId, canHere } = useOrganisation()
  const booking = useHereQuery<Booking>(`events/bookings/${id}`)
  const found = useHereQuery<Tab>(`events/bookings/${id}/tab`)
  const [editing, setEditing] = useState(false)
  if (!establishmentId) return <AdminPage title={t('banquets.tab.title')}><p>{t('context.chooseEstablishment')}</p></AdminPage>
  const row = booking.data
  const data = found.data
  const editable = !!data && data.active && data.editable && canHere('event.edit')
  return (
    <AdminPage title={row ? t('banquets.tab.named', { title: row.title }) : t('banquets.tab.title')} back={`/banquets/dossiers/${id}`} loading={booking.isPending || found.isPending} error={booking.error ?? found.error}
      actions={editable && data.version !== null && <Button onClick={() => setEditing(!editing)}>{t(editing ? 'common.cancel' : 'banquets.edit')}</Button>}>
      {row && data && (
        <>
          <p className="flex flex-wrap items-center gap-2"><span>{row.number}</span> <Badge tone={STATUS_TONES[row.status]}>{t(`banquets.statuses.${row.status}`)}</Badge></p>
          {!data.active && <p>{t('banquets.tab.noPos')}</p>}
          {data.active && !data.editable && data.version === null && <p>{t('banquets.tab.afterConfirmation')}</p>}
          {editable && (editing || data.version === null)
            ? <Settings key={data.version ?? 0} id={id} data={data} onDone={() => setEditing(false)} />
            : data.version !== null && <Current data={data} />}
          {data.open_orders.length > 0 && <p role="note" className="text-amber-800">{t('banquets.tab.openOrders', { list: data.open_orders.map((o) => t('banquets.tab.order', { number: o.number, outlet: o.outlet })).join(', ') })}</p>}
          {data.version !== null && <Charges data={data} />}
        </>
      )}
    </AdminPage>
  )
}

function Current({ data }: { data: Tab }) {
  const { t } = useTranslation()
  return (
    <section className="space-y-3">
      <CardTitle>{t('banquets.tab.account')}</CardTitle>
      {data.limit === null ? <p>{t('banquets.tab.noAccount')}</p> : (
        <p className="flex flex-wrap items-center gap-2">
          {t('banquets.tab.usedOf', { used: amount(data.used, data.currency), limit: amount(data.limit, data.currency) })}
          <Badge tone={TONES[data.level]}>{t(`banquets.tab.levels.${data.level}`)}</Badge>
        </p>
      )}
      <CardTitle>{t('banquets.tab.included')}</CardTitle>
      {data.items.length === 0 && <p>{t('banquets.tab.noItem')}</p>}
      <ul className="divide-y">
        {data.items.map((item) => (
          <li key={item.item_id} className="py-2">
            <strong>{item.name}</strong> · {t('banquets.tab.served', { used: item.used, planned: item.planned })}
            {item.per_person && <span className="block text-sm text-neutral-600">{t('banquets.tab.each', { count: item.quantity, people: data.people })}</span>}
          </li>
        ))}
      </ul>
    </section>
  )
}

function Settings({ id, data, onDone }: { id: string; data: Tab; onDone: () => void }) {
  const { t } = useTranslation()
  const menu = useHereQuery<MenuItem[]>('events/tab-menu')
  const [open, setOpen] = useState(data.version === null || data.limit !== null)
  const [limit, setLimit] = useState(data.limit?.replace('.', ',') ?? '')
  const [items, setItems] = useState<Draft[]>(() => data.items.map((i) => ({ item_id: i.item_id, name: i.name, quantity: String(i.quantity), per_person: i.per_person })))
  const save = useOrgMutation<Tab>(() => ({
    path: `events/bookings/${id}/tab`, here: true, method: 'PUT',
    body: { version: data.version, limit: open ? decimal(limit) : null, items: items.map(({ item_id, quantity, per_person }) => ({ item_id, quantity: Number(quantity), per_person })) },
  }), onDone)
  const change = (item: string, values: Partial<Draft>) => setItems(items.map((row) => (row.item_id === item ? { ...row, ...values } : row)))
  const free = menu.data?.filter((m) => !items.some((row) => row.item_id === m.id)) ?? []
  const places = new Set(menu.data?.map((m) => m.place)).size > 1
  return (
    <form className="space-y-4" onSubmit={(e) => { e.preventDefault(); save.mutate(undefined) }}>
      <CardTitle>{t('banquets.tab.account')}</CardTitle>
      <Tick label={t('banquets.tab.openAccount')} checked={open} onChange={setOpen} />
      {open && <Field label={t('banquets.tab.limit', { currency: data.currency })} inputMode="decimal" required value={limit} onChange={(e) => setLimit(e.target.value)} />}
      <p className="text-sm text-neutral-600">{t(open ? 'banquets.tab.limitHelp' : 'banquets.tab.noAccount')}</p>
      <CardTitle>{t('banquets.tab.included')}</CardTitle>
      <p className="text-sm text-neutral-600">{t('banquets.tab.includedHelp', { count: data.people })}</p>
      <ErrorMessage error={menu.error} />
      <ul className="divide-y">
        {items.map((row) => (
          <li key={row.item_id} className="flex flex-wrap items-end gap-3 py-2">
            <strong className="min-w-40 grow self-center">{row.name}</strong>
            <Field label={t('banquets.tab.quantityOf', { name: row.name })} type="number" min={1} required value={row.quantity} onChange={(e) => change(row.item_id, { quantity: e.target.value })} />
            <Tick label={t('banquets.tab.perPerson')} checked={row.per_person} onChange={(per_person) => change(row.item_id, { per_person })} />
            <Button aria-label={t('banquets.removeNamed', { name: row.name })} onClick={() => setItems(items.filter((x) => x !== row))}>{t('banquets.remove')}</Button>
          </li>
        ))}
      </ul>
      {free.length > 0 && (
        <Select label={t('banquets.tab.add')} value="" onChange={(e) => {
          const item = free.find((m) => m.id === e.target.value)
          if (item) setItems([...items, { item_id: item.id, name: item.name, quantity: '1', per_person: false }])
        }}>
          <option value="">{t('banquets.tab.choose')}</option>
          {free.map((m) => <option key={m.id} value={m.id}>{[m.name, m.category, places && m.place].filter(Boolean).join(' · ')}</option>)}
        </Select>
      )}
      <ErrorMessage error={save.error} />
      <Button type="submit" variant="primary" disabled={save.isPending}>{t('banquets.save')}</Button>
    </form>
  )
}

function Charges({ data }: { data: Tab }) {
  const { t } = useTranslation()
  return (
    <section className="space-y-3">
      <CardTitle>{t('banquets.tab.charges')}</CardTitle>
      {data.charges.length === 0 && <p>{t('banquets.tab.noCharge')}</p>}
      <ul className="divide-y">
        {data.charges.map((row) => (
          <li key={row.id} className="flex flex-wrap justify-between gap-3 py-2">
            <span>
              {t('banquets.tab.order', { number: row.order_number, outlet: row.outlet })} · {showDates(row.on_date)} {row.cancelled && <Badge>{t('banquets.tab.cancelled')}</Badge>}
              {row.cancelled && <span className="block text-sm text-neutral-600">{row.cancel_reason}</span>}
              {!row.cancelled && Number(row.over) > 0 && <span className="block text-sm text-amber-800">{t(row.agreed_name ? 'banquets.tab.overAgreed' : 'banquets.tab.over', { value: amount(row.over, data.currency), name: row.agreed_name })}</span>}
            </span>
            <span className={`tabular-nums ${row.cancelled ? 'line-through' : 'font-semibold'}`}>{amount(row.total, data.currency)}</span>
          </li>
        ))}
      </ul>
    </section>
  )
}
