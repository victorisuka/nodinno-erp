import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import type { components } from '@/api/schema'
import { Badge, Button, Field } from '@/components/ui'
import { useHereQuery, useOrganisation, useOrgMutation } from '@/features/admin/api'
import { AdminPage } from '@/features/admin/shared'
import { REFRESH } from '../orders'
import { ErrorMessage } from '../shared'
import { useOffline } from './store'

type Conflict = Required<components['schemas']['Conflict']>
type Resolution = components['schemas']['ConflictResolveInput']
const moment = (value: string) => new Date(value).toLocaleString('fr-FR', { dateStyle: 'short', timeStyle: 'short' })

/** E106 Synchronisation : ce qui attend ici, et ce qui demande une décision (9.3). */
export function SyncPage() {
  const { t } = useTranslation()
  const { establishmentId } = useOrganisation()
  const queue = useOffline((state) => state.queue)
  const conflicts = useHereQuery<Conflict[]>('pos/sync/conflicts', true, REFRESH)
  if (!establishmentId) return <AdminPage title={t('menu.pos.sync')}><p>{t('context.chooseEstablishment')}</p></AdminPage>
  // Une commande se traite d'un bloc, dans l'ordre des gestes.
  const groups = new Map<string, Conflict[]>()
  for (const row of conflicts.data ?? []) {
    const key = `${row.terminal_name}|${row.order_id ?? row.order_ref}`
    groups.set(key, [...(groups.get(key) ?? []), row])
  }
  return (
    <AdminPage title={t('menu.pos.sync')} subtitle={t('pos.offline.pageHelp')}>
      {queue.length > 0 && (
        <section className="space-y-3">
          <h2 className="text-base font-semibold">{t('pos.offline.here')}</h2>
          <p>{t('pos.offline.waiting', { count: queue.length })}</p>
          <ul className="space-y-1 text-sm">
            {queue.map((op) => <li key={op.operation_id}><span className="tabular-nums text-neutral-600">{moment(op.entered_at)}</span> · {op.label}</li>)}
          </ul>
        </section>
      )}
      <ErrorMessage error={conflicts.error} />
      {conflicts.isPending && <p role="status">{t('common.loading')}</p>}
      {conflicts.data?.length === 0 && <p>{t('pos.offline.noConflict')}</p>}
      {[...groups].map(([key, rows]) => <Group key={key} rows={rows} />)}
    </AdminPage>
  )
}

function Group({ rows }: { rows: Conflict[] }) {
  const { t } = useTranslation()
  const [first] = rows
  return (
    <section className="space-y-3" aria-label={first.place || t('pos.offline.unopened')}>
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <h2 className="text-base font-semibold">
          {first.place || t('pos.offline.unopened')}{first.order_number ? ` · ${t('pos.order.number', { number: first.order_number })}` : ''}
        </h2>
        {first.order_id && <Link to={`/salle/${first.order_id}`} className="text-sm underline">{t('pos.offline.seeOrder')}</Link>}
      </div>
      <p className="text-sm text-neutral-600">{t('pos.offline.from', { terminal: first.terminal_name, name: first.author_name || t('pos.offline.nobody'), date: moment(first.received_at) })}</p>
      <ul className="divide-y divide-neutral-200">{rows.map((row) => <Row key={row.id} row={row} />)}</ul>
    </section>
  )
}

function Row({ row }: { row: Conflict }) {
  const { t } = useTranslation()
  const [discarding, setDiscarding] = useState(false)
  const resolve = useOrgMutation<Conflict, Resolution>((body) => ({ path: `pos/sync/conflicts/${row.id}/resolve`, here: true, body }), () => setDiscarding(false))
  const blocked = row.status === 'bloquee'
  return (
    <li className="space-y-2 py-3">
      <p className="flex flex-wrap items-center gap-2">
        <Badge tone={blocked ? 'critical' : 'warning'}>{t(blocked ? 'pos.offline.notApplied' : 'pos.offline.applied')}</Badge>
        <strong>{t(`pos.offline.kinds.${row.kind}`)}</strong>
        <span>{row.summary}</span>
        <span className="text-sm text-neutral-600">{moment(row.entered_at)}</span>
      </p>
      {blocked && <p className="text-red-900">{row.refusal_message}</p>}
      {row.notices.map((notice, i) => <p key={i}>{t(`pos.offline.notices.${notice.kind}`, { detail: notice.detail })}</p>)}
      <ErrorMessage error={resolve.error} />
      {discarding ? (
        <form className="flex flex-wrap items-end gap-3" onSubmit={(e) => { e.preventDefault(); resolve.mutate({ action: 'ecarter', reason: String(new FormData(e.currentTarget).get('reason')) }) }}>
          <Field name="reason" label={t('pos.offline.reason')} required maxLength={300} autoFocus />
          <Button type="submit" className="min-h-11" disabled={resolve.isPending}>{t('pos.offline.discard')}</Button>
          <Button className="min-h-11" onClick={() => setDiscarding(false)}>{t('pos.cancel')}</Button>
          <p className="basis-full text-sm text-neutral-600">{t(row.kind === 'encaisser' ? 'pos.offline.discardCash' : 'pos.offline.discardHelp')}</p>
        </form>
      ) : (
        <div className="flex flex-wrap gap-2">
          {blocked ? (
            <>
              <Button variant="primary" className="min-h-11" disabled={resolve.isPending} onClick={() => resolve.mutate({ action: 'rejouer', reason: '' })}>{t('pos.offline.replay')}</Button>
              <Button className="min-h-11" disabled={resolve.isPending} onClick={() => setDiscarding(true)}>{t('pos.offline.discard')}</Button>
            </>
          ) : <Button className="min-h-11" disabled={resolve.isPending} onClick={() => resolve.mutate({ action: 'acquitter', reason: '' })}>{t('pos.offline.acknowledge')}</Button>}
        </div>
      )}
    </li>
  )
}
