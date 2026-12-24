import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useParams, useSearchParams } from 'react-router'
import { Badge, Button, CardTitle, ErrorMessage, Field, Form, LinkButton } from '@/components/ui'
import { useHereQuery, useOrganisation, useOrgMutation } from '@/features/admin/api'
import { AdminPage, Select } from '@/features/admin/shared'
import { ORDER_TONES, PRIORITIES, REQUEST_STATUSES, REQUEST_TONES, moment, type OrderPage, type Request, type RequestPage as RequestList } from './model'
import { ChoiceField, FileButton, Pager, Picture, PriorityBadge, RequestLine } from './shared'

/** Demandes de l'établissement, ou les siennes pour qui ne gère pas les ordres. */
export function RequestsPage() {
  const { t } = useTranslation()
  const { establishmentId, canHere } = useOrganisation()
  const [params, setParams] = useSearchParams()
  const page = Number(params.get('page') ?? 1)
  const list = useHereQuery<RequestList>(`maintenance/requests?${params}`)
  const manager = canHere('work_order.view')
  const title = t('menu.maintenance.requests')
  if (!establishmentId) return <AdminPage title={title}><p>{t('context.chooseEstablishment')}</p></AdminPage>
  function filter(name: string, value: string) {
    const next = new URLSearchParams(params)
    if (value) next.set(name, value)
    else next.delete(name)
    if (name !== 'page') next.delete('page')
    setParams(next, { replace: true })
  }
  return (
    <AdminPage title={title} subtitle={manager ? undefined : t('maintenance.ownRequests')} loading={list.isPending} error={list.error}
      actions={canHere('maintenance_request.create') && <LinkButton variant="primary" to="/signaler-une-panne">{t('menu.maintenance.report')}</LinkButton>}>
      <div className="grid gap-3 sm:grid-cols-2">
        <Field type="search" label={t('maintenance.search')} value={params.get('search') ?? ''} onChange={(e) => filter('search', e.target.value)} />
        <Select label={t('maintenance.status')} value={params.get('status') ?? ''} onChange={(e) => filter('status', e.target.value)}>
          <option value="">{t('common.all')}</option>
          <option value="ouvertes">{t('maintenance.openRequests')}</option>
          {REQUEST_STATUSES.map((s) => <option key={s} value={s}>{t(`maintenance.requestStatuses.${s}`)}</option>)}
        </Select>
      </div>
      {manager && <label className="flex gap-2"><input type="checkbox" checked={params.has('mine')} onChange={(e) => filter('mine', e.target.checked ? '1' : '')} /> {t('maintenance.onlyMyRequests')}</label>}
      {list.data?.results.length === 0 && <p>{t('maintenance.noRequest')}</p>}
      <ul className="divide-y">{list.data?.results.map((r) => <RequestLine key={r.id} row={r} />)}</ul>
      <Pager page={page} next={list.data?.next} onPage={(p) => filter('page', String(p))} />
    </AdminPage>
  )
}

export function RequestPage() {
  const { t } = useTranslation()
  const { id } = useParams()
  const { canHere } = useOrganisation()
  const found = useHereQuery<Request>(`maintenance/requests/${id}`)
  const row = found.data
  const manager = canHere('work_order.view')
  return (
    <AdminPage title={row?.description ?? t('menu.maintenance.requests')} subtitle={row?.number} back="/demandes-intervention" loading={found.isPending} error={found.error}>
      {row && (
        <>
          <section className="space-y-3">
            <p className="flex flex-wrap gap-2">
              <Badge tone={REQUEST_TONES[row.status]}>{t(`maintenance.requestStatuses.${row.status}`)}</Badge>
              <PriorityBadge priority={row.priority} />
              {row.is_blocking && <Badge tone="critical">{t('maintenance.blocking')}</Badge>}
              {row.late && <Badge tone="critical">{t('maintenance.late')}</Badge>}
            </p>
            <p><strong>{row.location}</strong> · {row.family}</p>
            {row.equipment && <p>{canHere('equipment.view') ? <Link className="underline" to={`/equipements/${row.equipment.id}`}>{row.equipment.name}</Link> : row.equipment.name} ({row.equipment.code})</p>}
            <p className="text-sm text-neutral-600">{t('maintenance.reportedBy', { name: row.requested_by || t('maintenance.someone'), at: moment(row.created_at) })}{row.followers > 0 && ` · ${t('maintenance.followers', { count: row.followers })}`}</p>
            {row.status === 'nouvelle' && row.due_at && <p className="text-sm">{t('maintenance.dueBefore', { at: moment(row.due_at) })}</p>}
            {row.reopen_reason && <p>{t('maintenance.reopenedBecause', { reason: row.reopen_reason })}</p>}
            {row.rejection_reason && <p>{t('maintenance.rejectedBecause', { reason: row.rejection_reason })}</p>}
            {row.solution && <p>{t('maintenance.solvedBy', { solution: row.solution })}</p>}
            {([['order', row.order], ['previousOrder', row.previous_order]] as const).map(([key, order]) => order && (
              <p key={key}>{t(`maintenance.${key}`)} {manager ? <Link className="underline" to={`/ordres-de-travail/${order.id}`}>{order.number}</Link> : order.number} <Badge tone={ORDER_TONES[order.status]}>{t(`maintenance.orderStatuses.${order.status}`)}</Badge></p>
            ))}
            {row.photos.length > 0 && <div className="flex flex-wrap gap-3">{row.photos.map((p) => <Picture key={p} path={`maintenance/photos/${p}`} alt={t('maintenance.photoOf', { name: row.number })} />)}</div>}
            {(row.mine || manager) && canHere('maintenance_request.create') && ['nouvelle', 'prise_en_charge'].includes(row.status) && row.photos.length < 5 && <div className="max-w-sm"><FileButton path={`maintenance/requests/${row.id}/photos`} label={t('maintenance.addPhoto')} /></div>}
          </section>
          {row.status === 'nouvelle' && <Triage key={row.version} row={row} />}
          {row.can_reopen && canHere('maintenance_request.create') && <Reopen row={row} />}
        </>
      )}
    </AdminPage>
  )
}

