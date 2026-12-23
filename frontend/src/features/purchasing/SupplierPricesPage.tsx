import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useSearchParams } from 'react-router'
import { Badge, Button, CardTitle, ErrorMessage, Field, Form, type Tone } from '@/components/ui'
import { useHereQuery, useOrganisation, useOrgMutation } from '@/features/admin/api'
import { AdminPage, Select } from '@/features/admin/shared'
import { NUMBER, decimal, plain, quantity, useStock } from '@/features/inventory/model'
import { plain as fold } from '@/features/shell/nav'
import { showDates } from '@/lib/dates'
import { days, figure, optional, useSetup, type Line, type Price, type Setup, type SupplierPage } from './model'

const TONES: Record<string, Tone> = { en_cours: 'good', a_venir: 'info' }

/** E133 : articles vendus par chaque fournisseur et prix convenus (Achats, 3.3 et 3.4). */
export function SupplierPricesPage() {
  const { t } = useTranslation()
  const { establishmentId, canHere } = useOrganisation()
  const [params, setParams] = useSearchParams()
  const [search, setSearch] = useState('')
  const [archived, setArchived] = useState(false)
  const [adding, setAdding] = useState(false)
  const supplier = params.get('fournisseur') ?? ''
  const lines = useHereQuery<Line[]>(`purchasing/supplier-items${archived ? '?archived=1' : ''}`)
  const setup = useSetup()
  const title = t('menu.purchasing.items')
  if (!establishmentId) return <AdminPage title={title}><p>{t('context.chooseEstablishment')}</p></AdminPage>
  const all = lines.data ?? []
  const sellers = [...new Map(all.map((l) => [l.supplier_id, l.supplier_name]))].sort((a, b) => a[1].localeCompare(b[1], 'fr'))
  const rows = all.filter((l) => (!supplier || l.supplier_id === supplier) && fold(`${l.item_name} ${l.item_code} ${l.reference}`).includes(fold(search)))
  const editable = canHere('supplier_price.edit')
  return (
    <AdminPage title={title} subtitle={t('purchasing.itemsHelp')} loading={lines.isPending || setup.isPending} error={lines.error ?? setup.error}
      actions={editable && !adding && <Button variant="primary" onClick={() => setAdding(true)}>{t('purchasing.addItem')}</Button>}>
      {adding && (
        <section>
          <CardTitle action={<Button onClick={() => setAdding(false)}>{t('common.cancel')}</Button>}>{t('purchasing.addItem')}</CardTitle>
          <AddLine supplier={supplier} onDone={() => setAdding(false)} />
        </section>
      )}
      <div className="grid gap-3 sm:grid-cols-2">
        <Select label={t('purchasing.supplier')} value={supplier} onChange={(e) => setParams(e.target.value ? { fournisseur: e.target.value } : {}, { replace: true })}>
          <option value="">{t('purchasing.allSuppliers')}</option>
          {supplier && !sellers.some(([id]) => id === supplier) && <option value={supplier}>{t('purchasing.supplier')}</option>}
          {sellers.map(([id, name]) => <option key={id} value={id}>{name}</option>)}
        </Select>
        <Field type="search" label={t('purchasing.searchItem')} value={search} onChange={(e) => setSearch(e.target.value)} />
      </div>
      <label className="flex gap-2"><input type="checkbox" checked={archived} onChange={(e) => setArchived(e.target.checked)} /> {t('purchasing.showArchived')}</label>
      {rows.length === 0 && <p>{t(all.length ? 'purchasing.noLineMatch' : 'purchasing.noLine')}</p>}
      <ul className="divide-y">{setup.data && rows.map((l) => <LineRow key={l.id} line={l} setup={setup.data} editable={editable} />)}</ul>
    </AdminPage>
  )
}

const packOf = (line: Line, unit: string) => line.purchase_unit || unit

