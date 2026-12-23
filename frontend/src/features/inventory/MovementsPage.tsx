import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useSearchParams } from 'react-router'
import { Badge, Button, CardTitle, ErrorMessage, Field, type Tone } from '@/components/ui'
import { useHereQuery, useOrganisation, useOrgMutation } from '@/features/admin/api'
import { ApiError } from '@/api/client'
import { AdminPage, Select } from '@/features/admin/shared'
import { showDates } from '@/lib/dates'
import { amount } from '@/features/socle/billing'
import { KINDS, MANUAL, NUMBER, decimal, quantity, useBatches, useStock, useWarehouses, type Movement, type MovementPage, type StockItem } from './model'

const TONES: Record<string, Tone> = { entree: 'good', perte: 'critical', transfert: 'info', retour: 'info' }

/** Mouvements : historique complet, et saisie du magasinier (EF-INV-03 et 04). */
export function MovementsPage() {
  const { t } = useTranslation()
  const { establishmentId, canHere } = useOrganisation()
  const [params, setParams] = useSearchParams()
  const [page, setPage] = useState(1)
  const [correcting, setCorrecting] = useState<string | null>(null)
  const [item, warehouse, kind] = ['article', 'depot', 'sorte'].map((name) => params.get(name) ?? '')
  const list = useHereQuery<MovementPage>(`inventory/movements?${new URLSearchParams({ item, warehouse, kind, page: String(page) })}`)
  const stock = useStock(true)
  const warehouses = useWarehouses(true)
  const title = t('menu.inventory.movements')
  if (!establishmentId) return <AdminPage title={title}><p>{t('context.chooseEstablishment')}</p></AdminPage>
  const adding = params.has('nouveau')
  function set(name: string, value: string) {
    const next = new URLSearchParams(params)
    if (value) next.set(name, value)
    else next.delete(name)
    setParams(next, { replace: true })
    setPage(1)
  }
  function close() {
    const next = new URLSearchParams(params)
    for (const name of ['nouveau', 'lot', 'quantite']) next.delete(name)
    setParams(next, { replace: true })
  }
  const currency = stock.data?.currency ?? ''
  const mayWrite = canHere('stock_movement.create')
  return (
    <AdminPage title={title} loading={list.isPending || stock.isPending || warehouses.isPending} error={list.error ?? stock.error ?? warehouses.error}
      actions={mayWrite && !adding && <Button variant="primary" onClick={() => set('nouveau', '1')}>{t('inventory.newMovement')}</Button>}>
      {adding && mayWrite && stock.data && warehouses.data && (
        <section>
          <CardTitle action={<Button onClick={close}>{t('common.cancel')}</Button>}>{t('inventory.newMovement')}</CardTitle>
          <MovementForm items={stock.data.items.filter((i) => i.status === 'actif')} currency={currency} first={item} start={{ kind: params.get('nouveau') ?? '', place: warehouse, batch: params.get('lot') ?? '', quantity: params.get('quantite') ?? '' }}
            warehouses={warehouses.data.filter((w) => w.status === 'actif')} onDone={close} />
        </section>
      )}
      <div className="grid gap-3 sm:grid-cols-3">
        <Select label={t('inventory.item')} value={item} onChange={(e) => set('article', e.target.value)}>
          <option value="">{t('common.all')}</option>
          {stock.data?.items.map((i) => <option key={i.id} value={i.id}>{i.name}</option>)}
        </Select>
        <Select label={t('inventory.warehouse')} value={warehouse} onChange={(e) => set('depot', e.target.value)}>
          <option value="">{t('common.all')}</option>
          {warehouses.data?.map((w) => <option key={w.id} value={w.id}>{w.name}</option>)}
        </Select>
        <Select label={t('inventory.kind')} value={kind} onChange={(e) => set('sorte', e.target.value)}>
          <option value="">{t('common.all')}</option>
          {KINDS.map((k) => <option key={k} value={k}>{t(`inventory.kinds.${k}`)}</option>)}
        </Select>
      </div>
      {list.data?.results.length === 0 && <p>{t('inventory.noMovement')}</p>}
      <ul className="divide-y">
        {list.data?.results.map((m) => (
          <li key={m.id} className="space-y-2">
            <div className="flex flex-wrap items-start justify-between gap-3">
              <div className="space-y-1">
                <p className="flex flex-wrap items-center gap-2">
                  <Badge tone={TONES[m.kind]}>{t(`inventory.kinds.${m.kind}`)}</Badge>
                  <strong>{m.item_name}</strong>
                  <span className="tabular-nums">{Number(m.quantity) > 0 && '+'}{quantity(m.quantity, t(`inventory.units.${m.unit}`))}</span>
                  {Number(m.shortage) > 0 && <Badge tone="critical">{t('inventory.shortage', { quantity: quantity(m.shortage!, t(`inventory.units.${m.unit}`)) })}</Badge>}
                  {m.reverses_id && <Badge>{t('inventory.correction')}</Badge>}
                  {m.reversed && <Badge>{t('inventory.corrected')}</Badge>}
                </p>
                <p className="text-sm text-neutral-600">
                  {[
                    m.warehouse_name,
                    t('inventory.balance', { quantity: quantity(m.balance) }),
                    m.value !== null && amount(Math.abs(Number(m.value)), currency),
                    m.reason, m.reference,
                  ].filter(Boolean).join(' · ')}
                </p>
                {m.batches.length > 0 && (
                  <p className="text-sm text-neutral-600">
                    {m.batches.map((b) => [t('inventory.expiry.taken', { quantity: quantity(b.quantity, t(`inventory.units.${m.unit}`)), date: b.expires_on }), b.lot && t('inventory.expiry.lotNamed', { lot: b.lot })].filter(Boolean).join(', ')).join(' ; ')}
                  </p>
                )}
                <p className="text-sm text-neutral-600">{new Date(m.created_at).toLocaleString('fr-FR')} · {m.by ?? t('inventory.automatic')}</p>
              </div>
              {mayWrite && m.reversible && correcting !== m.id && (
                <Button aria-label={t('inventory.correctNamed', { name: m.item_name })} onClick={() => setCorrecting(m.id)}>{t('inventory.correct')}</Button>
              )}
            </div>
            {correcting === m.id && <Correction movement={m} onDone={() => setCorrecting(null)} />}
          </li>
        ))}
      </ul>
      {list.data && (page > 1 || list.data.next) && (
        <div className="flex gap-2">
          <Button disabled={page === 1} onClick={() => setPage(page - 1)}>{t('common.previous')}</Button>
          <Button disabled={!list.data.next} onClick={() => setPage(page + 1)}>{t('common.next')}</Button>
        </div>
      )}
    </AdminPage>
  )
}

