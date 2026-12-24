import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useParams, useSearchParams } from 'react-router'
import { Badge, Button, CardTitle, ErrorMessage, Field, Loading } from '@/components/ui'
import { useHereQuery, useOrganisation } from '@/features/admin/api'
import { Select } from '@/features/admin/shared'
import { amount, download } from '@/features/socle/billing'
import { showDates } from '@/lib/dates'
import { decimalsOf, figure, type LedgerPage, type Situation, type TrialBalance } from './model'
import { LedgerFrame } from './shared'

const COLUMNS = ['opening_debit', 'opening_credit', 'debit', 'credit', 'closing_debit', 'closing_credit'] as const
const DRAFTS = ['draft_debit', 'draft_credit'] as const
const EXPORTS = ['journal', 'grand-livre', 'balance', 'balance-auxiliaire'] as const

/** Période et établissement, gardés dans l'adresse ; du 1er janvier à aujourd'hui par défaut. */
function useRange(today: string) {
  const [params, setParams] = useSearchParams()
  const end = params.get('end') || today
  const start = params.get('start') || `${end.slice(0, 4)}-01-01`
  const query = new URLSearchParams({ start, end })
  const place = params.get('establishment') ?? ''
  if (place) query.set('establishment', place)
  const change = (name: string, value: string) => {
    const next = new URLSearchParams(params)
    if (value) next.set(name, value)
    else next.delete(name)
    if (name !== 'page') next.delete('page')
    setParams(next, { replace: true })
  }
  return { params, start, end, place, query, change }
}
type Range = ReturnType<typeof useRange>

