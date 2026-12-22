import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import type { components } from '@/api/schema'
import { Button, ErrorMessage, Field } from '@/components/ui'
import { useHereQuery, useOrganisation, useOrgMutation } from '@/features/admin/api'
import { AdminPage } from '@/features/admin/shared'
import { showDates } from '@/lib/dates'
import { amount } from '@/features/socle/billing'
import { ExportButton } from '@/features/socle/ExportPanel'

type Schemas = components['schemas']
type Check = Schemas['ClosureCheck']
type Closure = Schemas['Closure']
type DayReport = Schemas['DayReport']
type Period = Schemas['PeriodReport']
type BalanceRow = Schemas['BalanceRow']
type NoShow = Schemas['NoShow']
type SourceRow = Schemas['SourceRow']

const percent = (ratio: string) => `${(Number(ratio) * 100).toFixed(1)} %`
const iso = (date: Date) => date.toISOString().slice(0, 10)

function NeedEstablishment({ title }: { title: string }) {
  const { t } = useTranslation()
  return <AdminPage title={title}><p>{t('context.chooseEstablishment')}</p></AdminPage>
}

/** Indicateurs d'une journée figée : mêmes formules partout (11.3). */
function Figures({ report }: { report: DayReport }) {
  const { t } = useTranslation()
  const code = report.currency
  return (
    <dl className="grid grid-cols-2 gap-x-4 text-sm md:grid-cols-4">
      <dt>{t('closure.occupancy')}</dt><dd>{percent(report.occupancy)} ({report.occupied}/{report.available})</dd>
      <dt>{t('closure.revenue')}</dt><dd>{amount(report.room_revenue, code)}</dd>
      <dt>ADR</dt><dd>{amount(report.adr, code)}</dd>
      <dt>RevPAR</dt><dd>{amount(report.revpar, code)}</dd>
      <dt>{t('closure.movements')}</dt>
      <dd>{t('closure.movementLine', { arrivals: report.arrivals, departures: report.departures, noShows: report.no_shows })}</dd>
      <dt>{t('closure.outOfService')}</dt><dd>{report.out_of_service}</dd>
    </dl>
  )
}

/** Clôture de journée (11.2) : contrôles, puis nuitées postées, rapport figé, date avancée. */
export function ClosurePage() {
  const { t } = useTranslation()
  const { establishmentId, canHere } = useOrganisation()
  const check = useHereQuery<Check>('pms/closure/check')
  const history = useHereQuery<Closure[]>('pms/closures', canHere('report.view'))
  const close = useOrgMutation<Closure, void>(() => ({ path: 'pms/closures', here: true }))
  if (!establishmentId) return <NeedEstablishment title={t('menu.pms.closure')} />
  const c = check.data
  return (
    <AdminPage title={t('menu.pms.closure')} loading={check.isPending} error={check.error}>
      {c && (
        <section className="space-y-2">
          <p>{t('closure.current', { day: c.day })}{c.clock_day !== c.day && ` · ${t('closure.clock', { day: c.clock_day })}`}</p>
          {c.blockers.length > 0 && (
            <div role="alert" className="rounded border border-red-500 bg-red-50 p-3 text-sm">
              <p className="font-medium">{t('closure.blockers')}</p>
              <ul className="list-disc pl-5">{c.blockers.map((b) => <li key={b}>{b}</li>)}</ul>
            </div>
          )}
          {c.warnings.length > 0 && (
            <div className="rounded border border-amber-500 bg-amber-50 p-3 text-sm">
              <p className="font-medium">{t('closure.warnings')}</p>
              <ul className="list-disc pl-5">{c.warnings.map((w) => <li key={w}>{w}</li>)}</ul>
            </div>
          )}
          <Button variant="primary" disabled={c.blockers.length > 0 || close.isPending}
            onClick={() => window.confirm(t('closure.confirm', { day: c.day })) && close.mutate()}>
            {t('closure.close', { day: c.day })}
          </Button>
          <ErrorMessage error={close.error} />
          {close.data && (
            <div role="status" className="space-y-1 rounded border border-emerald-600 bg-emerald-50 p-3">
              <p className="font-medium">{t('closure.done', { day: close.data.day })}</p>
              <Figures report={close.data.report} />
            </div>
          )}
        </section>
      )}
      {history.data && history.data.length > 0 && (
        <section className="space-y-2">
          <h2 className="font-medium">{t('closure.history')}</h2>
          <ul className="divide-y">
            {history.data.map((closure) => (
              <li key={closure.id} className="space-y-1 py-2">
                <p className="font-medium">{t('closure.dayLine', { day: closure.day, by: closure.closed_by })}</p>
                <Figures report={closure.report} />
                {closure.warnings.length > 0 && <p className="text-sm text-amber-700">{closure.warnings.join(' · ')}</p>}
              </li>
            ))}
          </ul>
        </section>
      )}
    </AdminPage>
  )
}

