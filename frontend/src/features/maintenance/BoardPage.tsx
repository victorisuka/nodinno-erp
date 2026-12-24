import { useTranslation } from 'react-i18next'
import { CardTitle, LinkButton } from '@/components/ui'
import { useHereQuery, useOrganisation } from '@/features/admin/api'
import { AdminPage } from '@/features/admin/shared'
import { cn } from '@/lib/utils'
import type { Board } from './model'
import { OrderLine, RequestLine } from './shared'

const FIGURES = ['new_requests', 'late_requests', 'late_orders', 'blocked_places', 'to_check', 'broken_equipment'] as const
const ALARMS = new Set<string>(['late_requests', 'late_orders'])

/** E180 : urgences, retards, lieux indisponibles, travaux à contrôler. */
export function BoardPage() {
  const { t } = useTranslation()
  const { establishmentId, canHere } = useOrganisation()
  const found = useHereQuery<Board>('maintenance/board', true, 60_000)
  const title = t('menu.maintenance.board')
  if (!establishmentId) return <AdminPage title={title}><p>{t('context.chooseEstablishment')}</p></AdminPage>
  const data = found.data
  return (
    <AdminPage title={title} loading={found.isPending} error={found.error}
      actions={(
        <>
          {canHere('maintenance_request.create') && <LinkButton to="/signaler-une-panne">{t('menu.maintenance.report')}</LinkButton>}
          {canHere('work_order.create') && <LinkButton variant="primary" to="/ordres-de-travail/nouveau">{t('maintenance.newOrder')}</LinkButton>}
        </>
      )}>
      {data && (
        <>
          <dl className="grid grid-cols-2 gap-4 sm:grid-cols-3 lg:grid-cols-6">
            {FIGURES.map((name) => (
              <div key={name}>
                <dt className="text-sm text-neutral-600">{t(`maintenance.figures.${name}`)}</dt>
                <dd className={cn('text-2xl font-semibold tabular-nums', ALARMS.has(name) && data[name] > 0 && 'text-red-700')}>{data[name]}</dd>
              </div>
            ))}
          </dl>
          {data.working.length > 0 && <p>{t('maintenance.workingNow', { names: data.working.join(', ') })}</p>}
          <section>
            <CardTitle action={<LinkButton to="/demandes-intervention?status=nouvelle">{t('maintenance.seeAll')}</LinkButton>}>{t('maintenance.toTriage')}</CardTitle>
            {data.requests.length === 0 ? <p>{t('maintenance.nothingToTriage')}</p> : <ul className="space-y-4">{data.requests.map((r) => <RequestLine key={r.id} row={r} />)}</ul>}
          </section>
          <section>
            <CardTitle action={<LinkButton to="/ordres-de-travail?status=ouverts">{t('maintenance.seeAll')}</LinkButton>}>{t('maintenance.pressing')}</CardTitle>
            {data.orders.length === 0 ? <p>{t('maintenance.nothingPressing')}</p> : <ul className="space-y-4">{data.orders.map((o) => <OrderLine key={o.id} row={o} />)}</ul>}
          </section>
          {data.rooms.length > 0 && (
            <section>
              <CardTitle>{t('maintenance.blockedRooms')}</CardTitle>
              <ul className="space-y-4">{data.rooms.map((o) => <OrderLine key={o.id} row={o} />)}</ul>
            </section>
          )}
          <section>
            <CardTitle action={<LinkButton to="/ordres-de-travail?status=termine">{t('maintenance.seeAll')}</LinkButton>}>{t('maintenance.toCheck')}</CardTitle>
            {data.checks.length === 0 ? <p>{t('maintenance.nothingToCheck')}</p> : <ul className="space-y-4">{data.checks.map((o) => <OrderLine key={o.id} row={o} />)}</ul>}
          </section>
        </>
      )}
    </AdminPage>
  )
}
