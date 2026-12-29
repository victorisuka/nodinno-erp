import { useTranslation } from 'react-i18next'
import { Link, useSearchParams } from 'react-router'
import { ReportBlock, type Cell } from '@/components/ReportBlock'
import { Button, ErrorMessage, Field, Loading } from '@/components/ui'
import { useHereQuery } from '@/features/admin/api'
import { amount } from '@/features/socle/billing'
import { showDates } from '@/lib/dates'
import { money } from './campaigns'
import { count } from './loyalty'
import { isoToday, monthName, number, rate, type CrmReport } from './reports'
import { CrmPage } from './shared'
import { signed } from './surveys'

/** E250 : des nombres, jamais un nom de client (14.4). */
export function CrmReportsPage() {
  const { t } = useTranslation()
  const [params, setParams] = useSearchParams()
  const today = isoToday()
  const first = params.get('du') ?? `${today.slice(0, 8)}01`
  const last = params.get('au') ?? today
  const report = useHereQuery<CrmReport>(`crm/reports?first=${first}&last=${last}`)
  const go = (du: string, au: string) => { if (du && au) setParams({ du, au }, { replace: true }) }
  return (
    <CrmPage wide title={t('menu.crm.reports')} subtitle={t('crmReports.help')}>
      <div className="flex flex-wrap items-end gap-3 print:hidden">
        <Field label={t('export.from')} type="date" value={first} onChange={(e) => go(e.target.value, e.target.value > last ? e.target.value : last)} />
        <Field label={t('export.to')} type="date" value={last} onChange={(e) => go(e.target.value < first ? e.target.value : first, e.target.value)} />
        <Button onClick={() => window.print()}>{t('stay.print')}</Button>
      </div>
      <ErrorMessage error={report.error} />
      {report.isPending && !report.error && <Loading />}
      <div className="grid grid-cols-1 items-start gap-4 2xl:grid-cols-2">
        {report.data && <Blocks report={report.data} />}
      </div>
    </CrmPage>
  )
}

function Blocks({ report }: { report: CrmReport }) {
  const { t } = useTranslation()
  const r = (key: string, values: Record<string, unknown> = {}) => t(`crmReports.${key}`, values)
  const { returning, arrivals, regained, agreements, campaigns, loyalty, complaints, gestures, satisfaction } = report
  const category = (code: string) => (code ? t(`complaints.categories.${code}`) : r('noCause'))
  return (
    <>
      <ReportBlock title={r('returning')} figures={1} note={showDates(r('returningNote', { day: report.last }))} heads={['', '']}
        rows={[[r('stayed'), count(returning.guests)], [r('cameBack'), count(returning.returning)], [r('share'), rate(returning.percent)]]} />
      <ReportBlock title={r('regained')} figures={1} note={r('regainedNote')} heads={['', '']}
        rows={[[r('throughAgents'), count(regained.guests)], [r('backDirect'), count(regained.regained)], [r('share'), rate(regained.percent)]]} />
      <ReportBlock title={r('arrivals')} figures={2} empty={r('noStay')} heads={[r('month'), r('source'), r('firstStays'), r('nextStays')]}
        rows={arrivals.map((x): Cell[] => [monthName(x.month), x.source ? t(`segments.values.sources.${x.source}`) : r('noSource'), count(x.first), count(x.again)])} />
      <ReportBlock title={r('agreements')} figures={3} note={r('agreementsNote', { count: agreements.guests })} heads={['', r('guests'), r('agreed'), r('share')]}
        rows={[
          ...agreements.channels.map((x): Cell[] => [t(`crmReports.channels.${x.channel}`), count(agreements.guests), count(x.count), rate(x.percent)]),
          ...agreements.teams.map((x): Cell[] => [r('team', { name: x.team || r('noTeam') }), count(x.asked), count(x.agreed), rate(x.percent)]),
        ]} />
      <div className="2xl:col-span-2">
        <ReportBlock title={r('campaigns')} figures={5} empty={r('noCampaign')} heads={[r('campaign'), r('delivered'), r('clicks'), r('withdrawals'), r('bookings'), r('cost')]}
          rows={campaigns.map((x): Cell[] => [<Link key="n" className="underline" to={`/campagnes/${x.id}`}>{x.name}</Link>, count(x.delivered), x.channel === 'email' ? count(x.clicks) : '–', count(x.withdrawals), count(x.bookings), (x.sms && money(x.sms.cost, x.sms.currency)) || '–'])} />
      </div>
      {loyalty && (
        <ReportBlock title={r('loyalty')} figures={1} note={r('loyaltyNote')} heads={['', '']}
          rows={[[r('members'), count(loyalty.members)], [r('joined'), count(loyalty.joined)], [r('earned'), count(loyalty.earned)], [r('used'), count(loyalty.used)], [r('expired'), count(loyalty.expired)],
            ...(loyalty.left ? [[r('left'), `${count(loyalty.left.points)} · ${amount(loyalty.left.value, loyalty.left.currency)}`]] : [])]} />
      )}
      <ReportBlock title={r('complaints')} figures={1} heads={['', '']}
        rows={[[r('opened'), count(complaints.count)], [r('per100'), number(complaints.per_100_stays)], [r('inTime'), complaints.judged ? r('inTimeOf', { percent: rate(complaints.percent_in_time), count: complaints.in_time, total: complaints.judged }) : '–'],
          ...complaints.categories.map((x): Cell[] => [category(x.category), count(x.count)])]} />
      <ReportBlock title={r('gestures')} figures={2} empty={r('noGesture')} heads={[r('cause'), r('number'), r('worth')]}
        rows={gestures.map((x): Cell[] => [category(x.category), count(x.count), amount(x.amount, x.currency)])} />
      <ReportBlock title={r('satisfaction')} figures={2} empty={r('noAnswer')} note={satisfaction.weak ? t('surveys.weak') : undefined} heads={['', r('answers'), r('result')]} strong={[0]}
        rows={satisfaction.count ? [
          [r('score'), count(satisfaction.count), signed(satisfaction.score)],
          ...satisfaction.months.map((x): Cell[] => [monthName(x.month), count(x.count), signed(x.score)]),
          ...satisfaction.themes.map((x): Cell[] => [x.label, count(x.count), r('outOf', { value: number(x.average) })]),
        ] : []} />
    </>
  )
}
