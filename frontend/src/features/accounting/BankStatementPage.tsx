import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useNavigate, useParams } from 'react-router'
import { Badge, Button, CardTitle, ErrorMessage, Field, Form } from '@/components/ui'
import { useHereQuery, useOrganisation, useOrgMutation } from '@/features/admin/api'
import { amount } from '@/features/socle/billing'
import { showDates } from '@/lib/dates'
import { BankEntryForm } from './BankEntryForm'
import { BANK_TONES, CONFIDENCE_TONES, type BankBookLine, type BankLine, type BankStatement, type Pointing } from './model'
import { units } from './selection'
import { LedgerFrame } from './shared'

type Line = Pick<BankLine, 'id' | 'date' | 'amount' | 'label' | 'reference'> & Partial<Pick<BankLine, 'opening' | 'earlier'>> & Partial<Pick<BankBookLine, 'entry_id' | 'document_number'>> & { note?: string }
const total = (lines: { amount: string }[]) => lines.reduce((sum, l) => sum + units(l.amount), 0) / 10_000

/** E165 : le relevé d'un côté, la comptabilité de l'autre, jusqu'à un écart nul (Comptabilité, 9.2). */
export function BankStatementPage() {
  const { t } = useTranslation()
  const { id } = useParams()
  const found = useHereQuery<BankStatement>(`accounting/bank-statements/${id}`)
  const data = found.data
  return (
    <LedgerFrame title={data ? data.name : t('menu.accounting.bank')} loading={found.isPending} error={found.error}>
      {() => data && <Workspace key={data.id} data={data} />}
    </LedgerFrame>
  )
}