function RangeFields({ range, situation }: { range: Range; situation: Situation }) {
  const { t } = useTranslation()
  return (
    <>
      <Field type="date" label={t('accounting.from')} value={range.start} onChange={(e) => e.target.value && range.change('start', e.target.value)} />
      <Field type="date" label={t('accounting.to')} value={range.end} onChange={(e) => e.target.value && range.change('end', e.target.value)} />
      {situation.places.length > 1 && (
        <Select label={t('accounting.entry.place')} value={range.place} onChange={(e) => range.change('establishment', e.target.value)}>
          <option value="">{t('accounting.balance.wholeCompany')}</option>
          {situation.places.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
        </Select>
      )}
    </>
  )
}

/** E160 : balance générale ou par tiers, exports et contrôle des empreintes (Comptabilité, 13.1). */
export function BalancePage() {
  const { t } = useTranslation()
  return <LedgerFrame title={t('menu.accounting.balance')}>{(situation) => <Balance situation={situation} />}</LedgerFrame>
}

function Balance({ situation }: { situation: Situation }) {
  const { t } = useTranslation()
  const { canHere } = useOrganisation()
  const range = useRange(situation.today)
  const auxiliary = range.params.get('auxiliary') === 'true'
  const active = situation.ledger!.status === 'actif'
  const found = useHereQuery<TrialBalance>(`accounting/reports/balance?${range.query}${auxiliary ? '&auxiliary=true' : ''}`, active)
  const data = found.data
  const pending = !!data && DRAFTS.some((c) => Number(data.totals[c]) !== 0)
  const decimals = data ? decimalsOf(data.totals.debit) : 2
  const columns = pending ? [...COLUMNS, ...DRAFTS] : COLUMNS
  if (!active) return <p>{t('accounting.entry.inactive')}</p>
  return (
    <>
      <section className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
        <RangeFields range={range} situation={situation} />
        <Select label={t('accounting.balance.kind')} value={auxiliary ? 'true' : ''} onChange={(e) => range.change('auxiliary', e.target.value)}>
          <option value="">{t('accounting.balance.general')}</option>
          <option value="true">{t('accounting.balance.auxiliary')}</option>
        </Select>
      </section>
      {found.isPending && <Loading />}
      <ErrorMessage error={found.error} />
      {data && (
        <section className="space-y-3">
          {pending && <p className="flex flex-wrap items-center gap-2 text-sm"><Badge tone="warning">{t('accounting.balance.provisional')}</Badge> {t('accounting.balance.provisionalHelp')}</p>}
          {Number(data.prior_result) !== 0 && !auxiliary && <p className="text-sm">{t('accounting.balance.priorResult', { amount: amount(data.prior_result, data.currency) })}</p>}
          {data.rows.length === 0 ? <p>{t('accounting.balance.empty')}</p> : (
            <div className="overflow-x-auto">
              <table className="w-full text-sm">
                <thead>
                  <tr className="text-left">
                    <th className="py-2 pr-3">{t('accounting.entry.account')}</th>
                    {columns.map((c) => <th key={c} className="px-2 py-2 text-right">{t(`accounting.balance.columns.${c}`)}</th>)}
                  </tr>
                </thead>
                <tbody>
                  {data.rows.map((row) => {
                    const query = new URLSearchParams(range.query)
                    if (row.third_party_id) query.set('third_party', row.third_party_id)
                    return (
                      <tr key={`${row.account_id}-${row.third_party_id}`} className="border-t">
                        <td className="min-w-48 py-2 pr-3"><Link className="font-semibold tabular-nums underline" to={`/grand-livre/${row.account_id}?${query}`}>{row.number}</Link> {row.code} {row.label}</td>
                        {columns.map((c) => <td key={c} className="whitespace-nowrap px-2 py-2 text-right tabular-nums">{figure(row[c], decimals)}</td>)}
                      </tr>
                    )
                  })}
                </tbody>
                <tfoot>
                  <tr className="border-t font-semibold">
                    <td className="py-2">{t('accounting.total', { currency: data.currency })}</td>
                    {columns.map((c) => <td key={c} className="whitespace-nowrap px-2 py-2 text-right tabular-nums">{figure(data.totals[c], decimals)}</td>)}
                  </tr>
                </tfoot>
              </table>
            </div>
          )}
        </section>
      )}
      {canHere('accounting_report.export') && <Exports range={range} />}
      <Chain />
    </>
  )
}

function Exports({ range }: { range: Range }) {
  const { t } = useTranslation()
  const { organisationId, establishmentId } = useOrganisation()
  const [kind, setKind] = useState<string>('journal')
  const [state, setState] = useState<{ pending: boolean; error: unknown }>({ pending: false, error: null })
  function run() {
    setState({ pending: true, error: null })
    download(`accounting/exports?${range.query}&kind=${kind}`, { organisationId, establishmentId })
      .then(() => setState({ pending: false, error: null }), (error: unknown) => setState({ pending: false, error }))
  }
  return (
    <section className="space-y-3">
      <CardTitle>{t('accounting.export.title')}</CardTitle>
      <p className="text-sm text-neutral-600">{t('accounting.export.help')}</p>
      <div className="flex flex-wrap items-end gap-3">
        <Select label={t('accounting.export.kind')} value={kind} onChange={(e) => setKind(e.target.value)}>
          {EXPORTS.map((k) => <option key={k} value={k}>{t(`accounting.export.kinds.${k}`)}</option>)}
        </Select>
        <Button disabled={state.pending} onClick={run}>{t(state.pending ? 'export.pending' : 'accounting.export.download')}</Button>
      </div>
      <ErrorMessage error={state.error} />
    </section>
  )
}

/** Recalcul des empreintes, à la demande : la nuit, il se fait tout seul. */
function Chain() {
  const { t } = useTranslation()
  const [asked, setAsked] = useState(false)
  const chain = useHereQuery<{ checked: number; broken: string[] }>('accounting/reports/chain', asked)
  return (
    <section className="space-y-3">
      <CardTitle>{t('accounting.chain.title')}</CardTitle>
      <p className="text-sm text-neutral-600">{t('accounting.chain.help')}</p>
      <Button disabled={chain.isFetching} onClick={() => (asked ? chain.refetch() : setAsked(true))}>{t('accounting.chain.check')}</Button>
      <ErrorMessage error={chain.error} />
      {chain.data && !chain.isFetching && (
        chain.data.broken.length === 0
          ? <p role="status">{t('accounting.chain.intact', { count: chain.data.checked })}</p>
          : <p role="alert" className="text-red-800">{t('accounting.chain.broken', { references: chain.data.broken.join(', ') })}</p>
      )}
    </section>
  )
}

/** Grand livre d'un compte : lignes validées et solde après chacune. */
export function AccountLedgerPage() {
  const { t } = useTranslation()
  return <LedgerFrame title={t('accounting.ledgerOf')}>{(situation) => <AccountLedger situation={situation} />}</LedgerFrame>
}

function AccountLedger({ situation }: { situation: Situation }) {
  const { t } = useTranslation()
  const { id } = useParams()
  const range = useRange(situation.today)
  const page = Number(range.params.get('page') ?? 1)
  const query = new URLSearchParams(range.query)
  const party = range.params.get('third_party')
  if (party) query.set('third_party', party)
  const found = useHereQuery<LedgerPage>(`accounting/reports/accounts/${id}?${query}&page=${page}`)
  const data = found.data
  const decimals = data ? decimalsOf(data.totals.debit) : 2
  const drafts = !!data && (Number(data.totals.draft_debit) !== 0 || Number(data.totals.draft_credit) !== 0)
  return (
    <>
      <p><Link className="text-sm underline" to={`/balance?${range.query}${party ? '&auxiliary=true' : ''}`}>{t('accounting.balance.back')}</Link></p>
      <section className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4"><RangeFields range={range} situation={situation} /></section>
      {found.isPending && <Loading />}
      <ErrorMessage error={found.error} />
      {data && (
        <section className="space-y-3">
          <CardTitle>{data.number} {data.label}{party && data.results[0]?.third_party ? ` · ${data.results[0].third_party}` : ''}</CardTitle>
          <dl className="flex flex-wrap gap-x-8 gap-y-2 text-sm">
            {(['opening', 'debit', 'credit', 'closing'] as const).map((k) => <div key={k}><dt className="text-neutral-600">{t(`accounting.ledgerTotals.${k}`)}</dt><dd className="font-semibold tabular-nums">{amount(data.totals[k], data.currency)}</dd></div>)}
          </dl>
          {drafts && <p className="text-sm"><Badge tone="warning">{t('accounting.balance.provisional')}</Badge> {t('accounting.ledgerDrafts', { debit: amount(data.totals.draft_debit, data.currency), credit: amount(data.totals.draft_credit, data.currency) })}</p>}
          {data.results.length === 0 ? <p>{t('accounting.balance.empty')}</p> : (
            <div className="overflow-x-auto">
              <table className="w-full text-sm">
                <thead>
                  <tr className="text-left">
                    <th className="py-2 pr-3">{t('accounting.entry.facts.date')}</th>
                    <th className="py-2 pr-3">{t('accounting.entry.one')}</th>
                    <th className="py-2 pr-3">{t('accounting.entry.lineLabel')}</th>
                    <th className="px-2 py-2 text-right">{t('accounting.debit')}</th>
                    <th className="px-2 py-2 text-right">{t('accounting.credit')}</th>
                    <th className="py-2 pl-2 text-right">{t('accounting.runningBalance')}</th>
                    <th className="py-2 pl-3">{t('accounting.matching.letters')}</th>
                  </tr>
                </thead>
                <tbody>
                  {data.results.map((l, i) => (
                    <tr key={i} className="border-t align-top">
                      <td className="whitespace-nowrap py-2 pr-3">{showDates(l.entry_date)}</td>
                      <td className="whitespace-nowrap py-2 pr-3"><Link className="underline" to={`/ecritures/${l.entry_id}`}>{l.reference}</Link></td>
                      <td className="min-w-48 py-2 pr-3">{l.label}<span className="block text-neutral-600">{[l.account_number !== data.number && l.account_number, l.third_party, l.document_number, l.department].filter(Boolean).join(' · ')}</span></td>
                      <td className="whitespace-nowrap px-2 py-2 text-right tabular-nums">{figure(l.debit, decimals)}</td>
                      <td className="whitespace-nowrap px-2 py-2 text-right tabular-nums">{figure(l.credit, decimals)}</td>
                      <td className="whitespace-nowrap py-2 pl-2 text-right tabular-nums">{figure(l.balance, decimals) || (0).toLocaleString('fr-FR', { minimumFractionDigits: decimals })}</td>
                      <td className="py-2 pl-3">{l.letters}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
          {(page > 1 || data.next) && (
            <div className="flex gap-2">
              <Button disabled={page === 1} onClick={() => range.change('page', String(page - 1))}>{t('common.previous')}</Button>
              <Button disabled={!data.next} onClick={() => range.change('page', String(page + 1))}>{t('common.next')}</Button>
            </div>
          )}
        </section>
      )}
    </>
  )
}
