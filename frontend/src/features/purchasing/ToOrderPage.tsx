import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useNavigate } from 'react-router'
import { Badge, Button, CardTitle, ErrorMessage, Field } from '@/components/ui'
import { useHereQuery, useOrganisation, useOrgMutation } from '@/features/admin/api'
import { AdminPage, Select } from '@/features/admin/shared'
import { NUMBER, plain, quantity } from '@/features/inventory/model'
import { showDates } from '@/lib/dates'
import { optional, type MadeOrder, type PlannedOrder, type SupplierPage, type ToOrderLine } from './model'

type Pick = { supplier: string; quantity: string }

/** E136 : lignes validées à regrouper en commandes, une par fournisseur (4.4). */
export function ToOrderPage() {
  const { t } = useTranslation()
  const { establishmentId, canHere } = useOrganisation()
  const found = useHereQuery<ToOrderLine[]>('purchasing/requests/to-order')
  const title = t('purchasing.requests.toOrder')
  if (!establishmentId) return <AdminPage title={title} back="/demandes-achat"><p>{t('context.chooseEstablishment')}</p></AdminPage>
  return (
    <AdminPage title={title} subtitle={t('purchasing.requests.toOrderHelp')} back="/demandes-achat" loading={found.isPending} error={found.error}>
      {found.data?.length === 0 && <p>{t('purchasing.requests.nothingToOrder')}</p>}
      {!!found.data?.length && (canHere('supplier_price.view') ? <Picker lines={found.data} /> : <p>{t('purchasing.requests.needPrices')}</p>)}
    </AdminPage>
  )
}

function Picker({ lines }: { lines: ToOrderLine[] }) {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const { canHere } = useOrganisation()
  const [picks, setPicks] = useState<Record<string, Pick>>({})
  const suppliers = useHereQuery<SupplierPage>(`purchasing/suppliers?${new URLSearchParams({ page_size: '100', page: '1' })}`, canHere('supplier.view'))
  const chosen = lines.filter((l) => picks[l.line_id])
  const body = {
    lines: chosen.map((l) => {
      const pick = picks[l.line_id]
      // Le reste exact, sans l'arrondi de l'affichage, quand la quantité n'a pas changé.
      return { line_id: l.line_id, supplier_id: pick.supplier || null, quantity: pick.quantity === plain(l.left) ? null : optional(pick.quantity) ?? '0' }
    }),
  }
  const plan = useOrgMutation<PlannedOrder[]>(() => ({ path: 'purchasing/requests/plan', here: true, body }))
  const convert = useOrgMutation<MadeOrder[]>(() => ({ path: 'purchasing/requests/convert', here: true, body }),
    (made) => navigate(made.length === 1 ? `/commandes-achat/${made[0].id}` : '/commandes-achat?status=brouillon'))
  // L'aperçu ne vaut que pour le choix à l'écran.
  const set = (next: Record<string, Pick>) => { plan.reset(); convert.reset(); setPicks(next) }
  const start = (l: ToOrderLine): Pick => ({ supplier: (l.sellers.find((s) => s.is_preferred) ?? (l.sellers.length === 1 ? l.sellers[0] : undefined))?.id ?? '', quantity: plain(l.left) })
  const others = suppliers.data?.results.filter((s) => s.status === 'actif') ?? []
  return (
    <form className="space-y-6" onSubmit={(e) => { e.preventDefault(); plan.mutate(undefined) }}>
      <section className="space-y-3">
        <CardTitle action={<Button onClick={() => set(chosen.length === lines.length ? {} : Object.fromEntries(lines.map((l) => [l.line_id, picks[l.line_id] ?? start(l)])))}>{t(chosen.length === lines.length ? 'purchasing.requests.pickNone' : 'purchasing.requests.pickAll')}</Button>}>{t('purchasing.requests.lines')}</CardTitle>
        <ErrorMessage error={suppliers.error} />
        <ul className="divide-y">
          {lines.map((l) => {
            const pick = picks[l.line_id]
            const unit = l.unit || (l.stock_unit ? t(`inventory.units.${l.stock_unit}`) : '')
            return (
              <li key={l.line_id} className="space-y-3 py-4">
                <label className="flex flex-wrap items-center gap-2">
                  <input type="checkbox" checked={!!pick} onChange={(e) => { const next = { ...picks }; if (e.target.checked) next[l.line_id] = start(l); else delete next[l.line_id]; set(next) }} />
                  <strong>{l.label}</strong> <span>{quantity(l.left, unit)}</span> {l.urgent && <Badge tone="critical">{t('purchasing.requests.urgent')}</Badge>}
                </label>
                <p className="text-sm text-neutral-600"><Link className="underline" to={`/demandes-achat/${l.request_id}`}>{l.number}</Link> · {l.department} · {t('purchasing.requests.neededFor', { date: showDates(l.needed_on) })}</p>
                {pick && (
                  <div className="form-grid">
                    <Select label={t('purchasing.requests.supplierFor', { name: l.label })} value={pick.supplier} required onChange={(e) => set({ ...picks, [l.line_id]: { ...pick, supplier: e.target.value } })}>
                      <option value="">{t('purchasing.choose')}</option>
                      {l.sellers.map((s) => <option key={s.id} value={s.id}>{s.is_preferred ? t('purchasing.requests.preferredSeller', { name: s.name }) : s.name}</option>)}
                      {others.filter((s) => !l.sellers.some((x) => x.id === s.id)).map((s) => <option key={s.id} value={s.id}>{l.stocked ? t('purchasing.requests.otherSeller', { name: s.name }) : s.name}</option>)}
                    </Select>
                    <Field inputMode="decimal" pattern={NUMBER} required label={t('purchasing.requests.quantity', { unit: unit || t('purchasing.receipts.one') })} value={pick.quantity} onChange={(e) => set({ ...picks, [l.line_id]: { ...pick, quantity: e.target.value } })} />
                  </div>
                )}
              </li>
            )
          })}
        </ul>
        <ErrorMessage error={plan.error} />
        {!plan.data && <Button type="submit" variant="primary" disabled={plan.isPending || chosen.length === 0}>{t('purchasing.requests.prepare')}</Button>}
      </section>
      {plan.data && (
        <section className="space-y-4" aria-live="polite">
          <CardTitle>{t('purchasing.requests.planned', { count: plan.data.length })}</CardTitle>
          {plan.data.map((o, i) => (
            <div key={i} className="space-y-1">
              <p><strong>{o.supplier}</strong> · {t('purchasing.requests.deliveredTo', { name: o.warehouse })}</p>
              <ul>
                {o.lines.map((l, n) => {
                  const stock = l.stock_unit ? t(`inventory.units.${l.stock_unit}`) : ''
                  return (
                    <li key={n}>
                      {l.label} · {quantity(l.quantity, l.unit || stock)} <span className="text-sm text-neutral-600">({l.requests.join(', ')})</span>
                      {l.rounded && <span className="text-sm font-semibold"> {t('purchasing.requests.rounded', { need: quantity(l.need, stock), total: quantity(Number(l.quantity) * Number(l.factor), stock) })}</span>}
                    </li>
                  )
                })}
              </ul>
            </div>
          ))}
          <p className="text-sm text-neutral-600">{t('purchasing.requests.plannedHelp')}</p>
          <ErrorMessage error={convert.error} />
          <Button variant="primary" disabled={convert.isPending} onClick={() => convert.mutate(undefined)}>{t('purchasing.requests.convert', { count: plan.data.length })}</Button>
        </section>
      )}
    </form>
  )
}
