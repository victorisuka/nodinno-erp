import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useSearchParams } from 'react-router'
import { Badge, Button, CardTitle, ErrorMessage, Field, Form, Loading } from '@/components/ui'
import { useHereQuery, useOrganisation, useOrgMutation } from '@/features/admin/api'
import { amount } from '@/features/socle/billing'
import { showDates } from '@/lib/dates'
import { decimalsOf, figure, type Matching, type MatchingPage as Page, type MatchingReport, type OpenLines, type Waiting } from './model'
import { selection, units, type OpenLine } from './selection'
import { LedgerFrame } from './shared'

const target = (accountId: string, partyId: string | null) => {
  const query = new URLSearchParams({ account: accountId })
  if (partyId) query.set('third_party', partyId)
  return query.toString()
}

/** E162 : lettrage. Sans tiers choisi, ceux qui ont de quoi lettrer (Comptabilité, 8.2). */
export function MatchingPage() {
  const { t } = useTranslation()
  const [params] = useSearchParams()
  const account = params.get('account')
  const party = params.get('third_party')
  return (
    <LedgerFrame title={t('menu.accounting.matching')} help={account ? undefined : t('accounting.matching.help')}>
      {(situation) => situation.ledger!.status !== 'actif'
        ? <p>{t('accounting.entry.inactive')}</p>
        : account ? <Workspace key={`${account}-${party}`} query={target(account, party)} /> : <ToMatch />}
    </LedgerFrame>
  )
}

function ToMatch() {
  const { t } = useTranslation()
  const { canHere } = useOrganisation()
  const found = useHereQuery<Waiting>('accounting/matchings/waiting')
  const auto = useOrgMutation<MatchingReport>(() => ({ path: 'accounting/matchings/auto', here: true }))
  const data = found.data
  return (
    <>
      {canHere('third_party.match') && (
        <section className="space-y-3">
          <div className="flex flex-wrap items-center gap-3">
            <Button disabled={auto.isPending} onClick={() => auto.mutate(undefined)}>{t('accounting.matching.auto')}</Button>
            <span className="text-sm text-neutral-600">{t('accounting.matching.autoHelp')}</span>
          </div>
          <ErrorMessage error={auto.error} />
          {auto.data && (
            <div role="status" className="space-y-1 text-sm">
              <p>{t('accounting.matching.matched', { count: auto.data.matched })}</p>
              {auto.data.blocked.map((b) => <p key={b.message}>{t('accounting.matching.blocked', { count: b.count, message: b.message })}</p>)}
            </div>
          )}
        </section>
      )}
      {found.isPending && <Loading />}
      <ErrorMessage error={found.error} />
      {data?.rows.length === 0 && <p>{t('accounting.matching.nothing')}</p>}
      {data && data.rows.length > 0 && (
        <ul className="divide-y">
          {data.rows.map((row) => (
            <li key={`${row.account_id}-${row.third_party_id}`} className="flex flex-wrap items-center justify-between gap-3 py-3">
              <div>
                <p><Link className="font-semibold underline" to={`/lettrage?${target(row.account_id, row.third_party_id)}`}>{row.name || row.label}</Link></p>
                <p className="text-sm text-neutral-600">{[row.number, row.code].filter(Boolean).join(' · ')}</p>
              </div>
              <p className="text-sm tabular-nums">{t('accounting.matching.openSides', { debits: row.debits, debit: amount(row.debit, data.currency), credits: row.credits, credit: amount(row.credit, data.currency) })}</p>
            </li>
          ))}
        </ul>
      )}
    </>
  )
}

