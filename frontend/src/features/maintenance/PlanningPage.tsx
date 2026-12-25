import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { Button, CardTitle, ErrorMessage } from '@/components/ui'
import { useHereQuery, useOrganisation, useOrgMutation } from '@/features/admin/api'
import { AdminPage } from '@/features/admin/shared'
import { showDates } from '@/lib/dates'
import { cn } from '@/lib/utils'
import { LIVE, addDays, dayOf, duration, monday, type Order, type OrderRow, type Planning } from './model'
import { OrderLine } from './shared'

type Row = { key: string; name: string; target: Record<string, unknown> }
type Drop = { order: OrderRow; row: Row; day: string }

/** Clé de ligne d'un ordre : son technicien, son équipe ou son prestataire. */
const rowOf = (o: OrderRow) => (o.assignee_id ? `t:${o.assignee_id}` : o.team_id ? `e:${o.team_id}` : `p:${o.provider_id ?? o.assignee}`)

/** E184 : techniciens et jours. On glisse un ordre, ou on ouvre sa fiche pour le planifier. */
export function PlanningPage() {
  const { t } = useTranslation()
  const { establishmentId } = useOrganisation()
  const [today] = useState(() => dayOf(new Date()))
  const [start, setStart] = useState(monday(today))
  const [held, setHeld] = useState<OrderRow | null>(null)
  const [over, setOver] = useState('')
  const found = useHereQuery<Planning>(`maintenance/planning?start=${start}&end=${addDays(start, 6)}`)
  const move = useOrgMutation<Order, Drop>(({ order, row, day }) => ({ path: `maintenance/work-orders/${order.id}/plan`, here: true, body: { version: order.version, ...row.target, planned_on: day } }))
  const title = t('menu.maintenance.planning')
  if (!establishmentId) return <AdminPage title={title}><p>{t('context.chooseEstablishment')}</p></AdminPage>
  const data = found.data
  const days = Array.from({ length: 7 }, (_, i) => addDays(start, i))
  const rows: Row[] = [
    ...(data?.technicians ?? []).map((p) => ({ key: `t:${p.id}`, name: p.name, target: { assignee_kind: 'technicien', user_id: p.id } })),
    ...(data?.teams ?? []).map((x) => ({ key: `e:${x.id}`, name: t('maintenance.teamNamed', { name: x.name }), target: { assignee_kind: 'equipe', team_id: x.id } })),
  ]
  // Un prestataire, ou une personne partie, n'a de ligne que s'il a du travail cette semaine.
  for (const o of data?.planned ?? []) {
    if (!rows.some((r) => r.key === rowOf(o))) {
      const target = o.assignee_id
        ? { assignee_kind: 'technicien', user_id: o.assignee_id }
        : o.team_id ? { assignee_kind: 'equipe', team_id: o.team_id } : { assignee_kind: 'prestataire', provider_id: o.provider_id, provider_name: o.assignee }
      rows.push({ key: rowOf(o), name: o.assignee, target })
    }
  }
  const card = (o: OrderRow) => {
    const movable = LIVE.includes(o.status)
    return (
      <Link key={o.id} to={`/ordres-de-travail/${o.id}`} draggable={movable} onDragStart={() => { move.reset(); setHeld(o) }} onDragEnd={() => { setHeld(null); setOver('') }}
        className={cn('block rounded border-l-4 bg-white p-2 text-sm shadow-card', o.priority === 'urgente' ? 'border-red-600' : o.priority === 'haute' ? 'border-amber-500' : 'border-brand-300', movable ? 'cursor-grab' : 'opacity-60')}>
        <span className="block font-semibold">{o.title}</span>
        <span className="block text-neutral-600">{o.location}</span>
        <span className="block text-neutral-600">{t(`maintenance.orderStatuses.${o.status}`)}</span>
      </Link>
    )
  }
  return (
    <AdminPage wide title={title} subtitle={t('maintenance.planningHelp')} loading={found.isPending} error={found.error}
      actions={(
        <>
          <Button onClick={() => setStart(addDays(start, -7))}>{t('common.previous')}</Button>
          <Button onClick={() => setStart(monday(today))}>{t('maintenance.thisWeek')}</Button>
          <Button onClick={() => setStart(addDays(start, 7))}>{t('common.next')}</Button>
        </>
      )}>
      <ErrorMessage error={move.error} />
      {data && (
        <>
          <section className="overflow-x-auto">
            {rows.length === 0 ? <p>{t('maintenance.noTechnician')}</p> : (
              <table className="w-full min-w-[64rem] table-fixed border-collapse">
                <thead>
                  <tr>
                    <th scope="col" className="w-40 p-2 text-left">{t('maintenance.assignee')}</th>
                    {days.map((d) => <th key={d} scope="col" className={cn('p-2 text-left text-sm', d === today && 'bg-brand-100')}>{weekday(d)}<br /><span className="font-normal">{showDates(d)}</span></th>)}
                  </tr>
                </thead>
                <tbody>
                  {rows.map((row) => (
                    <tr key={row.key} className="border-t border-neutral-200 align-top">
                      <th scope="row" className="p-2 text-left font-semibold">{row.name}<Expected orders={data.planned.filter((o) => rowOf(o) === row.key)} /></th>
                      {days.map((day) => {
                        const cell = `${row.key}|${day}`
                        return (
                          <td key={day} className={cn('space-y-2 border-l border-neutral-200 p-2', over === cell && 'bg-brand-100')}
                            onDragOver={(e) => { if (held) { e.preventDefault(); setOver(cell) } }}
                            onDrop={(e) => {
                              e.preventDefault()
                              setOver('')
                              if (held && !(rowOf(held) === row.key && held.planned_on === day)) move.mutate({ order: held, row, day })
                              setHeld(null)
                            }}>
                            {data.planned.filter((o) => rowOf(o) === row.key && o.planned_on === day).map(card)}
                          </td>
                        )
                      })}
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </section>
          <section>
            <CardTitle>{t('maintenance.unplanned', { count: data.waiting.length })}</CardTitle>
            {data.waiting.length === 0 ? <p>{t('maintenance.nothingUnplanned')}</p> : <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">{data.waiting.map(card)}</div>}
          </section>
          {/* Au téléphone, la même semaine se lit en liste. */}
          <section className="md:hidden">
            <CardTitle>{t('maintenance.weekList')}</CardTitle>
            <ul className="space-y-4">{data.planned.map((o) => <OrderLine key={o.id} row={o} />)}</ul>
          </section>
        </>
      )}
    </AdminPage>
  )
}

/** Charge de la semaine : durées prévues par les plans d'entretien. */
function Expected({ orders }: { orders: OrderRow[] }) {
  const { t } = useTranslation()
  const minutes = orders.reduce((sum, o) => sum + (o.expected_minutes ?? 0), 0)
  return minutes > 0 ? <span className="block text-sm font-normal text-neutral-600">{t('maintenance.plans.expectedShort', { time: duration(minutes) })}</span> : null
}

function weekday(day: string) {
  const [y, m, d] = day.split('-').map(Number)
  return new Date(y, m - 1, d).toLocaleDateString('fr-FR', { weekday: 'long' })
}