/** Un mouvement ne se modifie pas : un mouvement inverse l'annule (RG-INV-02). */
function Correction({ movement, onDone }: { movement: Movement; onDone: () => void }) {
  const { t } = useTranslation()
  const [reason, setReason] = useState('')
  const save = useOrgMutation(() => ({ path: `inventory/movements/${movement.id}/reverse`, here: true, body: { reason } }), onDone)
  return (
    <form className="space-y-3" onSubmit={(e) => { e.preventDefault(); save.mutate(undefined) }}>
      <p className="text-sm text-neutral-600">{t(movement.kind === 'transfert' ? 'inventory.correctTransferHelp' : 'inventory.correctHelp')}</p>
      <Field label={t('inventory.reason')} required maxLength={300} value={reason} onChange={(e) => setReason(e.target.value)} />
      <ErrorMessage error={save.error} />
      <div className="flex gap-2">
        <Button type="submit" disabled={save.isPending}>{t('inventory.confirmCorrection')}</Button>
        <Button onClick={onDone}>{t('common.cancel')}</Button>
      </div>
    </form>
  )
}

type Line = { item_id: string; quantity: string; packaged: boolean; unit_price: string; lot: string; expires_on: string; batch_id: string }

function MovementForm({ items, warehouses, currency, first, start, onDone }: {
  items: StockItem[]
  warehouses: { id: string; name: string; is_default: boolean }[]
  currency: string
  first: string
  /** Demandé par l'écran des péremptions : une perte, ce dépôt, ce lot. */
  start: { kind: string; place: string; batch: string; quantity: string }
  onDone: () => void
}) {
  const { t } = useTranslation()
  const empty = (id = ''): Line => ({ item_id: id, quantity: '', packaged: !!items.find((i) => i.id === id)?.purchase_unit, unit_price: '', lot: '', expires_on: '', batch_id: '' })
  const [kind, setKind] = useState<(typeof MANUAL)[number]>(MANUAL.find((k) => k === start.kind) ?? 'entree')
  const [place, setPlace] = useState(warehouses.find((w) => w.id === start.place)?.id ?? warehouses.find((w) => w.is_default)?.id ?? warehouses[0]?.id ?? '')
  const [target, setTarget] = useState('')
  const [lines, setLines] = useState<Line[]>([{ ...empty(items.some((i) => i.id === first) ? first : ''), ...(start.batch ? { batch_id: start.batch, quantity: start.quantity, packaged: false } : {}) }])
  const [header, setHeader] = useState({ reason: '', reference: '', fees: '' })
  // Le même envoi, répété après une coupure, ne compte qu'une fois.
  const [operation] = useState(() => crypto.randomUUID())
  const entry = kind === 'entree'
  const tracked = (id: string) => !!items.find((i) => i.id === id)?.tracks_expiry
  const batches = useBatches(!entry && lines.some((l) => tracked(l.item_id)))
  const lots = (id: string) => (batches.data?.rows ?? []).filter((b) => b.id && b.item_id === id && b.warehouse_id === place)
  const save = useOrgMutation<Movement[], boolean>((confirm_expiry) => ({
    path: 'inventory/movements',
    here: true,
    body: {
      operation_id: operation, kind, warehouse_id: place, target_id: kind === 'transfert' ? target : null,
      reason: header.reason, reference: header.reference,
      ...(confirm_expiry ? { confirm_expiry } : {}),
      ...(entry && header.fees ? { fees: decimal(header.fees) } : {}),
      lines: lines.map((l) => ({
        item_id: l.item_id, quantity: decimal(l.quantity), packaged: l.packaged,
        ...(entry ? { unit_price: decimal(l.unit_price) } : {}),
        ...(entry && tracked(l.item_id) ? { lot: l.lot, expires_on: l.expires_on } : {}),
        ...(!entry && l.batch_id ? { batch_id: l.batch_id } : {}),
      })),
    },
  }), onDone)
  const near = save.error instanceof ApiError && save.error.code === 'PEREMPTION_PROCHE'
  /** Un lot n'est que dans un dépôt : en changer annule le choix. */
  function move(id: string) {
    setPlace(id)
    setLines(lines.map((l) => ({ ...l, batch_id: '' })))
  }
  // Ce qui a été refusé n'est plus ce qui est à l'écran : la confirmation se redemande.
  const set = (index: number, change: Partial<Line>) => { if (near) save.reset(); setLines(lines.map((l, i) => (i === index ? { ...l, ...change } : l))) }
  const total = lines.reduce((sum, l) => sum + (Number(decimal(l.quantity)) || 0) * (Number(decimal(l.unit_price)) || 0), Number(decimal(header.fees)) || 0)
  return (
    <form className="space-y-4" onSubmit={(e) => { e.preventDefault(); save.mutate(false) }}>
      <div role="group" aria-label={t('inventory.kind')} className="tabs">
        {MANUAL.map((k) => <button key={k} type="button" aria-pressed={kind === k} className="tab min-h-11" onClick={() => setKind(k)}>{t(`inventory.kinds.${k}`)}</button>)}
      </div>
      <div className="grid gap-4 sm:grid-cols-2">
        <Select label={t(kind === 'transfert' ? 'inventory.fromWarehouse' : 'inventory.warehouse')} value={place} onChange={(e) => move(e.target.value)}>
          {warehouses.map((w) => <option key={w.id} value={w.id}>{w.name}</option>)}
        </Select>
        {kind === 'transfert' && (
          <Select label={t('inventory.toWarehouse')} value={target} required onChange={(e) => setTarget(e.target.value)}>
            <option value="" disabled>{t('inventory.choose')}</option>
            {warehouses.filter((w) => w.id !== place).map((w) => <option key={w.id} value={w.id}>{w.name}</option>)}
          </Select>
        )}
        <Field label={t(kind === 'sortie' || kind === 'perte' ? 'inventory.reason' : 'inventory.optionalReason')} maxLength={300}
          required={kind === 'sortie' || kind === 'perte'} value={header.reason} onChange={(e) => setHeader({ ...header, reason: e.target.value })} />
        {entry && <Field label={t('inventory.reference')} maxLength={60} value={header.reference} onChange={(e) => setHeader({ ...header, reference: e.target.value })} />}
        {entry && <Field label={t('inventory.fees', { currency })} inputMode="decimal" pattern={NUMBER} value={header.fees} onChange={(e) => setHeader({ ...header, fees: e.target.value })} />}
      </div>
      <fieldset className="space-y-3">
        <legend className="text-sm font-medium text-neutral-700">{t('inventory.lines')}</legend>
        {lines.map((l, i) => {
          const item = items.find((x) => x.id === l.item_id)
          const unit = item ? (l.packaged ? item.purchase_unit : t(`inventory.units.${item.unit}`)) : ''
          return (
            <div key={i} role="group" aria-label={t('inventory.lineN', { n: i + 1 })} className="flex flex-wrap items-end gap-3">
              <Select label={t('inventory.item')} value={l.item_id} required onChange={(e) => set(i, empty(e.target.value))}>
                <option value="" disabled>{t('inventory.choose')}</option>
                {items.filter((x) => x.id === l.item_id || x.tracks_expiry || !lines.some((o) => o.item_id === x.id)).map((x) => <option key={x.id} value={x.id}>{x.name}</option>)}
              </Select>
              {item?.purchase_unit && (
                <Select label={t('inventory.countedIn')} value={l.packaged ? '1' : ''} onChange={(e) => set(i, { packaged: !!e.target.value })}>
                  <option value="1">{t('inventory.packagingOf', { packaging: item.purchase_unit, quantity: quantity(item.purchase_factor!, t(`inventory.units.${item.unit}`)) })}</option>
                  <option value="">{t(`inventory.unitNames.${item.unit}`)}</option>
                </Select>
              )}
              <Field label={unit ? t('inventory.quantityIn', { unit }) : t('inventory.quantity')} inputMode="decimal" pattern={NUMBER} required value={l.quantity} onChange={(e) => set(i, { quantity: e.target.value })} />
              {entry && <Field label={unit ? t('inventory.priceFor', { unit, currency }) : t('inventory.price', { currency })} inputMode="decimal" pattern={NUMBER} required value={l.unit_price} onChange={(e) => set(i, { unit_price: e.target.value })} />}
              {entry && item?.tracks_expiry && (
                <>
                  <Field type="date" label={t('inventory.expiry.date')} required value={l.expires_on} onChange={(e) => set(i, { expires_on: e.target.value })} />
                  <Field label={t('inventory.expiry.lot')} maxLength={40} value={l.lot} onChange={(e) => set(i, { lot: e.target.value })} />
                </>
              )}
              {!entry && item?.tracks_expiry && (lots(item.id).length > 0 || l.batch_id) && (
                <Select label={t('inventory.expiry.which')} value={l.batch_id} onChange={(e) => set(i, { batch_id: e.target.value })}>
                  <option value="">{t('inventory.expiry.soonest')}</option>
                  {lots(item.id).map((b) => <option key={b.id} value={b.id!}>{showDates([b.expires_on, b.lot, quantity(b.quantity, t(`inventory.units.${item.unit}`))].filter(Boolean).join(' · '))}</option>)}
                </Select>
              )}
              {lines.length > 1 && <Button aria-label={t('inventory.removeLine', { n: i + 1 })} onClick={() => setLines(lines.filter((_, j) => j !== i))}>{t('inventory.remove')}</Button>}
            </div>
          )
        })}
        {(lines.length < items.length || items.some((i) => i.tracks_expiry)) && <Button onClick={() => setLines([...lines, empty()])}>{t('inventory.addLine')}</Button>}
      </fieldset>
      {entry && <p>{t('inventory.total', { total: amount(total, currency) })} <span className="text-sm text-neutral-600">{t('inventory.priceHelp')}</span></p>}
      <ErrorMessage error={save.error} />
      {near
        ? <Button variant="primary" disabled={save.isPending} onClick={() => save.mutate(true)}>{t('inventory.expiry.accept')}</Button>
        : <Button type="submit" disabled={save.isPending}>{t(`inventory.save.${kind}`)}</Button>}
    </form>
  )
}
