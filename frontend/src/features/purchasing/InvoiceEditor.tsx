import { useState } from 'react'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { useNavigate } from 'react-router'
import { ApiError, request } from '@/api/client'
import { Button, CardTitle, ErrorMessage, Field } from '@/components/ui'
import { useHereQuery, useOrganisation } from '@/features/admin/api'
import { Select } from '@/features/admin/shared'
import { NUMBER, plain, quantity } from '@/features/inventory/model'
import { amount, upload } from '@/features/socle/billing'
import { showDates } from '@/lib/dates'
import { choices, optional, type Billable, type Invoice, type InvoiceSetup, type SupplierPage } from './model'

type Row = { id: string; order_id: string | null; line_key: string | null; fee_kind: string; label: string; origin: string; unit: string; quantity: string; unit_price: string; tax_id: string }
type OrderRow = Billable['orders'][number]
let count = 0
const number = (value: string) => Number(optional(value) ?? 0) || 0

/** Saisie d'une facture : on part de ce qui est reçu, puis on corrige selon le document (8.1). */
export function InvoiceEditor({ setup, invoice, onDone }: { setup: InvoiceSetup; invoice?: Invoice; onDone?: () => void }) {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  const { organisationId, establishmentId } = useOrganisation()
  const context = { organisationId, establishmentId }
  const [head, setHead] = useState({
    supplier_id: invoice?.supplier_id ?? '', supplier_number: invoice?.supplier_number ?? '', currency: invoice?.currency ?? setup.main_currency, invoiced_on: invoice?.invoiced_on ?? '',
    due_on: invoice?.due_on ?? '', total: plain(invoice?.total), total_tax: plain(invoice?.total_tax ?? '0'), note: invoice?.note ?? '',
  })
  const [file, setFile] = useState<File | null>(null)
  const [q, setQ] = useState('')
  const [rows, setRows] = useState<Row[]>(() => (invoice?.lines ?? []).map((l) => ({
    id: l.id, order_id: l.order_id, line_key: l.line_key, fee_kind: l.fee_kind, label: l.label, origin: l.order_number, unit: l.unit || (l.stock_unit ? t(`inventory.units.${l.stock_unit}`) : ''),
    quantity: plain(l.quantity), unit_price: plain(l.unit_price), tax_id: l.tax_id ?? '',
  })))
  const suppliers = useHereQuery<SupplierPage>(`purchasing/suppliers?${new URLSearchParams({ page_size: '100', page: '1', q })}`, !invoice)
  const billable = useHereQuery<Billable>(
    `purchasing/invoices/billable?${new URLSearchParams({ supplier: head.supplier_id, currency: head.currency, ...(invoice && { invoice: invoice.id }) })}`, !!head.supplier_id,
  )
  const save = useMutation({
    mutationFn: async (thenMatch: boolean) => {
      const { supplier_id, currency, ...common } = head
      const body = {
        ...common, due_on: head.due_on || null, total: optional(head.total), total_tax: optional(head.total_tax) ?? '0',
        lines: rows.map((r) => ({
          order_id: r.order_id, line_key: r.line_key, fee_kind: r.fee_kind, unit_price: optional(r.unit_price), tax_id: r.tax_id || null,
          ...(!r.fee_kind && { quantity: optional(r.quantity) }), ...(!r.order_id && { label: r.label }),
        })),
      }
      let made = invoice
        ? await request<Invoice>(`purchasing/invoices/${invoice.id}`, { method: 'PATCH', ...context, body: { ...body, version: invoice.version } })
        : await request<Invoice>('purchasing/invoices', { method: 'POST', ...context, body: { ...body, supplier_id, currency } })
      // La facture est enregistrée : un refus de la suite se lit sur sa fiche, sans rien perdre.
      try {
        if (file) {
          const form = new FormData()
          form.append('file', file)
          made = await upload<Invoice>(`purchasing/invoices/${made.id}/file`, context, form)
        }
        if (thenMatch) await request(`purchasing/invoices/${made.id}/match`, { method: 'POST', ...context, body: { version: made.version } })
      } catch (error) {
        return { made, refusal: error instanceof ApiError ? error.message : t('purchasing.invoices.notFinished') }
      }
      return { made, refusal: '' }
    },
    onSuccess: async ({ made, refusal }) => {
      navigate(`/factures-fournisseurs/${made.id}`, { replace: !!invoice, state: { refusal } })
      onDone?.()
      await queryClient.invalidateQueries({ queryKey: ['org', organisationId] })
    },
  })
  const touched = () => { if (save.error) save.reset() }
  const fill = (values: Partial<typeof head>) => { touched(); setHead({ ...head, ...values }) }
  // Les lignes viennent des commandes d'un fournisseur, dans une devise : en changer les retire.
  const source = (values: Partial<typeof head>) => { fill(values); setRows(rows.filter((r) => !r.order_id)) }
  const change = (id: string, values: Partial<Row>) => { touched(); setRows(rows.map((r) => (r.id === id ? { ...r, ...values } : r))) }
  const fromOrder = (order: OrderRow, line_key: string, wanted: string): Row => {
    const line = order.lines.find((l) => l.line_key === line_key)!
    return {
      id: `n${count++}`, order_id: order.id, line_key, fee_kind: '', label: line.label, origin: order.number, unit: line.unit || (line.stock_unit ? t(`inventory.units.${line.stock_unit}`) : ''),
      quantity: plain(wanted), unit_price: plain(line.price), tax_id: line.tax_id ?? '',
    }
  }
  const orders = billable.data?.orders ?? []
  const receipts = billable.data?.receipts ?? []
  const has = (order_id: string, key: string | null, fee = '') => rows.some((r) => r.order_id === order_id && r.line_key === key && r.fee_kind === fee)
  /** Reprend des livraisons : un article livré deux fois tient sur une ligne. */
  const take = (chosen: Billable['receipts']) => {
    touched()
    const next = rows.map((r) => ({ ...r }))
    for (const receipt of chosen) {
      const order = orders.find((o) => o.id === receipt.order_id)
      if (!order) continue
      for (const line of receipt.lines) {
        const held = next.find((r) => r.order_id === order.id && r.line_key === line.line_key)
        if (held) held.quantity = String(Math.round((number(held.quantity) + Number(line.quantity)) * 1e6) / 1e6)
        else next.push(fromOrder(order, line.line_key, line.quantity))
      }
      for (const fee of order.fees) {
        if (Number(fee.left) > 0 && !next.some((r) => r.order_id === order.id && r.fee_kind === fee.kind)) next.push(feeRow(order, fee))
      }
    }
    setRows(next)
  }
  const feeRow = (order: OrderRow, fee: OrderRow['fees'][number]): Row => ({
    id: `n${count++}`, order_id: order.id, line_key: null, fee_kind: fee.kind, label: t(`purchasing.orders.feeKinds.${fee.kind}`), origin: order.number, unit: '', quantity: '1', unit_price: plain(fee.left), tax_id: fee.tax_id ?? '',
  })
  const addLine = (value: string) => {
    const [order_id, kind, key] = value.split('|')
    const order = orders.find((o) => o.id === order_id)
    if (!order) return
    touched()
    const line = order.lines.find((l) => l.line_key === key)
    const fee = order.fees.find((f) => f.kind === key)
    if (kind === 'line' && line) setRows([...rows, fromOrder(order, key, Number(line.left) > 0 ? line.left : line.ordered)])
    else if (fee) setRows([...rows, feeRow(order, fee)])
  }
  // Une livraison déjà reprise n'est plus proposée.
  const waiting = receipts.filter((r) => r.lines.some((l) => !has(r.order_id, l.line_key)))
  const rate = (id: string) => Number(setup.taxes.find((x) => x.id === id)?.rate ?? invoice?.lines.find((l) => l.tax_id === id)?.tax_rate ?? 0)
  const net = rows.reduce((sum, r) => sum + number(r.quantity) * number(r.unit_price), 0)
  const tax = rows.reduce((sum, r) => sum + number(r.quantity) * number(r.unit_price) * rate(r.tax_id) / 100, 0)
  const gap = Math.round((number(head.total) - net - tax) * 100) / 100
  const sellers = suppliers.data?.results ?? []
  const documented = !!file || !!invoice?.file_type
  return (
    <form className="space-y-6" onSubmit={(e) => { e.preventDefault(); save.mutate(documented) }}>
      <section className="space-y-4">
        <p>{t('purchasing.invoices.help')}</p>
        <ErrorMessage error={suppliers.error ?? billable.error} />
        {!invoice && (q || suppliers.data?.next) && <Field type="search" label={t('purchasing.search')} value={q} onChange={(e) => setQ(e.target.value)} />}
        <div className="form-grid">
          {!invoice && (
            <>
              <Select label={t('purchasing.supplier')} value={head.supplier_id} required onChange={(e) => source({ supplier_id: e.target.value })}>
                <option value="">{t('purchasing.choose')}</option>
                {sellers.map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}
              </Select>
              <Select label={t('purchasing.invoices.currency')} value={head.currency} onChange={(e) => source({ currency: e.target.value })}>
                {setup.currencies.map((c) => <option key={c} value={c}>{c}</option>)}
              </Select>
            </>
          )}
          <Field label={t('purchasing.invoices.number')} value={head.supplier_number} maxLength={60} required onChange={(e) => fill({ supplier_number: e.target.value })} />
          <Field type="date" label={t('purchasing.invoices.date')} value={head.invoiced_on} required onChange={(e) => fill({ invoiced_on: e.target.value })} />
          <Field type="date" label={t('purchasing.invoices.dueOptional')} value={head.due_on} onChange={(e) => fill({ due_on: e.target.value })} />
          <Field inputMode="decimal" pattern={NUMBER} required label={t('purchasing.invoices.total', { currency: head.currency })} value={head.total} onChange={(e) => fill({ total: e.target.value })} />
          <Field inputMode="decimal" pattern={NUMBER} label={t('purchasing.invoices.totalTax', { currency: head.currency })} value={head.total_tax} onChange={(e) => fill({ total_tax: e.target.value })} />
          <Field type="file" accept="image/jpeg,image/png,application/pdf" label={t(invoice?.file_type ? 'purchasing.invoices.replaceDocument' : 'purchasing.invoices.document')} onChange={(e) => { touched(); setFile(e.target.files?.[0] ?? null) }} />
          <Field label={t('purchasing.invoices.note')} value={head.note} maxLength={1000} onChange={(e) => fill({ note: e.target.value })} />
        </div>
      </section>
      <section className="space-y-4">
        <CardTitle action={waiting.length > 1 && <Button onClick={() => take(waiting)}>{t('purchasing.invoices.takeAll')}</Button>}>{t('purchasing.invoices.received')}</CardTitle>
        {!head.supplier_id && <p>{t('purchasing.invoices.supplierFirst')}</p>}
        {billable.data && waiting.length === 0 && <p>{t(receipts.length ? 'purchasing.invoices.allTaken' : 'purchasing.invoices.nothingReceived')}</p>}
        <ul className="divide-y">
          {waiting.map((r) => (
            <li key={r.id} className="flex flex-wrap items-center justify-between gap-3 py-3">
              <div>
                <p><strong>{r.number}</strong> · {showDates(r.received_on)} · {r.order_number}{r.delivery_note && ` · ${t('purchasing.receipts.noteNumber', { number: r.delivery_note })}`}</p>
                <p className="text-sm text-neutral-600">{r.lines.map((l) => `${l.label} × ${quantity(l.quantity)}`).join(', ')}</p>
              </div>
              <Button aria-label={t('purchasing.invoices.takeNamed', { number: r.number })} onClick={() => take([r])}>{t('purchasing.invoices.take')}</Button>
            </li>
          ))}
        </ul>
      </section>
      <section className="space-y-4">
        <CardTitle>{t('purchasing.invoices.lines')}</CardTitle>
        <p className="text-sm text-neutral-600">{t('purchasing.invoices.linesHelp')}</p>
        <ul className="divide-y">
          {rows.map((r) => {
            const name = r.label || t('purchasing.orders.freeLine')
            return (
              <li key={r.id} className="space-y-3 py-4">
                <div className="flex flex-wrap items-center justify-between gap-3">
                  <p><strong>{name}</strong> <span className="text-sm text-neutral-600">· {r.origin || t('purchasing.invoices.withoutOrder')}</span></p>
                  <Button aria-label={t('purchasing.removeNamed', { name })} onClick={() => { touched(); setRows(rows.filter((x) => x.id !== r.id)) }}>{t('purchasing.remove')}</Button>
                </div>
                <div className="form-grid">
                  {!r.order_id && <Field label={t('purchasing.orders.label')} value={r.label} maxLength={200} required onChange={(e) => change(r.id, { label: e.target.value })} />}
                  {!r.fee_kind && <Field inputMode="decimal" pattern={NUMBER} required label={t('purchasing.invoices.quantity', { unit: r.unit || t('purchasing.receipts.one') })} value={r.quantity} onChange={(e) => change(r.id, { quantity: e.target.value })} />}
                  <Field inputMode="decimal" pattern={NUMBER} required label={t(r.fee_kind ? 'purchasing.orders.feeAmount' : 'purchasing.invoices.price', { currency: head.currency })} value={r.unit_price} onChange={(e) => change(r.id, { unit_price: e.target.value })} />
                  {(setup.taxes.length > 0 || r.tax_id) && (
                    <Select label={t('purchasing.orders.tax')} value={r.tax_id} onChange={(e) => change(r.id, { tax_id: e.target.value })}>
                      <option value="">{t('purchasing.orders.noTax')}</option>
                      {choices(setup.taxes, r.tax_id).map((x) => <option key={x.id} value={x.id}>{t('purchasing.orders.taxRate', { name: x.name, rate: quantity(x.rate) })}</option>)}
                      {r.tax_id && !setup.taxes.some((x) => x.id === r.tax_id) && <option value={r.tax_id}>{t('purchasing.invoices.orderTax')}</option>}
                    </Select>
                  )}
                </div>
              </li>
            )
          })}
        </ul>
        {head.supplier_id && (
          <div className="flex flex-wrap items-end gap-3">
            {orders.length > 0 && (
              <Select label={t('purchasing.invoices.addOrderLine')} value="" onChange={(e) => addLine(e.target.value)}>
                <option value="">{t('purchasing.choose')}</option>
                {orders.map((o) => (
                  <optgroup key={o.id} label={o.number}>
                    {o.lines.map((l) => <option key={l.line_key} value={`${o.id}|line|${l.line_key}`}>{l.label}</option>)}
                    {o.fees.map((f) => <option key={f.kind} value={`${o.id}|fee|${f.kind}`}>{t(`purchasing.orders.feeKinds.${f.kind}`)}</option>)}
                  </optgroup>
                ))}
              </Select>
            )}
            <Button onClick={() => { touched(); setRows([...rows, { id: `n${count++}`, order_id: null, line_key: null, fee_kind: '', label: '', origin: '', unit: '', quantity: '1', unit_price: '', tax_id: '' }]) }}>{t('purchasing.invoices.addFree')}</Button>
          </div>
        )}
      </section>
      <section className="space-y-3">
        <p className="tabular-nums">{t('purchasing.invoices.computed', { net: amount(net, head.currency), tax: amount(tax, head.currency), total: amount(net + tax, head.currency) })}</p>
        {rows.length > 0 && head.total && Math.abs(gap) >= 0.01 && <p role="status" className="rounded border border-amber-400 bg-amber-50 p-3">{t('purchasing.invoices.difference', { value: amount(gap, head.currency) })}</p>}
        {!documented && <p className="text-sm text-neutral-600">{t('purchasing.invoices.noDocumentYet')}</p>}
        <ErrorMessage error={save.error} />
        <div className="flex flex-wrap gap-2">
          <Button type="submit" variant="primary" disabled={save.isPending}>{t(documented ? 'purchasing.invoices.saveAndMatch' : 'purchasing.save')}</Button>
          {onDone && <Button onClick={onDone}>{t('common.cancel')}</Button>}
        </div>
      </section>
    </form>
  )
}
