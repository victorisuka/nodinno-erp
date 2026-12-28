import { useTranslation } from 'react-i18next'
import { useSearchParams } from 'react-router'
import { ReportBlock, type Cell } from '@/components/ReportBlock'
import { Button, ErrorMessage, Field, Loading } from '@/components/ui'
import { useHereQuery } from '@/features/admin/api'
import { Select } from '@/features/admin/shared'
import { duration } from '@/features/maintenance/model'
import { showDates } from '@/lib/dates'
import { days, isoToday, type HrReport, type Options } from './model'
import { HrPage } from './shared'

const percent = (value: string | null) => (value === null ? '–' : `${(Number(value) * 100).toLocaleString('fr-FR', { maximumFractionDigits: 1 })} %`)
const figure = (value: string | null) => (value === null ? '–' : Number(value).toLocaleString('fr-FR', { maximumFractionDigits: 2 }))

/** E231 : effectif, heures et absences ; jamais un salaire (14.3). */
export function HrReportsPage() {
  const { t } = useTranslation()
  const [params, setParams] = useSearchParams()
  const today = isoToday()
  const first = params.get('du') ?? `${today.slice(0, 8)}01`
  const last = params.get('au') ?? today
  const department = params.get('service') ?? ''
  const options = useHereQuery<Options>('hr/options')
  const report = useHereQuery<HrReport>(`hr/reports?first=${first}&last=${last}${department && `&department=${department}`}`)
  const go = (values: Record<string, string>) => {
    const next = { du: first, au: last, service: department, ...values }
    if (next.du && next.au) setParams(Object.entries(next).filter(([, v]) => v), { replace: true })
  }
  return (
    <HrPage wide title={t('menu.hr.reports')} subtitle={t('hr.reports.help')}>
      <div className="flex flex-wrap items-end gap-3 print:hidden">
        <Field label={t('export.from')} type="date" value={first} onChange={(e) => go({ du: e.target.value, ...(e.target.value > last && { au: e.target.value }) })} />
        <Field label={t('export.to')} type="date" value={last} onChange={(e) => go({ au: e.target.value, ...(e.target.value < first && { du: e.target.value }) })} />
        <Select label={t('hr.department')} value={department} onChange={(e) => go({ service: e.target.value })}>
          <option value="">{t('hr.allDepartments')}</option>
          {options.data?.departments.map((d) => <option key={d.id} value={d.id}>{d.name}</option>)}
        </Select>
        <Button onClick={() => window.print()}>{t('stay.print')}</Button>
      </div>
      <ErrorMessage error={report.error} />
      {report.isPending && !report.error && <Loading />}
      {report.data && <Blocks report={report.data} />}
    </HrPage>
  )
}

function Blocks({ report }: { report: HrReport }) {
  const { t } = useTranslation()
  const r = (key: string, values: Record<string, unknown> = {}) => t(`hr.reports.${key}`, values)
  const { headcount, moves, absences, overtime, rooms, covers, leaves } = report
  return (
    <div className="grid items-start gap-4 2xl:grid-cols-2">
      <ReportBlock title={showDates(r('headcount', { day: report.last }))} figures={1} strong={[headcount.rows.length]} empty={r('nobody')} heads={[t('hr.department'), t('hr.contract.kind'), r('people')]}
        rows={headcount.total ? [...headcount.rows.map((x): Cell[] => [x.department, x.kind ? t(`hr.contract.kinds.${x.kind}`) : r('noContract'), x.count]), [r('total'), '', headcount.total]] : []} />
      <ReportBlock title={r('moves')} figures={1} note={r('movesNote')} heads={['', '']}
        rows={[[r('arrivals'), moves.arrivals], [r('departures'), moves.departures], [r('average'), figure(moves.average)], [r('turnover'), percent(moves.rate)]]} />
      <div className="2xl:col-span-2">
        <ReportBlock title={r('time')} figures={5} note={showDates(r('timeNote', { until: report.until }))} empty={r('noTime')} heads={[t('hr.department'), r('planned'), r('worked'), r('absent'), r('rate'), r('unvalidated')]}
          rows={report.time.map((x): Cell[] => [x.department, duration(x.planned), duration(x.worked), duration(x.absent), percent(x.rate), x.unvalidated])} />
      </div>
      <ReportBlock title={r('reasons')} figures={1} empty={r(absences.few ? 'few' : 'noAbsence')} heads={[r('reason'), r('hours')]} note={absences.unknown ? r('unknown', { count: absences.unknown }) : undefined}
        rows={absences.reasons.map((x): Cell[] => [x.name, duration(x.minutes)])} />
      <ReportBlock title={r('overtime')} figures={4} empty={r(overtime.unsorted ? 'unsorted' : 'noOvertime')} heads={[t('hr.department'), r('first'), r('second'), r('rest'), r('holiday')]} note={overtime.unsorted ? r('unsorted') : undefined}
        rows={overtime.rows.map((x): Cell[] => [x.department, duration(x.first), duration(x.second), duration(x.rest), duration(x.holiday)])} />
      {overtime.detail.length > 0 && (
        <div className="2xl:col-span-2">
          <ReportBlock title={r('overtimeDetail')} heads={[t('hr.planning.day'), t('hr.employee'), t('hr.department'), r('hours'), r('note')]} note={overtime.more ? r('more', { count: overtime.more }) : undefined}
            rows={overtime.detail.map((x): Cell[] => [showDates(x.day), x.employee, x.department, duration(x.minutes), x.note || '–'])} />
        </div>
      )}
      {rooms && (
        <ReportBlock title={r('rooms')} figures={1} note={r('roomsNote')} heads={['', '']}
          rows={[[r('departureRooms'), rooms.departures], [r('stayoverRooms'), rooms.stayovers], [r('points'), figure(rooms.points)], [r('worked'), duration(rooms.minutes)], [r('pointsPerHour'), figure(rooms.per_hour)]]} />
      )}
      <ReportBlock title={r('covers')} figures={3} heads={[t('hr.department'), r('coversServed'), r('worked'), r('coversPerHour')]}
        rows={covers.map((x): Cell[] => [x.department, x.covers, duration(x.minutes), figure(x.per_hour)])} />
      <ReportBlock title={r('leaves')} figures={1} strong={[leaves.rows.length]} empty={r('noLeave')} heads={[t('hr.employee'), r('days')]}
        rows={leaves.rows.length ? [...leaves.rows.map((x): Cell[] => [x.employee, days(x.days)]), [r('total'), days(leaves.total)]] : []} />
      <ReportBlock title={r('certificates')} figures={4} empty={r('noCertificate')} heads={[t('hr.position'), t('hr.trainings.training'), ...(['valable', 'bientot', 'expiree', 'manquante'] as const).map((s) => t(`hr.trainings.states.${s}`))]}
        rows={report.certificates.map((x): Cell[] => [x.position, x.training, x.valable, x.bientot, x.expiree, x.manquante])} />
    </div>
  )
}
