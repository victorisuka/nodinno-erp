import { useSearchParams } from 'react-router'
import type { components } from '@/api/schema'
import type { Tone } from '@/components/ui'
import { useHereQuery } from '@/features/admin/api'

type Schemas = components['schemas']
export type Situation = Schemas['LedgerSituation']
export type Check = Schemas['LedgerCheck']
export type Account = Schemas['LedgerAccount']
export type ImportRow = Schemas['AccountImportRow']
export type Journal = Schemas['Journal']
export type Year = Schemas['FiscalYear']
export type Period = Schemas['AccountingPeriod']

export const ACCOUNT_TONES: Record<string, Tone> = { actif: 'good', ferme: 'warning', archive: 'neutral' }
export const PERIOD_TONES: Record<string, Tone> = { a_venir: 'neutral', ouverte: 'info', fermee: 'good', cloturee: 'good' }
export const IMPORT_TONES: Record<string, Tone> = { a_creer: 'good', a_modifier: 'info', inchange: 'neutral', different: 'warning', ignore: 'neutral', erreur: 'critical' }
export const JOURNAL_TYPES = ['banque', 'caisse', 'monnaie_electronique', 'ventes', 'achats', 'stocks', 'paie', 'immobilisations', 'operations_diverses'] as const
export const TREASURY: readonly string[] = ['banque', 'caisse', 'monnaie_electronique']
export const CLASSES = ['1', '2', '3', '4', '5', '6', '7', '8'] as const

export const useSituation = () => useHereQuery<Situation>('accounting/ledger')
export const useAccounts = (enabled = true) => useHereQuery<Account[]>('accounting/accounts', enabled)
export const useYears = (enabled = true) => useHereQuery<Year[]>('accounting/fiscal-years', enabled)

/** Compte qui peut recevoir une écriture : actif et sans sous-compte (RG-PLC-03). */
export const postable = (row: Account) => row.status === 'actif' && !row.subdivided

// Écritures (lot C-L2).
export type Entry = Schemas['Entry']
export type EntryPage = Schemas['EntryPage']
export type EntrySetup = Schemas['EntrySetup']
export type EntryBatchRow = Schemas['EntryBatchRow']
export type Department = Schemas['AccountingDepartment']
export type Party = Schemas['ThirdParty']
export type PartyPage = Schemas['ThirdPartyPage']
export type TrialBalance = Schemas['TrialBalance']
export type LedgerPage = Schemas['LedgerPage']

export const ENTRY_STATUSES = ['brouillard', 'a_approuver', 'validee', 'corrigee'] as const
export const ENTRY_TONES: Record<string, Tone> = { brouillard: 'neutral', a_approuver: 'warning', validee: 'good', corrigee: 'info' }
export const PARTY_KINDS = ['client', 'fournisseur', 'salarie', 'etat', 'autre'] as const

export const useEntrySetup = (enabled = true) => useHereQuery<EntrySetup>('accounting/entries/setup', enabled)
export const useJournals = () => useHereQuery<Journal[]>('accounting/journals')
export const useDepartments = () => useHereQuery<Department[]>('accounting/departments')

export const isDraft = (entry: { status: string }) => entry.status === 'brouillard' || entry.status === 'a_approuver'

/** Montant dans la monnaie des livres ; un zéro reste vide dans un tableau comptable. */
export const figure = (value: string, decimals = 2) => {
  const number = Number(value)
  return number === 0 ? '' : number.toLocaleString('fr-FR', { minimumFractionDigits: decimals, maximumFractionDigits: decimals })
}
export const decimalsOf = (value: string) => (value.split('.')[1] ?? '').length

// Pièces reçues et règles d'imputation (lot C-L3).
export type SourceDocument = Schemas['SourceDocument']
export type SourceDocumentPage = Schemas['SourceDocumentPage']
export type DocumentSummary = Schemas['DocumentSummary']
export type ReplayReport = Schemas['ReplayReport']
export type PostingRule = Schemas['PostingRule']
export type RuleVersion = Schemas['RuleVersion']
export type RuleSetup = Schemas['RuleSetup']
export type RuleTrial = Schemas['RuleTrial']
export type RuleReport = Schemas['RuleReport']

