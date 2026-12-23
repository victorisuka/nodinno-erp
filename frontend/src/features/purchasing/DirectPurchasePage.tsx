import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useNavigate } from 'react-router'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { ApiError } from '@/api/client'
import { Button, CardTitle, ErrorMessage, Field } from '@/components/ui'
import { useHereQuery, useOrganisation } from '@/features/admin/api'
import { AdminPage, Select } from '@/features/admin/shared'
import { NUMBER, quantity, useStock } from '@/features/inventory/model'
import { amount, upload } from '@/features/socle/billing'
import { FEES, choices, optional, useOrderSetup, useSetup, type Line, type Order, type SupplierPage } from './model'

type Row = {
  id: string; stock_item_id: string | null; label: string; department_id: string; unit: string; by_stock_unit: boolean
  quantity: string; unit_price: string; tax_id: string; lot: string; expires_on: string; temperature: string
}
type FeeRow = { id: string; kind: string; amount: string }
let count = 0
const blank = (values: Partial<Row>): Row => ({
  id: `n${count++}`, stock_item_id: null, label: '', department_id: '', unit: '', by_stock_unit: false, quantity: '1', unit_price: '', tax_id: '', lot: '', expires_on: '', temperature: '', ...values,
})

/** E141 : achat au marché, déjà payé et emporté (Achats, 5.6). */
export function DirectPurchasePage() {
  const { t } = useTranslation()
  const { establishmentId } = useOrganisation()
  const setup = useSetup()
  const options = useOrderSetup()
  const stock = useStock()
  const body = !establishmentId
    ? <p>{t('context.chooseEstablishment')}</p>
    : options.data && !options.data.direct_limit
      ? <p>{t('purchasing.direct.closed')}</p>
      : setup.data && options.data && stock.data && <Editor currencies={setup.data.currencies} options={options.data} items={stock.data.items} />
  return (
    <AdminPage title={t('purchasing.direct.title')} back="/commandes-achat" loading={!!establishmentId && (setup.isPending || options.isPending || stock.isPending)} error={setup.error ?? options.error ?? stock.error}>
      {body}
    </AdminPage>
  )
}

type Options = NonNullable<ReturnType<typeof useOrderSetup>['data']>
type Items = NonNullable<ReturnType<typeof useStock>['data']>['items']

