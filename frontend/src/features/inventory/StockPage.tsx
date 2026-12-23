import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { Badge, Button, CardTitle, Field, Form, LinkButton } from '@/components/ui'
import { useOrganisation, useOrgMutation } from '@/features/admin/api'
import { AdminPage, Select } from '@/features/admin/shared'
import { plain as fold } from '@/features/shell/nav'
import { amount } from '@/features/socle/billing'
import { EXPIRY_TONES, NUMBER, UNITS, decimal, plain, quantity, useStock, type StockItem } from './model'
import { ArchivedToggle, RowActions } from './shared'

/** Stock : ce qu'il reste, où, et ce que cela vaut (EF-INV-01, 04 et 05). */
export function StockPage() {
  const { t } = useTranslation()
  const { establishmentId, canHere } = useOrganisation()
  const [archived, setArchived] = useState(false)
  const [search, setSearch] = useState('')
  const [low, setLow] = useState(false)
  const [adding, setAdding] = useState(false)
  const [editing, setEditing] = useState<string | null>(null)
  const stock = useStock(archived)
  const title = t('menu.inventory.items')
  if (!establishmentId) return <AdminPage title={title}><p>{t('context.chooseEstablishment')}</p></AdminPage>
  const all = stock.data?.items ?? []
  const currency = stock.data?.currency ?? ''
  const rows = all.filter((i) => fold(`${i.name} ${i.code} ${i.family}`).includes(fold(search)) && (!low || i.low))
  const editable = canHere('stock_item.edit')
  return (
    <AdminPage title={title} loading={stock.isPending} error={stock.error}
      subtitle={stock.data && t('inventory.worth', { value: amount(stock.data.value, currency) })}
      actions={(
        <>
          {canHere('stock_movement.create') && all.length > 0 && <LinkButton to="/mouvements-stock?nouveau=1">{t('inventory.newMovement')}</LinkButton>}
          {editable && !adding && <Button variant="primary" onClick={() => setAdding(true)}>{t('inventory.newItem')}</Button>}
        </>
      )}>
      {adding && (
        <section>
          <CardTitle action={<Button onClick={() => setAdding(false)}>{t('common.cancel')}</Button>}>{t('inventory.newItem')}</CardTitle>
          <ItemForm families={families(all)} onDone={() => setAdding(false)} />
        </section>
      )}
      <div className="flex flex-wrap items-end gap-x-6 gap-y-3">
        <Field type="search" label={t('inventory.search')} value={search} onChange={(e) => setSearch(e.target.value)} />
        <label className="flex gap-2 pb-2"><input type="checkbox" checked={low} onChange={(e) => setLow(e.target.checked)} /> {t('inventory.onlyLow')}</label>
        <div className="pb-2"><ArchivedToggle checked={archived} onChange={setArchived} /></div>
      </div>
      {rows.length === 0 && <p>{t(all.length ? 'inventory.noMatch' : 'inventory.noItem')}</p>}
      <ul className="divide-y">
        {rows.map((item) => (
          <li key={item.id} className="space-y-3">
            <div className="flex flex-wrap items-start justify-between gap-3">
              <div className="space-y-1">
                <p className="flex flex-wrap items-center gap-2">
                  <Link className="font-semibold underline" to={`/mouvements-stock?article=${item.id}`}>{item.name}</Link>
                  <strong className="tabular-nums">{quantity(item.quantity, t(`inventory.units.${item.unit}`))}</strong>
                  {Number(item.quantity) < 0 ? <Badge tone="critical">{t('inventory.negative')}</Badge>
                    : item.low && <Badge tone="warning">{t('inventory.low')}</Badge>}
                  {item.next_expiry && item.expiry_state !== 'bon' && <Badge tone={EXPIRY_TONES[item.expiry_state]}>{t(item.expiry_state === 'perime' ? 'inventory.expiry.past' : 'inventory.expiry.on', { date: item.next_expiry })}</Badge>}
                  {item.status === 'archive' && <Badge>{t('inventory.archived')}</Badge>}
                </p>
                <p className="text-sm text-neutral-600">
                  {[item.code, item.family, ...item.levels.map((l) => `${l.warehouse_name} : ${quantity(l.quantity)}`)].filter(Boolean).join(' · ')}
                </p>
                <p className="text-sm text-neutral-600">
                  {item.average_cost === null ? t('inventory.noCost')
                    : t('inventory.cost', { cost: amount(item.average_cost, currency), unit: t(`inventory.units.${item.unit}`), value: amount(item.value, currency) })}
                </p>
              </div>
              {editable && <RowActions path="items" row={item} onEdit={() => setEditing(editing === item.id ? null : item.id)} />}
            </div>
            {editing === item.id && <ItemForm key={item.version} item={item} families={families(all)} onDone={() => setEditing(null)} />}
          </li>
        ))}
      </ul>
    </AdminPage>
  )
}