export const DOCUMENT_STATUSES = ['en_anomalie', 'en_attente', 'comptabilisee', 'ecartee'] as const
export const DOCUMENT_TONES: Record<string, Tone> = { en_anomalie: 'critical', en_attente: 'info', comptabilisee: 'good', ecartee: 'neutral' }
export const RULE_TONES: Record<string, Tone> = { brouillon: 'warning', testee: 'info', publiee: 'good', remplacee: 'neutral' }

// Lettrage, balance âgée et reprise des soldes (lot C-L4).
export type OpenLines = Schemas['OpenLines']
export type Waiting = Schemas['WaitingList']
export type Matching = Schemas['Matching']
export type MatchingPage = Schemas['MatchingPage']
export type MatchingReport = Schemas['MatchingReport']
export type Aging = Schemas['Aging']
export type OpeningSituation = Schemas['OpeningSituation']
export type OpeningReport = Schemas['OpeningReport']

export const isDraftRule = (version: { status: string }) => version.status === 'brouillon' || version.status === 'testee'

// Natures d'articles, factures de frais et règlements (lot C-L5).
export type FamilyNature = Schemas['FamilyNature']
export type Creditor = Schemas['Creditor']
export type Expense = Schemas['Expense']
export type ExpensePage = Schemas['ExpensePage']
export type ExpenseSetup = Schemas['ExpenseSetup']
export type Payable = Schemas['Payable']
export type PayableList = Schemas['PayableList']
export type PaymentOrder = Schemas['PaymentOrder']
export type PaymentOrderPage = Schemas['PaymentOrderPage']

export const STOCK_NATURES = ['marchandises', 'matieres', 'fournitures'] as const
export const EXPENSE_TONES: Record<string, Tone> = { brouillon: 'neutral', a_approuver: 'warning', a_payer: 'info', payee: 'good', annulee: 'neutral' }
export const ORDER_TONES: Record<string, Tone> = { brouillon: 'neutral', a_approuver: 'warning', approuve: 'info', execute: 'info', confirme: 'good', annule: 'neutral' }
/** Un avoir ou une avance déjà versée diminue ce qui sort. */
export const isTaken = (kind: string) => kind === 'avoir' || kind === 'deduction'

// États financiers et clôture informatique (lot C-L6).
export type Statements = Schemas['Statements']
export type StatementRow = Schemas['StatementRow']
export type StatementTable = Schemas['StatementTable']
export type StatementTables = Schemas['StatementTables']
export type TableImport = Schemas['TableImport']
export type BookSeal = Schemas['BookSeal']
export type Seals = Schemas['Seals']

