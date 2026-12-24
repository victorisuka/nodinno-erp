import type { Creditor, Payable, PaymentOrder } from './model'

/** Une ligne à régler. Une avance n'a pas de pièce : on choisit son fournisseur. */
export type OrderLine = { key: number; kind: string; objectId: string | null; party: string; creditor: Pick<Creditor, 'third_party_id' | 'supplier_id'> | null; number: string; amount: string; withheld: string }
export type OrderBody = Record<string, unknown>
let last = 0
const typed = (value: string) => String(Number(value)).replace('.', ',')
export const fromPayable = (row: Payable): OrderLine => ({ key: ++last, kind: row.kind, objectId: row.object_id, party: row.name, creditor: null, number: row.number, amount: typed(row.amount), withheld: '' })
export const fromOrder = (order: PaymentOrder): OrderLine[] => order.lines.map((l) => ({
  key: ++last, kind: l.kind, objectId: l.object_id, party: l.third_party, creditor: { third_party_id: l.third_party_id, supplier_id: null }, number: l.number, amount: typed(l.amount), withheld: Number(l.withheld) ? typed(l.withheld) : '',
}))
export const advance = (): OrderLine => ({ key: ++last, kind: 'avance', objectId: null, party: '', creditor: null, number: '', amount: '', withheld: '' })