function LineRow({ line, setup, editable }: { line: Line; setup: Setup; editable: boolean }) {
  const { t } = useTranslation()
  const { canHere } = useOrganisation()
  const [open, setOpen] = useState<'edit' | 'prices' | null>(null)
  const unit = t(`inventory.units.${line.unit}`)
  const pack = packOf(line, unit)
  const name = `${line.item_name} (${line.supplier_name})`
  const alive = line.status === 'actif'
  const status = useOrgMutation(() => ({ path: `purchasing/supplier-items/${line.id}/${alive ? 'archive' : 'reactivate'}`, here: true }))
  const usable = editable && alive && line.supplier_status === 'actif'
  return (
    <li className="space-y-3">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="space-y-1">
          <p className="flex flex-wrap items-center gap-2">
            <strong>{line.item_name}</strong>
            <Link className="underline" to={`/fournisseurs/${line.supplier_id}`}>{line.supplier_name}</Link>
            {line.is_preferred && <Badge tone="info">{t('purchasing.preferred')}</Badge>}
            {line.supplier_status === 'bloque' && <Badge tone="critical">{t('purchasing.statuses.bloque')}</Badge>}
            {!alive && <Badge>{t('purchasing.archived')}</Badge>}
            {line.item_archived && <Badge>{t('purchasing.itemArchived')}</Badge>}
          </p>
          {canHere('supplier_price.view') && (
            <p>
              {line.current ? (
                <>
                  <strong className="tabular-nums">{t('purchasing.current', { price: figure(line.current.price), currency: line.current.currency, unit: pack })}</strong>
                  {Number(line.factor) !== 1 && <span className="text-neutral-600"> · {t('purchasing.perUnit', { price: figure(line.current.unit_price), currency: line.current.currency, unit })}</span>}
                </>
              ) : t('purchasing.noPrice')}
            </p>
          )}
          <p className="text-sm text-neutral-600">
            {[
              line.purchase_unit && t('purchasing.pack', { unit: line.purchase_unit, factor: quantity(line.factor!, unit) }),
              line.reference && t('purchasing.ref', { reference: line.reference }),
              line.minimum && `${t('purchasing.minimum')} : ${quantity(line.minimum)}`,
              line.multiple && `${t('purchasing.multiple')} ${quantity(line.multiple)}`,
              line.is_weighed && t('purchasing.weighed'),
              line.is_cold && t('purchasing.cold'),
            ].filter(Boolean).join(' · ')}
          </p>
        </div>
        <div className="flex flex-wrap gap-2">
          {canHere('supplier_price.view') && <Button aria-expanded={open === 'prices'} aria-label={t('purchasing.pricesNamed', { name })} onClick={() => setOpen(open === 'prices' ? null : 'prices')}>{t('purchasing.prices')}</Button>}
          {usable && <Button aria-label={t('purchasing.editNamed', { name })} onClick={() => setOpen(open === 'edit' ? null : 'edit')}>{t('purchasing.edit')}</Button>}
          {editable && <Button disabled={status.isPending} aria-label={t(alive ? 'purchasing.archiveNamed' : 'purchasing.reactivateNamed', { name })} onClick={() => status.mutate(undefined)}>{t(alive ? 'purchasing.archive' : 'purchasing.reactivate')}</Button>}
        </div>
      </div>
      <ErrorMessage error={status.error} />
      {open === 'edit' && <EditLine key={line.version} line={line} onDone={() => setOpen(null)} />}
      {open === 'prices' && <Prices line={line} pack={pack} setup={setup} editable={usable} />}
    </li>
  )
}

