import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useNavigate, useSearchParams } from 'react-router'
import { Button, ErrorMessage, Field, LinkButton } from '@/components/ui'
import { useHereQuery, useOrganisation, useOrgMutation } from '@/features/admin/api'
import { AdminPage, Select } from '@/features/admin/shared'
import { KINDS, ORDER_STATUSES, PRIORITIES, type Options, type Order, type OrderPage as OrderList } from './model'
import { Area, ChoiceField, OrderLine, Pager, Tick } from './shared'

/** Ordres de travail ; « les miens » pour un technicien. */
export function OrdersPage() {
  const { t } = useTranslation()
  const { establishmentId, canHere } = useOrganisation()
  const [params, setParams] = useSearchParams()
  // Le technicien arrive sur ses ordres ouverts ; un choix de sa part l'emporte.
  const technician = canHere('work_order.execute') && !canHere('work_order.plan')
  const asked = new URLSearchParams(params)
  if (!asked.has('status')) asked.set('status', 'ouverts')
  if (!asked.has('mine') && technician) asked.set('mine', '1')
  const page = Number(asked.get('page') ?? 1)
  const query = new URLSearchParams(asked)
  if (query.get('status') === 'tous') query.delete('status')
  const list = useHereQuery<OrderList>(`maintenance/work-orders?${query}`)
  const title = t('menu.maintenance.orders')
  if (!establishmentId) return <AdminPage title={title}><p>{t('context.chooseEstablishment')}</p></AdminPage>
  function filter(name: string, value: string) {
    const next = new URLSearchParams(asked)
    next.set(name, value)
    if (name !== 'page') next.delete('page')
    setParams(next, { replace: true })
  }
  return (
    <AdminPage title={title} loading={list.isPending} error={list.error}
      actions={canHere('work_order.create') && <LinkButton variant="primary" to="/ordres-de-travail/nouveau">{t('maintenance.newOrder')}</LinkButton>}>
      <div className="grid gap-3 sm:grid-cols-2">
        <Field type="search" label={t('maintenance.search')} value={asked.get('search') ?? ''} onChange={(e) => filter('search', e.target.value)} />
        <Select label={t('maintenance.status')} value={asked.get('status') ?? ''} onChange={(e) => filter('status', e.target.value)}>
          <option value="ouverts">{t('maintenance.openOrders')}</option>
          <option value="tous">{t('common.all')}</option>
          {ORDER_STATUSES.map((s) => <option key={s} value={s}>{t(`maintenance.orderStatuses.${s}`)}</option>)}
        </Select>
      </div>
      {canHere('work_order.execute') && <label className="flex gap-2"><input type="checkbox" checked={asked.get('mine') === '1'} onChange={(e) => filter('mine', e.target.checked ? '1' : '0')} /> {t('maintenance.onlyMyOrders')}</label>}
      {list.data?.results.length === 0 && <p>{t('maintenance.noOrder')}</p>}
      <ul className="divide-y">{list.data?.results.map((o) => <OrderLine key={o.id} row={o} />)}</ul>
      <Pager page={page} next={list.data?.next} onPage={(p) => filter('page', String(p))} />
    </AdminPage>
  )
}

export function NewOrderPage() {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const { establishmentId } = useOrganisation()
  const [params] = useSearchParams()
  const options = useHereQuery<Options>('maintenance/work-orders/options')
  const previous = params.get('previous') ?? ''
  const old = useHereQuery<Order>(`maintenance/work-orders/${previous}`, !!previous)
  const save = useOrgMutation<Order, OrderBody>((body) => ({ path: 'maintenance/work-orders', here: true, body: { ...body, previous_id: previous || null } }), (order) => navigate(`/ordres-de-travail/${order.id}`))
  const title = t('maintenance.newOrder')
  if (!establishmentId) return <AdminPage title={title}><p>{t('context.chooseEstablishment')}</p></AdminPage>
  return (
    <AdminPage title={title} subtitle={old.data && t('maintenance.follows', { number: old.data.number })} back="/ordres-de-travail" loading={options.isPending || old.isLoading} error={options.error ?? old.error}>
      {options.data && <OrderForm options={options.data} place={old.data?.location_id} item={old.data?.equipment?.id ?? params.get('equipment') ?? ''} pending={save.isPending} error={save.error} submit={t('maintenance.create')} onSubmit={save.mutate} />}
    </AdminPage>
  )
}