function Workspace({ query }: { query: string }) {
  const { t } = useTranslation()
  const { canHere } = useOrganisation()
  const found = useHereQuery<OpenLines>(`accounting/matchings/open-lines?${query}`)
  const [chosen, setChosen] = useState<Set<string>>(new Set())
  const [made, setMade] = useState<string | null>(null)
  const match = useOrgMutation<Matching, { line_ids: string[]; mode: string }>((body) => ({ path: 'accounting/matchings', here: true, body }), (group) => {
    setChosen(new Set())
    setMade(group.letters)
  })
  const data = found.data
  // Une ligne lettrée entre-temps par quelqu'un d'autre quitte la sélection.
  const picked = (data?.lines ?? []).filter((l) => chosen.has(l.id))
  const can = canHere('third_party.match')
  const pick = (ids: string[]) => { setChosen(new Set(ids)); setMade(null); match.reset() }
  const toggle = (id: string) => {
    const next = new Set(chosen)
    if (!next.delete(id)) next.add(id)
    pick([...next])
  }
  return (
    <>
      <p><Link className="text-sm underline" to="/lettrage">{t('accounting.matching.back')}</Link></p>
      {found.isPending && <Loading />}
      <ErrorMessage error={found.error} />
      {data && (
        <>
          <section className="space-y-4">
            <CardTitle>{data.name ? `${data.name} · ${data.account_number}` : `${data.account_number} ${data.account_label}`}</CardTitle>
            {data.lines.length === 0 && <p>{t('accounting.matching.allMatched')}</p>}
            {data.truncated && <p className="text-sm"><Badge tone="warning">{t('accounting.matching.truncated')}</Badge></p>}
            {can && data.proposals.length > 0 && (
              <div className="space-y-2">
                <h3 className="text-sm font-semibold">{t('accounting.matching.proposals')}</h3>
                <ul className="flex flex-wrap gap-2">
                  {data.proposals.map((p) => {
                    const lines = data.lines.filter((l) => p.line_ids.includes(l.id))
                    const sum = selection(lines, data.currency)
                    const money = amount(Math.min(sum.debit, sum.credit), sum.currency)
                    return <li key={p.line_ids.join()}><Button onClick={() => pick(p.line_ids)}>{t(`accounting.matching.reasons.${p.reason}`, { count: lines.length, amount: money })}</Button></li>
                  })}
                </ul>
              </div>
            )}
            {data.lines.length > 0 && (
              <div className="grid gap-6 lg:grid-cols-2">
                {(['debit', 'credit'] as const).map((side) => (
                  <Side key={side} side={side} data={data} chosen={chosen} onToggle={can ? toggle : undefined} />
                ))}
              </div>
            )}
          </section>
          {made && <p role="status">{t('accounting.matching.done', { letters: made })}</p>}
          {picked.length > 0 && <Decision lines={picked} data={data} pending={match.isPending} error={match.error} onMatch={(mode) => match.mutate({ line_ids: picked.map((l) => l.id), mode })} onClear={() => pick([])} />}
          <History query={query} currency={data.currency} />
        </>
      )}
    </>
  )
}

function Side({ side, data, chosen, onToggle }: { side: 'debit' | 'credit'; data: OpenLines; chosen: Set<string>; onToggle?: (id: string) => void }) {
  const { t } = useTranslation()
  const lines = data.lines.filter((l) => l.side === side)
  return (
    <div>
      <h3 className="mb-2 text-sm font-semibold">{t(`accounting.${side}`)}</h3>
      {lines.length === 0 && <p className="text-sm text-neutral-600">{t('accounting.matching.emptySide')}</p>}
      <ul className="divide-y text-sm">
        {lines.map((l) => (
          <li key={l.id} className="flex items-start gap-3 py-2">
            {onToggle && <input type="checkbox" className="mt-1" checked={chosen.has(l.id)} onChange={() => onToggle(l.id)} aria-label={t('accounting.matching.pick', { reference: l.reference, amount: amount(l.left, data.currency) })} />}
            <div className="min-w-0 flex-1">
              <p>{showDates(l.entry_date)} · <Link className="underline" to={`/ecritures/${l.entry_id}`}>{l.reference}</Link></p>
              <p className="text-neutral-600">{[l.label, !l.label.includes(l.document_number) && l.document_number].filter(Boolean).join(' · ')}</p>
            </div>
            <p className="text-right tabular-nums">
              <strong className="whitespace-nowrap">{amount(l.left, data.currency)}</strong>
              {l.currency && <span className="block whitespace-nowrap text-neutral-600">{amount(l.left_original, l.currency)}</span>}
              {l.left !== l.amount && <span className="block text-neutral-600">{t('accounting.matching.restOf', { amount: amount(l.amount, data.currency) })}</span>}
            </p>
          </li>
        ))}
      </ul>
    </div>
  )
}

