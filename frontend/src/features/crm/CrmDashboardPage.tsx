import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import type { components } from '@/api/schema'
import { Badge, CardTitle, LinkButton } from '@/components/ui'
import { useHereQuery, useOrganisation } from '@/features/admin/api'
import { showDates } from '@/lib/dates'
import { TONES } from './campaigns'
import { ComplaintLine } from './ComplaintLine'
import { moment } from './model'
import { signed } from './surveys'
import { CrmPage } from './shared'

type Board = components['schemas']['CrmDashboard']

/** Tableau de bord de la relation client (E233) : d'abord ce qui attend quelqu'un. */
export function CrmDashboardPage() {
  const { t } = useTranslation()
  const { canHere, establishmentId } = useOrganisation()
  const board = useHereQuery<Board>('crm/dashboard')
  const d = board.data
  return (
    <CrmPage title={t('menu.crm.dashboard')} loading={board.isPending && !!establishmentId} error={board.error}
      actions={canHere('complaint.create') && <LinkButton variant="primary" to="/reclamations/nouvelle">{t('complaints.new')}</LinkButton>}>
      {d?.complaints && <Complaints data={d.complaints} days={d.period_days} />}
      {d && (
        <section className="space-y-4">
          <CardTitle action={<Link className="underline" to="/historique-clients">{t('crmBoard.seeGuests')}</Link>}>{t('crmBoard.guests')}</CardTitle>
          <Figures rows={[
            [t('crmBoard.stayed'), d.guests],
            [t('crmBoard.returning'), d.guests ? t('crmBoard.share', { count: d.returning, percent: Math.round((100 * d.returning) / d.guests) }) : d.returning],
          ]} />
        </section>
      )}
      {d?.opinions && (
        <section className="space-y-4">
          <CardTitle action={<Link className="underline" to="/avis">{t('crmBoard.seeReviews')}</Link>}>{t('crmBoard.opinions', { count: d.period_days })}</CardTitle>
          <Figures rows={[
            [t('crmBoard.score', { count: d.opinions.count }), <span key="score">{signed(d.opinions.score)}{d.opinions.weak && d.opinions.count > 0 && <> <Badge tone="warning">{t('surveys.weak')}</Badge></>}</span>],
            [t('crmBoard.toRead'), d.opinions.to_read],
            [t('crmBoard.toAnswer'), d.opinions.to_answer],
          ]} />
        </section>
      )}
      {!!d?.campaigns?.length && (
        <section className="space-y-2">
          <CardTitle action={<Link className="underline" to="/campagnes">{t('crmBoard.seeCampaigns')}</Link>}>{t('crmBoard.campaigns')}</CardTitle>
          <ul className="divide-y">
            {d.campaigns.map((row) => (
              <li key={row.id} className="flex flex-wrap items-center justify-between gap-2 py-2">
                <span><Link className="underline" to={`/campagnes/${row.id}`}>{row.name}</Link> <Badge tone={TONES[row.status]}>{t(`campaigns.statuses.${row.status}`)}</Badge></span>
                <span className="text-sm text-neutral-600">{row.status === 'en_cours' || row.status === 'suspendue' ? t('campaigns.waiting', { count: row.waiting }) : row.scheduled_at && moment(row.scheduled_at)}</span>
              </li>
            ))}
          </ul>
        </section>
      )}
      {d?.requests && (
        <section className="space-y-2">
          <CardTitle action={<Link className="underline" to="/demandes-donnees">{t('crmBoard.seeRequests')}</Link>}>{t('crmBoard.requests')}</CardTitle>
          <p>{d.requests.open === 0 ? t('crmBoard.noRequest') : t('crmBoard.openRequests', { count: d.requests.open, date: showDates(d.requests.due_on ?? '') })}</p>
        </section>
      )}
    </CrmPage>
  )
}

function Complaints({ data, days }: { data: NonNullable<Board['complaints']>; days: number }) {
  const { t } = useTranslation()
  const most = Math.max(1, ...data.categories.map((c) => c.count))
  return (
    <>
      <section className="space-y-4">
        <CardTitle action={<Link className="underline" to="/reclamations">{t('crmBoard.seeComplaints')}</Link>}>{t('crmBoard.now')}</CardTitle>
        <Figures rows={[
          [t('crmBoard.late'), <span key="late" className={data.late ? 'text-red-700' : undefined}>{data.late}</span>],
          [t('crmBoard.noOwner'), data.open],
          [t('crmBoard.live'), data.live],
        ]} />
        {data.rows.length === 0 ? <p>{t('crmBoard.nothingLate')}</p> : <ul className="divide-y">{data.rows.map((row) => <ComplaintLine key={row.id} row={row} status />)}</ul>}
      </section>
      <section className="space-y-4">
        <CardTitle>{t('crmBoard.period', { count: days })}</CardTitle>
        <Figures rows={[
          [t('crmBoard.opened'), data.opened],
          [t('crmBoard.inTime'), data.judged ? t('crmBoard.inTimeOf', { percent: Math.round((100 * data.in_time) / data.judged), count: data.in_time, total: data.judged }) : '–'],
          [t('crmBoard.per100'), data.per_100_stays ?? '–'],
        ]} />
        {data.categories.length > 0 && (
          <>
            <h3 className="font-medium">{t('crmBoard.causes')}</h3>
            <ul className="space-y-2">
              {data.categories.map((c) => (
                <li key={c.category} className="grid grid-cols-[8rem_1fr_2rem] items-center gap-3 text-sm">
                  <span>{t(`complaints.categories.${c.category}`)}</span>
                  <span aria-hidden="true" className="h-3 rounded-r bg-brand-600" style={{ width: `${(100 * c.count) / most}%` }} />
                  <span className="text-right tabular-nums">{c.count}</span>
                </li>
              ))}
            </ul>
          </>
        )}
      </section>
    </>
  )
}

function Figures({ rows }: { rows: [string, ReactNode][] }) {
  return (
    <dl className="grid grid-cols-1 gap-4 sm:grid-cols-3">
      {rows.map(([label, value]) => <div key={label}><dt className="text-sm text-neutral-600">{label}</dt><dd className="text-2xl font-semibold tabular-nums">{value}</dd></div>)}
    </dl>
  )
}
