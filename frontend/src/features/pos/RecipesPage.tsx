import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import type { components } from '@/api/schema'
import { Badge, Button, Field } from '@/components/ui'
import { useHereQuery, useOrganisation, useOrgMutation } from '@/features/admin/api'
import { AdminPage, Select } from '@/features/admin/shared'
import { plain } from '@/features/shell/nav'
import { amount } from '@/features/socle/billing'
import { ErrorMessage } from './shared'

type Schemas = components['schemas']
type Book = Schemas['RecipeBook']
type Dish = Schemas['DishRecipe']
type Choice = Schemas['OptionRecipe']
type Ingredient = Schemas['RecipeStockItem']
type Line = { stock_item_id: string; quantity: string; unit: string }

const TABS = ['items', 'options'] as const

/** Recettes : ce qu'un plat sort du stock, ce qu'il coûte et ce qu'il laisse (EF-POS-06, EF-INV-12). */
export function RecipesPage() {
  const { t } = useTranslation()
  const { establishmentId, canHere } = useOrganisation()
  const [tab, setTab] = useState<(typeof TABS)[number]>('items')
  const [search, setSearch] = useState('')
  const [missing, setMissing] = useState(false)
  const [editing, setEditing] = useState<string | null>(null)
  const book = useHereQuery<Book>('pos/recipes')
  const title = t('menu.pos.recipes')
  if (!establishmentId) return <AdminPage title={title}><p>{t('context.chooseEstablishment')}</p></AdminPage>
  if (!book.data) return <AdminPage title={title} loading={book.isPending} error={book.error}>{null}</AdminPage>
  const { active, currency, stock_items: stock } = book.data
  if (!active) return <AdminPage title={title}><p>{t('pos.recipes.inactive')}</p></AdminPage>
  const editable = canHere('recipe.edit')
  const shown = <T extends { name: string; lines: unknown[] }>(rows: T[]) =>
    rows.filter((r) => plain(r.name).includes(plain(search)) && (!missing || !r.lines.length))
  const row = (r: Dish | Choice, path: string, removal = false) => (
    <li key={r.id} className="space-y-3">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="space-y-1">
          <p className="flex flex-wrap items-center gap-2">
            <strong>{r.name}</strong>
            <span className="text-sm text-neutral-600">{'category_name' in r ? r.category_name : r.group_name}</span>
            {!r.lines.length && <Badge>{t('pos.recipes.none')}</Badge>}
            {r.lines.length > 0 && !r.complete && <Badge tone="warning">{t('pos.recipes.incomplete')}</Badge>}
          </p>
          <p className="text-sm text-neutral-600">{r.lines.map((l) => told(l, stock, t)).join(', ')}</p>
          {r.cost !== null && (
            <p className="text-sm tabular-nums">
              {t('pos.recipes.cost', { cost: amount(r.cost, currency) })}
              {'margin' in r && r.margin !== null && ` · ${t('pos.recipes.margin', { margin: amount(r.margin, currency), price: amount(r.price_ht, currency), ratio: Number(r.ratio).toLocaleString('fr-FR') })}`}
            </p>
          )}
        </div>
        {editable && <Button aria-label={t('pos.recipes.editNamed', { name: r.name })} onClick={() => setEditing(editing === r.id ? null : r.id)}>{t(r.lines.length ? 'pos.edit' : 'pos.recipes.write')}</Button>}
      </div>
      {editing === r.id && <RecipeForm key={r.version} path={path} row={r} removal={removal} stock={stock} onDone={() => setEditing(null)} />}
    </li>
  )
  return (
    <AdminPage title={title} subtitle={t('pos.recipes.help')}>
      <div role="tablist" className="tabs">
        {TABS.map((name) => (
          <button key={name} type="button" role="tab" aria-selected={tab === name} className="tab" onClick={() => setTab(name)}>{t(`pos.tabs.${name}`)}</button>
        ))}
      </div>
      {!stock.some((s) => s.active) && <p>{t('pos.recipes.noStock')}</p>}
      <div className="flex flex-wrap items-end gap-x-6 gap-y-3">
        <Field type="search" label={t('pos.searchItem')} value={search} onChange={(e) => setSearch(e.target.value)} />
        <label className="flex gap-2 pb-2"><input type="checkbox" checked={missing} onChange={(e) => setMissing(e.target.checked)} /> {t('pos.recipes.onlyMissing')}</label>
      </div>
      <ul className="divide-y">
        {tab === 'items' && shown(book.data.items).map((r) => row(r, `pos/menu-items/${r.id}/recipe`))}
        {tab === 'options' && shown(book.data.options).map((r) => row(r, `pos/options/${r.id}/recipe`, r.removal))}
      </ul>
    </AdminPage>
  )
}