/** Rapports (11.3) : lus sur les journées clôturées, qui ne changent plus. */
export function ReportsPage() {
  const { t } = useTranslation()
  const { establishmentId } = useOrganisation()
  const [range, setRange] = useState(() => {
    const end = new Date(Date.now() - 86_400_000)
    return { start: iso(new Date(end.getTime() - 6 * 86_400_000)), end: iso(end) }
  })
  const query = `start=${range.start}&end=${range.end}`
  const period = useHereQuery<Period>(`pms/reports/period?${query}`)
  const noShows = useHereQuery<NoShow[]>(`pms/reports/no-shows?${query}`)
  const balances = useHereQuery<BalanceRow[]>('pms/reports/balances')
  const sources = useHereQuery<SourceRow[]>(`pms/reports/sources?${query}`)
  if (!establishmentId) return <NeedEstablishment title={t('menu.pms.reports')} />
  const p = period.data
  return (
    <AdminPage title={t('menu.pms.reports')} loading={period.isPending} error={period.error} wide>
      <div className="flex flex-wrap items-end gap-2">
        <Field label={t('reports.from')} type="date" value={range.start} onChange={(e) => e.target.value && setRange({ ...range, start: e.target.value })} />
        <Field label={t('reports.to')} type="date" value={range.end} onChange={(e) => e.target.value && setRange({ ...range, end: e.target.value })} />
        <Button onClick={() => window.print()}>{t('stay.print')}</Button>
        <ExportButton path={`pms/reports/export?from=${range.start}&to=${range.end}`} />
      </div>
      {p && p.days.length === 0 && <p>{t('reports.noClosure')}</p>}
      {p && p.days.length > 0 && (
        <section className="space-y-2">
          <table className="w-full text-sm">
            <thead>
              <tr className="text-left">
                <th>{t('reports.day')}</th><th>{t('closure.occupancy')}</th><th>{t('reports.rooms')}</th>
                <th>{t('closure.revenue')}</th><th>ADR</th><th>RevPAR</th><th>{t('reports.noShows')}</th>
              </tr>
            </thead>
            <tbody>
              {p.days.map((d) => (
                <tr key={d.day} className="border-t">
                  <td>{showDates(d.day)}</td><td>{percent(d.occupancy)}</td><td>{d.occupied}/{d.available}</td>
                  <td>{amount(d.room_revenue, p.currency)}</td><td>{amount(d.adr, p.currency)}</td>
                  <td>{amount(d.revpar, p.currency)}</td><td>{d.no_shows}</td>
                </tr>
              ))}
              <tr className="border-t font-medium">
                <td>{t('reports.total')}</td><td>{percent(p.totals.occupancy)}</td><td>{p.totals.occupied}/{p.totals.available}</td>
                <td>{amount(p.totals.room_revenue, p.currency)}</td><td>{amount(p.totals.adr, p.currency)}</td>
                <td>{amount(p.totals.revpar, p.currency)}</td><td>{p.totals.no_shows}</td>
              </tr>
            </tbody>
          </table>
          <h2 className="font-medium">{t('reports.byType')}</h2>
          <ul className="text-sm">
            {p.by_type.map((row) => (
              <li key={row.code}>{t('reports.typeLine', { code: row.code, rooms: row.rooms, revenue: amount(row.revenue, p.currency) })}</li>
            ))}
          </ul>
        </section>
      )}
      {sources.data && sources.data.length > 0 && (
        <section className="space-y-1">
          <h2 className="font-medium">{t('reports.bySource')}</h2>
          <table className="w-full text-sm">
            <thead>
              <tr className="text-left">
                <th>{t('booking.source')}</th><th>{t('reports.nightsSold')}</th><th>{t('closure.revenue')}</th>
                <th>{t('reports.lost')}</th><th>{t('reports.commissionDue')}</th><th>{t('reports.commissionPaid')}</th>
              </tr>
            </thead>
            <tbody>
              {sources.data.map((s) => (
                <tr key={`${s.source}-${s.agent}`} className="border-t">
                  <td>{s.source}{s.agent && ` · ${s.agent}`}</td><td>{s.nights}</td>
                  <td>
                    {amount(s.revenue, s.currency)}
                    {s.by_type.length > 1 && <span className="block text-xs">{s.by_type.map((x) => `${x.code} ${amount(x.revenue, s.currency)}`).join(' · ')}</span>}
                  </td>
                  <td>{t('reports.lostLine', { cancelled: s.cancelled, noShows: s.no_shows, total: s.reservations, percent: s.lost_percent })}</td>
                  <td>{amount(s.commission_due, s.currency)}</td><td>{amount(s.commission_paid, s.currency)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </section>
      )}
      <section className="space-y-1">
        <h2 className="font-medium">{t('reports.noShowTitle')}</h2>
        {noShows.data?.length === 0 && <p className="text-sm">{t('reports.none')}</p>}
        <ul className="text-sm">
          {noShows.data?.map((r) => (
            <li key={r.id}>
              <Link className="underline" to={`/reservations/${r.id}`}>{r.number}</Link> · {r.customer_name} · {r.arrival}
              {' '}· {t('reports.penalty', { value: amount(r.penalty, r.currency) })}{r.penalty_invoice && ` (${r.penalty_invoice})`}
            </li>
          ))}
        </ul>
      </section>
      <section className="space-y-1">
        <h2 className="font-medium">{t('reports.balances')}</h2>
        {balances.data?.length === 0 && <p className="text-sm">{t('reports.none')}</p>}
        <ul className="text-sm">
          {balances.data?.map((row) => (
            <li key={`${row.reservation_id}-${row.folio}`}>
              <Link className="underline" to={`/reservations/${row.reservation_id}`}>{row.number}</Link>
              {row.room && ` · ${t('booking.room')} ${row.room}`} · {t('folio.folio', { n: row.folio })} · {row.payer}
              {row.invoice && row.invoice_id && <> · <Link className="underline" to={`/factures/${row.invoice_id}`}>{row.invoice}</Link></>}
              {' '}· <strong>{amount(row.balance, row.currency)}</strong>
            </li>
          ))}
        </ul>
      </section>
    </AdminPage>
  )
}
