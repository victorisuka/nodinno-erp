import { plain as search } from '@/features/shell/nav'
import { postable, type Account, type Entry, type EntrySetup, type Journal } from './model'

/** Une ligne telle qu'on la tape : tout est texte, rien n'est perdu si elle est incomplète. */
export type DraftLine = {
  key: string
  account: string
  party: string
  partyId: string
  place: string
  department: string
  label: string
  debit: string
  credit: string
  currency: string
  original: string
  rate: string
  rateDate: string
  due: string
}
export type Draft = {
  journal: string
  entryDate: string
  documentDate: string
  documentNumber: string
  label: string
  reverses: boolean
  inventory: boolean
  lines: DraftLine[]
}

let count = 0
export const newLine = (place: string, values: Partial<DraftLine> = {}): DraftLine => ({
  account: '', party: '', partyId: '', place, department: '', label: '', debit: '', credit: '', currency: '', original: '', rate: '', rateDate: '', due: '', ...values, key: `${Date.now()}-${(count += 1)}`,
})

export const emptyDraft = (setup: EntrySetup, journals: Journal[]): Draft => {
  const place = setup.establishments[0]?.id ?? ''
  return {
    journal: journals.find((j) => j.type === 'operations_diverses')?.id ?? journals[0]?.id ?? '',
    entryDate: setup.today, documentDate: setup.today, documentNumber: '', label: '', reverses: false, inventory: false,
    lines: [newLine(place), newLine(place)],
  }
}

/** 100.0000 → 100 ; les zéros inutiles gênent la saisie. */
const short = (value: string | null | undefined) => (value ? String(Number(value)).replace('.', ',') : '')
const filled = (value: string) => (Number(value) === 0 ? '' : value.replace('.', ','))

export const fromEntry = (entry: Entry): Draft => ({
  journal: entry.journal_id,
  entryDate: entry.entry_date,
  documentDate: entry.document_date,
  documentNumber: entry.document_number,
  label: entry.label,
  reverses: !!entry.reverses_on,
  inventory: entry.inventory,
  lines: entry.lines.map((l) => newLine(l.establishment_id, {
    account: `${l.account_number} ${l.account_label}`, party: l.third_party, partyId: l.third_party_id ?? '', department: l.department_id ?? '', label: l.label,
    debit: filled(l.debit), credit: filled(l.credit), currency: l.currency, original: short(l.original_amount), rate: short(l.rate), rateDate: l.rate_date ?? '', due: l.due_on ?? '',
  })),
})

/** « 1 250,50 » → 1250.5 ; NaN si ce n'est pas un nombre. */
export const read = (text: string) => (text.trim() ? Number(text.replace(/[\s\u202f\u00a0]/g, '').replace(',', '.')) : 0)
const units = (text: string, decimals: number) => Math.round((read(text) || 0) * 10 ** decimals)

/** Écart débit moins crédit, compté en unités entières pour ne pas dériver. */
export function gap(lines: DraftLine[], decimals: number) {
  const debit = lines.reduce((sum, l) => sum + units(l.debit, decimals), 0)
  const credit = lines.reduce((sum, l) => sum + units(l.credit, decimals), 0)
  return { debit: debit / 10 ** decimals, credit: credit / 10 ** decimals, gap: (debit - credit) / 10 ** decimals }
}

/** Compte tapé : son numéro, seul ou suivi de l'intitulé ; sinon un intitulé exact ou unique. */
export function findAccount(text: string, accounts: Account[]) {
  const wanted = search(text.trim())
  if (!wanted) return undefined
  const number = wanted.split(' ')[0]
  if (/^\d+$/.test(number)) return accounts.find((a) => a.number === number)
  const named = accounts.filter((a) => postable(a) && search(a.label).includes(wanted))
  return named.find((a) => search(a.label) === wanted) ?? (named.length === 1 ? named[0] : undefined)
}

export const needsDepartment = (account?: Account) => account !== undefined && '67'.includes(account.number[0])
const untouched = (l: DraftLine) => !l.account && !l.debit && !l.credit && !l.party && !l.original

/** Ce qui manque avant d'envoyer : une clé de traduction par ligne, dans l'ordre des lignes. */
export function problems(draft: Draft, accounts: Account[]) {
  const found: { line: number; code: string }[] = []
  draft.lines.forEach((l, index) => {
    if (untouched(l)) return
    const account = findAccount(l.account, accounts)
    const add = (code: string) => found.push({ line: index + 1, code })
    if (!account) return add('account')
    if (!postable(account)) return add('postable')
    if (account.is_control && !l.partyId) add('party')
    if (needsDepartment(account) && !l.department) add('department')
    const debit = read(l.debit)
    const credit = read(l.credit)
    if (!(debit >= 0) || !(credit >= 0) || (debit === 0) === (credit === 0)) add('amount')
    if (l.currency && (!(read(l.original) > 0) || !(read(l.rate) > 0) || !l.rateDate)) add('currency')
  })
  return found
}

export function toBody(draft: Draft, accounts: Account[], currency: string) {
  return {
    journal_id: draft.journal,
    document_date: draft.documentDate,
    document_number: draft.documentNumber,
    label: draft.label,
    reverses: draft.reverses,
    lines: draft.lines.filter((l) => !untouched(l)).map((l) => {
      const account = findAccount(l.account, accounts)!
      const foreign = l.currency && l.currency !== currency
      return {
        account_id: account.id,
        third_party_id: account.is_control ? l.partyId : null,
        establishment_id: l.place,
        department_id: l.department || null,
        label: l.label,
        debit: read(l.debit) ? String(read(l.debit)) : null,
        credit: read(l.credit) ? String(read(l.credit)) : null,
        due_on: (account.is_control && l.due) || null,
        ...(foreign ? { currency: l.currency, original_amount: String(read(l.original)), rate: String(read(l.rate)), rate_date: l.rateDate } : {}),
      }
    }),
  }
}

// Saisie gardée sur ce poste : une écriture incomplète ne s'enregistre pas au serveur.

export function restore(key: string): Draft | null {
  try {
    const found = JSON.parse(localStorage.getItem(key) ?? 'null') as Draft | null
    return Array.isArray(found?.lines) ? found : null
  } catch {
    return null
  }
}
export function keep(key: string, draft: Draft | null) {
  try {
    if (draft) localStorage.setItem(key, JSON.stringify(draft))
    else localStorage.removeItem(key)
  } catch {
    // Stockage refusé par le navigateur : la saisie reste à l'écran.
  }
}

/** « 2411 Matériel », comme on le choisit dans une liste. */
export const accountText = (row?: { number: string; label: string } | null) => (row ? `${row.number} ${row.label}` : '')
/** Comptes ouverts à la saisie qui commencent par l'un de ces numéros. */
export const usable = (accounts: Account[], prefixes: readonly string[]) => accounts.filter((a) => postable(a) && prefixes.some((p) => a.number.startsWith(p)))
export const TANGIBLE = ['20', '21', '22', '23', '24'] as const
export const DEPRECIATED = ['28'] as const
export const CHARGES = ['68', '85'] as const
