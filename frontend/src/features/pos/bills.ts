import { useMutation } from '@tanstack/react-query'
import type { components } from '@/api/schema'
import { useOrganisation } from '@/features/admin/api'
import { openPdf } from '@/features/socle/billing'
import type { Line, Order } from './orders'

export type Part = Order['bills'][number]
export type Bill = Required<components['schemas']['Bill']>
export type BillRow = Required<components['schemas']['BillRow']>
export type Collection = components['schemas']['Collection']
export type Method = Collection['methods'][number]
export type Customer = components['schemas']['PosCustomer']

/** Note ou ticket, ouvert dans un onglet : l'imprimante du terminal fait le reste. */
export function usePrint() {
  const { organisationId, establishmentId } = useOrganisation()
  return useMutation({
    mutationFn: ({ id, document }: { id: string; document: 'note' | 'ticket' }) => openPdf(`pos/bills/${id}/${document}`, { organisationId, establishmentId }, {}),
  })
}

/** Quantité lisible : 2, 0,5 ou 0,33. */
export const quantity = (value: string | number) => Number(value).toLocaleString('fr-FR', { maximumFractionDigits: 2 })

/** Unités d'une ligne que personne d'autre ne prend en charge. */
export const payable = (line: Line) => line.quantity - line.cancelled_quantity - line.inclusions.reduce((sum, row) => sum + row.quantity, 0)

/** Ce qui reste de chaque ligne, une fois retiré ce qui est réglé et ce qu'un séjour comprend ou qui est offert. */
export function unpaid(order: Order) {
  const settled = new Map<string, number>()
  for (const part of order.bills) {
    if (part.status !== 'reglee') continue
    for (const row of part.lines) settled.set(row.line_id, (settled.get(row.line_id) ?? 0) + Number(row.quantity))
  }
  return order.lines
    .map((line) => ({ line, left: payable(line) - (line.discount?.kind === 'offert' ? line.discount.quantity : 0) - (settled.get(line.id) ?? 0) }))
    .filter((row) => row.left > 0.00005)
}

const round = (value: number, decimals: number) => Math.round((value + Number.EPSILON) * 10 ** decimals) / 10 ** decimals

/** Reste à payer dans la devise de l'addition, après ces paiements. */
export function restAfter(total: string, paid: { method: Method; amount: string }[]) {
  return paid.reduce((left, row) => left - round(Number(row.amount) * Number(row.method.rate), 2), Number(total))
}

/** Le même reste dans la devise d'un moyen ; le serveur refait le calcul exact. */
export const inMethod = (rest: number, method: Pick<Method, 'rate' | 'decimals'>) => round(rest / Number(method.rate), method.decimals).toFixed(method.decimals)