function Workspace({ data }: { data: BankStatement }) {
  const { t } = useTranslation()
  const { canHere } = useOrganisation()
  const navigate = useNavigate()
  const [bank, setBank] = useState<Set<string>>(new Set())
  const [book, setBook] = useState<Set<string>>(new Set())
  const [creating, setCreating] = useState(false)
  const path = `accounting/bank-statements/${data.id}`
  const clear = () => { setBank(new Set()); setBook(new Set()); setCreating(false) }
  const match = useOrgMutation<BankStatement, { line_ids: string[]; entry_line_ids: string[] }>((body) => ({ path: `${path}/match`, here: true, body }), clear)
  const exact = useOrgMutation<{ count: number }>(() => ({ path: `${path}/match-exact`, here: true }), clear)
  const remove = useOrgMutation(() => ({ path, method: 'DELETE', here: true }), () => navigate('/rapprochement-bancaire'))
  const open = data.status === 'a_rapprocher'
  const can = open && canHere('bank_statement.manage')
  // Une ligne pointée entre-temps par quelqu'un d'autre quitte la sélection.
  const lines = data.bank_lines.filter((l) => bank.has(l.id))
  const entries = data.book_lines.filter((l) => book.has(l.id))
  const toggle = (set: Set<string>, change: (next: Set<string>) => void) => (id: string) => {
    const next = new Set(set)
    if (!next.delete(id)) next.add(id)
    change(next)
    setCreating(false)
    match.reset()
  }
  const { reconciliation: state, currency } = data
  return (
    <>
      <p className="flex flex-wrap items-center gap-3 text-sm">
        <Link className="underline" to="/rapprochement-bancaire">{t('accounting.bank.back')}</Link>
        <Badge tone={BANK_TONES[data.status]}>{t(`accounting.bank.statuses.${data.status}`)}</Badge>
        <span>{data.journal_code} {data.journal_label} · {showDates(t('accounting.bank.period', { start: data.starts_on, end: data.ends_on }))}</span>
      </p>
      <section className="space-y-3">
        <dl className="flex flex-wrap gap-x-10 gap-y-3">
          {([['bankBalance', state.bank], ['bookBalance', state.book], ['gap', state.gap]] as const).map(([name, value]) => (
            <div key={name}><dt className="text-sm text-neutral-600">{t(`accounting.bank.${name}`)}</dt><dd className="text-lg font-semibold tabular-nums">{amount(value, currency)}</dd></div>
          ))}
        </dl>
        <p className="text-sm">{t('accounting.bank.pending', { bank: state.bank_lines.length, book: state.book_lines.length })}</p>
        <p className="text-sm text-neutral-600">{t('accounting.bank.gapHelp')}</p>
        {state.drafts > 0 && <p className="text-sm"><Badge tone="warning">{t('accounting.bank.drafts', { count: state.drafts })}</Badge> {t('accounting.bank.draftsHelp')}</p>}
        {!open && <p className="text-sm">{t('accounting.bank.closedBy', { name: data.closed_by })}</p>}
      </section>
      {open ? (
        <>
          <section className="space-y-4">
            <CardTitle action={can && data.proposals.some((p) => p.confidence === 'forte') && <Button variant="primary" disabled={exact.isPending} onClick={() => exact.mutate(undefined)}>{t('accounting.bank.exact')}</Button>}>{t('accounting.bank.toMatch')}</CardTitle>
            <ErrorMessage error={exact.error} />
            {exact.data && <p role="status" className="text-sm">{t('accounting.bank.exactDone', { count: exact.data.count })}</p>}
            {data.truncated && <p className="text-sm"><Badge tone="warning">{t('accounting.bank.truncated')}</Badge></p>}
            {can && data.proposals.length > 0 && (
              <div className="space-y-2">
                <h3 className="text-sm font-semibold">{t('accounting.matching.proposals')}</h3>
                <ul className="max-h-60 space-y-2 overflow-auto">
                  {data.proposals.map((p) => {
                    const side = p.line_ids.length ? data.bank_lines.filter((l) => p.line_ids.includes(l.id)) : []
                    const label = t(`accounting.bank.reasons.${p.reason}`, { count: p.entry_ids.length, amount: amount(total(side), currency), label: side[0]?.label || side[0]?.reference || '' })
                    return (
                      <li key={[...p.line_ids, ...p.entry_ids].join()} className="flex flex-wrap items-center gap-2">
                        <Button onClick={() => { setBank(new Set(p.line_ids)); setBook(new Set(p.entry_ids)); setCreating(false); match.reset() }}>{label}</Button>
                        <Badge tone={CONFIDENCE_TONES[p.confidence]}>{t(`accounting.bank.confidence.${p.confidence}`)}</Badge>
                      </li>
                    )
                  })}
                </ul>
              </div>
            )}
            <div className="grid gap-6 lg:grid-cols-2">
              <Lines title={t('accounting.bank.statementSide')} empty={t('accounting.bank.allPointed')} lines={data.bank_lines} currency={currency} chosen={bank} onToggle={can ? toggle(bank, setBank) : undefined} />
              <Lines title={t('accounting.bank.bookSide')} empty={t('accounting.bank.allPointed')} lines={data.book_lines} currency={currency} chosen={book} onToggle={can ? toggle(book, setBook) : undefined} />
            </div>
          </section>
          {lines.length + entries.length > 0 && !creating && (
            <section className="sticky bottom-3 z-10 space-y-3 border-brand-300">
              <Decision bank={total(lines)} book={total(entries)} currency={currency} />
              <ErrorMessage error={match.error} />
              <div className="flex flex-wrap gap-2">
                {units(String(total(lines))) === units(String(total(entries))) && <Button variant="primary" disabled={match.isPending} onClick={() => match.mutate({ line_ids: lines.map((l) => l.id), entry_line_ids: entries.map((l) => l.id) })}>{t('accounting.bank.point')}</Button>}
                {lines.length === 1 && entries.length === 0 && !lines[0].opening && <Button variant="primary" onClick={() => setCreating(true)}>{t('accounting.bank.create')}</Button>}
                <Button onClick={clear}>{t('accounting.matching.clear')}</Button>
              </div>
            </section>
          )}
          {creating && lines.length === 1 && <BankEntryForm key={lines[0].id} statement={data} line={lines[0]} onDone={clear} onCancel={() => setCreating(false)} />}
          {can && <Close data={data} />}
        </>
      ) : (
        <section className="space-y-4">
          <CardTitle>{t('accounting.bank.outstanding')}</CardTitle>
          <div className="grid gap-6 lg:grid-cols-2">
            <Lines title={t('accounting.bank.notInBooks')} empty={t('accounting.bank.none')} lines={state.bank_lines} currency={currency} />
            <Lines title={t('accounting.bank.notAtBank')} empty={t('accounting.bank.none')} lines={state.book_lines} currency={currency} />
          </div>
        </section>
      )}
      <Pointed data={data} />
      {can && data.last && data.pointings.length === 0 && (
        <section className="space-y-2">
          <ErrorMessage error={remove.error} />
          <Button variant="danger" disabled={remove.isPending} onClick={() => { if (window.confirm(t('accounting.bank.removeConfirm', { name: data.name }))) remove.mutate(undefined) }}>{t('accounting.bank.remove')}</Button>
        </section>
      )}
    </>
  )
}

function Decision({ bank, book, currency }: { bank: number; book: number; currency: string }) {
  const { t } = useTranslation()
  return (
    <dl className="flex flex-wrap gap-x-8 gap-y-2 text-sm">
      {([['statementSide', bank], ['bookSide', book], ['difference', bank - book]] as const).map(([name, value]) => (
        <div key={name}><dt className="text-neutral-600">{t(`accounting.bank.${name}`)}</dt><dd className="font-semibold tabular-nums">{amount(Math.round(value * 10_000) / 10_000, currency)}</dd></div>
      ))}
    </dl>
  )
}

