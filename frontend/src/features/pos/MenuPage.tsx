import { useState, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { Badge, Button, CardTitle, ErrorMessage, Field, Form } from '@/components/ui'
import { useHereQuery, useOrganisation, useOrgMutation } from '@/features/admin/api'
import { AdminPage, Select } from '@/features/admin/shared'
import { amount, imageUrl, upload } from '@/features/socle/billing'
import { MEALS, listPath, translations, useSetup, type Category, type Item, type OptionGroup, type Outlet, type Station } from './model'
import { COURSES } from './orders'
import { ArchivedToggle, Blockers, CheckList, RowActions } from './shared'

const TABS = ['items', 'categories', 'options'] as const
const ALLERGENS = [
  'gluten', 'crustaces', 'oeufs', 'poisson', 'arachides', 'soja', 'lait',
  'fruits_a_coque', 'celeri', 'moutarde', 'sesame', 'sulfites', 'lupin', 'mollusques',
]
const WEEK = [1, 2, 3, 4, 5, 6, 7]

/** E102 Carte : articles, familles et options (3.2 et 3.3). */
export function MenuPage() {
  const { t } = useTranslation()
  const { establishmentId } = useOrganisation()
  const [tab, setTab] = useState<(typeof TABS)[number]>('items')
  const setup = useSetup()
  if (!establishmentId) return <AdminPage title={t('menu.pos.menu')}><p>{t('context.chooseEstablishment')}</p></AdminPage>
  return (
    <AdminPage title={t('menu.pos.menu')} loading={setup.isPending} error={setup.error}
      subtitle={setup.data && t(setup.data.prices_include_tax ? 'pos.pricesIncluded' : 'pos.pricesExcluded', { currency: setup.data.currency })}>
      <div role="tablist" className="tabs">
        {TABS.map((name) => (
          <button key={name} type="button" role="tab" aria-selected={tab === name} className="tab" onClick={() => setTab(name)}>{t(`pos.tabs.${name}`)}</button>
        ))}
      </div>
      {tab === 'items' && <Items onCategories={() => setTab('categories')} />}
      {tab === 'categories' && <Categories />}
      {tab === 'options' && <Groups />}
    </AdminPage>
  )
}

/** Bouton « nouveau », puis formulaire ; replié après la création. */
function Adder({ title, children }: { title: string; children: (done: () => void) => ReactNode }) {
  const { t } = useTranslation()
  const [open, setOpen] = useState(false)
  if (!open) return <Button variant="primary" onClick={() => setOpen(true)}>{title}</Button>
  return (
    <section>
      <CardTitle action={<Button onClick={() => setOpen(false)}>{t('pos.cancel')}</Button>}>{title}</CardTitle>
      {children(() => setOpen(false))}
    </section>
  )
}

function Items({ onCategories }: { onCategories: () => void }) {
  const { t } = useTranslation()
  const { canHere } = useOrganisation()
  const setup = useSetup()
  const [archived, setArchived] = useState(false)
  const [editing, setEditing] = useState<string | null>(null)
  const list = useHereQuery<Item[]>(listPath('menu-items', archived))
  const categories = useHereQuery<Category[]>('pos/categories')
  const groups = new Map<string, Item[]>()
  for (const row of list.data ?? []) groups.set(row.category_id, [...(groups.get(row.category_id) ?? []), row])
  const editable = canHere('menu_item.edit')
  return (
    <>
      {editable && categories.data?.length === 0 && (
        <p>{t('pos.categoryFirst')} <button type="button" className="underline" onClick={onCategories}>{t('pos.newCategory')}</button></p>
      )}
      {editable && !!categories.data?.length && (
        <div className="flex flex-wrap gap-2 [&>section]:w-full">
          <Adder title={t('pos.newItem')}>{(done) => <ItemForm onDone={done} />}</Adder>
          {!!list.data?.length && <Adder title={t('pos.menus.new')}>{(done) => <ItemForm menu onDone={done} />}</Adder>}
        </div>
      )}
      <ArchivedToggle checked={archived} onChange={setArchived} />
      <ErrorMessage error={list.error ?? categories.error} />
      {list.data?.length === 0 && <p>{t('pos.noItem')}</p>}
      {[...groups.entries()].map(([id, rows]) => (
        <section key={id} className="space-y-2">
          <h2 className="flex items-center gap-2 text-base font-semibold">
            <span aria-hidden="true" className="size-3 rounded-sm" style={{ background: categories.data?.find((c) => c.id === id)?.color }} />
            {rows[0].category_name}
          </h2>
          <ul className="divide-y">
            {rows.map((row) => (
              <li key={row.id} className="space-y-3 py-3">
                <div className="flex flex-wrap items-start justify-between gap-3">
                  <div className="space-y-1">
                    <p className="flex flex-wrap items-center gap-2">
                      <strong>{row.name}</strong> {row.is_menu && <Badge tone="info">{t('pos.menus.badge')}</Badge>}
                      <span className="tabular-nums">{row.price !== null ? amount(row.price, setup.data?.currency ?? '') : row.open_price && t('pos.openPrice')}</span>
                      <Blockers item={row} />
                      {row.untaxed && <Badge tone="warning">{t('pos.untaxed')}</Badge>}
                    </p>
                    <p className="text-sm text-neutral-600">
                      {row.is_menu ? row.steps.map((s) => s.name).join(', ') : row.effective_station ?? t('pos.notPrepared')}
                      {row.price_rules.length > 0 && ` · ${t('pos.prices.count', { count: row.price_rules.length })}`}
                      {row.allergens.length > 0 && ` · ${t('pos.contains', { list: row.allergens.map((a) => t(`pos.allergens.${a}`)).join(', ') })}`}
                    </p>
                  </div>
                  {editable && <RowActions path="menu-items" row={row} onEdit={() => setEditing(editing === row.id ? null : row.id)} />}
                </div>
                {editing === row.id && (
                  <>
                    <Photo item={row} />
                    <ItemForm key={row.version} item={row} onDone={() => setEditing(null)} />
                  </>
                )}
              </li>
            ))}
          </ul>
        </section>
      ))}
    </>
  )
}

function Photo({ item }: { item: Item }) {
  const { t } = useTranslation()
  const { organisationId, establishmentId } = useOrganisation()
  const queryClient = useQueryClient()
  const path = `pos/menu-items/${item.id}/photo`
  const context = { organisationId, establishmentId }
  const shown = useQuery({
    queryKey: ['photo', organisationId, item.photo_id],
    queryFn: () => imageUrl(path, context),
    enabled: !!item.photo_id,
    staleTime: Infinity,
  })
  const remove = useOrgMutation(() => ({ path, method: 'DELETE', here: true }))
  const [error, setError] = useState<unknown>(null)
  const [busy, setBusy] = useState(false)
  async function choose(file: File) {
    setBusy(true)
    setError(null)
    const form = new FormData()
    form.append('file', file)
    try {
      await upload(path, context, form)
      await queryClient.invalidateQueries({ queryKey: ['org', organisationId] })
    } catch (e) {
      setError(e)
    } finally {
      setBusy(false)
    }
  }
  return (
    <div className="flex flex-wrap items-center gap-3">
      {item.photo_id && shown.data && <img src={shown.data} alt={t('pos.photoOf', { name: item.name })} className="h-24 rounded border border-neutral-300" />}
      <label className="text-sm">
        {t(item.photo_id ? 'pos.replacePhoto' : 'pos.addPhoto')}{' '}
        <input type="file" accept="image/png,image/jpeg" disabled={busy}
          className="file:mx-2 file:cursor-pointer file:rounded-md file:border file:border-neutral-300 file:bg-white file:px-3 file:py-2 file:font-medium"
          onChange={(e) => { const file = e.target.files?.[0]; if (file) void choose(file); e.target.value = '' }} />
      </label>
      {item.photo_id && <Button disabled={remove.isPending} onClick={() => remove.mutate(undefined)}>{t('pos.removePhoto')}</Button>}
      <ErrorMessage error={error ?? shown.error ?? remove.error} />
    </div>
  )
}

type Rule = { outlet_id: string; days: number[]; start: string; end: string; price: string }
type Step = { name: string; course: string; choices: { item_id: string; supplement: string }[] }
const plain = (value: string) => (Number(value) ? String(Number(value)) : '')
const decimal = (value: string) => (value ? value.replace(',', '.') : '0')

/** Jours d'une semaine, à cocher. */
function Days({ value, onChange }: { value: number[]; onChange: (days: number[]) => void }) {
  const { t } = useTranslation()
  return (
    <div className="flex flex-wrap gap-2 text-sm">
      {WEEK.map((day) => (
        <label key={day} className="flex gap-1">
          <input type="checkbox" checked={value.includes(day)} onChange={(e) => onChange(e.target.checked ? [...value, day] : value.filter((d) => d !== day))} /> {t(`pos.days.${day}`)}
        </label>
      ))}
    </div>
  )
}

/** Prix d'un lieu, d'une période, ou des deux (3.5) ; ailleurs, le prix de la carte. */
function Prices({ outlets, value, onChange }: { outlets: Outlet[]; value: Rule[]; onChange: (rules: Rule[]) => void }) {
  const { t } = useTranslation()
  const set = (index: number, change: Partial<Rule>) => onChange(value.map((r, i) => (i === index ? { ...r, ...change } : r)))
  return (
    <fieldset className="space-y-2">
      <legend className="text-sm font-medium text-neutral-700">{t('pos.prices.title')}</legend>
      <p className="text-sm text-neutral-600">{t('pos.prices.help')}</p>
      {value.map((r, i) => (
        <div key={i} className="flex flex-wrap items-end gap-3">
          <Field label={t('pos.prices.price', { n: i + 1 })} inputMode="decimal" pattern="[0-9]+([.,][0-9]+)?" required value={r.price} onChange={(e) => set(i, { price: e.target.value })} />
          <Select label={t('pos.outlet')} value={r.outlet_id} onChange={(e) => set(i, { outlet_id: e.target.value })}>
            <option value="">{t('pos.prices.everywhere')}</option>
            {outlets.map((o) => <option key={o.id} value={o.id}>{o.name}</option>)}
          </Select>
          <Select label={t('pos.prices.when')} value={r.start ? 'period' : ''} onChange={(e) => set(i, e.target.value ? { days: WEEK, start: '17:00', end: '19:00' } : { days: [], start: '', end: '' })}>
            <option value="">{t('pos.prices.always')}</option>
            <option value="period">{t('pos.prices.period')}</option>
          </Select>
          {r.start && (
            <>
              <Days value={r.days} onChange={(days) => set(i, { days })} />
              <Field label={t('pos.from')} type="time" required value={r.start} onChange={(e) => set(i, { start: e.target.value || '00:00' })} />
              <Field label={t('pos.to')} type="time" required value={r.end} onChange={(e) => set(i, { end: e.target.value })} />
            </>
          )}
          <Button onClick={() => onChange(value.filter((_, j) => j !== i))}>{t('pos.remove')}</Button>
        </div>
      ))}
      <Button onClick={() => onChange([...value, { outlet_id: outlets[0]?.id ?? '', days: outlets.length ? [] : WEEK, start: outlets.length ? '' : '17:00', end: outlets.length ? '' : '19:00', price: '' }])}>{t('pos.prices.add')}</Button>
    </fieldset>
  )
}

/** Étapes d'un menu composé, et les articles proposés à chacune (3.4). */
function Steps({ items, currency, value, onChange }: { items: Item[]; currency: string; value: Step[]; onChange: (steps: Step[]) => void }) {
  const { t } = useTranslation()
  const set = (index: number, change: Partial<Step>) => onChange(value.map((s, i) => (i === index ? { ...s, ...change } : s)))
  const nameOf = (id: string) => items.find((i) => i.id === id)?.name ?? '—'
  return (
    <fieldset className="space-y-4">
      <legend className="text-sm font-medium text-neutral-700">{t('pos.menus.steps')}</legend>
      {value.map((step, i) => (
        <div key={i} role="group" aria-label={t('pos.menus.stepN', { n: i + 1 })} className="space-y-3 rounded-lg border border-neutral-300 p-3">
          <div className="flex flex-wrap items-end gap-3">
            <Field label={t('pos.menus.stepN', { n: i + 1 })} placeholder={t('pos.menus.stepExample')} maxLength={60} required value={step.name} onChange={(e) => set(i, { name: e.target.value })} />
            <Select label={t('pos.menus.course')} value={step.course} onChange={(e) => set(i, { course: e.target.value })}>
              <option value="">{t('pos.order.noCourse')}</option>
              {COURSES.map((c) => <option key={c} value={c}>{t(`pos.order.courses.${c}`)}</option>)}
            </Select>
            {value.length > 1 && <Button onClick={() => onChange(value.filter((_, j) => j !== i))}>{t('pos.menus.removeStep')}</Button>}
          </div>
          {step.choices.map((c, k) => (
            <div key={c.item_id} className="flex flex-wrap items-end gap-3">
              <span className="min-w-40 self-center">{nameOf(c.item_id)}</span>
              <Field label={t('pos.extraPrice', { currency })} aria-label={t('pos.menus.extraFor', { name: nameOf(c.item_id) })} inputMode="decimal" pattern="[0-9]+([.,][0-9]+)?" value={c.supplement}
                onChange={(e) => set(i, { choices: step.choices.map((x, j) => (j === k ? { ...x, supplement: e.target.value } : x)) })} />
              <Button aria-label={t('pos.removeNamed', { name: nameOf(c.item_id) })} onClick={() => set(i, { choices: step.choices.filter((_, j) => j !== k) })}>{t('pos.remove')}</Button>
            </div>
          ))}
          <Select label={t('pos.menus.addChoice')} value="" onChange={(e) => e.target.value && set(i, { choices: [...step.choices, { item_id: e.target.value, supplement: '' }] })}>
            <option value="">{t('pos.chooseFamily')}</option>
            {items.filter((x) => !x.is_menu && !step.choices.some((c) => c.item_id === x.id)).map((x) => <option key={x.id} value={x.id}>{x.category_name} · {x.name}</option>)}
          </Select>
        </div>
      ))}
      <Button onClick={() => onChange([...value, { name: '', course: '', choices: [] }])}>{t('pos.menus.addStep')}</Button>
    </fieldset>
  )
}

function ItemForm({ item, menu = false, onDone }: { item?: Item; menu?: boolean; onDone: () => void }) {
  const { t } = useTranslation()
  const setup = useSetup()
  const categories = useHereQuery<Category[]>('pos/categories')
  const stations = useHereQuery<Station[]>('pos/stations')
  const outlets = useHereQuery<Outlet[]>('pos/outlets')
  const optionGroups = useHereQuery<OptionGroup[]>('pos/option-groups')
  const [allergens, setAllergens] = useState<string[]>(item?.allergens ?? [])
  const [outletIds, setOutletIds] = useState<string[]>(item?.outlet_ids ?? [])
  const [groupIds, setGroupIds] = useState<string[]>(item?.group_ids ?? [])
  const [hours, setHours] = useState(item?.hours ?? [])
  const isMenu = item?.is_menu ?? menu
  const dishes = useHereQuery<Item[]>('pos/menu-items', isMenu)
  const [rules, setRules] = useState<Rule[]>(() => (item?.price_rules ?? []).map((r) => ({ outlet_id: r.outlet_id ?? '', days: r.days ?? [], start: r.start ?? '', end: r.end ?? '', price: String(Number(r.price)) })))
  const [steps, setSteps] = useState<Step[]>(() => item?.steps.map((s) => ({ name: s.name, course: s.course, choices: s.choices.map((c) => ({ item_id: c.item_id, supplement: plain(c.supplement) })) })) ?? [{ name: '', course: '', choices: [] }])
  const save = useOrgMutation<Item, Record<string, string>>((v) => ({
    path: item ? `pos/menu-items/${item.id}` : 'pos/menu-items',
    method: item ? 'PATCH' : 'POST',
    here: true,
    body: {
      ...(item ? { version: item.version } : {}),
      category_id: v.category_id,
      name: v.name,
      short_name: v.short_name ?? '',
      translations: translations(item?.translations, v.name_en),
      description: v.description ?? '',
      price: v.price ? v.price.replace(',', '.') : null,
      display_order: Number(v.display_order || 0),
      allergens, hours, outlet_ids: outletIds,
      price_rules: rules.map((r) => ({ ...r, outlet_id: r.outlet_id || null, price: decimal(r.price) })),
      ...(isMenu ? {
        ...(item ? {} : { is_menu: true }),
        steps: steps.map((s) => ({ ...s, choices: s.choices.map((c) => ({ ...c, supplement: decimal(c.supplement) })) })),
      } : {
        open_price: v.open_price === 'on',
        takeaway_family: v.takeaway_family ?? '',
        meal: v.meal ?? '',
        prepared: v.preparation !== 'none',
        station_id: ['none', 'family'].includes(v.preparation) ? null : v.preparation,
        group_ids: groupIds,
      }),
    },
  }), onDone)
  const lists = [setup, categories, stations, outlets, optionGroups, ...(isMenu ? [dishes] : [])]
  const failure = lists.find((q) => q.error)?.error
  if (failure) return <ErrorMessage error={failure} />
  // Un choix par défaut ne se pose qu'une fois les listes arrivées.
  if (lists.some((q) => !q.data)) return null
  const available = optionGroups.data!.filter((g) => !groupIds.includes(g.id))
  const setHour = (index: number, change: Partial<Item['hours'][number]>) =>
    setHours(hours.map((h, i) => (i === index ? { ...h, ...change } : h)))
  return (
    <Form onSubmit={save.mutate} pending={save.isPending} error={save.error} submit={t(item ? 'profile.save' : 'pos.create')}>
      <Field name="name" label={t('pos.name')} defaultValue={item?.name} maxLength={100} required />
      <Select name="category_id" label={t('pos.category')} defaultValue={item?.category_id ?? ''} required>
        <option value="" disabled>{t('pos.chooseFamily')}</option>
        {categories.data!.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
      </Select>
      <Field name="price" label={t(setup.data!.prices_include_tax ? 'pos.priceIncluded' : 'pos.priceExcluded', { currency: setup.data!.currency })}
        inputMode="decimal" pattern="[0-9]+([.,][0-9]+)?" required={isMenu} defaultValue={item?.price ? String(Number(item.price)) : ''} />
      {isMenu && <Steps items={dishes.data!} currency={setup.data!.currency} value={steps} onChange={setSteps} />}
      {!isMenu && <Select name="preparation" label={t('pos.preparation')} defaultValue={!item || (item.prepared && !item.station_id) ? 'family' : item.prepared ? item.station_id! : 'none'}>
        <option value="family">{t('pos.familyStation')}</option>
        {stations.data!.map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}
        <option value="none">{t('pos.notPrepared')}</option>
      </Select>}
      {!isMenu && <Field name="short_name" label={t('pos.shortName')} defaultValue={item?.short_name} maxLength={30} />}
      <Field name="name_en" label={t('pos.nameEnglish')} defaultValue={item?.translations.en} maxLength={100} />
      {!isMenu && <label className="flex gap-2 text-sm"><input type="checkbox" name="open_price" defaultChecked={item?.open_price} /> {t('pos.openPriceHelp')}</label>}
      {!isMenu && <OrderedGroups all={optionGroups.data!} available={available} value={groupIds} onChange={setGroupIds} />}
      <Prices outlets={outlets.data!} value={rules} onChange={setRules} />
      <details>
        <summary>{t('pos.moreFields')}</summary>
        <div className="space-y-4 pt-3">
          <Field name="description" label={t('pos.description')} defaultValue={item?.description} maxLength={1000} />
          {!isMenu && <Select name="takeaway_family" label={t('pos.takeawayFamily')} defaultValue={item?.takeaway_family}>
            <option value="">{t('pos.sameFamily')}</option>
            {setup.data!.sales_families.map((f) => <option key={f.code} value={f.code}>{f.name}</option>)}
          </Select>}
          {!isMenu && <Select name="meal" label={t('pos.included.itemMeal')} defaultValue={item?.meal ?? ''}>
            <option value="">{t('pos.included.noMeal')}</option>
            {MEALS.map((m) => <option key={m} value={m}>{t(`pos.meals.${m}`)}</option>)}
          </Select>}
          <Field name="display_order" type="number" min="0" label={t('pos.displayOrder')} defaultValue={String(item?.display_order ?? 0)} />
          <CheckList legend={t('pos.allergensTitle')} options={ALLERGENS.map((a) => ({ id: a, name: t(`pos.allergens.${a}`) }))} value={allergens} onChange={setAllergens} />
          {outlets.data!.length > 0 && (
            <CheckList legend={t('pos.soldAt')} help={t('pos.soldAtHelp')} options={outlets.data!} value={outletIds} onChange={setOutletIds} />
          )}
          <fieldset className="space-y-2">
            <legend className="text-sm font-medium text-neutral-700">{t('pos.saleHours')}</legend>
            <p className="text-sm text-neutral-600">{t('pos.saleHoursHelp')}</p>
            {hours.map((h, i) => (
              <div key={i} className="flex flex-wrap items-end gap-3">
                <Days value={h.days} onChange={(days) => setHour(i, { days })} />
                <Field label={t('pos.from')} type="time" value={h.start} required onChange={(e) => setHour(i, { start: e.target.value })} />
                <Field label={t('pos.to')} type="time" value={h.end} required onChange={(e) => setHour(i, { end: e.target.value })} />
                <Button onClick={() => setHours(hours.filter((_, j) => j !== i))}>{t('pos.remove')}</Button>
              </div>
            ))}
            <Button onClick={() => setHours([...hours, { days: WEEK, start: '07:00', end: '11:00' }])}>{t('pos.addHours')}</Button>
          </fieldset>
        </div>
      </details>
    </Form>
  )
}

/** L'ordre de la liste est celui des questions posées au serveur. */
function OrderedGroups({ all, available, value, onChange }: {
  all: OptionGroup[]
  available: OptionGroup[]
  value: string[]
  onChange: (ids: string[]) => void
}) {
  const { t } = useTranslation()
  const nameOf = (id: string) => all.find((g) => g.id === id)?.name ?? '—'
  function up(index: number) {
    const next = [...value]
    ;[next[index - 1], next[index]] = [next[index], next[index - 1]]
    onChange(next)
  }
  if (all.length === 0) return null
  return (
    <fieldset className="space-y-2">
      <legend className="text-sm font-medium text-neutral-700">{t('pos.itemOptions')}</legend>
      <ol className="space-y-1">
        {value.map((id, i) => (
          <li key={id} className="flex flex-wrap items-center gap-2 text-sm">
            <span className="min-w-40">{i + 1}. {nameOf(id)}</span>
            <Button className="px-2 py-1" disabled={i === 0} aria-label={t('pos.moveUpNamed', { name: nameOf(id) })} onClick={() => up(i)}>{t('pos.moveUp')}</Button>
            <Button className="px-2 py-1" aria-label={t('pos.removeNamed', { name: nameOf(id) })} onClick={() => onChange(value.filter((v) => v !== id))}>{t('pos.remove')}</Button>
          </li>
        ))}
      </ol>
      {available.length > 0 && (
        <Select label={t('pos.addGroup')} value="" onChange={(e) => e.target.value && onChange([...value, e.target.value])}>
          <option value="">{t('pos.chooseGroup')}</option>
          {available.map((g) => <option key={g.id} value={g.id}>{g.name}</option>)}
        </Select>
      )}
    </fieldset>
  )
}

function Categories() {
  const { t } = useTranslation()
  const { canHere } = useOrganisation()
  const setup = useSetup()
  const [archived, setArchived] = useState(false)
  const [editing, setEditing] = useState<string | null>(null)
  const list = useHereQuery<Category[]>(listPath('categories', archived))
  const editable = canHere('menu_item.edit')
  return (
    <>
      {editable && <Adder title={t('pos.newCategory')}>{(done) => <CategoryForm onDone={done} />}</Adder>}
      <ArchivedToggle checked={archived} onChange={setArchived} />
      <ErrorMessage error={list.error} />
      {list.data?.length === 0 && <p>{t('pos.noCategory')}</p>}
      <ul className="divide-y">
        {list.data?.map((c) => (
          <li key={c.id} className="space-y-3">
            <div className="flex flex-wrap items-start justify-between gap-3">
              <div>
                <p className="flex flex-wrap items-center gap-2">
                  <span aria-hidden="true" className="size-4 rounded-sm" style={{ background: c.color }} />
                  <strong>{c.name}</strong> {c.status === 'archive' && <Badge>{t('pos.archived')}</Badge>}
                </p>
                <p className="text-sm text-neutral-600">
                  {t('pos.salesFamily')} : {setup.data?.sales_families.find((f) => f.code === c.sales_family)?.name ?? c.sales_family}
                  {' '}· {c.station_name ?? t('pos.notPrepared')}
                </p>
              </div>
              {editable && <RowActions path="categories" row={c} onEdit={() => setEditing(editing === c.id ? null : c.id)} />}
            </div>
            {editing === c.id && <CategoryForm key={c.version} category={c} onDone={() => setEditing(null)} />}
          </li>
        ))}
      </ul>
    </>
  )
}

function CategoryForm({ category, onDone }: { category?: Category; onDone: () => void }) {
  const { t } = useTranslation()
  const setup = useSetup()
  const stations = useHereQuery<Station[]>('pos/stations')
  const save = useOrgMutation<Category, Record<string, string>>((v) => ({
    path: category ? `pos/categories/${category.id}` : 'pos/categories',
    method: category ? 'PATCH' : 'POST',
    here: true,
    body: {
      ...(category ? { version: category.version } : {}),
      name: v.name, translations: translations(category?.translations, v.name_en), color: v.color,
      sales_family: v.sales_family, station_id: v.station_id || null, display_order: Number(v.display_order || 0),
    },
  }), onDone)
  if (stations.error) return <ErrorMessage error={stations.error} />
  if (!setup.data || !stations.data) return null
  return (
    <Form onSubmit={save.mutate} pending={save.isPending} error={save.error} submit={t(category ? 'profile.save' : 'pos.create')}>
      <Field name="name" label={t('pos.name')} defaultValue={category?.name} maxLength={60} required />
      <Field name="name_en" label={t('pos.nameEnglish')} defaultValue={category?.translations.en} maxLength={60} />
      <Select name="sales_family" label={t('pos.salesFamily')} defaultValue={category?.sales_family ?? ''} required>
        <option value="" disabled>{t('pos.chooseFamily')}</option>
        {setup.data.sales_families.map((f) => <option key={f.code} value={f.code}>{f.name}</option>)}
      </Select>
      <Select name="station_id" label={t('pos.station')} defaultValue={category?.station_id ?? ''}>
        <option value="">{t('pos.notPrepared')}</option>
        {stations.data.map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}
      </Select>
      <Field name="color" type="color" label={t('pos.color')} defaultValue={category?.color ?? '#0a7199'} className="h-10 p-1" />
      <Field name="display_order" type="number" min="0" label={t('pos.displayOrder')} defaultValue={String(category?.display_order ?? 0)} />
    </Form>
  )
}

function Groups() {
  const { t } = useTranslation()
  const { canHere } = useOrganisation()
  const setup = useSetup()
  const [archived, setArchived] = useState(false)
  const [editing, setEditing] = useState<string | null>(null)
  const list = useHereQuery<OptionGroup[]>(listPath('option-groups', archived))
  const editable = canHere('menu_item.edit')
  const rule = (g: OptionGroup) => {
    if (g.kind === 'retrait') return t('pos.ruleRemoval')
    if (g.minimum === g.maximum) return t('pos.ruleExact', { count: g.minimum })
    if (g.minimum === 0) return g.maximum ? t('pos.ruleUpTo', { count: g.maximum }) : t('pos.ruleFree')
    return g.maximum ? t('pos.ruleBetween', { min: g.minimum, max: g.maximum }) : t('pos.ruleAtLeast', { count: g.minimum })
  }
  return (
    <>
      {editable && <Adder title={t('pos.newGroup')}>{(done) => <GroupForm onDone={done} />}</Adder>}
      <ArchivedToggle checked={archived} onChange={setArchived} />
      <ErrorMessage error={list.error} />
      {list.data?.length === 0 && <p>{t('pos.noGroup')}</p>}
      <ul className="divide-y">
        {list.data?.map((g) => (
          <li key={g.id} className="space-y-3">
            <div className="flex flex-wrap items-start justify-between gap-3">
              <div>
                <p className="flex flex-wrap items-center gap-2">
                  <strong>{g.name}</strong> <span className="text-sm text-neutral-600">{rule(g)}</span>
                  {g.status === 'archive' && <Badge>{t('pos.archived')}</Badge>}
                </p>
                <p className="text-sm text-neutral-600">
                  {g.options.map((o) => (Number(o.price) ? `${o.name} (+${amount(o.price, setup.data?.currency ?? '')})` : o.name)).join(', ')}
                </p>
              </div>
              {editable && <RowActions path="option-groups" row={g} onEdit={() => setEditing(editing === g.id ? null : g.id)} />}
            </div>
            {editing === g.id && <GroupForm key={g.version} group={g} onDone={() => setEditing(null)} />}
          </li>
        ))}
      </ul>
    </>
  )
}

function GroupForm({ group, onDone }: { group?: OptionGroup; onDone: () => void }) {
  const { t } = useTranslation()
  const setup = useSetup()
  const [kind, setKind] = useState<string>(group?.kind ?? 'choix')
  const [options, setOptions] = useState<{ id?: string; name: string; price: string }[]>(
    group?.options.map((o) => ({ id: o.id, name: o.name, price: Number(o.price) ? String(Number(o.price)) : '' })) ?? [{ name: '', price: '' }],
  )
  const removal = kind === 'retrait'
  const save = useOrgMutation<OptionGroup, Record<string, string>>((v) => ({
    path: group ? `pos/option-groups/${group.id}` : 'pos/option-groups',
    method: group ? 'PATCH' : 'POST',
    here: true,
    body: {
      ...(group ? { version: group.version } : {}),
      name: v.name, kind,
      minimum: removal ? 0 : Number(v.minimum || 0),
      maximum: removal || !v.maximum ? null : Number(v.maximum),
      options: options.map((o) => ({ ...(o.id ? { id: o.id } : {}), name: o.name, price: removal || !o.price ? '0' : o.price.replace(',', '.') })),
    },
  }), onDone)
  const change = (index: number, field: 'name' | 'price', value: string) =>
    setOptions(options.map((o, i) => (i === index ? { ...o, [field]: value } : o)))
  return (
    <Form onSubmit={save.mutate} pending={save.isPending} error={save.error} submit={t(group ? 'profile.save' : 'pos.create')}>
      <Field name="name" label={t('pos.name')} placeholder={t('pos.groupExample')} defaultValue={group?.name} maxLength={60} required />
      <Select label={t('pos.groupKind')} value={kind} onChange={(e) => setKind(e.target.value)}>
        {['choix', 'retrait'].map((k) => <option key={k} value={k}>{t(`pos.groupKinds.${k}`)}</option>)}
      </Select>
      {!removal && <Field name="minimum" type="number" min="0" max="50" label={t('pos.minimum')} defaultValue={String(group?.minimum ?? 1)} />}
      {!removal && <Field name="maximum" type="number" min="1" max="50" label={t('pos.maximum')} defaultValue={group ? String(group.maximum ?? '') : '1'} />}
      <fieldset className="space-y-2">
        <legend className="text-sm font-medium text-neutral-700">{t('pos.choices')}</legend>
        {options.map((o, i) => (
          <div key={o.id ?? `new-${i}`} className="flex flex-wrap items-end gap-3">
            <Field label={t('pos.choiceN', { n: i + 1 })} value={o.name} maxLength={60} required onChange={(e) => change(i, 'name', e.target.value)} />
            {!removal && (
              <Field label={t('pos.extraPrice', { currency: setup.data?.currency })} value={o.price} inputMode="decimal" pattern="[0-9]+([.,][0-9]+)?"
                onChange={(e) => change(i, 'price', e.target.value)} />
            )}
            {options.length > 1 && <Button onClick={() => setOptions(options.filter((_, j) => j !== i))}>{t('pos.remove')}</Button>}
          </div>
        ))}
        <Button onClick={() => setOptions([...options, { name: '', price: '' }])}>{t('pos.addChoice')}</Button>
      </fieldset>
    </Form>
  )
}
