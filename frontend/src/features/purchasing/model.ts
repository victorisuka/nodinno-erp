import { useState } from 'react'
import type { components } from '@/api/schema'
import type { Tone } from '@/components/ui'
import { useNavigate } from 'react-router'
import { useHereQuery, useOrgMutation } from '@/features/admin/api'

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

// Commandes.
export type Order = Schemas['PurchaseOrder']
export type OrderPage = Schemas['OrderPage']
export type OrderVersion = Schemas['OrderVersion']
export type OrderLine = Schemas['OrderLine']
export type OrderFee = Schemas['OrderFee']
export type OrderSetup = Schemas['OrderSetup']
export type PurchaseTax = Schemas['PurchaseTax']

export const ORDER_STATUSES = ['brouillon', 'en_approbation', 'approuvee', 'envoyee', 'soldee', 'annulee'] as const
export const ORDER_TONES: Record<string, Tone> = { en_approbation: 'warning', approuvee: 'good', envoyee: 'info', annulee: 'critical', en_vigueur: 'good' }
export const FEES = ['transport', 'manutention', 'douane', 'autre'] as const
export const CHANNELS = ['email', 'telephone', 'messagerie', 'main_propre'] as const

export const useOrderSetup = (enabled = true) => useHereQuery<OrderSetup>('purchasing/orders/setup', enabled)

// Demandes des services.
export type PurchaseRequest = Schemas['PurchaseRequest']
export type RequestLine = Schemas['RequestLine']
export type RequestPage = Schemas['RequestPage']
export type RequestSetup = Schemas['RequestSetup']
export type RequestItem = Schemas['RequestItem']
export type ToOrderLine = Schemas['RequestToOrder']
export type PlannedOrder = Schemas['PlannedOrder']
export type MadeOrder = Schemas['MadeOrder']

export const REQUEST_STATUSES = ['brouillon', 'soumise', 'validee', 'en_commande', 'satisfaite', 'refusee', 'annulee'] as const
export const REQUEST_TONES: Record<string, Tone> = { soumise: 'warning', validee: 'good', en_commande: 'info', satisfaite: 'good', refusee: 'critical', annulee: 'critical' }
export const useRequestSetup = (enabled = true) => useHereQuery<RequestSetup>('purchasing/requests/setup', enabled)

// Réceptions.
export type Receipt = Schemas['PurchaseReceipt']
export type ReceiptList = Schemas['ReceiptPage']
export type ReceivableLine = Schemas['ReceivableLine']
export type Deliveries = Schemas['ExpectedDeliveryPage']

// Suivi et rapports.
export type Board = Schemas['PurchaseBoard']
export type ExpectedOrder = Schemas['ExpectedOrder']
export type Report = Schemas['PurchaseReport']
export type PriceHistory = Schemas['PriceHistory']
/** Taux déjà en pour cent : « 12,5 % ». */
export const percent = (value: string | null) => (value === null ? '' : `${Number(value).toLocaleString('fr-FR')} %`)

export const RECEIPT_STATUSES = ['en_controle', 'validee', 'contrepassee'] as const
export const RECEIPT_TONES: Record<string, Tone> = { en_controle: 'info', validee: 'good', contrepassee: 'critical' }
export const PROGRESS_TONES: Record<string, Tone> = { partielle: 'warning', complete: 'good' }
export const REFUSALS = ['casse', 'perime', 'temperature', 'qualite', 'erreur_article', 'surplus'] as const

/** Ouvre le contrôle d'une livraison. Une commande garde son numéro d'envoi d'un essai à l'autre : une seule fiche. */
export function useReceive() {
  const navigate = useNavigate()
  const [operations] = useState(() => new Map<string, string>())
  return useOrgMutation<Receipt, string>(
    (order_id) => {
      const operation_id = operations.get(order_id) ?? crypto.randomUUID()
      operations.set(order_id, operation_id)
      return { path: 'purchasing/receipts', here: true, body: { order_id, operation_id } }
    },
    (made) => navigate(`/receptions/${made.id}`),
  )
}

// Factures fournisseurs.
export type Invoice = Schemas['SupplierInvoice']
export type InvoiceLine = Schemas['SupplierInvoiceLine']
export type InvoicePage = Schemas['SupplierInvoicePage']
export type InvoiceSetup = Schemas['InvoiceSetup']
export type Billable = Schemas['Billable']

export const INVOICE_STATUSES = ['saisie', 'en_ecart', 'bonne_a_payer', 'payee', 'rejetee'] as const
export const INVOICE_TONES: Record<string, Tone> = { saisie: 'info', en_ecart: 'warning', bonne_a_payer: 'good', payee: 'good', rejetee: 'critical' }
export const PAYMENT_METHODS = ['especes', 'virement', 'mobile_money', 'cheque', 'autre'] as const
export const useInvoiceSetup = (enabled = true) => useHereQuery<InvoiceSetup>('purchasing/invoices/setup', enabled)

// Retours et avoirs.
export type ReturnPage = Schemas['SupplierReturnPage']
export type SupplierReturn = Schemas['SupplierReturn']
export type ExpectedCredit = Schemas['ExpectedCredit']
export type CreditNotePage = Schemas['SupplierCreditNotePage']
export type CreditNote = Schemas['SupplierCreditNote']

export const RETURN_STATUSES = ['brouillon', 'valide', 'contrepasse'] as const
export const RETURN_TONES: Record<string, Tone> = { brouillon: 'info', valide: 'good', contrepasse: 'critical' }
export const OUTCOMES = ['avoir', 'remplacement'] as const
export const NOTE_TONES: Record<string, Tone> = { saisi: 'warning', controle: 'good' }
/** Saisie d'un avoir, sur sa facture et pour ce qu'on attend. */
export const creditPath = (row: { invoice_id: string; kind?: string; return_id?: string | null }) =>
  `/retours-fournisseurs/avoirs/nouveau?${new URLSearchParams({ invoice: row.invoice_id, ...(row.kind && { kind: row.kind }), ...(row.return_id && { return: row.return_id }) })}`