function Lines({ title, empty, lines, currency, chosen, onToggle }: { title: string; empty: string; lines: Line[]; currency: string; chosen?: Set<string>; onToggle?: (id: string) => void }) {
  const { t } = useTranslation()
  return (
    <div>
      <h3 className="mb-2 text-sm font-semibold">{title}</h3>
      {lines.length === 0 && <p className="text-sm text-neutral-600">{empty}</p>}
      <ul className="divide-y text-sm">
        {lines.map((l) => (
          <li key={l.id} className="flex items-start gap-3 py-2">
            {onToggle && <input type="checkbox" className="mt-1" checked={chosen!.has(l.id)} onChange={() => onToggle(l.id)} aria-label={t('accounting.bank.pick', { label: l.label || l.reference, amount: amount(l.amount, currency) })} />}
            <div className="min-w-0 flex-1">
              <p>{showDates(l.date)}{l.reference && ' · '}{l.entry_id ? <Link className="underline" to={`/ecritures/${l.entry_id}`}>{l.reference}</Link> : l.reference}</p>
              <p className="break-words text-neutral-600">{[l.label, l.document_number && !l.label.includes(l.document_number) && l.document_number].filter(Boolean).join(' · ')}</p>
              {l.earlier && <Badge>{t('accounting.bank.earlier')}</Badge>}
              {l.note && <p className="text-neutral-600">{l.note}</p>}
            </div>
            <strong className="whitespace-nowrap tabular-nums">{amount(l.amount, currency)}</strong>
          </li>
        ))}
      </ul>
    </div>
  )
}

/** Arrêter : l'écart est nul, et chaque ligne du relevé qui reste a son explication (RG-TRE-03). */
function Close({ data }: { data: BankStatement }) {
  const { t } = useTranslation()
  const left = data.reconciliation.bank_lines
  const close = useOrgMutation<BankStatement, Record<string, string>>((v) => ({
    path: `accounting/bank-statements/${data.id}/close`, here: true, body: { version: data.version, notes: left.map((l) => ({ line_id: l.id, note: v[l.id] ?? '' })) },
  }))
  const waiting = data.reconciliation.book_lines
  // Une écriture encore à valider : rien à expliquer, le rappel est déjà en haut.
  if (data.reconciliation.drafts > 0) return null
  return (
    <section className="space-y-3">
      <CardTitle>{t('accounting.bank.closeTitle')}</CardTitle>
      <p className="text-sm text-neutral-600">{t('accounting.bank.closeHelp')}</p>
      {waiting.length > 0 && <p className="text-sm">{t('accounting.bank.bookWaiting', { count: waiting.length, amount: amount(total(waiting), data.currency) })}</p>}
      <Form pending={close.isPending || Number(data.reconciliation.gap) !== 0} error={close.error} submit={t('accounting.bank.close')} onSubmit={(v) => { if (window.confirm(t('accounting.bank.closeConfirm'))) close.mutate(v) }}>
        {left.map((l) => <Field key={l.id} name={l.id} label={showDates(t('accounting.bank.noteFor', { date: l.date, label: l.label || l.reference, amount: amount(l.amount, data.currency) }))} maxLength={300} defaultValue={l.note} required />)}
      </Form>
    </section>
  )
}

function Pointed({ data }: { data: BankStatement }) {
  const { t } = useTranslation()
  if (data.pointings.length === 0) return null
  return (
    <section className="space-y-3">
      <CardTitle>{t('accounting.bank.pointed', { count: data.pointings.length })}</CardTitle>
      <ul className="divide-y">{data.pointings.map((p) => <Group key={p.id} group={p} currency={data.currency} />)}</ul>
    </section>
  )
}

function Group({ group, currency }: { group: Pointing; currency: string }) {
  const { t } = useTranslation()
  const { canHere } = useOrganisation()
  const [asking, setAsking] = useState(false)
  const undo = useOrgMutation<void, Record<string, string>>((v) => ({ path: `accounting/bank-pointings/${group.id}/undo`, here: true, body: { reason: v.reason } }))
  const first = group.bank_lines[0]
  const name = first ? first.label || first.reference : group.book_lines[0]?.label ?? ''
  return (
    <li className="space-y-2 py-3 text-sm">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <p className="flex flex-wrap items-center gap-2">
          <strong className="tabular-nums">{amount(total(group.bank_lines), currency)}</strong> {first && showDates(first.date)} {name}
          <Badge>{t(`accounting.bank.origins.${group.origin}`)}</Badge>
          {group.draft && <Badge tone="warning">{t('accounting.bank.toValidate')}</Badge>}
        </p>
        {!group.closed && canHere('bank_statement.manage') && !asking && <Button aria-label={t('accounting.bank.undoNamed', { name })} onClick={() => setAsking(true)}>{t('accounting.bank.undo')}</Button>}
      </div>
      <ul className="text-neutral-700">
        {group.book_lines.map((l) => (
          <li key={l.id} className="flex flex-wrap justify-between gap-x-4">
            <span>{showDates(l.date)} · <Link className="underline" to={`/ecritures/${l.entry_id}`}>{l.reference}</Link> {l.label}</span>
            <span className="tabular-nums">{amount(l.amount, currency)}</span>
          </li>
        ))}
      </ul>
      {asking && (
        <Form pending={undo.isPending} error={undo.error} submit={t('accounting.bank.undoSubmit')} onSubmit={undo.mutate}>
          {group.draft && <p>{t('accounting.bank.undoDraft')}</p>}
          <Field name="reason" label={t('accounting.matching.reason')} maxLength={300} required />
          <Button onClick={() => setAsking(false)}>{t('common.cancel')}</Button>
        </Form>
      )}
    </li>
  )
}
