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
