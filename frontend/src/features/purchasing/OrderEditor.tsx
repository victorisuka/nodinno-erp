import { useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Button, CardTitle, ErrorMessage, Field } from '@/components/ui'
import { useHereQuery, useOrgMutation } from '@/features/admin/api'
import { Select } from '@/features/admin/shared'
import { NUMBER, plain, quantity, useStock } from '@/features/inventory/model'
import { OrderTotals } from './OrderSheet'
import { FEES, choices, figure, optional, useOrderSetup, useSetup, type Line, type Order, type OrderVersion } from './model'

/** Une ligne en cours de saisie ; `id` ne sert qu'à l'écran. */
type Row = {
  id: string; line_key: string | null; stock_item_id: string | null; department_id: string; label: string; unit: string
  quantity: string; unit_price: string; discount_percent: string; tax_id: string; expected_on: string; hint: string; marks: string
}
type FeeRow = { id: string; kind: string; amount: string; tax_id: string }

const EMPTY = { line_key: null, stock_item_id: null, department_id: '', label: '', unit: '', quantity: '1', unit_price: '', discount_percent: '', tax_id: '', expected_on: '', hint: '', marks: '' }

/** Brouillon d'une commande ou de sa version suivante (Achats, 5.1). */
export function OrderEditor({ order, version, submitting, submitError, onSubmit }: { order: Order; version: OrderVersion; submitting: boolean; submitError: unknown; onSubmit?: (version: number) => void }) {
  const { t } = useTranslation()
  const setup = useSetup()
  const options = useOrderSetup()
  const stock = useStock()
  const sold = useHereQuery<Line[]>(`purchasing/supplier-items?supplier=${order.supplier_id}`)
  const [head, setHead] = useState({
    currency: order.currency, warehouse_id: version.warehouse_id ?? '', payment_term_id: version.payment_term_id ?? '', expected_on: version.expected_on ?? '', note: version.note,
  })
  const [rows, setRows] = useState<Row[]>(() => version.lines.map((l) => ({
    id: l.line_key, line_key: l.line_key, stock_item_id: l.stock_item_id, department_id: l.department_id ?? '', label: l.label,
    unit: l.unit || (l.stock_unit ? t(`inventory.units.${l.stock_unit}`) : ''),
    quantity: plain(l.quantity), unit_price: plain(l.unit_price), discount_percent: Number(l.discount_percent) ? plain(l.discount_percent) : '', tax_id: l.tax_id ?? '', expected_on: l.expected_on ?? '',
    hint: l.agreed_price ? figure(l.agreed_price) : '',
    marks: l.stock_item_id && l.stock !== null ? t('purchasing.orders.marks', { stock: quantity(l.stock), incoming: quantity(l.incoming ?? 0), unit: t(`inventory.units.${l.stock_unit}`) }) : '',
  })))
  const [fees, setFees] = useState<FeeRow[]>(() => version.fees.map((f, i) => ({ id: `f${i}`, kind: f.kind, amount: plain(f.amount), tax_id: f.tax_id ?? '' })))
  const [next, setNext] = useState(1)
  const body = () => ({
    version: order.version,
    ...(locked ? {} : { currency: head.currency }),
    warehouse_id: head.warehouse_id || null, payment_term_id: head.payment_term_id || null, expected_on: head.expected_on || null, note: head.note,
    lines: rows.map((r) => ({
      line_key: r.line_key, stock_item_id: r.stock_item_id, quantity: optional(r.quantity), unit_price: optional(r.unit_price), discount_percent: optional(r.discount_percent) ?? '0',
      tax_id: r.tax_id || null, expected_on: r.expected_on || null, ...(r.stock_item_id ? {} : { label: r.label, unit: r.unit, department_id: r.department_id || null }),
    })),
    fees: fees.map((f) => ({ kind: f.kind, amount: optional(f.amount), tax_id: f.tax_id || null })),
  })
  // « Enregistrer et soumettre » : la soumission part quand la saisie est gardée.
  const then = useRef(false)
  const save = useOrgMutation<Order>(() => ({ path: `purchasing/orders/${order.id}`, method: 'PATCH', here: true, body: body() }), (saved) => { if (then.current) onSubmit?.(saved.version) })
  // Une version déjà approuvée fixe le fournisseur et la devise.
  const locked = order.versions.some((v) => v.status === 'en_vigueur')
  const failure = setup.error ?? options.error ?? stock.error ?? sold.error
  if (failure) return <ErrorMessage error={failure} />
  if (!setup.data || !options.data || !stock.data || !sold.data) return null

  const units = new Map(sold.data.map((l) => [l.stock_item_id, l]))
  const taxes = options.data.taxes
  const patch = (id: string, values: Partial<Row>) => setRows(rows.map((r) => (r.id === id ? { ...r, ...values } : r)))
  function add(values: Partial<Row>) {
    setRows([...rows, { ...EMPTY, id: `n${next}`, ...values }])
    setNext(next + 1)
  }
  function addItem(id: string) {
    const item = stock.data?.items.find((i) => i.id === id)
    if (!item) return
    const line = units.get(id)
    const pack = line ? line.purchase_unit : item.purchase_unit
    add({
      stock_item_id: id, label: item.name, unit: pack || t(`inventory.units.${item.unit}`), quantity: plain(line?.minimum) || plain(line?.multiple) || '1',
      hint: line?.current?.currency === head.currency ? figure(line.current.price) : '',
    })
  }
  const known = stock.data.items.filter((i) => units.has(i.id))
  const others = stock.data.items.filter((i) => !units.has(i.id))
  const taxChoice = (current: string, onChange: (value: string) => void) => (taxes.length > 0 || current) && (
    <Select label={t('purchasing.orders.tax')} value={current} onChange={(e) => onChange(e.target.value)}>
      <option value="">{t('purchasing.orders.noTax')}</option>
      {choices(taxes, current).map((x) => <option key={x.id} value={x.id}>{t('purchasing.orders.taxRate', { name: x.name, rate: quantity(x.rate) })}</option>)}
    </Select>
  )
  return (
    <form className="space-y-6" onSubmit={(e) => {
      e.preventDefault()
      then.current = (e.nativeEvent as SubmitEvent).submitter?.getAttribute('name') === 'submit'
      save.mutate(undefined)
    }}>
      <section className="space-y-4">
        <CardTitle>{t('purchasing.orders.terms')}</CardTitle>
        <div className="grid gap-3 sm:grid-cols-2">
          <Select label={t('purchasing.orders.warehouse')} value={head.warehouse_id} onChange={(e) => setHead({ ...head, warehouse_id: e.target.value })}>
            <option value="">{t('purchasing.orders.noWarehouse')}</option>
            {options.data.warehouses.map((w) => <option key={w.id} value={w.id}>{w.name}</option>)}
          </Select>
          <Field type="date" label={t('purchasing.orders.expectedOn')} value={head.expected_on} onChange={(e) => setHead({ ...head, expected_on: e.target.value })} />
          <Select label={t('purchasing.term')} value={head.payment_term_id} onChange={(e) => setHead({ ...head, payment_term_id: e.target.value })}>
            <option value="">{t('purchasing.noChoice')}</option>
            {choices(setup.data.terms, head.payment_term_id).map((x) => <option key={x.id} value={x.id}>{x.name}</option>)}
          </Select>
          <Select label={t('purchasing.orders.currency')} value={head.currency} disabled={locked} onChange={(e) => setHead({ ...head, currency: e.target.value })}>
            {setup.data.currencies.map((c) => <option key={c} value={c}>{c}</option>)}
          </Select>
        </div>
        <Field label={t('purchasing.orders.note')} value={head.note} maxLength={1000} onChange={(e) => setHead({ ...head, note: e.target.value })} />
      </section>
      <section className="space-y-4">
        <CardTitle>{t('purchasing.orders.lines')}</CardTitle>
        {rows.length === 0 && <p>{t('purchasing.orders.noLine')}</p>}
        <ul className="divide-y">
          {rows.map((r) => {
            const name = r.label || t('purchasing.orders.freeLine')
            return (
              <li key={r.id} className="space-y-3 py-4">
                <div className="flex flex-wrap items-center justify-between gap-3">
                  <p><strong>{name}</strong>{r.stock_item_id && r.unit && <span className="text-sm text-neutral-600"> · {r.unit}</span>}{r.marks && <span className="block text-sm text-neutral-600">{r.marks}</span>}</p>
                  <Button aria-label={t('purchasing.removeNamed', { name })} onClick={() => setRows(rows.filter((x) => x.id !== r.id))}>{t('purchasing.remove')}</Button>
                </div>
                <div className="grid gap-3 sm:grid-cols-3">
                  {!r.stock_item_id && (
                    <>
                      <Field label={t('purchasing.orders.label')} value={r.label} maxLength={200} required onChange={(e) => patch(r.id, { label: e.target.value })} />
                      <Select label={t('purchasing.orders.department')} value={r.department_id} onChange={(e) => patch(r.id, { department_id: e.target.value })}>
                        <option value="">{t('purchasing.choose')}</option>
                        {choices(options.data.departments, r.department_id).map((d) => <option key={d.id} value={d.id}>{d.name}</option>)}
                      </Select>
                      <Field label={t('purchasing.orders.unit')} value={r.unit} maxLength={30} onChange={(e) => patch(r.id, { unit: e.target.value })} />
                    </>
                  )}
                  <Field inputMode="decimal" pattern={NUMBER} required label={t('purchasing.orders.quantity')} value={r.quantity} onChange={(e) => patch(r.id, { quantity: e.target.value })} />
                  <Field inputMode="decimal" pattern={NUMBER} label={t('purchasing.orders.unitPrice', { currency: head.currency })} value={r.unit_price} placeholder={r.hint}
                    onChange={(e) => patch(r.id, { unit_price: e.target.value })} />
                  <Field inputMode="decimal" pattern={NUMBER} label={t('purchasing.orders.discount')} value={r.discount_percent} onChange={(e) => patch(r.id, { discount_percent: e.target.value })} />
                  {taxChoice(r.tax_id, (tax_id) => patch(r.id, { tax_id }))}
                  <Field type="date" label={t('purchasing.orders.lineDate')} value={r.expected_on} onChange={(e) => patch(r.id, { expected_on: e.target.value })} />
                </div>
              </li>
            )
          })}
        </ul>
        <p className="text-sm text-neutral-600">{t('purchasing.orders.priceHelp')}</p>
        <div className="flex flex-wrap items-end gap-3">
          <Select label={t('purchasing.orders.addItem')} value="" onChange={(e) => addItem(e.target.value)}>
            <option value="">{t('purchasing.choose')}</option>
            {known.length > 0 && <optgroup label={t('purchasing.orders.soldBy', { name: order.supplier_name })}>{known.map((i) => <option key={i.id} value={i.id}>{i.name}</option>)}</optgroup>}
            {others.length > 0 && <optgroup label={t('purchasing.orders.otherItems')}>{others.map((i) => <option key={i.id} value={i.id}>{i.name}</option>)}</optgroup>}
          </Select>
          <Button onClick={() => add({})}>{t('purchasing.orders.addFree')}</Button>
        </div>
      </section>
      <section className="space-y-4">
        <CardTitle action={<Button onClick={() => { setFees([...fees, { id: `m${next}`, kind: 'transport', amount: '', tax_id: '' }]); setNext(next + 1) }}>{t('purchasing.orders.addFee')}</Button>}>{t('purchasing.orders.fees')}</CardTitle>
        {fees.length === 0 && <p>{t('purchasing.orders.noFee')}</p>}
        <ul className="divide-y">
          {fees.map((f) => {
            const change = (values: Partial<FeeRow>) => setFees(fees.map((x) => (x.id === f.id ? { ...x, ...values } : x)))
            return (
              <li key={f.id} className="flex flex-wrap items-end gap-3 py-3">
                <Select label={t('purchasing.orders.feeKind')} value={f.kind} onChange={(e) => change({ kind: e.target.value })}>
                  {FEES.map((k) => <option key={k} value={k}>{t(`purchasing.orders.feeKinds.${k}`)}</option>)}
                </Select>
                <Field inputMode="decimal" pattern={NUMBER} required label={t('purchasing.orders.feeAmount', { currency: head.currency })} value={f.amount} onChange={(e) => change({ amount: e.target.value })} />
                {taxChoice(f.tax_id, (tax_id) => change({ tax_id }))}
                <Button aria-label={t('purchasing.removeNamed', { name: t(`purchasing.orders.feeKinds.${f.kind}`) })} onClick={() => setFees(fees.filter((x) => x.id !== f.id))}>{t('purchasing.remove')}</Button>
              </li>
            )
          })}
        </ul>
      </section>
      <section className="space-y-4">
        <OrderTotals version={version} currency={order.currency} fresh />
        <ErrorMessage error={save.error ?? submitError} />
        <div className="flex flex-wrap gap-2">
          <Button type="submit" variant="secondary" disabled={save.isPending || submitting}>{t('purchasing.orders.saveDraft')}</Button>
          {onSubmit && <Button type="submit" name="submit" disabled={save.isPending || submitting}>{t('purchasing.orders.saveSubmit')}</Button>}
        </div>
      </section>
    </form>
  )
}
