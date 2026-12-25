import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Badge, Button, CardTitle, ErrorMessage, Field, Form, Loading } from '@/components/ui'
import { useHereQuery, useOrganisation, useOrgMutation } from '@/features/admin/api'
import { Select } from '@/features/admin/shared'
import { NUMBER, decimal, quantity } from '@/features/inventory/model'
import { dayOf, moment, type Order, type PartOptions } from './model'
import { ChoiceField, Tick } from './shared'

type Part = Order['parts'][number]
type Send = { path: string; method?: string; body: Record<string, unknown> }

/** Pièces prises, rendues ou demandées aux Achats. `works` : la personne peut agir sur l'ordre. */
export function OrderParts({ order, works }: { order: Order; works: boolean }) {
  const { t } = useTranslation()
  const { canHere } = useOrganisation()
  const [panel, setPanel] = useState('')
  const act = useOrgMutation<Order, Send>(({ path, method, body }) => ({ path: `maintenance/work-orders/${order.id}/${path}`, method, here: true, body }), () => setPanel(''))
  // Une copie gardée par le téléphone avant ce lot n'a pas ces listes.
  const parts = order.parts ?? []
  const purchases = order.purchases ?? []
  const takes = works && !!order.started_at && ['en_cours', 'en_attente', 'termine'].includes(order.status)
  const asks = works && canHere('purchase_request.create') && !['termine', 'cloture', 'annule'].includes(order.status)
  const open = (name: string) => { act.reset(); setPanel(panel === name ? '' : name) }
  if (parts.length === 0 && purchases.length === 0 && !takes && !asks) return null
  const unit = (part: Part) => (part.unit ? t(`inventory.units.${part.unit}`, { defaultValue: part.unit }) : undefined)
  return (
    <section className="space-y-3">
      <CardTitle>{t('maintenance.parts.title')}</CardTitle>
      {parts.length === 0 && <p className="text-sm text-neutral-600">{t('maintenance.parts.none')}</p>}
      <ul className="space-y-3">
        {parts.map((part) => (
          <li key={part.id} className="space-y-2">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <span>
                <strong className={Number(part.used) === 0 ? 'font-normal text-neutral-500 line-through' : undefined}>{part.label}</strong> · {quantity(part.used, unit(part))}
                <span className="block text-sm text-neutral-600">{[part.in_stock ? part.warehouse : t('maintenance.parts.outside'), Number(part.used) < Number(part.quantity) && t(part.in_stock ? 'maintenance.parts.givenBack' : 'maintenance.parts.notUsed', { quantity: quantity(Number(part.quantity) - Number(part.used), unit(part)) })].filter(Boolean).join(' · ')}</span>
              </span>
              {takes && Number(part.used) > 0 && <Button className="min-h-11" disabled={act.isPending} aria-label={t('maintenance.parts.returnNamed', { name: part.label })} onClick={() => open(part.id)}>{t('maintenance.parts.return')}</Button>}
            </div>
            {panel === part.id && (
              <Form pending={act.isPending} error={null} submit={t('maintenance.save')} onSubmit={(v) => act.mutate({ path: `parts/${part.id}`, method: 'PUT', body: { used: decimal(v.used) } })}>
                <Field name="used" inputMode="decimal" pattern={NUMBER} label={t('maintenance.parts.reallyUsed')} placeholder={t('maintenance.parts.zeroForAll')} required />
              </Form>
            )}
          </li>
        ))}
      </ul>
      {purchases.length > 0 && (
        <ul className="space-y-2">
          {purchases.map((row) => (
            <li key={row.id}>
              {t('maintenance.parts.asked', { items: row.label, number: row.number })}{' '}
              {row.arrived_at ? <Badge tone="good">{t('maintenance.parts.arrived', { date: moment(row.arrived_at) })}</Badge> : row.status && <Badge tone="info">{t(`purchasing.requests.statuses.${row.status}`, { defaultValue: row.status })}</Badge>}
            </li>
          ))}
        </ul>
      )}
      <div className="flex flex-wrap gap-2">
        {takes && <Button className="min-h-11" disabled={act.isPending} onClick={() => open('take')}>{t('maintenance.parts.add')}</Button>}
        {asks && <Button className="min-h-11" disabled={act.isPending} onClick={() => open('ask')}>{t('maintenance.parts.ask')}</Button>}
      </div>
      <ErrorMessage error={act.error} />
      {panel === 'take' && takes && <Take pending={act.isPending} onSend={act.mutate} />}
      {panel === 'ask' && asks && <Ask pending={act.isPending} onSend={act.mutate} />}
    </section>
  )
}

type Panel = { pending: boolean; onSend: (send: Send) => void }