/** « 300 g de Poulet cru » ; pour un retrait, le seul nom de ce qui s'enlève. */
function told(line: Schemas['RecipeLine'], stock: Ingredient[], t: ReturnType<typeof useTranslation>['t']) {
  const name = stock.find((s) => s.id === line.stock_item_id)?.name ?? '—'
  if (line.quantity === null) return t('pos.recipes.without', { name })
  const quantity = Number(line.quantity).toLocaleString('fr-FR', { maximumFractionDigits: 6 })
  return `${quantity} ${t(`inventory.units.${line.unit}`)} ${name}`
}

function RecipeForm({ path, row, removal, stock, onDone }: { path: string; row: Dish | Choice; removal: boolean; stock: Ingredient[]; onDone: () => void }) {
  const { t } = useTranslation()
  const [lines, setLines] = useState<Line[]>(row.lines.map((l) => ({ ...l, quantity: l.quantity === null ? '' : String(Number(l.quantity)) })))
  const save = useOrgMutation(() => ({
    path, method: 'PUT', here: true,
    body: {
      version: row.version,
      lines: lines.map((l) => (removal ? { stock_item_id: l.stock_item_id } : { ...l, quantity: l.quantity.trim().replace(',', '.') })),
    },
  }), onDone)
  const set = (index: number, change: Partial<Line>) => setLines(lines.map((l, i) => (i === index ? { ...l, ...change } : l)))
  const nameOf = (id: string) => stock.find((s) => s.id === id)?.name ?? '—'
  const free = stock.filter((s) => s.active && !lines.some((l) => l.stock_item_id === s.id))
  return (
    <form className="space-y-3" onSubmit={(e) => { e.preventDefault(); save.mutate(undefined) }}>
      <p className="text-sm text-neutral-600">{t(removal ? 'pos.recipes.removalHelp' : 'pos.recipes.portionHelp')}</p>
      {lines.map((l, i) => {
        const item = stock.find((s) => s.id === l.stock_item_id)
        return (
          <div key={l.stock_item_id} role="group" aria-label={nameOf(l.stock_item_id)} className="flex flex-wrap items-end gap-3">
            <span className="min-w-40 self-center font-medium">{nameOf(l.stock_item_id)}</span>
            {!removal && (
              <>
                <Field label={t('pos.quantity')} inputMode="decimal" pattern="[0-9]+([.,][0-9]+)?" required className="w-28" value={l.quantity} onChange={(e) => set(i, { quantity: e.target.value })} />
                <Select label={t('inventory.unit')} value={l.unit} onChange={(e) => set(i, { unit: e.target.value })}>
                  {(item?.units ?? [l.unit]).map((u) => <option key={u} value={u}>{t(`inventory.unitNames.${u}`)}</option>)}
                </Select>
              </>
            )}
            <Button aria-label={t('pos.removeNamed', { name: nameOf(l.stock_item_id) })} onClick={() => setLines(lines.filter((_, j) => j !== i))}>{t('pos.remove')}</Button>
          </div>
        )
      })}
      {free.length > 0 && (
        <Select label={t('pos.recipes.add')} value="" onChange={(e) => {
          const item = stock.find((s) => s.id === e.target.value)
          if (item) setLines([...lines, { stock_item_id: item.id, quantity: '', unit: finest(item) }])
        }}>
          <option value="">{t('inventory.choose')}</option>
          {free.map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}
        </Select>
      )}
      <ErrorMessage error={save.error} />
      <div className="flex gap-2">
        <Button type="submit" disabled={save.isPending}>{t('profile.save')}</Button>
        <Button onClick={onDone}>{t('pos.cancel')}</Button>
      </div>
    </form>
  )
}

/** Une recette se pense en grammes et en centilitres, même si l'achat se fait au kilo. */
const finest = (item: Ingredient) => ({ kg: 'g', l: 'cl' })[item.unit] ?? item.unit
