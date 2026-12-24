import { useId, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { Badge, Button, CardTitle, ErrorMessage, Field, Form, Loading } from '@/components/ui'
import { useHereQuery, useOrganisation, useOrgMutation } from '@/features/admin/api'
import { Select } from '@/features/admin/shared'
import { amount } from '@/features/socle/billing'
import { showDates } from '@/lib/dates'
import { findAccount, needsDepartment, read } from './draft'
import { PartyField } from './EntryEditor'
import { ENTRY_TONES, postable, useAccounts, useDepartments, useSituation, type Account, type Department, type InventoryWork, type WorkProposal, type YearClosing } from './model'

/** Travaux d'inventaire : une réponse pour chacun, et l'écriture proposée en brouillard (12.2). */
export function InventoryWorks({ year }: { year: YearClosing }) {
  const { t } = useTranslation()
  const answered = year.works.filter((w) => w.state).length
  return (
    <section>
      <CardTitle action={<span className="text-sm">{t('accounting.closing.answered', { count: answered, total: year.works.length })}</span>}>{t('accounting.closing.views.travaux')}</CardTitle>
      <p className="text-sm text-neutral-600">{t('accounting.closing.worksHelp')}</p>
      <ul className="divide-y">{year.works.map((w) => <Work key={w.code} year={year} work={w} />)}</ul>
    </section>
  )
}

function Work({ year, work }: { year: YearClosing; work: InventoryWork }) {
  const { t } = useTranslation()
  const { canHere } = useOrganisation()
  const [panel, setPanel] = useState<'write' | 'none' | null>(null)
  const mark = useOrgMutation<YearClosing, { state: string; reason?: string }>((body) => ({ path: `accounting/fiscal-years/${year.id}/works/${work.code}`, method: 'PUT', here: true, body }), () => setPanel(null))
  const may = !year.closed && canHere('journal_entry.create')
  const named = (key: string) => ({ 'aria-label': t('accounting.closing.named', { action: t(key), work: work.label }) })
  return (
    <li className="space-y-3 py-3">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0 space-y-1 text-sm">
          <p className="flex flex-wrap items-center gap-2 text-base">
            <strong>{work.label}</strong>
            <Badge tone={work.state === 'fait' ? 'good' : work.state ? 'neutral' : 'warning'}>{t(`accounting.closing.states.${work.state || 'a_faire'}`)}</Badge>
          </p>
          <p className="text-neutral-600">{t(`accounting.closing.work.${work.code}`)}</p>
          {work.reason && <p>{t('accounting.closing.because', { reason: work.reason, name: work.by })}</p>}
          {work.entries.map((e) => (
            <p key={e.id} className="flex flex-wrap items-center gap-2">
              <Link className="underline" to={`/ecritures/${e.id}`}>{e.reference}</Link> {e.label} <strong className="tabular-nums">{amount(e.total, year.currency)}</strong>
              <Badge tone={ENTRY_TONES[e.status]}>{t(`accounting.entry.statuses.${e.status}`)}</Badge>
              {e.reverses_on && <span>{showDates(t('accounting.closing.reversedOn', { date: e.reverses_on }))}</span>}
            </p>
          ))}
        </div>
        {may && !panel && (
          <div className="flex flex-wrap gap-2">
            {!work.state && !(work.form === 'calcul' && work.entries.length > 0) && <Button {...named('accounting.closing.write')} onClick={() => setPanel('write')}>{t('accounting.closing.write')}</Button>}
            {!work.state && <Button {...named('accounting.closing.markDone')} disabled={mark.isPending} onClick={() => mark.mutate({ state: 'fait' })}>{t('accounting.closing.markDone')}</Button>}
            {!work.state && work.entries.length === 0 && <Button {...named('accounting.closing.markNone')} onClick={() => setPanel('none')}>{t('accounting.closing.markNone')}</Button>}
            {work.state && <Button {...named('accounting.closing.again')} disabled={mark.isPending} onClick={() => mark.mutate({ state: '' })}>{t('accounting.closing.again')}</Button>}
          </div>
        )}
      </div>
      {panel !== 'none' && <ErrorMessage error={mark.error} />}
      {panel === 'none' && (
        <Form pending={mark.isPending} error={mark.error} submit={t('accounting.closing.markNone')} onSubmit={(v) => mark.mutate({ state: 'sans_objet', reason: v.reason })}>
          <Field name="reason" label={t('accounting.closing.reason')} maxLength={300} required />
          <Button onClick={() => setPanel(null)}>{t('common.cancel')}</Button>
        </Form>
      )}
      {panel === 'write' && <Writing year={year} work={work} onDone={() => setPanel(null)} />}
    </li>
  )
}

function Writing({ year, work, onDone }: { year: YearClosing; work: InventoryWork; onDone: () => void }) {
  const proposal = useHereQuery<WorkProposal>(`accounting/fiscal-years/${year.id}/works/${work.code}`)
  const accounts = useAccounts()
  const departments = useDepartments()
  const failed = proposal.error ?? accounts.error ?? departments.error
  if (failed) return <ErrorMessage error={failed} />
  if (!proposal.data || !accounts.data || !departments.data) return <Loading />
  const shared = { year, proposal: proposal.data, accounts: accounts.data, departments: departments.data.filter((d) => d.status === 'actif'), onDone }
  return proposal.data.form === 'calcul' ? <Conversion {...shared} /> : <Rows {...shared} />
}

type Shared = { year: YearClosing; proposal: WorkProposal; accounts: Account[]; departments: Department[]; onDone: () => void }
const shown = (a: { number: string; label: string } | null) => (a ? `${a.number} ${a.label}` : '')

function Conversion({ year, proposal, accounts, departments, onDone }: Shared) {
  const { t } = useTranslation()
  const listId = useId()
  const usable = accounts.filter((a) => postable(a) && !a.is_control)
  const [typed, setTyped] = useState({ debit: shown(proposal.debit), credit: shown(proposal.credit), loss: shown(proposal.loss), gain: shown(proposal.gain) })
  const [department, setDepartment] = useState('')
  const save = useOrgMutation<YearClosing, Record<string, unknown>>((body) => ({ path: `accounting/fiscal-years/${year.id}/conversion`, here: true, body }), onDone)
  const treasury = proposal.gaps.some((g) => g.treasury)
  const names = treasury ? (['debit', 'credit', 'loss', 'gain'] as const) : (['debit', 'credit'] as const)
  const found = { debit: findAccount(typed.debit, usable), credit: findAccount(typed.credit, usable), loss: findAccount(typed.loss, usable), gain: findAccount(typed.gain, usable) }
  const cancel = <Button onClick={onDone}>{t('common.cancel')}</Button>
  if (proposal.missing.length > 0) return <div className="space-y-2"><p role="alert">{t('accounting.closing.missingRates', { currencies: proposal.missing.join(', ') })}</p>{cancel}</div>
  if (proposal.gaps.length === 0) return <div className="space-y-2"><p>{t('accounting.closing.noGap')}</p>{cancel}</div>
  return (
    <form className="space-y-4 rounded border border-neutral-200 p-3" onSubmit={(e) => {
      e.preventDefault()
      save.mutate({ debit_id: found.debit!.id, credit_id: found.credit!.id, loss_id: found.loss?.id ?? null, gain_id: found.gain?.id ?? null, department_id: department || null })
    }}>
      <div className="overflow-x-auto">
        <table className="w-full text-sm">
          <thead><tr className="text-left">{(['who', 'original', 'rate', 'value', 'closing', 'gap'] as const).map((c, i) => <th key={c} className={`px-2 py-2 ${i ? 'text-right' : ''}`}>{t(`accounting.closing.gaps.${c}`)}</th>)}</tr></thead>
          <tbody>
            {proposal.gaps.map((g, i) => (
              <tr key={i} className="border-t">
                <td className="min-w-40 px-2 py-2">{g.account_number} {g.name}</td>
                {[amount(g.original, g.currency), Number(g.rate).toLocaleString('fr-FR', { maximumFractionDigits: 10 }), amount(g.value, year.currency), amount(g.closing, year.currency), amount(g.gap, year.currency)].map((v, j) => <td key={j} className="whitespace-nowrap px-2 py-2 text-right tabular-nums">{v}</td>)}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <p className="text-sm text-neutral-600">{t('accounting.closing.conversionHelp')}</p>
      <datalist id={listId} className="hidden">{usable.map((a) => <option key={a.id} value={shown(a)} />)}</datalist>
      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
        {names.map((n) => <Field key={n} label={t(`accounting.closing.conversion.${n}`)} list={listId} autoComplete="off" value={typed[n]} onChange={(e) => setTyped({ ...typed, [n]: e.target.value })} required />)}
        {treasury && <DepartmentSelect value={department} departments={departments} onChange={setDepartment} />}
      </div>
      <ErrorMessage error={save.error} />
      <div className="flex flex-wrap gap-2">
        <Button type="submit" variant="primary" disabled={save.isPending || names.some((n) => !found[n])}>{t('accounting.closing.writeSubmit')}</Button>
        {cancel}
      </div>
    </form>
  )
}

function DepartmentSelect({ value, departments, onChange }: { value: string; departments: Department[]; onChange: (id: string) => void }) {
  const { t } = useTranslation()
  return (
    <Select label={t('accounting.entry.department')} value={value} onChange={(e) => onChange(e.target.value)} required>
      <option value="" disabled>{t('accounting.choose')}</option>
      {departments.map((d) => <option key={d.id} value={d.id}>{d.label}</option>)}
    </Select>
  )
}

type Row = { key: number; debit: string; credit: string; debitParty: string; debitPartyId: string; creditParty: string; creditPartyId: string; place: string; department: string; label: string; amount: string; base: string; percent: string; start: string; end: string }
let last = 0

/** Ce que la ligne donnera ; le serveur refait le calcul et l'écrit dans le libellé. */
function reckon(row: Row, form: string, closing: string) {
  if (form === 'part') return ((read(row.base) || 0) * (read(row.percent) || 0)) / 100
  if (form !== 'periode') return read(row.amount) || 0
  if (!row.start || !row.end) return 0
  const day = (text: string) => Date.parse(`${text}T00:00:00Z`) / 86_400_000
  const days = day(row.end) - day(row.start) + 1
  const after = day(row.end) - Math.max(day(row.start), day(closing) + 1) + 1
  return days > 0 && after > 0 ? ((read(row.base) || 0) * after) / days : 0
}

function Rows({ year, proposal, accounts, departments, onDone }: Shared) {
  const { t } = useTranslation()
  const listId = useId()
  const places = useSituation().data?.places ?? []
  const usable = accounts.filter(postable)
  const blank = (values: Partial<Row> = {}): Row => ({
    debit: shown(proposal.debit), credit: shown(proposal.credit), debitParty: '', debitPartyId: '', creditParty: '', creditPartyId: '', place: places[0]?.id ?? '', department: '',
    label: '', amount: '', base: '', percent: '', start: '', end: '', ...values, key: ++last,
  })
  const [rows, setRows] = useState<Row[]>(() => [blank()])
  const [reverses, setReverses] = useState(proposal.reverses)
  const save = useOrgMutation<YearClosing, unknown>((body) => ({ path: `accounting/fiscal-years/${year.id}/works/${proposal.code}`, here: true, body }), onDone)
  const set = (key: number, values: Partial<Row>) => setRows(rows.map((r) => (r.key === key ? { ...r, ...values } : r)))
  const total = rows.reduce((sum, r) => sum + reckon(r, proposal.form, year.ends_on), 0)
  const ready = rows.every((r) => {
    const [debit, credit] = [findAccount(r.debit, usable), findAccount(r.credit, usable)]
    return debit && credit && (!debit.is_control || r.debitPartyId) && (!credit.is_control || r.creditPartyId) && reckon(r, proposal.form, year.ends_on) > 0
  })
  function send() {
    save.mutate({
      reverses,
      rows: rows.map((r) => {
        const debit = findAccount(r.debit, usable)!
        const credit = findAccount(r.credit, usable)!
        return {
          debit_account_id: debit.id, credit_account_id: credit.id, establishment_id: r.place || places[0]?.id, label: r.label,
          debit_party_id: debit.is_control ? r.debitPartyId : null, credit_party_id: credit.is_control ? r.creditPartyId : null,
          department_id: needsDepartment(debit) || needsDepartment(credit) ? r.department || null : null,
          ...(proposal.form === 'montant' ? { amount: String(read(r.amount)) } : { base: String(read(r.base)) }),
          ...(proposal.form === 'part' ? { percent: String(read(r.percent)) } : {}),
          ...(proposal.form === 'periode' ? { starts_on: r.start, ends_on: r.end } : {}),
        }
      }),
    })
  }
  return (
    <form className="space-y-4 rounded border border-neutral-200 p-3" onSubmit={(e) => { e.preventDefault(); send() }}>
      {proposal.bases.length > 0 && (
        <div className="space-y-1 text-sm">
          <p>{t('accounting.closing.doubtful')}</p>
          <ul className="divide-y">
            {proposal.bases.map((b) => (
              <li key={b.code} className="flex flex-wrap items-center justify-between gap-2 py-2">
                <span>{b.label} : {t('accounting.closing.doubtfulFacts', { older: amount(b.older, year.currency), amount: amount(b.amount, year.currency) })}</span>
                <Button aria-label={t('accounting.closing.takeNamed', { name: b.label })} onClick={() => {
                  const row = blank({ label: b.label, base: String(Number(b.older)).replace('.', ',') })
                  setRows(rows.length === 1 && !rows[0].base ? [row] : [...rows, row])
                }}>{t('accounting.closing.take')}</Button>
              </li>
            ))}
          </ul>
        </div>
      )}
      <datalist id={listId} className="hidden">{usable.map((a) => <option key={a.id} value={shown(a)} />)}</datalist>
      {rows.map((r, i) => {
        const debit = findAccount(r.debit, usable)
        const credit = findAccount(r.credit, usable)
        const side = (name: 'debit' | 'credit', account?: Account) => (
          <div className="space-y-2">
            <Field label={t(`accounting.closing.${name}`)} list={listId} autoComplete="off" placeholder={t('accounting.entry.accountHint')} value={r[name]} onChange={(e) => set(r.key, { [name]: e.target.value, [`${name}Party`]: '', [`${name}PartyId`]: '' })} required />
            {r[name].trim() && !account && <p className="text-xs text-red-700">{t('accounting.entry.unknownAccount')}</p>}
            {account?.is_control && <PartyField line={{ party: r[`${name}Party`], partyId: r[`${name}PartyId`] }} account={account} onChange={(v) => set(r.key, { [`${name}Party`]: v.party, [`${name}PartyId`]: v.partyId })} />}
          </div>
        )
        const text = (name: 'label' | 'amount' | 'base' | 'percent', more = {}) => <Field label={t(`accounting.closing.fields.${name}`)} value={r[name]} onChange={(e) => set(r.key, { [name]: e.target.value })} {...more} />
        return (
          <fieldset key={r.key} className="grid items-start gap-3 rounded border border-neutral-200 p-3 sm:grid-cols-2 lg:grid-cols-3">
            <legend className="px-1 text-sm font-semibold">{t('accounting.entry.line', { number: i + 1 })}</legend>
            {side('debit', debit)}
            {side('credit', credit)}
            {(needsDepartment(debit) || needsDepartment(credit)) && <DepartmentSelect value={r.department} departments={departments} onChange={(department) => set(r.key, { department })} />}
            {places.length > 1 && (
              <Select label={t('accounting.entry.place')} value={r.place || places[0].id} onChange={(e) => set(r.key, { place: e.target.value })}>
                {places.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
              </Select>
            )}
            {text('label', { maxLength: 150 })}
            {proposal.form === 'montant' ? text('amount', { inputMode: 'decimal', required: true }) : text('base', { inputMode: 'decimal', required: true })}
            {proposal.form === 'part' && text('percent', { inputMode: 'decimal', required: true })}
            {proposal.form === 'periode' && (
              <>
                <Field type="date" label={t('accounting.closing.fields.start')} value={r.start} onChange={(e) => set(r.key, { start: e.target.value })} required />
                <Field type="date" label={t('accounting.closing.fields.end')} value={r.end} onChange={(e) => set(r.key, { end: e.target.value })} required />
              </>
            )}
            {proposal.form !== 'montant' && <p role="status" className="self-end text-sm">{t('accounting.closing.reckoned')} <strong className="tabular-nums">{amount(reckon(r, proposal.form, year.ends_on), year.currency)}</strong></p>}
            {rows.length > 1 && <Button className="self-end" aria-label={t('accounting.entry.removeLine', { number: i + 1 })} onClick={() => setRows(rows.filter((x) => x.key !== r.key))}>{t('accounting.entry.remove')}</Button>}
          </fieldset>
        )
      })}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <Button onClick={() => setRows([...rows, blank()])}>{t('accounting.entry.addLine')}</Button>
        <p>{t('accounting.closing.total')} <strong className="tabular-nums">{amount(total, year.currency)}</strong></p>
      </div>
      <label className="flex min-h-11 items-center gap-2 text-sm"><input type="checkbox" checked={reverses} onChange={(e) => setReverses(e.target.checked)} /> {t('accounting.closing.reverses')}</label>
      <ErrorMessage error={save.error} />
      <div className="flex flex-wrap gap-2">
        <Button type="submit" variant="primary" disabled={save.isPending || !ready}>{t('accounting.closing.writeSubmit')}</Button>
        <Button onClick={onDone}>{t('common.cancel')}</Button>
      </div>
    </form>
  )
}
