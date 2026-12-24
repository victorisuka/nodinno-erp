import { useId, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { Badge, Button, CardTitle, ErrorMessage, Field, Loading } from '@/components/ui'
import { useHereQuery, useOrganisation, useOrgMutation } from '@/features/admin/api'
import { amount } from '@/features/socle/billing'
import { showDates } from '@/lib/dates'
import { findAccount, read } from './draft'
import { PartyField } from './EntryEditor'
import { decimalsOf, ENTRY_TONES, figure, postable, useAccounts, type YearClosing, type YearOpening as Opening } from './model'

/** Ce que l'exercice suivant reprend, puis l'affectation du résultat (12.3). */
export function YearOpening({ year, today }: { year: YearClosing; today: string }) {
  const { t } = useTranslation()
  const found = useHereQuery<Opening>(`accounting/fiscal-years/${year.id}/opening`)
  if (found.isPending) return <Loading />
  if (found.error) return <ErrorMessage error={found.error} />
  const { rows, debit, credit, definitive } = found.data
  const decimals = decimalsOf(debit)
  const cell = 'whitespace-nowrap px-2 py-2 text-right tabular-nums'
  return (
    <>
      {year.appropriation && <Appropriation year={year} today={today} />}
      <section className="space-y-3">
        <CardTitle action={<Badge tone={definitive ? 'good' : 'warning'}>{t(definitive ? 'accounting.statement.final' : 'accounting.statement.provisional')}</Badge>}>{t('accounting.closing.opening', { year: Number(year.ends_on.slice(0, 4)) + 1 })}</CardTitle>
        <p className="text-sm text-neutral-600">{t(definitive ? 'accounting.closing.openingFrozen' : 'accounting.closing.openingDraft')}</p>
        <div className="overflow-x-auto">
          <table className="w-full text-sm">
            <thead><tr className="text-left"><th className="py-2 pr-3">{t('accounting.entry.account')}</th><th className="px-2 py-2">{t('accounting.closing.detail')}</th><th className="px-2 py-2 text-right">{t('accounting.debit')}</th><th className="px-2 py-2 text-right">{t('accounting.credit')}</th></tr></thead>
            <tbody>
              {rows.map((r) => (
                <tr key={r.number} className="border-t">
                  <td className="min-w-48 py-2 pr-3">{r.account_id ? <Link className="tabular-nums underline" to={`/grand-livre/${r.account_id}?start=${year.starts_on}&end=${year.ends_on}`}>{r.number}</Link> : r.number} {r.label}</td>
                  <td className="px-2 py-2">{r.parties > 0 && t('accounting.closing.openingParties', { count: r.lines, parties: r.parties })}</td>
                  <td className={cell}>{figure(r.debit, decimals)}</td>
                  <td className={cell}>{figure(r.credit, decimals)}</td>
                </tr>
              ))}
              <tr className="border-t bg-neutral-50 font-semibold"><td className="py-2 pr-3" colSpan={2}>{t('accounting.closing.total')}</td><td className={cell}>{figure(debit, decimals)}</td><td className={cell}>{figure(credit, decimals)}</td></tr>
            </tbody>
          </table>
        </div>
      </section>
    </>
  )
}

type Row = { key: number; account: string; party: string; partyId: string; amount: string }
let last = 0
const blank = (left = 0): Row => ({ key: ++last, account: '', party: '', partyId: '', amount: left > 0 ? String(Math.round(left * 100) / 100).replace('.', ',') : '' })

function Appropriation({ year, today }: { year: YearClosing; today: string }) {
  const { t } = useTranslation()
  const { canHere } = useOrganisation()
  const listId = useId()
  const { amount: result, entry_id, reference, status } = year.appropriation!
  const whole = Math.abs(Number(result))
  const mayWrite = !entry_id && whole > 0 && canHere('journal_entry.create')
  const accounts = useAccounts(mayWrite)
  const [day, setDay] = useState(today)
  const [rows, setRows] = useState<Row[]>(() => [blank(whole)])
  const save = useOrgMutation<YearClosing, unknown>((body) => ({ path: `accounting/fiscal-years/${year.id}/appropriation`, here: true, body }))
  const usable = accounts.data?.filter((a) => postable(a) && !'678'.includes(a.number[0])) ?? []
  const set = (key: number, values: Partial<Row>) => setRows(rows.map((r) => (r.key === key ? { ...r, ...values } : r)))
  const left = Math.round((whole - rows.reduce((sum, r) => sum + (read(r.amount) || 0), 0)) * 10_000) / 10_000
  const ready = rows.every((r) => {
    const account = findAccount(r.account, usable)
    return account && (!account.is_control || r.partyId) && read(r.amount) > 0
  })
  return (
    <section className="space-y-3 text-sm">
      <CardTitle>{t('accounting.closing.appropriation')}</CardTitle>
      <p>{t(Number(result) < 0 ? 'accounting.closing.loss' : 'accounting.closing.profit', { amount: amount(whole, year.currency) })}</p>
      {entry_id && <p className="flex flex-wrap items-center gap-2">{t('accounting.closing.appropriated')} <Link className="underline" to={`/ecritures/${entry_id}`}>{reference}</Link> <Badge tone={ENTRY_TONES[status]}>{t(`accounting.entry.statuses.${status}`)}</Badge></p>}
      {mayWrite && (
        <form className="space-y-4" onSubmit={(e) => {
          e.preventDefault()
          save.mutate({ day, lines: rows.map((r) => {
            const account = findAccount(r.account, usable)!
            return { account_id: account.id, third_party_id: account.is_control ? r.partyId : null, amount: String(read(r.amount)) }
          }) })
        }}>
          <p className="text-neutral-600">{showDates(t('accounting.closing.appropriationHelp', { date: year.ends_on }))}</p>
          <Field type="date" label={t('accounting.closing.meeting')} value={day} onChange={(e) => setDay(e.target.value)} required />
          <datalist id={listId} className="hidden">{usable.map((a) => <option key={a.id} value={`${a.number} ${a.label}`} />)}</datalist>
          {rows.map((r, i) => {
            const account = findAccount(r.account, usable)
            return (
              <fieldset key={r.key} className="grid items-start gap-3 rounded border border-neutral-200 p-3 sm:grid-cols-2 lg:grid-cols-3">
                <legend className="px-1 font-semibold">{t('accounting.entry.line', { number: i + 1 })}</legend>
                <div className="space-y-2">
                  <Field label={t('accounting.closing.appropriatedTo')} list={listId} autoComplete="off" placeholder={t('accounting.entry.accountHint')} value={r.account} onChange={(e) => set(r.key, { account: e.target.value, party: '', partyId: '' })} required />
                  {r.account.trim() && !account && <p className="text-xs text-red-700">{t('accounting.entry.unknownAccount')}</p>}
                  {account?.is_control && <PartyField line={r} account={account} onChange={(v) => set(r.key, v)} />}
                </div>
                <Field label={t('accounting.closing.fields.amount')} inputMode="decimal" value={r.amount} onChange={(e) => set(r.key, { amount: e.target.value })} required />
                {rows.length > 1 && <Button className="self-end" aria-label={t('accounting.entry.removeLine', { number: i + 1 })} onClick={() => setRows(rows.filter((x) => x.key !== r.key))}>{t('accounting.entry.remove')}</Button>}
              </fieldset>
            )
          })}
          <div className="flex flex-wrap items-center justify-between gap-3">
            <Button onClick={() => setRows([...rows, blank(left)])}>{t('accounting.entry.addLine')}</Button>
            <p role="status">{t('accounting.closing.left')} <strong className="tabular-nums">{amount(left, year.currency)}</strong></p>
          </div>
          <ErrorMessage error={save.error ?? accounts.error} />
          <Button type="submit" variant="primary" disabled={save.isPending || !ready || left !== 0}>{t('accounting.closing.writeSubmit')}</Button>
        </form>
      )}
    </section>
  )
}
