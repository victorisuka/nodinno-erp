import { useId, useRef, useState, type KeyboardEvent, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { request } from '@/api/client'
import { Badge, Button, ErrorMessage, Field } from '@/components/ui'
import { useHereQuery, useOrganisation } from '@/features/admin/api'
import { Select } from '@/features/admin/shared'
import { cn } from '@/lib/utils'
import { findAccount, gap, needsDepartment, newLine, problems, read, toBody, type Draft, type DraftLine } from './draft'
import { postable, type Account, type Department, type EntrySetup, type Journal, type PartyPage } from './model'

const show = (value: number, decimals: number) => value.toLocaleString('fr-FR', { minimumFractionDigits: decimals, maximumFractionDigits: decimals })

/**
 * E158 : grille de saisie au clavier (Comptabilité, 6.3). Entrée passe à la case suivante, Alt+C
 * recopie la ligne du dessus, Alt+S solde l'écart sur la ligne en cours.
 */
export function EntryEditor({ initial, setup, accounts, journals, departments, correcting = false, pending, error, submit, onChange, onSubmit, children }: {
  initial: Draft; setup: EntrySetup; accounts: Account[]; journals: Journal[]; departments: Department[]
  /** Correction : la date est celle du jour, posée par le serveur. */
  correcting?: boolean
  pending: boolean; error: unknown; submit: string
  onChange?: (draft: Draft) => void
  onSubmit: (body: ReturnType<typeof toBody> & { entry_date: string; inventory: boolean }) => void
  children?: ReactNode
}) {
  const { t } = useTranslation()
  const [draft, setDraft] = useState(initial)
  const [missing, setMissing] = useState<{ line: number; code: string }[]>([])
  const grid = useRef<HTMLDivElement>(null)
  const listId = useId()
  const usable = accounts.filter(postable)
  const totals = gap(draft.lines, setup.decimals)
  const inventory = setup.periods.find((p) => p.kind === 'inventaire' && p.ends_on === draft.entryDate)

  function change(next: Draft) {
    setDraft(next)
    onChange?.(next)
  }
  const patch = (values: Partial<Draft>) => change({ ...draft, ...values })
  const setLine = (index: number, values: Partial<DraftLine>) =>
    patch({ lines: draft.lines.map((l, i) => (i === index ? { ...l, ...values } : l)) })

  /** Montant qui solde l'écriture sur cette ligne, sans compter ce qu'elle porte déjà. */
  function balance(lines: DraftLine[], index: number): Partial<DraftLine> {
    const rest = gap(lines.filter((_, i) => i !== index), setup.decimals).gap
    const value = Math.abs(rest).toFixed(setup.decimals).replace('.', ',')
    return { debit: rest < 0 ? value : '', credit: rest > 0 ? value : '' }
  }

  function addLine() {
    const last = draft.lines[draft.lines.length - 1]
    const line = newLine(last?.place ?? setup.establishments[0]?.id ?? '', { label: last?.label ?? '' })
    const lines = [...draft.lines, line]
    // Dans un journal de trésorerie, la contrepartie est le compte du journal.
    const own = journals.find((j) => j.id === draft.journal)?.account_number
    if (own && !draft.lines.some((l) => findAccount(l.account, accounts)?.number === own)) {
      Object.assign(line, { account: own }, balance(lines, lines.length - 1))
    }
    patch({ lines })
    focusCell(-1)
  }

  /** Après l'affichage : la première case de la dernière ligne, ou celle qui suit. */
  function focusCell(position: number) {
    setTimeout(() => {
      const rows = grid.current?.querySelectorAll('[data-line]')
      const cells = position < 0 ? rows?.[rows.length - 1]?.querySelectorAll<HTMLElement>('[data-cell]') : grid.current?.querySelectorAll<HTMLElement>('[data-cell]')
      cells?.[Math.max(position, 0)]?.focus()
    })
  }

  function keys(event: KeyboardEvent<HTMLDivElement>) {
    const target = event.target as HTMLElement
    const index = Number(target.closest<HTMLElement>('[data-line]')?.dataset.line ?? -1)
    if (index < 0) return
    if (event.key === 'Enter' && target.matches('[data-cell]')) {
      event.preventDefault()
      const cells = [...(grid.current?.querySelectorAll<HTMLElement>('[data-cell]') ?? [])]
      const position = cells.indexOf(target)
      if (position < cells.length - 1) cells[position + 1].focus()
      else addLine()
    } else if (event.altKey && !event.ctrlKey && event.key.toLowerCase() === 'c' && index > 0) {
      event.preventDefault()
      const { key: _, ...above } = draft.lines[index - 1]
      setLine(index, above)
    } else if (event.altKey && !event.ctrlKey && event.key.toLowerCase() === 's') {
      event.preventDefault()
      setLine(index, balance(draft.lines, index))
    }
  }

  function send() {
    const found = problems(draft, accounts)
    setMissing(found)
    if (found.length) return
    onSubmit({ ...toBody(draft, accounts, setup.currency), entry_date: draft.entryDate, inventory: draft.inventory && !!inventory })
  }

  return (
    <form className="space-y-5" onSubmit={(e) => { e.preventDefault(); send() }}>
      <section className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
        <Select label={t('accounting.entry.journal')} value={draft.journal} onChange={(e) => patch({ journal: e.target.value })} required>
          {journals.filter((j) => (j.status === 'actif' && j.type !== 'a_nouveaux') || j.id === draft.journal).map((j) => <option key={j.id} value={j.id}>{j.code} {j.label}</option>)}
        </Select>
        {!correcting && <Field type="date" label={t('accounting.entry.date')} value={draft.entryDate} onChange={(e) => patch({ entryDate: e.target.value })} required />}
        <Field type="date" label={t('accounting.entry.documentDate')} value={draft.documentDate} onChange={(e) => patch({ documentDate: e.target.value })} required />
        <Field label={t('accounting.entry.documentNumber')} value={draft.documentNumber} maxLength={60} onChange={(e) => patch({ documentNumber: e.target.value })} />
        <div className="sm:col-span-2 lg:col-span-4">
          <Field label={t('accounting.entry.label')} value={draft.label} maxLength={200} onChange={(e) => patch({ label: e.target.value })} required />
        </div>
        <label className="flex gap-2 text-sm sm:col-span-2 lg:col-span-4"><input type="checkbox" checked={draft.reverses} onChange={(e) => patch({ reverses: e.target.checked })} /> {t('accounting.entry.reverses')}</label>
        {inventory && !correcting && <label className="flex gap-2 text-sm sm:col-span-2 lg:col-span-4"><input type="checkbox" checked={draft.inventory} onChange={(e) => patch({ inventory: e.target.checked })} /> {t('accounting.entry.inventory')}</label>}
      </section>

      <section className="space-y-4">
        <p className="hidden text-sm text-neutral-600 md:block">{t('accounting.entry.keys')}</p>
        <datalist id={listId} className="hidden">{usable.map((a) => <option key={a.id} value={`${a.number} ${a.label}`} />)}</datalist>
        <div ref={grid} onKeyDown={keys} className="space-y-4">
          {draft.lines.map((line, index) => (
            <LineRow key={line.key} line={line} index={index} listId={listId} setup={setup} departments={departments} account={findAccount(line.account, accounts)}
              documentDate={draft.documentDate} onChange={(values) => setLine(index, values)}
              onRemove={draft.lines.length > 2 ? () => patch({ lines: draft.lines.filter((_, i) => i !== index) }) : undefined} />
          ))}
        </div>
        <div className="flex flex-wrap items-center justify-between gap-3 border-t pt-4">
          <Button onClick={addLine}>{t('accounting.entry.addLine')}</Button>
          <p role="status" className="flex flex-wrap items-center gap-x-4 gap-y-1 tabular-nums">
            <span>{t('accounting.debit')} <strong>{show(totals.debit, setup.decimals)}</strong></span>
            <span>{t('accounting.credit')} <strong>{show(totals.credit, setup.decimals)}</strong></span>
            {totals.gap === 0
              ? totals.debit > 0 && <Badge tone="good">{t('accounting.entry.balanced')}</Badge>
              : <Badge tone="warning">{t(totals.gap > 0 ? 'accounting.entry.missingCredit' : 'accounting.entry.missingDebit', { amount: show(Math.abs(totals.gap), setup.decimals) })}</Badge>}
          </p>
        </div>
      </section>

      {children}
      {missing.length > 0 && (
        <ul role="alert" className="list-disc space-y-1 pl-5 text-sm text-red-800">
          {missing.map((m) => <li key={`${m.line}-${m.code}`}>{t('accounting.entry.problem', { line: m.line, what: t(`accounting.entry.problems.${m.code}`) })}</li>)}
        </ul>
      )}
      <ErrorMessage error={error} />
      <Button type="submit" disabled={pending || totals.gap !== 0 || totals.debit === 0}>{submit}</Button>
    </form>
  )
}

function LineRow({ line, index, listId, setup, departments, account, documentDate, onChange, onRemove }: {
  line: DraftLine; index: number; listId: string; setup: EntrySetup; departments: Department[]; account?: Account; documentDate: string
  onChange: (values: Partial<DraftLine>) => void; onRemove?: () => void
}) {
  const { t } = useTranslation()
  const { organisationId, establishmentId } = useOrganisation()
  const [asked, setAsked] = useState(false)
  const foreign = asked || !!line.currency
  const [rateError, setRateError] = useState<unknown>(null)
  const several = setup.establishments.length > 1
  const service = needsDepartment(account)

  /** Contre-valeur dans la monnaie des livres, du côté déjà choisi. */
  const convert = (original: string, rate: string): Partial<DraftLine> => {
    const value = read(original) * read(rate)
    if (!(value > 0)) return {}
    const text = (Math.round(value * 10 ** setup.decimals) / 10 ** setup.decimals).toFixed(setup.decimals).replace('.', ',')
    return read(line.credit) > 0 ? { credit: text, debit: '' } : { debit: text, credit: '' }
  }
  async function chooseCurrency(currency: string, day: string) {
    onChange({ currency, rateDate: day })
    setRateError(null)
    if (!currency || !day) return
    try {
      const found = await request<{ rate: string }>(`accounting/entries/rate?${new URLSearchParams({ currency, date: day })}`, { organisationId, establishmentId })
      const rate = String(Number(found.rate))
      onChange({ currency, rateDate: day, rate, ...convert(line.original, rate) })
    } catch (error) {
      setRateError(error)
    }
  }
  const money = (side: 'debit' | 'credit') => (
    <Field data-cell label={t(`accounting.${side}`)} inputMode="decimal" className="text-right tabular-nums" value={line[side]}
      onChange={(e) => onChange({ [side]: e.target.value, ...(e.target.value ? { [side === 'debit' ? 'credit' : 'debit']: '' } : {}) })} />
  )
  return (
    <fieldset data-line={index} className="space-y-3 rounded border border-neutral-200 p-3">
      <legend className="px-1 text-sm font-semibold">{t('accounting.entry.line', { number: index + 1 })}</legend>
      <div className="grid gap-3 md:grid-cols-[minmax(0,3fr)_minmax(0,3fr)_minmax(0,1.5fr)_minmax(0,1.5fr)]">
        <div>
          <Field data-cell label={t('accounting.entry.account')} list={listId} autoComplete="off" value={line.account} placeholder={t('accounting.entry.accountHint')}
            onChange={(e) => onChange({ account: e.target.value, party: '', partyId: '' })} />
          <p className={cn('mt-1 text-xs', line.account && !account ? 'text-red-700' : 'text-neutral-600')}>
            {line.account ? (account ? `${account.number} ${account.label}` : t('accounting.entry.unknownAccount')) : ''}
          </p>
        </div>
        <Field data-cell label={t('accounting.entry.lineLabel')} value={line.label} maxLength={200} placeholder={t('accounting.entry.lineLabelHint')} onChange={(e) => onChange({ label: e.target.value })} />
        {money('debit')}
        {money('credit')}
      </div>
      {(account?.is_control || service || several) && (
        <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
          {account?.is_control && <PartyField line={line} account={account} onChange={onChange} />}
          {account?.is_control && <Field data-cell type="date" label={t('accounting.entry.due')} value={line.due} onChange={(e) => onChange({ due: e.target.value })} />}
          {service && (
            <Select data-cell label={t('accounting.entry.department')} value={line.department} onChange={(e) => onChange({ department: e.target.value })}>
              <option value="">{t('accounting.choose')}</option>
              {departments.filter((d) => d.status === 'actif' || d.id === line.department).map((d) => <option key={d.id} value={d.id}>{d.label}</option>)}
            </Select>
          )}
          {several && (
            <Select data-cell label={t('accounting.entry.place')} value={line.place} onChange={(e) => onChange({ place: e.target.value })}>
              {setup.establishments.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
            </Select>
          )}
        </div>
      )}
      {foreign && (
        <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
          <Select label={t('accounting.entry.currency')} value={line.currency} onChange={(e) => chooseCurrency(e.target.value, line.rateDate || documentDate)}>
            <option value="">{t('accounting.choose')}</option>
            {setup.currencies.filter((c) => c !== setup.currency).map((c) => <option key={c} value={c}>{c}</option>)}
          </Select>
          <Field label={t('accounting.entry.original')} inputMode="decimal" value={line.original} onChange={(e) => onChange({ original: e.target.value, ...convert(e.target.value, line.rate) })} />
          <Field label={t('accounting.entry.rate', { currency: setup.currency })} inputMode="decimal" value={line.rate} onChange={(e) => onChange({ rate: e.target.value, ...convert(line.original, e.target.value) })} />
          <Field type="date" label={t('accounting.entry.rateDate')} value={line.rateDate} onChange={(e) => chooseCurrency(line.currency, e.target.value)} />
        </div>
      )}
      <ErrorMessage error={rateError} />
      <div className="flex flex-wrap gap-x-4 gap-y-1 text-sm">
        {setup.currencies.length > 1 && (
          <button type="button" className="text-brand-700 underline" onClick={() => { if (foreign) onChange({ currency: '', original: '', rate: '', rateDate: '' }); setAsked(!foreign) }}>
            {t(foreign ? 'accounting.entry.noForeign' : 'accounting.entry.foreign')}
          </button>
        )}
        {onRemove && <button type="button" className="text-brand-700 underline" aria-label={t('accounting.entry.removeLine', { number: index + 1 })} onClick={onRemove}>{t('accounting.entry.remove')}</button>}
      </div>
    </fieldset>
  )
}

/** Tiers du compte collectif : la liste suit ce qu'on tape. */
export function PartyField({ line, account, onChange }: { line: Pick<DraftLine, 'party' | 'partyId'>; account: Account; onChange: (values: Pick<DraftLine, 'party' | 'partyId'>) => void }) {
  const { t } = useTranslation()
  const listId = useId()
  const params = new URLSearchParams({ account: account.id, status: 'actif', page: '1', page_size: '100' })
  if (line.party && !line.partyId) params.set('search', line.party)
  const parties = useHereQuery<PartyPage>(`accounting/third-parties?${params}`)
  const rows = parties.data?.results ?? []
  const nobody = parties.isSuccess && rows.length === 0
  return (
    <div>
      <Field data-cell label={t('accounting.entry.party')} list={listId} autoComplete="off" value={line.party} onChange={(e) => {
        const text = e.target.value
        const wanted = text.trim().toLowerCase()
        const same = rows.filter((p) => p.name.toLowerCase() === wanted)
        const found = rows.find((p) => p.code.toLowerCase() === wanted || `${p.code} ${p.name}`.toLowerCase() === wanted) ?? (same.length === 1 ? same[0] : undefined)
        onChange({ party: text, partyId: found?.id ?? '' })
      }} />
      <datalist id={listId} className="hidden">{rows.map((p) => <option key={p.id} value={`${p.code} ${p.name}`} />)}</datalist>
      {!line.partyId && nobody && <p className="mt-1 text-xs text-red-700">{t('accounting.entry.noParty')}</p>}
    </div>
  )
}