export type OrderBody = Record<string, unknown>
/** Création et modification ; le lieu et l'équipement ne changent plus ensuite. */
export function OrderForm({ order, options, place: firstPlace = '', item: firstItem = '', pending, error, submit, onSubmit, onCancel }: {
  order?: Order
  options?: Options
  place?: string
  item?: string
  pending: boolean
  error: unknown
  submit: string
  onSubmit: (body: OrderBody) => void
  onCancel?: () => void
}) {
  const { t } = useTranslation()
  const [item, setItem] = useState(firstItem)
  const [place, setPlace] = useState(firstPlace || options?.equipment.find((e) => e.id === firstItem)?.location_id || '')
  const [title, setTitle] = useState(order?.title ?? '')
  const [kind, setKind] = useState<string>(order?.kind ?? 'correctif')
  const [priority, setPriority] = useState<string>(order?.priority ?? 'normale')
  const [description, setDescription] = useState(order?.description ?? '')
  const [safety, setSafety] = useState(order?.safety ?? '')
  const [tasks, setTasks] = useState(order?.tasks.map((x) => x.label).join('\n') ?? '')
  const [blocking, setBlocking] = useState(order?.is_blocking ?? false)
  const inside = (options?.equipment ?? []).filter((e) => !place || e.location_id === place)
  return (
    <form className="card max-w-3xl space-y-4" onSubmit={(e) => {
      e.preventDefault()
      onSubmit({
        title, kind, priority, description, safety, is_blocking: blocking,
        tasks: tasks.split('\n').map((x) => x.trim()).filter(Boolean),
        ...(order ? { version: order.version } : { location_id: place || null, equipment_id: item || null }),
      })
    }}>
      <Field label={t('maintenance.title')} value={title} maxLength={150} required onChange={(e) => setTitle(e.target.value)} />
      {options && (
        <div className="grid gap-4 sm:grid-cols-2">
          <ChoiceField label={t('maintenance.place')} value={place} required choices={options.locations.map((l) => ({ id: l.id, label: l.path }))} onChange={(id) => { setPlace(id); setItem('') }} />
          <Select label={t('maintenance.equipmentOptional')} value={item} onChange={(e) => {
            setItem(e.target.value)
            const found = options.equipment.find((x) => x.id === e.target.value)
            if (found) setPlace(found.location_id)
          }}>
            <option value="">{t('maintenance.noEquipment')}</option>
            {inside.map((e) => <option key={e.id} value={e.id}>{e.name} ({e.code})</option>)}
          </Select>
        </div>
      )}
      <div className="grid gap-4 sm:grid-cols-2">
        <Select label={t('maintenance.kind')} value={kind} onChange={(e) => setKind(e.target.value)}>{KINDS.map((k) => <option key={k} value={k}>{t(`maintenance.kinds.${k}`)}</option>)}</Select>
        <Select label={t('maintenance.priority')} value={priority} onChange={(e) => setPriority(e.target.value)}>{PRIORITIES.map((p) => <option key={p} value={p}>{t(`maintenance.priorities.${p}`)}</option>)}</Select>
      </div>
      <Area label={t('maintenance.details')} value={description} maxLength={2000} onChange={(e) => setDescription(e.target.value)} />
      <Area label={t('maintenance.checklist')} value={tasks} onChange={(e) => setTasks(e.target.value)} />
      <Area label={t('maintenance.safety')} value={safety} maxLength={2000} onChange={(e) => setSafety(e.target.value)} />
      <Tick label={t('maintenance.placeClosedAsk')} checked={blocking} onChange={setBlocking} />
      <ErrorMessage error={error} />
      <div className="flex gap-2">
        <Button type="submit" disabled={pending || (!!options && !place)}>{submit}</Button>
        {onCancel && <Button onClick={onCancel}>{t('common.cancel')}</Button>}
      </div>
    </form>
  )
}
