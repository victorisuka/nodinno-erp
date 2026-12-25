import { useTranslation } from 'react-i18next'
import { Link, useSearchParams } from 'react-router'
import { ReportBlock, type Cell } from '@/components/ReportBlock'
import { Button, ErrorMessage, Field, Loading } from '@/components/ui'
import { useHereQuery, useOrganisation } from '@/features/admin/api'
import { AdminPage } from '@/features/admin/shared'
import { amount } from '@/features/socle/billing'
import { duration, share, type MaintenanceReport } from './model'

const SHOWN = 20

/** E188 : coûts et indicateurs de la maintenance. */
export function CostsPage() {
  const { t } = useTranslation()
  const { establishmentId } = useOrganisation()
  const [params, setParams] = useSearchParams()
  // Sans dates, le serveur prend les quatre-vingt-dix derniers jours.
  const asked = ['start', 'end'].flatMap((key) => (params.get(key) ? [[key, params.get(key)!]] : []))
  const report = useHereQuery<MaintenanceReport>(`maintenance/reports${asked.length ? `?${new URLSearchParams(asked)}` : ''}`)
  const start = params.get('start') ?? report.data?.start ?? ''
  const end = params.get('end') ?? report.data?.end ?? ''
  const change = (from: string, to: string) => from && to && setParams({ start: from, end: to }, { replace: true })
  const title = t('menu.maintenance.reports')
  if (!establishmentId) return <AdminPage title={title}><p>{t('context.chooseEstablishment')}</p></AdminPage>
  return (
    <AdminPage wide title={title} subtitle={t('maintenance.reports.help')}>
      <div className="flex flex-wrap items-end gap-3 print:hidden">
        <Field label={t('export.from')} type="date" value={start} onChange={(e) => change(e.target.value, e.target.value > end ? e.target.value : end)} />
        <Field label={t('export.to')} type="date" value={end} onChange={(e) => change(e.target.value < start ? e.target.value : start, e.target.value)} />
        <Button onClick={() => window.print()}>{t('stay.print')}</Button>
      </div>
      <ErrorMessage error={report.error} />
      {report.isPending && !report.error && <Loading />}
      {report.data && <Blocks report={report.data} />}
    </AdminPage>
  )
}

function Blocks({ report }: { report: MaintenanceReport }) {
  const { t } = useTranslation()
  const { canHere } = useOrganisation()
  const money = (value: string | null) => amount(value, report.currency)
  const none = t('maintenance.reports.noMeasure')
  const { costs } = report
  const machine = (row: { id: string; name: string; code: string }) => (canHere('equipment.view') ? <Link className="underline" to={`/equipements/${row.id}`}>{row.name} ({row.code})</Link> : `${row.name} (${row.code})`)
  const figures: [string, string, string][] = [
    [t('maintenance.reports.takeup'), report.takeup_minutes === null ? none : duration(report.takeup_minutes), t('maintenance.reports.takeupNote', { count: report.takeup_count })],
    [t('maintenance.reports.repair'), report.repair_minutes === null ? none : duration(report.repair_minutes), t('maintenance.reports.repairNote', { count: report.repair_count })],
    [t('maintenance.reports.preventive'), report.preventive_due === 0 ? none : share(report.preventive_on_time, report.preventive_due), [report.preventive_due > 0 && t('maintenance.reports.preventiveNote', { done: report.preventive_on_time, count: report.preventive_due }), report.preventive_skipped > 0 && t('maintenance.reports.skipped', { count: report.preventive_skipped })].filter(Boolean).join(' ')],
    [t('maintenance.reports.nights'), String(report.lost_nights), t('maintenance.reports.nightsNote')],
    [t('maintenance.reports.total'), money(costs.total), t('maintenance.reports.totalNote', { count: costs.orders })],
  ]
  const row = (label: Cell, x: Pick<typeof costs, 'labour' | 'parts' | 'provider' | 'total' | 'orders'>): Cell[] => [label, x.orders, money(x.labour), money(x.parts), money(x.provider), money(x.total)]
  return (
    <>
      <dl className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3 2xl:grid-cols-5">
        {figures.map(([label, value, note]) => (
          <div key={label} className="card">
            <dt className="text-sm text-neutral-600">{label}</dt>
            <dd className="text-xl font-semibold tabular-nums">{value}</dd>
            <dd className="text-sm text-neutral-600">{note}</dd>
          </div>
        ))}
      </dl>
      {costs.incomplete > 0 && <p role="note" className="rounded border border-amber-300 bg-amber-50 p-3">{t('maintenance.reports.incomplete', { count: costs.incomplete })}</p>}
      <div className="grid items-start gap-4 lg:grid-cols-2 [&>*:nth-child(-n+2)]:lg:col-span-2">
        <ReportBlock title={t('maintenance.reports.byKind')} figures={5} empty={t('maintenance.reports.noOrder')} strong={[report.kinds.length]}
          heads={['', t('maintenance.reports.orders'), t('maintenance.costs.labour'), t('maintenance.costs.parts'), t('maintenance.costs.provider'), t('maintenance.costs.total')]}
          rows={report.kinds.length ? [...report.kinds.map((k) => row(t(`maintenance.kinds.${k.kind}`), k)), row(t('maintenance.costs.total'), costs)] : []} />
        <ReportBlock title={t('maintenance.reports.byEquipment')} figures={5} empty={t('maintenance.reports.noEquipment')} note={t('maintenance.reports.byEquipmentNote')}
          heads={['', t('maintenance.reports.orders'), t('maintenance.reports.inPeriod'), t('maintenance.reports.ever'), t('maintenance.reports.value'), t('maintenance.reports.share')]}
          rows={report.equipment.slice(0, SHOWN).map((e): Cell[] => [<>{machine(e)}{e.incomplete > 0 && <span className="block text-neutral-600">{t('maintenance.reports.partly', { count: e.incomplete })}</span>}</>, e.orders, money(e.cost), money(e.total), money(e.purchase_value), Number(e.purchase_value) > 0 ? share(Number(e.total), Number(e.purchase_value)) : '—'])} />
        <ReportBlock title={t('maintenance.reports.repeated')} figures={1} empty={t('maintenance.reports.noRepeated')} heads={['', t('maintenance.reports.failures')]}
          rows={report.repeated.map((e): Cell[] => [machine(e), e.failures])} />
        <ReportBlock title={t('maintenance.reports.rooms')} figures={1} empty={t('maintenance.reports.noRoom')} heads={['', t('maintenance.reports.nightsHead')]}
          rows={report.rooms.slice(0, SHOWN).map((r): Cell[] => [r.name, r.nights])} />
        <ReportBlock title={t('maintenance.reports.capitalise')} figures={1} heads={['', t('maintenance.costs.total')]} note={t('maintenance.reports.capitaliseNote')}
          rows={report.to_capitalise.map((o): Cell[] => [canHere('work_order.view') ? <Link className="underline" to={`/ordres-de-travail/${o.id}`}>{o.number} · {o.title}</Link> : `${o.number} · ${o.title}`, money(o.total)])} />
      </div>
    </>
  )
}
