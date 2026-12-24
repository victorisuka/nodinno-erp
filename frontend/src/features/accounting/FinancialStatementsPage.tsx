import { Fragment, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { Badge, Button, CardTitle, ErrorMessage, Loading } from '@/components/ui'
import { useHereQuery, useOrganisation } from '@/features/admin/api'
import { showDates } from '@/lib/dates'
import { decimalsOf, figure, useRange, type Situation, type StatementRow, type Statements } from './model'
import { DownloadButton, LedgerFrame, RangeFields } from './shared'
import { StatementTables } from './StatementTables'
import { YearAnnexes } from './YearAnnexes'

const VIEWS = ['bilan', 'resultat', 'flux', 'notes', 'table'] as const

/** E167 : bilan, compte de résultat et table de correspondance (Comptabilité, 13.2 à 13.4). */
export function FinancialStatementsPage() {
  const { t } = useTranslation()
  return <LedgerFrame title={t('menu.accounting.statements')} help={t('accounting.statement.help')}>{(situation) => <Views situation={situation} />}</LedgerFrame>
}

function Views({ situation }: { situation: Situation }) {
  const { t } = useTranslation()
  const range = useRange(situation.today)
  const asked = range.params.get('view')
  const view = VIEWS.find((v) => v === asked) ?? 'bilan'
  if (situation.ledger!.status !== 'actif') return <p>{t('accounting.entry.inactive')}</p>
  return (
    <>
      <div className="flex flex-wrap gap-2">
        {VIEWS.map((v) => <button key={v} type="button" aria-pressed={view === v} className="tab min-h-11" onClick={() => range.change('view', v)}>{t(`accounting.statement.views.${v}`)}</button>)}
      </div>
      {view === 'table' ? <StatementTables /> : view === 'flux' || view === 'notes' ? <YearAnnexes notes={view === 'notes'} range={range} /> : <Shown situation={situation} income={view === 'resultat'} />}
    </>
  )
}

function Shown({ situation, income }: { situation: Situation; income: boolean }) {
  const { t } = useTranslation()
  const { canHere } = useOrganisation()
  const range = useRange(situation.today)
  const found = useHereQuery<Statements>(`accounting/reports/statements?${range.query}`)
  const data = found.data
  return (
    <>
      <section className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4"><RangeFields range={range} situation={situation} /></section>
      {found.isPending && <Loading />}
      <ErrorMessage error={found.error} />
      {data && (
        <>
          <section className="space-y-2 text-sm">
            <p className="flex flex-wrap items-center gap-2">
              <Badge tone={data.final ? 'good' : 'warning'}>{t(data.final ? 'accounting.statement.final' : 'accounting.statement.provisional')}</Badge>
              {showDates(t(income ? 'accounting.statement.incomeFacts' : 'accounting.statement.balanceFacts', { start: data.start, end: data.end, currency: data.currency, table: data.table_number }))}
            </p>
            {data.drafts > 0 && <p>{t('accounting.statement.drafts', { count: data.drafts })}</p>}
            {data.problems.map((p) => <p key={p.code} role="alert" className="flex flex-wrap items-center gap-2"><Badge tone="critical">{t('accounting.checks.blocking')}</Badge> {t(`accounting.checks.${p.code}`, { detail: p.detail })}</p>)}
          </section>
          {income && <Rows title={t('accounting.statement.views.resultat')} rows={data.income} query={String(range.query)} />}
          {!income && !data.assets && <p>{t('accounting.statement.wholeOnly')}</p>}
          {!income && data.assets && <Rows title={t('accounting.statement.assets')} rows={data.assets} query={String(range.query)} gross />}
          {!income && data.liabilities && <Rows title={t('accounting.statement.liabilities')} rows={data.liabilities} query={String(range.query)} />}
          {canHere('accounting_report.export') && <DownloadButton path={`accounting/exports/pdf?${range.query}&kind=etats`} label={t('accounting.statement.pdf')} />}
        </>
      )}
    </>
  )
}

/** Un poste s'ouvre sur ses comptes, et chaque compte sur son grand livre (RG-ETA-03). */
function Rows({ title, rows, query, gross }: { title: string; rows: StatementRow[]; query: string; gross?: boolean }) {
  const { t } = useTranslation()
  const [opened, setOpened] = useState<string | null>(null)
  const [all, setAll] = useState(false)
  const columns = gross ? (['gross', 'depreciation', 'amount', 'previous'] as const) : (['amount', 'previous'] as const)
  const empty = (row: StatementRow) => row.kind === 'poste' && row.accounts.length === 0 && Number(row.previous ?? 0) === 0
  const shown = all ? rows : rows.filter((row) => !empty(row))
  const decimals = decimalsOf(rows[0]?.amount ?? '0.00')
  const cell = 'whitespace-nowrap px-2 py-2 text-right tabular-nums'
  return (
    <section className="space-y-3">
      <CardTitle action={rows.some(empty) && <Button aria-pressed={all} onClick={() => setAll(!all)}>{t(all ? 'accounting.statement.hideEmpty' : 'accounting.statement.showEmpty')}</Button>}>{title}</CardTitle>
      <div className="overflow-x-auto">
        <table className="w-full text-sm">
          <thead>
            <tr className="text-left">
              <th className="py-2 pr-3">{t('accounting.statement.item')}</th>
              {columns.map((c) => <th key={c} className="px-2 py-2 text-right">{t(`accounting.statement.columns.${gross && c === 'amount' ? 'net' : c}`)}</th>)}
            </tr>
          </thead>
          <tbody>
            {shown.map((row) => (
              <Fragment key={row.code}>
                <tr className={`border-t ${row.kind === 'poste' ? '' : 'bg-neutral-50 font-semibold'}`}>
                  <td className="min-w-48 py-2 pr-3">
                    {row.accounts.length > 0
                      ? <button type="button" className="text-left underline" aria-expanded={opened === row.code} onClick={() => setOpened(opened === row.code ? null : row.code)}>{row.code} {row.label}</button>
                      : <>{row.code} {row.label}</>}
                  </td>
                  {columns.map((c) => <td key={c} className={cell}>{figure(row[c] ?? '0', decimals)}</td>)}
                </tr>
                {opened === row.code && row.accounts.map((a) => (
                  <tr key={a.number}>
                    <td className="py-2 pl-6 pr-3">{a.account_id ? <Link className="tabular-nums underline" to={`/grand-livre/${a.account_id}?${query}`}>{a.number}</Link> : a.number} {a.label}</td>
                    {columns.map((c) => <td key={c} className={cell}>{c === 'amount' ? figure(a.amount, decimals) : ''}</td>)}
                  </tr>
                ))}
              </Fragment>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  )
}
