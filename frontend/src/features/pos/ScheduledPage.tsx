import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import type { components } from '@/api/schema'
import { Badge, Button, LinkButton, type Tone } from '@/components/ui'
import { useHereQuery, useOrganisation, useOrgMutation } from '@/features/admin/api'
import { AdminPage } from '@/features/admin/shared'
import { dayName } from './days'
import { REFRESH, useMinute } from './orders'
import { usePlaceName } from './place'
import { useAllowed } from './server'
import { CurrentServer, ServerGate } from './ServerGate'
import { ErrorMessage } from './shared'

type Scheduled = components['schemas']['ScheduledOrder']
const TONES: Record<Scheduled['progress'], Tone> = { a_envoyer: 'warning', en_preparation: 'info', prete: 'good', remise: 'neutral' }

/** E95 À emporter et en chambre : ce qui est attendu, dans l'ordre des heures (4.7). */
export function ScheduledPage() {
  return <ServerGate><ScheduledScreen /></ServerGate>
}

function ScheduledScreen() {
  const { t } = useTranslation()
  const { establishmentId } = useOrganisation()
  const allowed = useAllowed()
  const placeName = usePlaceName()
  const now = useMinute()
  const list = useHereQuery<components['schemas']['ScheduledList']>('pos/scheduled-orders', true, REFRESH)
  const hand = useOrgMutation<null, string>((id) => ({ path: `pos/orders/${id}/hand-over`, here: true }))
  if (!establishmentId) return <AdminPage title={t('menu.pos.scheduled')}><p>{t('context.chooseEstablishment')}</p></AdminPage>
  const { today, orders = [] } = list.data ?? {}
  return (
    <AdminPage title={t('menu.pos.scheduled')} loading={list.isPending} error={list.error}
      actions={<><CurrentServer />{allowed('order.create') && <LinkButton to="/salle" className="min-h-11">{t('pos.scheduled.new')}</LinkButton>}</>}>
      <ErrorMessage error={hand.error} />
      {orders.length === 0 && <p>{t('pos.scheduled.none')}</p>}
      <ul className="divide-y divide-neutral-200">
        {orders.map((o) => {
          const late = Date.parse(o.due_at ?? '') < now && o.progress !== 'remise'
          return (
            <li key={o.id} className="flex flex-wrap items-center gap-x-4 gap-y-2 py-3">
              <p className="w-20 shrink-0">
                <strong className="text-xl tabular-nums">{o.due_time}</strong>
                {o.due_day !== today && <span className="block text-sm">{dayName(o.due_day, { weekday: 'short', day: 'numeric', month: 'short' })}</span>}
              </p>
              <p className="min-w-40 flex-1">
                {o.accessible ? <Link to={`/salle/${o.id}`} className="font-semibold underline">{placeName(o)}</Link> : <strong>{placeName(o)}</strong>}
                {o.mode === 'en_chambre' && o.contact_name && ` · ${o.contact_name}`}
                <span className="block text-sm text-neutral-600">{[t('pos.order.number', { number: o.number }), o.contact_phone, o.server_name, o.outlet_name].filter(Boolean).join(' · ')}</span>
              </p>
              <p className="flex flex-wrap gap-1.5">
                {late && <Badge tone="critical">{t('pos.scheduled.late')}</Badge>}
                <Badge tone={TONES[o.progress]}>{t(`pos.scheduled.progress.${o.progress}`)}</Badge>
                {o.paid && <Badge tone="good">{t('pos.scheduled.paid')}</Badge>}
              </p>
              {o.accessible && o.progress === 'prete' && allowed('order.create') && (
                <Button variant="primary" className="min-h-11" disabled={hand.isPending} aria-label={t('pos.scheduled.handOverOf', { name: placeName(o) })} onClick={() => hand.mutate(o.id)}>
                  {t('pos.scheduled.handOver')}
                </Button>
              )}
            </li>
          )
        })}
      </ul>
    </AdminPage>
  )
}