function Editor({ currencies, options, items }: { currencies: string[]; options: Options; items: Items }) {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  const { organisationId, establishmentId } = useOrganisation()
  // Un seul achat, même si l'envoi se répète après une coupure.
  const [operation_id] = useState(() => crypto.randomUUID())
  const [head, setHead] = useState({
    supplier_id: '', currency: options.main_currency, bought_on: '', receipt_number: '', internal_note: '',
    warehouse_id: options.warehouses.find((w) => w.is_default)?.id ?? options.warehouses[0]?.id ?? '',
  })
  const [fromCash, setFromCash] = useState(false)
  const [file, setFile] = useState<File | null>(null)
  const [rows, setRows] = useState<Row[]>([])
  const [fees, setFees] = useState<FeeRow[]>([])
  const [q, setQ] = useState('')
  const suppliers = useHereQuery<SupplierPage>(`purchasing/suppliers?${new URLSearchParams({ page_size: '100', page: '1', q })}`)
  const sold = useHereQuery<Line[]>(`purchasing/supplier-items?supplier=${head.supplier_id}`, !!head.supplier_id)
  const cashable = options.cash_register !== null && options.cash_currencies.includes(head.currency)
  const buy = useMutation({
    mutationFn: (confirm_expiry: boolean) => {
      const form = new FormData()
      form.append('file', file!)
      form.append('content', JSON.stringify({
        ...head, operation_id, confirm_expiry, from_cash: cashable && fromCash, bought_on: head.bought_on || null, warehouse_id: head.warehouse_id || null,
        lines: rows.map((r) => ({
          quantity: optional(r.quantity), unit_price: optional(r.unit_price), tax_id: r.tax_id || null,
          ...(r.stock_item_id
            ? { stock_item_id: r.stock_item_id, by_stock_unit: r.by_stock_unit, lot: r.lot, expires_on: r.expires_on || null, temperature: optional(r.temperature) }
            : { label: r.label, unit: r.unit, department_id: r.department_id || null }),
        })),
        fees: fees.map((f) => ({ kind: f.kind, amount: optional(f.amount) })),
      }))
      return upload<Order>('purchasing/direct-purchases', { organisationId, establishmentId }, form)
    },
    onSuccess: async (made) => {
      await queryClient.invalidateQueries({ queryKey: ['org', organisationId] })
      navigate(`/commandes-achat/${made.id}`)
    },
  })
  const near = buy.error instanceof ApiError && buy.error.code === 'PEREMPTION_PROCHE'
  // La confirmation des dates ne vaut que pour ce qui est à l'écran.
  const touched = () => { if (buy.error) buy.reset() }
  const fill = (values: Partial<typeof head>) => { touched(); setHead({ ...head, ...values }) }
  const change = (id: string, values: Partial<Row>) => { touched(); setRows(rows.map((r) => (r.id === id ? { ...r, ...values } : r))) }
  const changeFee = (id: string, values: Partial<FeeRow>) => { touched(); setFees(fees.map((f) => (f.id === id ? { ...f, ...values } : f))) }
  const units = new Map((sold.data ?? []).map((l) => [l.stock_item_id, l]))
  const number = (value: string) => Number(optional(value) ?? 0) || 0
  const total = rows.reduce((sum, r) => sum + number(r.quantity) * number(r.unit_price) * (1 + Number(options.taxes.find((x) => x.id === r.tax_id)?.rate ?? 0) / 100), 0)
    + fees.reduce((sum, f) => sum + number(f.amount), 0)
  const sellers = suppliers.data?.results.filter((s) => s.status === 'actif' || s.id === head.supplier_id) ?? []
  return (
    <form className="space-y-6" onSubmit={(e) => { e.preventDefault(); buy.mutate(false) }}>
      <section className="space-y-4">
        <p>{t('purchasing.direct.help', { limit: amount(options.direct_limit, options.main_currency) })}</p>
        <ErrorMessage error={suppliers.error ?? sold.error} />
        {(q || suppliers.data?.next) && <Field type="search" label={t('purchasing.search')} value={q} onChange={(e) => setQ(e.target.value)} />}
        <div className="form-grid">
          <Select label={t('purchasing.supplier')} value={head.supplier_id} required onChange={(e) => fill({ supplier_id: e.target.value })}>
            <option value="">{t('purchasing.choose')}</option>
            {sellers.map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}
          </Select>
          <Field type="date" label={t('purchasing.direct.boughtOn')} value={head.bought_on} onChange={(e) => fill({ bought_on: e.target.value })} />
          <Select label={t('purchasing.direct.currency')} value={head.currency} onChange={(e) => fill({ currency: e.target.value })}>
            {currencies.map((c) => <option key={c} value={c}>{c}</option>)}
          </Select>
          {options.warehouses.length > 1 && (
            <Select label={t('purchasing.receipts.place')} value={head.warehouse_id} onChange={(e) => fill({ warehouse_id: e.target.value })}>
              {options.warehouses.map((w) => <option key={w.id} value={w.id}>{w.name}</option>)}
            </Select>
          )}
          <Field type="file" accept="image/jpeg,image/png,application/pdf" label={t('purchasing.direct.proof')} required onChange={(e) => { touched(); setFile(e.target.files?.[0] ?? null) }} />
          <Field label={t('purchasing.direct.receiptNumber')} value={head.receipt_number} maxLength={60} onChange={(e) => fill({ receipt_number: e.target.value })} />
        </div>
      </section>
      <section className="space-y-4">
        <CardTitle>{t('purchasing.direct.lines')}</CardTitle>
        {!head.supplier_id && <p>{t('purchasing.direct.supplierFirst')}</p>}
        <ul className="divide-y">
          {rows.map((r) => {
            const item = items.find((i) => i.id === r.stock_item_id)
            const line = item && units.get(item.id)
            const pack = item ? (line ? line.purchase_unit : item.purchase_unit) : ''
            const factor = line ? line.factor : item?.purchase_factor
            const stockUnit = item ? t(`inventory.units.${item.unit}`) : ''
            const unit = item ? (r.by_stock_unit ? stockUnit : pack || stockUnit) : r.unit || t('purchasing.receipts.one')
            const name = r.label || t('purchasing.orders.freeLine')
            return (
              <li key={r.id} className="space-y-3 py-4">
                <div className="flex flex-wrap items-center justify-between gap-3">
                  <p><strong>{name}</strong>{pack && factor && !r.by_stock_unit && <span className="text-sm text-neutral-600"> · {t('purchasing.pack', { unit: pack, factor: quantity(factor, stockUnit) })}</span>}</p>
                  <Button aria-label={t('purchasing.removeNamed', { name })} onClick={() => { touched(); setRows(rows.filter((x) => x.id !== r.id)) }}>{t('purchasing.remove')}</Button>
                </div>
                <div className="form-grid">
                  {!item && (
                    <>
                      <Field label={t('purchasing.orders.label')} value={r.label} maxLength={200} required onChange={(e) => change(r.id, { label: e.target.value })} />
                      <Select label={t('purchasing.orders.department')} value={r.department_id} required onChange={(e) => change(r.id, { department_id: e.target.value })}>
                        <option value="">{t('purchasing.choose')}</option>
                        {choices(options.departments).map((d) => <option key={d.id} value={d.id}>{d.name}</option>)}
                      </Select>
                    </>
                  )}
                  <Field inputMode="decimal" pattern={NUMBER} required label={t('purchasing.direct.quantity', { unit })} value={r.quantity} onChange={(e) => change(r.id, { quantity: e.target.value })} />
                  <Field inputMode="decimal" pattern={NUMBER} required label={t('purchasing.direct.price', { unit, currency: head.currency })} value={r.unit_price} onChange={(e) => change(r.id, { unit_price: e.target.value })} />
                  {options.taxes.some((x) => x.status === 'actif') && (
                    <Select label={t('purchasing.orders.tax')} value={r.tax_id} onChange={(e) => change(r.id, { tax_id: e.target.value })}>
                      <option value="">{t('purchasing.orders.noTax')}</option>
                      {choices(options.taxes).map((x) => <option key={x.id} value={x.id}>{t('purchasing.orders.taxRate', { name: x.name, rate: quantity(x.rate) })}</option>)}
                    </Select>
                  )}
                  {item?.tracks_expiry && (
                    <>
                      <Field type="date" required label={t('purchasing.receipts.expiresOn')} value={r.expires_on} onChange={(e) => change(r.id, { expires_on: e.target.value })} />
                      <Field label={t('purchasing.receipts.lot')} value={r.lot} maxLength={40} onChange={(e) => change(r.id, { lot: e.target.value })} />
                    </>
                  )}
                  {options.temperature && line?.is_cold && <Field inputMode="decimal" pattern={`-?${NUMBER}`} required label={t('purchasing.receipts.temperature')} value={r.temperature} onChange={(e) => change(r.id, { temperature: e.target.value })} />}
                </div>
                {pack && <label className="flex gap-2 text-sm"><input type="checkbox" checked={r.by_stock_unit} onChange={(e) => change(r.id, { by_stock_unit: e.target.checked })} /> {t('purchasing.receipts.countIn', { unit: stockUnit })}</label>}
              </li>
            )
          })}
        </ul>
        {head.supplier_id && sold.data && (
          <div className="flex flex-wrap items-end gap-3">
            <Select label={t('purchasing.orders.addItem')} value="" onChange={(e) => { const item = items.find((i) => i.id === e.target.value); if (item) { touched(); setRows([...rows, blank({ stock_item_id: item.id, label: item.name })]) } }}>
              <option value="">{t('purchasing.choose')}</option>
              {items.map((i) => <option key={i.id} value={i.id}>{i.name}</option>)}
            </Select>
            <Button onClick={() => { touched(); setRows([...rows, blank({})]) }}>{t('purchasing.orders.addFree')}</Button>
          </div>
        )}
      </section>
      <section className="space-y-4">
        <CardTitle action={<Button onClick={() => { touched(); setFees([...fees, { id: `f${count++}`, kind: 'transport', amount: '' }]) }}>{t('purchasing.orders.addFee')}</Button>}>{t('purchasing.orders.fees')}</CardTitle>
        <p className="text-sm text-neutral-600">{t('purchasing.direct.feesHelp')}</p>
        <ul className="divide-y">
          {fees.map((f) => (
            <li key={f.id} className="flex flex-wrap items-end gap-3 py-3">
              <Select label={t('purchasing.orders.feeKind')} value={f.kind} onChange={(e) => changeFee(f.id, { kind: e.target.value })}>
                {FEES.map((k) => <option key={k} value={k}>{t(`purchasing.orders.feeKinds.${k}`)}</option>)}
              </Select>
              <Field inputMode="decimal" pattern={NUMBER} required label={t('purchasing.orders.feeAmount', { currency: head.currency })} value={f.amount} onChange={(e) => changeFee(f.id, { amount: e.target.value })} />
              <Button aria-label={t('purchasing.removeNamed', { name: t(`purchasing.orders.feeKinds.${f.kind}`) })} onClick={() => { touched(); setFees(fees.filter((x) => x.id !== f.id)) }}>{t('purchasing.remove')}</Button>
            </li>
          ))}
        </ul>
      </section>
      <section className="space-y-4">
        <CardTitle action={<strong className="tabular-nums">{t('purchasing.direct.total', { value: amount(String(total), head.currency) })}</strong>}>{t('purchasing.direct.payment')}</CardTitle>
        {cashable
          ? <label className="flex gap-2"><input type="checkbox" checked={fromCash} onChange={(e) => { touched(); setFromCash(e.target.checked) }} /> {t('purchasing.direct.fromCash', { name: options.cash_register })}</label>
          : <p>{t(options.cash_register === null ? 'purchasing.direct.noCash' : 'purchasing.direct.otherCurrency', { name: options.cash_register, currency: head.currency })}</p>}
        <Field label={t('purchasing.direct.note')} value={head.internal_note} maxLength={1000} onChange={(e) => fill({ internal_note: e.target.value })} />
        <ErrorMessage error={buy.error} />
        {near
          ? <Button variant="primary" disabled={buy.isPending} onClick={() => buy.mutate(true)}>{t('purchasing.direct.confirmNear')}</Button>
          : <Button type="submit" disabled={buy.isPending || rows.length === 0}>{t('purchasing.direct.save')}</Button>}
      </section>
    </form>
  )
}
