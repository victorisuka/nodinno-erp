import { useState } from 'react'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { useNavigate } from 'react-router'
import { request as send } from '@/api/client'
import { Button, CardTitle, ErrorMessage, Field } from '@/components/ui'
import { useOrganisation } from '@/features/admin/api'
import { Select } from '@/features/admin/shared'
import { NUMBER, plain, quantity } from '@/features/inventory/model'
import { choices, optional, type PurchaseRequest, type RequestItem, type RequestSetup } from './model'

type Row = { id: string; stock_item_id: string | null; label: string; unit: string; by_purchase_unit: boolean; quantity: string; estimated_price: string }
let count = 0
const blank = (values: Partial<Row>): Row => ({ id: `r${count++}`, stock_item_id: null, label: '', unit: '', by_purchase_unit: false, quantity: '', estimated_price: '', ...values })
const packed = (item: RequestItem) => !!item.purchase_unit && !!item.purchase_factor

/** E135 : saisir un besoin, avec le stock et les quantités déjà attendues sous les yeux (4.1). */
export function RequestEditor({ setup, request }: { setup: RequestSetup; request?: PurchaseRequest }) {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  const { organisationId, establishmentId } = useOrganisation()
  const departments = choices(setup.departments, request?.department_id)
  const main = setup.warehouses.find((w) => w.is_default)?.id ?? setup.warehouses[0]?.id ?? ''
  const placeOf = (id: string) => {
    const usual = departments.find((d) => d.id === id)?.warehouse_id
    return setup.warehouses.some((w) => w.id === usual) ? usual! : main
  }
  const [head, setHead] = useState({
    department_id: request?.department_id ?? '', warehouse_id: request?.warehouse_id ?? main, needed_on: request?.needed_on ?? '',
    urgent: request?.urgent ?? false, urgency_reason: request?.urgency_reason ?? '', note: request?.note ?? '',
  })
  const [rows, setRows] = useState<Row[]>(() => (request?.lines ?? []).map((l) => blank({
    id: l.id, stock_item_id: l.stock_item_id, label: l.label, unit: l.unit, by_purchase_unit: !!l.stock_item_id && Number(l.factor) !== 1,
    quantity: plain(l.quantity), estimated_price: plain(l.estimated_price),
  })))
  const [today] = useState(() => new Date().toLocaleDateString('sv'))
  const items = new Map(setup.items.map((i) => [i.id, i]))
  const save = useMutation({
    mutationFn: async (submit: boolean) => {
      const options = { organisationId, establishmentId }
      const body = {
        ...head, warehouse_id: head.warehouse_id || null, needed_on: head.needed_on || null,
        lines: rows.map((r) => ({
          quantity: optional(r.quantity), ...(setup.priced ? { estimated_price: optional(r.estimated_price) } : {}),
          ...(r.stock_item_id ? { stock_item_id: r.stock_item_id, by_purchase_unit: r.by_purchase_unit } : { label: r.label, unit: r.unit }),
        })),
      }
      const kept = request
        ? await send<PurchaseRequest>(`purchasing/requests/${request.id}`, { ...options, method: 'PATCH', body: { ...body, version: request.version } })
        : await send<PurchaseRequest>('purchasing/requests', { ...options, method: 'POST', body })
      let refusal: unknown = null
      if (submit) {
        // Le brouillon est déjà enregistré : un refus se lit sur sa fiche, sans rien perdre.
        try { await send(`purchasing/requests/${kept.id}/submit`, { ...options, method: 'POST', body: { version: kept.version } }) } catch (error) { refusal = error }
      }
      return { id: kept.id, refusal }
    },
    onSuccess: async ({ id, refusal }) => {
      navigate(`/demandes-achat/${id}`, { replace: true, state: refusal instanceof Error ? { refusal: refusal.message } : null })
      await queryClient.invalidateQueries({ queryKey: ['org', organisationId] })
    },
  })
  const fill = (values: Partial<typeof head>) => setHead({ ...head, ...values })
  const change = (id: string, values: Partial<Row>) => setRows(rows.map((r) => (r.id === id ? { ...r, ...values } : r)))
  const add = (found: RequestItem[]) => setRows([...rows, ...found.map((i) => blank({ stock_item_id: i.id, label: i.name, by_purchase_unit: packed(i) }))])
  const taken = new Set(rows.map((r) => r.stock_item_id))
  const low = setup.items.filter((i) => i.low && !taken.has(i.id))
  const lead = head.needed_on ? Math.round((Date.parse(head.needed_on) - Date.parse(today)) / 86_400_000) : null
  return (
    <form className="space-y-6" onSubmit={(e) => { e.preventDefault(); save.mutate(((e.nativeEvent as SubmitEvent).submitter as HTMLButtonElement | null)?.value === 'submit') }}>
      <section className="space-y-4">
        <div className="form-grid">
          <Select label={t('purchasing.requests.department')} value={head.department_id} required onChange={(e) => fill({ department_id: e.target.value, warehouse_id: placeOf(e.target.value) })}>
            <option value="">{t('purchasing.choose')}</option>
            {departments.map((d) => <option key={d.id} value={d.id}>{d.name}</option>)}
          </Select>
          <Field type="date" label={t('purchasing.requests.neededOn')} value={head.needed_on} required onChange={(e) => fill({ needed_on: e.target.value })} />
          {setup.warehouses.length > 1 && (
            <Select label={t('purchasing.requests.warehouse')} value={head.warehouse_id} onChange={(e) => fill({ warehouse_id: e.target.value })}>
              {setup.warehouses.map((w) => <option key={w.id} value={w.id}>{w.name}</option>)}
            </Select>
          )}
          <Field label={t('purchasing.requests.note')} value={head.note} maxLength={1000} onChange={(e) => fill({ note: e.target.value })} />
        </div>
        <label className="flex gap-2"><input type="checkbox" checked={head.urgent} onChange={(e) => fill({ urgent: e.target.checked })} /> {t('purchasing.requests.isUrgent')}</label>
        {head.urgent && <Field label={t('purchasing.requests.urgencyReason')} value={head.urgency_reason} maxLength={300} required onChange={(e) => fill({ urgency_reason: e.target.value })} />}
      </section>
      <section className="space-y-4">
        <CardTitle action={low.length > 0 && <Button onClick={() => add(low)}>{t('purchasing.requests.addLow', { count: low.length })}</Button>}>{t('purchasing.requests.lines')}</CardTitle>
        <ul className="divide-y">
          {rows.map((r) => {
            const item = r.stock_item_id ? items.get(r.stock_item_id) : undefined
            const stockUnit = item ? t(`inventory.units.${item.unit}`) : ''
            const unit = item ? (r.by_purchase_unit ? item.purchase_unit : stockUnit) : r.unit || t('purchasing.receipts.one')
            const name = r.label || t('purchasing.requests.freeLine')
            const converted = item && r.by_purchase_unit && item.purchase_factor && Number(optional(r.quantity) ?? 0) * Number(item.purchase_factor)
            return (
              <li key={r.id} className="space-y-3 py-4">
                <div className="flex flex-wrap items-center justify-between gap-3">
                  <strong>{name}</strong>
                  <Button aria-label={t('purchasing.removeNamed', { name })} onClick={() => setRows(rows.filter((x) => x.id !== r.id))}>{t('purchasing.remove')}</Button>
                </div>
                {item && (
                  <p className="text-sm text-neutral-600">
                    {[
                      t('purchasing.requests.stock', { value: quantity(item.stock[head.warehouse_id] ?? 0, stockUnit) }),
                      item.alert_threshold !== null && t('purchasing.requests.threshold', { value: quantity(item.alert_threshold, stockUnit) }),
                      Number(item.incoming) > 0 && t('purchasing.requests.incoming', { value: quantity(item.incoming, stockUnit) }),
                    ].filter(Boolean).join(' · ')}
                  </p>
                )}
                {item && item.lead_time_days !== null && lead !== null && lead < item.lead_time_days && <p role="status" className="text-sm font-semibold">{t('purchasing.requests.shortNotice', { count: item.lead_time_days })}</p>}
                <div className="form-grid">
                  {!r.stock_item_id && <Field label={t('purchasing.requests.what')} value={r.label} maxLength={200} required onChange={(e) => change(r.id, { label: e.target.value })} />}
                  {!r.stock_item_id && <Field label={t('purchasing.requests.unit')} value={r.unit} maxLength={30} onChange={(e) => change(r.id, { unit: e.target.value })} />}
                  <Field inputMode="decimal" pattern={NUMBER} required label={t('purchasing.requests.quantity', { unit })} value={r.quantity} onChange={(e) => change(r.id, { quantity: e.target.value })} />
                  {setup.priced && <Field inputMode="decimal" pattern={NUMBER} label={t('purchasing.requests.estimate', { unit, currency: setup.currency })} value={r.estimated_price} onChange={(e) => change(r.id, { estimated_price: e.target.value })} />}
                </div>
                {!!converted && <p className="text-sm text-neutral-600">{t('purchasing.requests.converted', { value: quantity(converted, stockUnit) })}</p>}
                {item && packed(item) && <label className="flex gap-2 text-sm"><input type="checkbox" checked={!r.by_purchase_unit} onChange={(e) => change(r.id, { by_purchase_unit: !e.target.checked, estimated_price: '' })} /> {t('purchasing.receipts.countIn', { unit: stockUnit })}</label>}
              </li>
            )
          })}
        </ul>
        <div className="flex flex-wrap items-end gap-3">
          <Select label={t('purchasing.orders.addItem')} value="" onChange={(e) => { const item = items.get(e.target.value); if (item) add([item]) }}>
            <option value="">{t('purchasing.choose')}</option>
            {setup.items.map((i) => <option key={i.id} value={i.id}>{i.name}</option>)}
          </Select>
          <Button onClick={() => setRows([...rows, blank({ quantity: '1' })])}>{t('purchasing.requests.addFree')}</Button>
        </div>
      </section>
      <ErrorMessage error={save.error} />
      <div className="flex flex-wrap gap-2">
        <Button type="submit" value="submit" variant="primary" disabled={save.isPending || rows.length === 0}>{t('purchasing.requests.submit')}</Button>
        <Button type="submit" value="save" variant="secondary" disabled={save.isPending}>{t('purchasing.requests.keep')}</Button>
      </div>
      {!request && <p className="text-sm text-neutral-600">{t('purchasing.requests.filesLater')}</p>}
    </form>
  )
}