/** Période et établissement, gardés dans l'adresse ; du 1er janvier à aujourd'hui par défaut. */
export function useRange(today: string) {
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
export type Range = ReturnType<typeof useRange>

// Banque et taxes (lot C-L7).
export type Treasury = Schemas['Treasury']
export type TreasuryAccount = Schemas['TreasuryAccount']
export type StatementRead = Schemas['StatementRead']
export type BankStatementRow = Schemas['TreasuryStatementRow']
export type BankStatement = Schemas['TreasuryStatement']
export type BankLine = Schemas['TreasuryLine']
export type BankBookLine = Schemas['BankBookLine']
export type Pointing = Schemas['Pointing']
export type ClearingLine = Schemas['ClearingLine']
export type TaxReturn = Schemas['TaxReturn']
export type TaxReturnList = Schemas['TaxReturnList']
export type TaxAmount = Schemas['TaxAmount']
export type TaxLinePage = Schemas['TaxLinePage']

export const BANK_FIELDS = ['date', 'amount', 'debit', 'credit', 'fee', 'balance', 'reference', 'label'] as const
export const BANK_TONES: Record<string, Tone> = { a_rapprocher: 'warning', arrete: 'good' }
export const RETURN_TONES: Record<string, Tone> = { preparee: 'warning', arretee: 'good' }
export const CONFIDENCE_TONES: Record<string, Tone> = { forte: 'good', moyenne: 'info', faible: 'neutral' }
export const TAX_BLOCKS = ['facturee', 'recuperable', 'autre'] as const
/** Journaux qui ont un relevé ; une caisse se compte, elle ne se rapproche pas. */
export const hasStatement = (account: { type: string }) => account.type !== 'caisse'

// Analytique, résultat de l'hôtel et exports (lot C-L8).
export type HotelResult = Schemas['HotelResult']
export type ResultService = Schemas['ResultService']
export type ResultLine = Schemas['ResultLine']
export type AllocationKey = Schemas['AllocationKey']
export type CostAllocation = Schemas['CostAllocation']
export type AllocationMonth = Schemas['AllocationMonth']
export type AnalyticEntry = Schemas['AnalyticEntry']
export type AnalyticEntryPage = Schemas['AnalyticEntryPage']
export type ExportPage = Schemas['ExportPage']
export type ExportTemplate = Schemas['ExportTemplate']
export type ExportTemplates = Schemas['ExportTemplates']
export type ExportTemplateInput = Schemas['ExportTemplateInput']

export const SECTIONS = ['exploite', 'non_reparti', 'apres_rbe'] as const
export const KEY_BASES = ['pourcentage', 'surface', 'effectif', 'chambres_occupees', 'chiffre_affaires'] as const
/** Une clé calculée prend ses poids dans l'activité du mois ; les autres se saisissent. */
export const isComputed = (basis: string) => basis === 'chambres_occupees' || basis === 'chiffre_affaires'
export const ALLOCATION_TONES: Record<string, Tone> = { a_jour: 'good', a_refaire: 'warning', a_faire: 'info' }
export const EXPORT_KINDS = ['journal', 'grand-livre', 'balance', 'balance-auxiliaire', 'balance-agee-clients', 'balance-agee-fournisseurs', 'resultat-hotel', 'ecritures', 'a-nouveaux', 'immobilisations', 'dossier-revision'] as const

// Inventaire, clôture annuelle, flux et notes annexes (lot C-L9).
export type YearClosing = Schemas['YearClosing']
export type InventoryWork = Schemas['InventoryWork']
export type WorkProposal = Schemas['WorkProposal']
export type YearOpening = Schemas['YearOpening']
export type Annexes = Schemas['YearAnnexes']
export type YearNote = Schemas['YearNote']

// Immobilisations, budgets, prévision et consolidation (lot C-L10).
export type AssetFamily = Schemas['AssetFamily']
export type Asset = Schemas['Asset']
export type AssetPage = Schemas['AssetPage']
export type AssetComponent = Schemas['AssetComponent']
export type AssetControl = Schemas['AssetControl']
export type AssetSetup = Schemas['AssetSetup']
export type AssetCount = Schemas['AssetCount']
export type AssetCountRow = Schemas['AssetCountRow']
export type CountedAsset = Schemas['CountedAsset']
export type AssetImportRow = Schemas['AssetImportRow']
export type DepreciationMonth = Schemas['DepreciationMonth']
export type ExitPreview = Schemas['ExitPreview']
export type Budget = Schemas['Budget']
export type BudgetList = Schemas['BudgetList']
export type BudgetRow = Schemas['BudgetRow']
export type Followup = Schemas['Followup']
export type FollowupRow = Schemas['FollowupRow']
export type ExpenseBudget = Schemas['ExpenseBudget']
export type Forecast = Schemas['Forecast']
export type CashTable = Schemas['CashTable']
export type CashSchedule = Schemas['CashSchedule']
export type Consolidation = Schemas['Consolidation']
export type ConsolidationList = Schemas['ConsolidationList']
export type ConsolidationRow = Schemas['ConsolidationRow']
export type ConsolidatedLine = Schemas['ConsolidatedLine']

export const ASSET_STATUSES = ['en_cours', 'en_service', 'sortie'] as const
export const ASSET_TONES: Record<string, Tone> = { en_cours: 'warning', en_service: 'good', sortie: 'neutral' }
export const SIGHTINGS = ['bon', 'abime', 'absent'] as const
export const SIGHTING_TONES: Record<string, Tone> = { bon: 'good', abime: 'warning', absent: 'critical' }
export const BUDGET_TONES: Record<string, Tone> = { brouillon: 'warning', approuve: 'good', remplace: 'neutral' }
export const SCHEDULE_KINDS = ['paie', 'taxe', 'loyer', 'emprunt', 'autre'] as const
export const FREQUENCIES = ['une_fois', 'semaine', 'mois', 'trimestre', 'annee'] as const

/** « 03/2026 » à partir du premier jour du mois. */
export const monthName = (day: string) => `${day.slice(5, 7)}/${day.slice(0, 4)}`
