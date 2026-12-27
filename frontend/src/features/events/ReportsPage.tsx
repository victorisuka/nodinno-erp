import { useTranslation } from 'react-i18next'
import { Link, useSearchParams } from 'react-router'
import type { components } from '@/api/schema'
import { ReportBlock, type Cell } from '@/components/ReportBlock'
import { Badge, Button, ErrorMessage, Field, Loading } from '@/components/ui'
import { useHereQuery, useOrganisation } from '@/features/admin/api'
import { AdminPage } from '@/features/admin/shared'
import { amount } from '@/features/socle/billing'
import { ExportButton } from '@/features/socle/ExportPanel'
import { showDates } from '@/lib/dates'
import { STATUS_TONES } from './model'

type Schemas = components['schemas']
type Report = Schemas['EventReport']

const percent = (value: number | string | null) => (value === null ? '–' : `${String(value).replace('.', ',')} %`)

/** E211 : occupation, conversion, chiffre d'affaires et marge. */
export function ReportsPage() {
  const { t } = useTranslation()
  const { establishmentId } = useOrganisation()
  const [params, setParams] = useSearchParams()
  // Sans dates, le serveur prend les quatre-vingt-dix derniers jours.
  const asked = ['start', 'end'].flatMap((key) => (params.get(key) ? [[key, params.get(key)!]] : []))
  const query = asked.length ? `?${new URLSearchParams(asked)}` : ''
  const report = useHereQuery<Report>(`events/reports${query}`)
  const start = params.get('start') ?? report.data?.start ?? ''
  const end = params.get('end') ?? report.data?.end ?? ''
  const change = (from: string, to: string) => from && to && setParams({ start: from, end: to }, { replace: true })
  const title = t('menu.banquets.reports')
  if (!establishmentId) return <AdminPage title={title}><p>{t('context.chooseEstablishment')}</p></AdminPage>
  return (
    <AdminPage wide title={title} subtitle={t('banquets.reports.help')}>
      <div className="flex flex-wrap items-end gap-3 print:hidden">
        <Field label={t('export.from')} type="date" value={start} onChange={(e) => change(e.target.value, e.target.value > end ? e.target.value : end)} />
        <Field label={t('export.to')} type="date" value={end} onChange={(e) => change(e.target.value < start ? e.target.value : start, e.target.value)} />
        <Button onClick={() => window.print()}>{t('stay.print')}</Button>
        <ExportButton path={`events/reports/export${query}`} />
      </div>
      <ErrorMessage error={report.error} />
      {report.isPending && !report.error && <Loading />}
      {report.data && <Blocks report={report.data} />}
    </AdminPage>
  )
}

function Blocks({ report }: { report: Report }) {
  const { t } = useTranslation()
  const { canHere } = useOrganisation()
  const r = (key: string) => t(`banquets.reports.${key}`)
  const { total, types, sources, reasons } = report.conversion
  const counts = (x: Schemas['RequestConversion']): Cell[] => [x.asked, x.sold, x.lost, x.cancelled, x.open, percent(x.percent)]
  const countHeads = ['asked', 'sold', 'lost', 'cancelled', 'open', 'rate'].map(r)
  const margin = <T,>(cells: T[]) => (report.margins ? cells : [])
  return (
    <div className="grid items-start gap-4 2xl:grid-cols-2">
      {report.revenue.length === 0 && <p className="2xl:col-span-2">{r('noEvent')}</p>}
      {report.revenue.map((money) => {
        const row = (label: Cell, x: Schemas['TypeRevenue'] | typeof money): Cell[] => [label, x.events, amount(x.invoiced, money.currency), amount(x.coming, money.currency), ...margin([x.margin === null ? '–' : amount(x.margin, money.currency)])]
        const notes = [Number(money.penalties) > 0 && t('banquets.reports.penalties', { value: amount(money.penalties, money.currency) }), report.margins && money.unknown > 0 && t('banquets.review.unknown', { count: money.unknown })]
        return (
          <div key={money.currency} className="2xl:col-span-2">
            <ReportBlock title={t('banquets.reports.revenue', { currency: money.currency })} figures={report.margins ? 4 : 3} strong={[money.types.length]} note={notes.filter(Boolean).join(' ') || undefined}
              heads={['', r('events'), r('invoiced'), r('coming'), ...margin([r('margin')])]}
              rows={[...money.types.map((x) => row(t(`banquets.types.${x.type}`), x)), row(r('total'), money)]} />
          </div>
        )
      })}
      <ReportBlock title={r('spaces')} note={t('banquets.reports.spacesNote', { count: report.days })} figures={4} empty={r('noSpace')} heads={['', r('events'), r('days'), r('hours'), r('occupation')]}
        rows={report.spaces.map((s): Cell[] => [s.name, s.events, s.days, s.hours, percent(s.percent)])} />
      <ReportBlock title={r('conversion')} note={r('conversionNote')} figures={6} strong={[types.length]} heads={['', ...countHeads]} empty={r('noRequest')}
        rows={total.asked ? [...types.map((x): Cell[] => [t(`banquets.types.${x.type}`), ...counts(x)]), [r('total'), ...counts(total)]] : []} />
      <ReportBlock title={r('sources')} figures={6} heads={['', ...countHeads]} rows={sources.map((x): Cell[] => [x.source || r('noSource'), ...counts(x)])} />
      <ReportBlock title={r('reasons')} figures={1} heads={['', r('lost')]} rows={reasons.map((x): Cell[] => [x.reason, x.count])} />
      <div className="2xl:col-span-2">
        <ReportBlock title={r('list')} figures={report.margins ? 4 : 3} heads={[r('event'), r('guests'), r('planned'), r('invoiced'), ...margin([r('margin')])]}
          rows={report.events.map((e): Cell[] => [
            <>{canHere('event.view') ? <Link className="underline" to={`/banquets/dossiers/${e.id}`}>{e.title}</Link> : e.title} <Badge tone={STATUS_TONES[e.status]}>{t(`banquets.statuses.${e.status}`)}</Badge><span className="block text-neutral-600">{showDates(e.starts_on)} · {e.number}</span></>,
            e.guests, amount(e.planned, e.currency), e.real === null ? '–' : amount(e.real, e.currency),
            ...margin([e.margin === null ? '–' : <>{amount(e.margin, e.currency)}{e.unknown > 0 && <span className="block text-neutral-600">{t('banquets.reports.partly', { count: e.unknown })}</span>}</>]),
          ])} />
      </div>
    </div>
  )
}
