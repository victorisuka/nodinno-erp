import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { Badge, CardTitle } from '@/components/ui'
import { useHereQuery } from '@/features/admin/api'
import { showDates } from '@/lib/dates'
import type { Deadline } from './model'
import { HrPage } from './shared'

/** E219 : ce qui arrive à échéance, puis ce qui manque. */
export function DeadlinesPage() {
  const { t } = useTranslation()
  const list = useHereQuery<Deadline[]>('hr/deadlines')
  const dated = list.data?.filter((d) => d.due_on) ?? []
  const missing = list.data?.filter((d) => !d.due_on) ?? []
  const where = (d: Deadline) => (d.contract_id ? `/contrats-travail/${d.contract_id}` : `/salaries/${d.employee_id}`)
  const what = (d: Deadline) => (d.kind === 'certification' ? d.label : d.kind === 'document' ? t(`hr.papers.categories.${d.category as 'autre'}`) : t(`hr.deadlines.kinds.${d.kind}`))
  const block = (title: string, rows: Deadline[], empty: string) => (
    <section className="space-y-3">
      <CardTitle>{title}</CardTitle>
      {rows.length === 0 && <p>{empty}</p>}
      <ul className="divide-y">
        {rows.map((d) => (
          <li key={d.kind + d.object_id} className="flex flex-wrap items-center justify-between gap-2 py-3">
            <p><Link className="font-semibold underline" to={where(d)}>{d.employee}</Link> · {what(d)}</p>
            {d.due_on && d.days !== null && (
              <p className="flex flex-wrap items-center gap-2 text-sm">
                {showDates(d.due_on)}
                <Badge tone={d.days < 0 ? 'critical' : d.days <= 7 ? 'warning' : 'neutral'}>{d.days < 0 ? t('hr.deadlines.passed') : t('hr.deadlines.inDays', { count: d.days })}</Badge>
              </p>
            )}
          </li>
        ))}
      </ul>
    </section>
  )
  return (
    <HrPage title={t('menu.hr.deadlines')} subtitle={t('hr.deadlines.help')} loading={list.isPending} error={list.error}>
      {block(t('hr.deadlines.coming'), dated, t('hr.deadlines.noneComing'))}
      {block(t('hr.deadlines.missing'), missing, t('hr.deadlines.noneMissing'))}
    </HrPage>
  )
}