/** Champs communs à la création et à la modification. */
function LineFields({ line, unit }: { line?: Partial<Line>; unit: string }) {
  const { t } = useTranslation()
  const [pack, setPack] = useState(line?.purchase_unit ?? '')
  return (
    <>
      <Field name="purchase_unit" label={t('purchasing.unitName')} placeholder={t('purchasing.unitExample')} title={t('purchasing.unitHelp')} value={pack} maxLength={30} onChange={(e) => setPack(e.target.value)} />
      {pack.trim() && <Field name="factor" inputMode="decimal" pattern={NUMBER} label={t('purchasing.factor', { unit })} defaultValue={line?.purchase_unit ? plain(line.factor) : ''} required />}
      <Field name="reference" label={t('purchasing.reference')} defaultValue={line?.reference} maxLength={60} />
      <Field name="minimum" inputMode="decimal" pattern={NUMBER} label={t('purchasing.minimum')} defaultValue={plain(line?.minimum)} />
      <Field name="multiple" inputMode="decimal" pattern={NUMBER} label={t('purchasing.multiple')} defaultValue={plain(line?.multiple)} />
      <Field name="lead_time_days" type="number" min={0} max={365} label={t('purchasing.leadTime')} defaultValue={line?.lead_time_days ?? ''} />
      <label className="flex gap-2 text-sm"><input type="checkbox" name="is_weighed" defaultChecked={line?.is_weighed} /> {t('purchasing.weighed')}</label>
      <label className="flex gap-2 text-sm"><input type="checkbox" name="is_cold" defaultChecked={line?.is_cold} /> {t('purchasing.cold')}</label>
      <label className="flex gap-2 text-sm"><input type="checkbox" name="is_preferred" defaultChecked={line?.is_preferred} /> {t('purchasing.makePreferred')}</label>
    </>
  )
}

const readLine = (v: Record<string, string>) => ({
  purchase_unit: v.purchase_unit, factor: v.factor ? decimal(v.factor) : '1', reference: v.reference, minimum: optional(v.minimum), multiple: optional(v.multiple),
  lead_time_days: days(v.lead_time_days), is_weighed: v.is_weighed === 'on', is_cold: v.is_cold === 'on', is_preferred: v.is_preferred === 'on',
})

function AddLine({ supplier, onDone }: { supplier: string; onDone: () => void }) {
  const { t } = useTranslation()
  const [itemId, setItemId] = useState('')
  const stock = useStock()
  const [q, setQ] = useState('')
  const suppliers = useHereQuery<SupplierPage>(`purchasing/suppliers?${new URLSearchParams({ page_size: '100', page: '1', q })}`)
  const save = useOrgMutation<Line, Record<string, unknown>>((body) => ({ path: 'purchasing/supplier-items', body, here: true }), onDone)
  const item = stock.data?.items.find((i) => i.id === itemId)
  return (
    <>
      <ErrorMessage error={stock.error ?? suppliers.error} />
      {/* Au-delà de cent fournisseurs, la recherche réduit la liste. */}
      {(q || suppliers.data?.next) && <Field type="search" label={t('purchasing.search')} value={q} onChange={(e) => setQ(e.target.value)} />}
      {suppliers.data && (
        <Form pending={save.isPending} error={save.error} submit={t('purchasing.create')} onSubmit={(v) => save.mutate({ supplier_id: v.supplier_id, stock_item_id: itemId, ...readLine(v) })}>
          <Select name="supplier_id" label={t('purchasing.supplier')} defaultValue={supplier} required>
            <option value="">{t('purchasing.choose')}</option>
            {suppliers.data.results.filter((s) => s.status === 'actif').map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}
          </Select>
          <Select label={t('purchasing.item')} value={itemId} required onChange={(e) => setItemId(e.target.value)}>
            <option value="">{t('purchasing.choose')}</option>
            {stock.data?.items.map((i) => <option key={i.id} value={i.id}>{i.name}</option>)}
          </Select>
          {/* Le conditionnement de la fiche de stock est proposé ; chaque fournisseur peut avoir le sien. */}
          {item && <LineFields key={item.id} line={{ purchase_unit: item.purchase_unit, factor: item.purchase_factor ?? undefined }} unit={t(`inventory.units.${item.unit}`)} />}
        </Form>
      )}
    </>
  )
}

function EditLine({ line, onDone }: { line: Line; onDone: () => void }) {
  const { t } = useTranslation()
  const save = useOrgMutation<Line, Record<string, string>>((v) => ({
    path: `purchasing/supplier-items/${line.id}`, method: 'PATCH', here: true, body: { version: line.version, ...readLine(v) },
  }), onDone)
  return <Form pending={save.isPending} error={save.error} submit={t('purchasing.save')} onSubmit={save.mutate}><LineFields line={line} unit={t(`inventory.units.${line.unit}`)} /></Form>
}