/** Trier : un nouvel ordre, un ordre déjà ouvert, une autre priorité ou un refus. */
function Triage({ row }: { row: Request }) {
  const { t } = useTranslation()
  const { canHere } = useOrganisation()
  const [way, setWay] = useState<'' | 'join' | 'reject'>('')
  const act = useOrgMutation<Request, { action: string; [key: string]: unknown }>(({ action, ...body }) => ({ path: `maintenance/requests/${row.id}/${action}`, here: true, body: { version: row.version, ...body } }))
  const open = useHereQuery<OrderPage>('maintenance/work-orders?status=ouverts&page_size=100', way === 'join')
  const [order, setOrder] = useState('')
  const plan = canHere('work_order.plan')
  const create = canHere('work_order.create')
  if (!plan && !create) return null
  // Un ordre terminé attend son contrôle : on n'y ajoute plus rien.
  const choices = (open.data?.results ?? []).filter((o) => o.status !== 'termine').map((o) => ({ id: o.id, label: `${o.number} · ${o.title}` }))
  return (
    <section className="space-y-4">
      <CardTitle>{t('maintenance.triage')}</CardTitle>
      {plan && (
        <div className="max-w-xs">
          <Select label={t('maintenance.priority')} value={row.priority} disabled={act.isPending} onChange={(e) => act.mutate({ action: 'priority', priority: e.target.value })}>
            {PRIORITIES.map((p) => <option key={p} value={p}>{t(`maintenance.priorities.${p}`)}</option>)}
          </Select>
        </div>
      )}
      <div className="flex flex-wrap gap-2">
        {create && <Button variant="primary" disabled={act.isPending} onClick={() => act.mutate({ action: 'assign' })}>{t('maintenance.makeOrder')}</Button>}
        {create && <Button onClick={() => setWay(way === 'join' ? '' : 'join')}>{t('maintenance.attachOrder')}</Button>}
        {plan && <Button onClick={() => setWay(way === 'reject' ? '' : 'reject')}>{t('maintenance.reject')}</Button>}
      </div>
      {way === 'join' && (
        <Form pending={act.isPending || !order} error={open.error} submit={t('maintenance.attach')} onSubmit={() => act.mutate({ action: 'assign', work_order_id: order })}>
          <ChoiceField label={t('maintenance.openOrder')} value={order} onChange={setOrder} choices={choices} required />
        </Form>
      )}
      {way === 'reject' && (
        <Form pending={act.isPending} error={null} submit={t('maintenance.confirmReject')} onSubmit={(v) => act.mutate({ action: 'reject', reason: v.reason })}>
          <Field name="reason" label={t('maintenance.rejectReason')} maxLength={300} required />
        </Form>
      )}
      <ErrorMessage error={act.error} />
    </section>
  )
}

function Reopen({ row }: { row: Request }) {
  const { t } = useTranslation()
  const save = useOrgMutation<Request, Record<string, string>>((v) => ({ path: `maintenance/requests/${row.id}/reopen`, here: true, body: { reason: v.reason } }))
  return (
    <section>
      <CardTitle>{t('maintenance.reopenTitle')}</CardTitle>
      <Form pending={save.isPending} error={save.error} submit={t('maintenance.reopen')} onSubmit={save.mutate}>
        <Field name="reason" label={t('maintenance.reopenReason')} maxLength={300} required />
      </Form>
    </section>
  )
}