const families = (items: StockItem[]) => [...new Set(items.map((i) => i.family).filter(Boolean))].sort()

function ItemForm({ item, families: known, onDone }: { item?: StockItem; families: string[]; onDone: () => void }) {
  const { t } = useTranslation()
  const [unit, setUnit] = useState<string>(item?.unit ?? 'kg')
  const [packaging, setPackaging] = useState(item?.purchase_unit ?? '')
  const [dated, setDated] = useState(item?.tracks_expiry ?? false)
  const save = useOrgMutation<StockItem, Record<string, string>>((v) => ({
    path: item ? `inventory/items/${item.id}` : 'inventory/items',
    method: item ? 'PATCH' : 'POST',
    here: true,
    body: {
      ...(item ? { version: item.version } : { code: v.code }),
      name: v.name, family: v.family, unit,
      purchase_unit: packaging,
      purchase_factor: v.purchase_factor ? decimal(v.purchase_factor) : null,
      alert_threshold: v.alert_threshold ? decimal(v.alert_threshold) : null,
      tracks_expiry: dated, expiry_alert_days: dated && v.expiry_alert_days ? Number(v.expiry_alert_days) : null,
    },
  }), onDone)
  return (
    <Form onSubmit={save.mutate} pending={save.isPending} error={save.error} submit={t(item ? 'profile.save' : 'inventory.create')}>
      {!item && <Field name="code" label={t('inventory.code')} placeholder="RIZ" maxLength={30} pattern="[A-Za-z0-9_\-]+" required />}
      <Field name="name" label={t('inventory.name')} defaultValue={item?.name} maxLength={100} required />
      <Field name="family" label={t('inventory.family')} placeholder={t('inventory.familyExample')} list="stock-families" defaultValue={item?.family} maxLength={60} />
      <datalist id="stock-families" className="hidden">{known.map((f) => <option key={f} value={f} />)}</datalist>
      <Select label={t('inventory.unit')} value={unit} onChange={(e) => setUnit(e.target.value)}>
        {UNITS.map((u) => <option key={u} value={u}>{t(`inventory.unitNames.${u}`)}</option>)}
      </Select>
      <Field label={t('inventory.packaging')} placeholder={t('inventory.packagingExample')} value={packaging} maxLength={30} onChange={(e) => setPackaging(e.target.value)} />
      {packaging && (
        <Field name="purchase_factor" label={t('inventory.factor', { packaging, unit: t(`inventory.units.${unit}`) })} inputMode="decimal" pattern={NUMBER} required
          defaultValue={plain(item?.purchase_factor)} />
      )}
      <Field name="alert_threshold" label={t('inventory.threshold', { unit: t(`inventory.units.${unit}`) })} inputMode="decimal" pattern={NUMBER} defaultValue={plain(item?.alert_threshold)} />
      <div className="space-y-1">
        <label className="flex gap-2"><input type="checkbox" checked={dated} onChange={(e) => setDated(e.target.checked)} /> {t('inventory.expiry.track')}</label>
        <p className="text-sm text-neutral-600">{t(item?.tracks_expiry && !dated ? 'inventory.expiry.stopHelp' : 'inventory.expiry.trackHelp')}</p>
      </div>
      {dated && <Field name="expiry_alert_days" type="number" min={0} max={365} label={t('inventory.expiry.alertDays')} placeholder={t('inventory.expiry.alertDaysDefault')} defaultValue={item?.expiry_alert_days ?? ''} />}
    </Form>
  )
}