function Prices({ line, pack, setup, editable }: { line: Line; pack: string; setup: Setup; editable: boolean }) {
  const { t } = useTranslation()
  const [ending, setEnding] = useState<string | null>(null)
  const add = useOrgMutation<Line, Record<string, string>>((v) => ({
    path: `purchasing/supplier-items/${line.id}/prices`, here: true,
    body: { price: decimal(v.price), currency: v.currency, from_quantity: v.from_quantity ? decimal(v.from_quantity) : '0', starts_on: v.starts_on, ends_on: v.ends_on || null, everywhere: v.everywhere === 'on' },
  }))
  const end = useOrgMutation<Line, { id: string; on: string }>(({ id, on }) => ({ path: `purchasing/supplier-prices/${id}/end`, here: true, body: { ends_on: on } }), () => setEnding(null))
  const period = (p: Price) => showDates(p.ends_on ? t('purchasing.period', { start: p.starts_on, end: p.ends_on }) : t(p.state === 'a_venir' ? 'purchasing.starting' : 'purchasing.since', { start: p.starts_on }))
  return (
    <div className="space-y-4 rounded border border-neutral-200 p-4">
      {line.prices.length === 0 && <p>{t('purchasing.noPrice')}</p>}
      <ul className="divide-y">
        {line.prices.map((p) => (
          <li key={p.id} className="space-y-2 py-2">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <p className="flex flex-wrap items-center gap-2">
                <strong className="tabular-nums">{t('purchasing.current', { price: figure(p.price), currency: p.currency, unit: pack })}</strong>
                <Badge tone={TONES[p.state]}>{t(`purchasing.states.${p.state}`)}</Badge>
                {p.everywhere && <Badge>{t('purchasing.group')}</Badge>}
                <span className="text-sm text-neutral-600">{[period(p), Number(p.from_quantity) > 0 && t('purchasing.from', { quantity: quantity(p.from_quantity!, pack) })].filter(Boolean).join(' · ')}</span>
              </p>
              {editable && p.state !== 'passe' && ending !== p.id && (
                <Button aria-label={t('purchasing.endNamed', { price: figure(p.price), currency: p.currency })} onClick={() => setEnding(p.id)}>{t('purchasing.end')}</Button>
              )}
            </div>
            {ending === p.id && (
              <Form pending={end.isPending} error={end.error} submit={t('purchasing.end')} onSubmit={(v) => end.mutate({ id: p.id, on: v.on })}>
                <Field name="on" type="date" label={t('purchasing.lastDay')} defaultValue={setup.today} required />
                <Button onClick={() => setEnding(null)}>{t('common.cancel')}</Button>
              </Form>
            )}
          </li>
        ))}
      </ul>
      {editable && (
        <>
          <h3 className="font-semibold">{t('purchasing.newPrice')}</h3>
          <p className="text-sm text-neutral-600">{t('purchasing.addPriceHelp')}</p>
          {/* Le nombre de prix dans la clé : le formulaire se vide une fois le prix ajouté. */}
          <Form key={line.prices.length} pending={add.isPending} error={add.error} submit={t('purchasing.addPrice')} onSubmit={add.mutate}>
            <Field name="price" inputMode="decimal" pattern={NUMBER} label={`${t('purchasing.price')} / ${pack}`} required />
            <Select name="currency" label={t('establishment.currency')} defaultValue={line.current?.currency ?? setup.currency}>
              {setup.currencies.map((c) => <option key={c} value={c}>{c}</option>)}
            </Select>
            <Field name="from_quantity" inputMode="decimal" pattern={NUMBER} label={t('purchasing.fromQuantity')} placeholder="0" />
            <Field name="starts_on" type="date" label={t('purchasing.startsOn')} defaultValue={setup.today} required />
            <Field name="ends_on" type="date" label={t('purchasing.endsOn')} />
            <label className="flex gap-2 text-sm"><input type="checkbox" name="everywhere" /> {t('purchasing.groupHelp')}</label>
          </Form>
        </>
      )}
    </div>
  )
}