function Take({ pending, onSend }: Panel) {
  const { t } = useTranslation()
  // La même clé à chaque essai : une réponse perdue ne sort pas la pièce deux fois.
  const [operation] = useState(() => crypto.randomUUID())
  const [item, setItem] = useState('')
  const [free, setFree] = useState(false)
  const found = useHereQuery<PartOptions>('maintenance/parts/options')
  if (!found.data) return found.error ? <ErrorMessage error={found.error} /> : <Loading />
  const items = found.data.items
  const chosen = items.find((i) => i.id === item)
  const outside = free || items.length === 0
  const unit = chosen ? t(`inventory.units.${chosen.unit}`, { defaultValue: chosen.unit }) : ''
  return (
    <Form pending={pending || (!outside && !chosen?.places.length)} error={null} submit={t(outside ? 'maintenance.parts.confirm' : 'maintenance.parts.takeOut')} onSubmit={(v) => onSend({
      path: 'parts',
      body: {
        operation_id: operation,
        quantity: decimal(v.quantity),
        ...(outside ? { label: v.label, unit_cost: v.unit_cost ? decimal(v.unit_cost) : null } : { item_id: item, warehouse_id: v.warehouse_id }),
      },
    })}>
      {items.length > 0 && <Tick label={t('maintenance.parts.freePart')} checked={free} onChange={setFree} />}
      {outside ? (
        <>
          <Field name="label" label={t('maintenance.parts.name')} maxLength={150} required />
          <Field name="unit_cost" inputMode="decimal" pattern={NUMBER} label={t('maintenance.parts.unitCost')} />
        </>
      ) : (
        <>
          <ChoiceField label={t('maintenance.parts.item')} value={item} onChange={setItem} choices={items.map((i) => ({ id: i.id, label: `${i.name} (${i.code})` }))} required />
          {chosen && chosen.places.length === 0 && <p role="alert">{t('maintenance.parts.outOfStock')}</p>}
          {chosen && chosen.places.length > 0 && (
            <Select name="warehouse_id" label={t('maintenance.parts.warehouse')}>
              {chosen.places.map((p) => <option key={p.warehouse_id} value={p.warehouse_id}>{t('maintenance.parts.left', { name: p.name, quantity: quantity(p.quantity, unit) })}</option>)}
            </Select>
          )}
        </>
      )}
      <Field name="quantity" inputMode="decimal" pattern={NUMBER} label={unit && !outside ? t('maintenance.parts.quantityIn', { unit }) : t('maintenance.parts.quantity')} defaultValue="1" required />
    </Form>
  )
}

function Ask({ pending, onSend }: Panel) {
  const { t } = useTranslation()
  const [operation] = useState(() => crypto.randomUUID())
  const [today] = useState(() => dayOf(new Date()))
  const [item, setItem] = useState('')
  const [free, setFree] = useState(false)
  const [urgent, setUrgent] = useState(false)
  const found = useHereQuery<PartOptions>('maintenance/parts/options')
  if (!found.data) return found.error ? <ErrorMessage error={found.error} /> : <Loading />
  const { items, departments } = found.data
  if (departments.length === 0) return <p>{t('maintenance.parts.noPurchasing')}</p>
  const outside = free || items.length === 0
  return (
    <Form pending={pending || (!outside && !item)} error={null} submit={t('maintenance.parts.sendAsk')} onSubmit={(v) => onSend({
      path: 'part-requests',
      body: {
        operation_id: operation,
        department_id: v.department_id,
        needed_on: v.needed_on,
        urgent,
        urgency_reason: v.urgency_reason ?? '',
        lines: [{ quantity: decimal(v.quantity), ...(outside ? { label: v.label } : { item_id: item }) }],
      },
    })}>
      {items.length > 0 && <Tick label={t('maintenance.parts.unknownItem')} checked={free} onChange={setFree} />}
      {outside
        ? <Field name="label" label={t('maintenance.parts.name')} maxLength={150} required />
        : <ChoiceField label={t('maintenance.parts.item')} value={item} onChange={setItem} choices={items.map((i) => ({ id: i.id, label: `${i.name} (${i.code})` }))} required />}
      <Field name="quantity" inputMode="decimal" pattern={NUMBER} label={t('maintenance.parts.quantity')} defaultValue="1" required />
      <Select name="department_id" label={t('maintenance.parts.department')}>{departments.map((d) => <option key={d.id} value={d.id}>{d.name}</option>)}</Select>
      <Field name="needed_on" type="date" min={today} label={t('maintenance.parts.neededOn')} required />
      <Tick label={t('maintenance.parts.urgent')} checked={urgent} onChange={setUrgent} />
      {urgent && <Field name="urgency_reason" label={t('maintenance.parts.urgencyReason')} maxLength={300} required />}
    </Form>
  )
}
