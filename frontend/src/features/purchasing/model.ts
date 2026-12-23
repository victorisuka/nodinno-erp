import type { components } from '@/api/schema'
import type { Tone } from '@/components/ui'
import { useHereQuery } from '@/features/admin/api'

type Schemas = components['schemas']
export type SupplierRow = Schemas['SupplierRow']
export type SupplierPage = Schemas['SupplierPage']
export type Supplier = Schemas['Supplier']
export type Contact = Schemas['SupplierContact']
export type Address = Schemas['SupplierAddress']
export type SupplierDocument = Schemas['SupplierDocument']
export type BankAccount = Schemas['BankAccount']
export type BankDetails = Schemas['BankDetails']
export type ImportRow = Schemas['SupplierImportRow']
export type Line = Schemas['SupplierItem']
export type Price = Schemas['SupplierPrice']
export type Setup = Schemas['PurchasingSetup']
export type Category = Schemas['SupplierCategory']
export type Term = Schemas['PaymentTerm']

export const STATUS_TONES: Record<string, Tone> = { actif: 'good', bloque: 'critical' }

export const useSetup = () => useHereQuery<Setup>('purchasing/setup')
/** Liste de choix : les entrées actives, et celle que la fiche porte déjà. */
export const choices = <T extends { id: string; status?: string }>(rows: T[] | undefined, current?: string | null) =>
  (rows ?? []).filter((row) => row.status === 'actif' || row.id === current)

/** Un prix garde ses décimales utiles, deux au moins : « 0,125 », « 12,00 ». */
export const figure = (value: string) => Number(value).toLocaleString('fr-FR', { minimumFractionDigits: 2, maximumFractionDigits: 6 })
/** Quantité facultative d'un formulaire : vide veut dire « aucune ». */
export const optional = (value: string | undefined) => (value?.trim() ? value.trim().replace(',', '.') : null)
export const days = (value: string | undefined) => (value?.trim() ? Number(value) : null)