/** Ce que donnerait la sélection : tout soldé, un reste dû, ou un petit écart à passer. */
function Decision({ lines, data, pending, error, onMatch, onClear }: { lines: OpenLine[]; data: OpenLines; pending: boolean; error: unknown; onMatch: (mode: string) => void; onClear: () => void }) {
  const { t } = useTranslation()
  const sum = selection(lines, data.currency)
  const both = sum.debit > 0 && sum.credit > 0
  const gap = Math.abs(sum.gap)
  // En devise, la valeur exacte de l'écart se calcule sur le serveur, qui vérifie le seuil.
  const small = gap > 0 && Number(data.tolerance) > 0 && (sum.foreign || gap <= Number(data.tolerance))
  return (
    <section className="sticky bottom-3 z-10 space-y-3 border-brand-300">
      <dl className="flex flex-wrap gap-x-8 gap-y-2 text-sm">
        {([['debit', sum.debit], ['credit', sum.credit], ['gap', gap]] as const).map(([name, value]) => (
          <div key={name}><dt className="text-neutral-600">{t(name === 'gap' ? 'accounting.matching.gap' : `accounting.${name}`)}</dt><dd className="font-semibold tabular-nums">{amount(value, sum.currency)}</dd></div>
        ))}
      </dl>
      {sum.foreign && both && gap === 0 && sum.legalGap !== 0 && <p className="text-sm">{t('accounting.matching.exchange', { amount: amount(Math.abs(sum.legalGap), data.currency) })}</p>}
      <ErrorMessage error={error} />
      <div className="flex flex-wrap gap-2">
        {both && gap === 0 && <Button variant="primary" disabled={pending} onClick={() => onMatch('exact')}>{t('accounting.matching.match')}</Button>}
        {both && gap > 0 && <Button variant="primary" disabled={pending} onClick={() => onMatch('partiel')}>{t('accounting.matching.partial')}</Button>}
        {small && <Button disabled={pending} onClick={() => { if (window.confirm(t('accounting.matching.writeOffConfirm', { amount: amount(gap, sum.currency) }))) onMatch('solde') }}>{t('accounting.matching.writeOff')}</Button>}
        <Button onClick={onClear}>{t('accounting.matching.clear')}</Button>
      </div>
      {both && gap > 0 && <p className="text-sm text-neutral-600">{t('accounting.matching.partialHelp')}</p>}
    </section>
  )
}

function History({ query, currency }: { query: string; currency: string }) {
  const { t } = useTranslation()
  const [page, setPage] = useState(1)
  const found = useHereQuery<Page>(`accounting/matchings?${query}&page=${page}`)
  const data = found.data
  if (data?.count === 0) return null
  return (
    <section className="space-y-3">
      <CardTitle>{t('accounting.matching.history')}</CardTitle>
      <ErrorMessage error={found.error} />
      <ul className="divide-y">{data?.results.map((g) => <Group key={g.id} group={g} currency={currency} />)}</ul>
      {(page > 1 || data?.next) && (
        <div className="flex gap-2">
          <Button disabled={page === 1} onClick={() => setPage(page - 1)}>{t('common.previous')}</Button>
          <Button disabled={!data?.next} onClick={() => setPage(page + 1)}>{t('common.next')}</Button>
        </div>
      )}
    </section>
  )
}

function Group({ group, currency }: { group: Matching; currency: string }) {
  const { t } = useTranslation()
  const { canHere } = useOrganisation()
  const [asking, setAsking] = useState(false)
  const undo = useOrgMutation<Matching, Record<string, string>>((v) => ({ path: `accounting/matchings/${group.id}/undo`, here: true, body: { reason: v.reason } }), () => setAsking(false))
  const total = group.parts.reduce((sum, p) => sum + Math.max(units(p.amount), 0), 0) / 10_000
  return (
    <li className="space-y-2 py-3 text-sm">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <p className="flex flex-wrap items-center gap-2">
          <strong>{group.letters}</strong> <span className="tabular-nums">{amount(total, currency)}</span> · {showDates(group.settled_on)}
          <Badge tone={group.undone_at ? 'neutral' : 'good'}>{t(group.undone_at ? 'accounting.matching.undone' : `accounting.matching.origins.${group.origin}`)}</Badge>
        </p>
        {!group.undone_at && group.origin !== 'correction' && canHere('third_party.unmatch') && !asking && <Button aria-label={t('accounting.matching.undoNamed', { letters: group.letters })} onClick={() => setAsking(true)}>{t('accounting.matching.undo')}</Button>}
      </div>
      {group.undone_at && <p className="text-neutral-600">{t('accounting.matching.undoneBy', { name: group.undone_by, reason: group.undone_reason })}</p>}
      <ul className="text-neutral-700">
        {group.parts.map((p, i) => (
          <li key={i} className="flex flex-wrap justify-between gap-x-4">
            <span><Link className="underline" to={`/ecritures/${p.entry_id}`}>{p.reference}</Link> {p.label}{p.entry_id === group.gap_entry_id ? '' : p.whole ? '' : ` (${t('accounting.matching.part')})`}</span>
            <span className="tabular-nums">{figure(p.amount, decimalsOf(p.amount))}</span>
          </li>
        ))}
      </ul>
      {asking && (
        <Form pending={undo.isPending} error={undo.error} submit={t('accounting.matching.undoSubmit')} onSubmit={undo.mutate}>
          {group.gap_entry_id && <p>{t('accounting.matching.undoGap')}</p>}
          <Field name="reason" label={t('accounting.matching.reason')} maxLength={300} required />
          <Button onClick={() => setAsking(false)}>{t('common.cancel')}</Button>
        </Form>
      )}
    </li>
  )
}
