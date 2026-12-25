import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useSearchParams } from 'react-router'
import { Badge, Button, CardTitle, ErrorMessage, Field, Form, Loading } from '@/components/ui'
import { useHereQuery, useOrganisation, useOrgMutation } from '@/features/admin/api'
import { AdminPage, Select } from '@/features/admin/shared'
import { FileButton, Picture, Tick } from '@/features/maintenance/shared'
import { amount, imageUrl } from '@/features/socle/billing'
import { showDates } from '@/lib/dates'
import { LAYOUTS, SPACE_TONES, UNITS, type Layout, type Options, type Resource, type Space } from './model'

type Act = { path?: string; method?: string; body?: unknown }
const useWrite = (path: string, onDone?: () => void) => useOrgMutation<unknown, Act>((act) => ({ path: `events/${path}${act.path ?? ''}`, here: true, method: act.method, body: act.body }), onDone)

/** E209 : salles, réunions de salles, capacités, prix, et matériel mobile. */
export function SpacesPage() {
  const { t } = useTranslation()
  const { establishmentId } = useOrganisation()
  const [params, setParams] = useSearchParams()
  const tab = params.get('view') === 'materiel' ? 'materiel' : 'espaces'
  const title = t('menu.banquets.spaces')
  if (!establishmentId) return <AdminPage title={title}><p>{t('context.chooseEstablishment')}</p></AdminPage>
  return (
    <AdminPage title={title}>
      <div role="tablist" className="tabs">
        {(['espaces', 'materiel'] as const).map((name) => <button key={name} type="button" role="tab" className="tab" aria-selected={tab === name} onClick={() => setParams(name === 'materiel' ? { view: name } : {}, { replace: true })}>{t(`banquets.setupTabs.${name}`)}</button>)}
      </div>
      {tab === 'materiel' ? <Resources /> : <Spaces />}
    </AdminPage>
  )
}

function Spaces() {
  const { t } = useTranslation()
  const [archived, setArchived] = useState(false)
  const [adding, setAdding] = useState(false)
  const options = useHereQuery<Options>('events/options')
  const list = useHereQuery<Space[]>(`events/spaces${archived ? '?archived=1' : ''}`)
  if (!list.data || !options.data) return list.error || options.error ? <ErrorMessage error={list.error ?? options.error} /> : <Loading />
  const currency = options.data.currency
  return (
    <section className="space-y-4">
      <CardTitle action={<Button variant="primary" onClick={() => setAdding(!adding)}>{t(adding ? 'common.cancel' : 'banquets.newSpace')}</Button>}>{t('banquets.setupTabs.espaces')}</CardTitle>
      {adding && <SpaceForm spaces={list.data} currency={currency} onDone={() => setAdding(false)} />}
      <Tick label={t('banquets.showArchived')} checked={archived} onChange={setArchived} />
      {list.data.length === 0 && <p>{t('banquets.noSpaceYet')}</p>}
      <ul className="divide-y">{list.data.map((space) => <SpaceLine key={space.id} space={space} spaces={list.data} currency={currency} />)}</ul>
    </section>
  )
}

function SpaceLine({ space, spaces, currency }: { space: Space; spaces: Space[]; currency: string }) {
  const { t } = useTranslation()
  const { organisationId, establishmentId } = useOrganisation()
  const [open, setOpen] = useState<'' | 'edit' | 'files'>('')
  const [failure, setFailure] = useState<unknown>(null)
  const act = useWrite(`spaces/${space.id}`)
  const photo = useWrite('photos')
  const status = (value: Space['status']) => act.mutate({ path: '/status', body: { version: space.version, status: value } })
  const parts = space.part_ids.map((id) => spaces.find((s) => s.id === id)?.name).filter(Boolean)
  const toggle = (name: typeof open) => setOpen(open === name ? '' : name)
  return (
    <li className="space-y-2 py-3">
      <p className="flex flex-wrap items-center gap-2"><strong>{space.name}</strong> <span className="text-sm text-neutral-600">{space.code}</span> <Badge tone={SPACE_TONES[space.status]}>{t(`banquets.spaceStatuses.${space.status}`)}</Badge>
        {space.status === 'actif' && !space.sellable && <Badge tone="warning">{t('banquets.partUnavailable')}</Badge>}</p>
      <p className="text-sm text-neutral-600">
        {[
          space.is_composite && t('banquets.union', { names: parts.join(' + ') }),
          space.area && t('banquets.areaShown', { area: Number(space.area) }),
          space.features,
          space.opens_at && space.closes_at && t('banquets.openShown', { from: space.opens_at, to: space.closes_at }),
          space.quiet_from && t('banquets.quietShown', { at: space.quiet_from }),
        ].filter(Boolean).join(' · ')}
      </p>
      {space.layouts.length === 0 && <p className="text-sm text-amber-800">{t('banquets.noLayout')}</p>}
      <p className="text-sm">{space.layouts.map((l) => `${t(`banquets.layouts.${l.layout}`)} : ${t('banquets.people', { count: l.capacity })}`).join(' · ')}</p>
      {space.rates.length > 0 && (
        <ul className="text-sm">
          {space.rates.map((r, i) => (
            <li key={i}>{[
              `${t(`banquets.units.${r.unit}`)} : ${amount(r.price, r.currency)}`, r.season,
              r.starts_on && t('banquets.fromDate', { date: showDates(r.starts_on) }), r.ends_on && t('banquets.toDate', { date: showDates(r.ends_on) }),
              r.weekdays.map((d) => t(`banquets.weekdays.${d}`)).join(', '),
            ].filter(Boolean).join(' · ')}</li>
          ))}
        </ul>
      )}
      <div className="flex flex-wrap gap-2">
        <Button aria-label={t('banquets.editNamed', { name: space.name })} onClick={() => toggle('edit')}>{t(open === 'edit' ? 'common.cancel' : 'banquets.edit')}</Button>
        <Button aria-label={t('banquets.filesNamed', { name: space.name })} onClick={() => toggle('files')}>{t('banquets.files')}</Button>
        {space.status === 'actif' && <Button disabled={act.isPending} aria-label={t('banquets.closeNamed', { name: space.name })} onClick={() => status('indisponible')}>{t('banquets.makeUnavailable')}</Button>}
        {space.status !== 'actif' && <Button disabled={act.isPending} aria-label={t('banquets.reactivateNamed', { name: space.name })} onClick={() => status('actif')}>{t('banquets.reactivate')}</Button>}
        {space.status !== 'archive' && <Button disabled={act.isPending} aria-label={t('banquets.archiveNamed', { name: space.name })} onClick={() => status('archive')}>{t('banquets.archive')}</Button>}
      </div>
      <ErrorMessage error={act.error} />
      {open === 'edit' && <SpaceForm key={space.version} space={space} spaces={spaces} currency={currency} onDone={() => setOpen('')} />}
      {open === 'files' && (
        <div className="space-y-3">
          <div className="flex flex-wrap gap-3">
            {space.photos.map((id, i) => (
              <figure key={id} className="space-y-1">
                <Picture path={`events/photos/${id}`} alt={t('banquets.photoOf', { name: space.name, rank: i + 1 })} className="h-32 rounded border border-neutral-200 object-cover" />
                <Button disabled={photo.isPending} aria-label={t('banquets.removePhoto', { rank: i + 1 })} onClick={() => photo.mutate({ path: `/${id}`, method: 'DELETE' })}>{t('banquets.remove')}</Button>
              </figure>
            ))}
          </div>
          <ErrorMessage error={photo.error ?? failure} />
          <FileButton path={`events/spaces/${space.id}/photos`} label={t('banquets.addPhoto')} />
          {space.has_plan && <Button onClick={() => {
            setFailure(null)
            imageUrl(`events/spaces/${space.id}/plan`, { organisationId, establishmentId }).then((url) => window.open(url, '_blank', 'noopener'), setFailure)
          }}>{t('banquets.openPlan')}</Button>}
          <FileButton path={`events/spaces/${space.id}/plan`} label={t(space.has_plan ? 'banquets.replacePlan' : 'banquets.addPlan')} accept="application/pdf,image/jpeg,image/png" />
        </div>
      )}
    </li>
  )
}

type LayoutDraft = { capacity: string; setup: string; teardown: string }
type RateDraft = { unit: Space['rates'][number]['unit']; season: string; starts_on: string; ends_on: string; weekdays: number[]; price: string }

function SpaceForm({ space, spaces, currency, onDone }: { space?: Space; spaces: Space[]; currency: string; onDone: () => void }) {
  const { t } = useTranslation()
  const [union, setUnion] = useState(space?.is_composite ?? false)
  const [parts, setParts] = useState<string[]>(space?.part_ids ?? [])
  const [layouts, setLayouts] = useState<Partial<Record<Layout, LayoutDraft>>>(() => Object.fromEntries((space?.layouts ?? []).map((l) => [l.layout, { capacity: String(l.capacity), setup: String(l.setup_minutes), teardown: String(l.teardown_minutes) }])))
  const [rates, setRates] = useState<RateDraft[]>(() => (space?.rates ?? []).map((r) => ({ unit: r.unit, season: r.season, starts_on: r.starts_on ?? '', ends_on: r.ends_on ?? '', weekdays: r.weekdays, price: r.price })))
  const save = useWrite(space ? `spaces/${space.id}` : 'spaces', onDone)
  const simple = spaces.filter((s) => !s.is_composite && s.status !== 'archive')
  const setLayout = (name: Layout, values: Partial<LayoutDraft>) => setLayouts({ ...layouts, [name]: { capacity: '', setup: '', teardown: '', ...layouts[name], ...values } })
  const setRate = (index: number, values: Partial<RateDraft>) => setRates(rates.map((r, i) => (i === index ? { ...r, ...values } : r)))
  return (
    <Form pending={save.isPending} error={save.error} submit={t(space ? 'banquets.save' : 'banquets.create')} onSubmit={(v) => save.mutate({
      method: space ? 'PUT' : 'POST',
      body: {
        ...(space ? { version: space.version } : { is_composite: union }),
        code: v.code, name: v.name, features: v.features, area: v.area || null,
        opens_at: v.opens_at || null, closes_at: v.closes_at || null, quiet_from: v.quiet_from || null,
        part_ids: union ? parts : [],
        layouts: LAYOUTS.filter((name) => Number(layouts[name]?.capacity) > 0).map((name) => ({ layout: name, capacity: Number(layouts[name]!.capacity), setup_minutes: Number(layouts[name]!.setup || 0), teardown_minutes: Number(layouts[name]!.teardown || 0) })),
        rates: rates.map((r) => ({ ...r, starts_on: r.starts_on || null, ends_on: r.ends_on || null, price: r.price.replace(',', '.') })),
      },
    })}>
      <Field name="code" label={t('banquets.code')} defaultValue={space?.code} maxLength={20} required />
      <Field name="name" label={t('banquets.spaceName')} defaultValue={space?.name} maxLength={80} required />
      {!space && <Tick label={t('banquets.isUnion')} checked={union} onChange={setUnion} />}
      {union && (
        <fieldset>
          <legend className="text-sm font-medium text-neutral-700">{t('banquets.parts')}</legend>
          <div className="flex flex-wrap gap-x-6">{simple.map((s) => <Tick key={s.id} label={s.name} checked={parts.includes(s.id)} onChange={(on) => setParts(on ? [...parts, s.id] : parts.filter((id) => id !== s.id))} />)}</div>
        </fieldset>
      )}
      <Field name="area" type="number" min={0} step="0.01" label={t('banquets.area')} defaultValue={space?.area ?? ''} />
      <Field name="features" label={t('banquets.features')} defaultValue={space?.features} maxLength={500} />
      <Field name="opens_at" type="time" label={t('banquets.opensAt')} defaultValue={space?.opens_at ?? ''} />
      <Field name="closes_at" type="time" label={t('banquets.closesAt')} defaultValue={space?.closes_at ?? ''} />
      <Field name="quiet_from" type="time" label={t('banquets.quietFrom')} defaultValue={space?.quiet_from ?? ''} />
      <fieldset className="space-y-3">
        <legend className="font-medium">{t('banquets.layoutsTitle')}</legend>
        <p className="text-sm text-neutral-600">{t('banquets.layoutsHelp')}</p>
        {LAYOUTS.map((name) => {
          const label = t(`banquets.layouts.${name}`)
          return (
            <div key={name} role="group" aria-label={label} className="grid items-end gap-3 sm:grid-cols-3">
              <Field type="number" min={0} label={t('banquets.capacityOf', { layout: label })} value={layouts[name]?.capacity ?? ''} onChange={(e) => setLayout(name, { capacity: e.target.value })} />
              <Field type="number" min={0} label={t('banquets.setup')} value={layouts[name]?.setup ?? ''} onChange={(e) => setLayout(name, { setup: e.target.value })} />
              <Field type="number" min={0} label={t('banquets.teardown')} value={layouts[name]?.teardown ?? ''} onChange={(e) => setLayout(name, { teardown: e.target.value })} />
            </div>
          )
        })}
      </fieldset>
      <fieldset className="space-y-3">
        <legend className="font-medium">{t('banquets.ratesTitle')}</legend>
        <p className="text-sm text-neutral-600">{t('banquets.ratesHelp')}</p>
        {rates.map((rate, i) => (
          <div key={i} role="group" aria-label={t('banquets.rateNumber', { rank: i + 1 })} className="space-y-2 rounded border border-neutral-200 p-3">
            <div className="grid items-end gap-3 sm:grid-cols-3">
              <Select label={t('banquets.unit')} value={rate.unit} onChange={(e) => setRate(i, { unit: e.target.value as RateDraft['unit'] })}>{UNITS.map((u) => <option key={u} value={u}>{t(`banquets.units.${u}`)}</option>)}</Select>
              <Field inputMode="decimal" label={t('banquets.price', { currency })} value={rate.price} required onChange={(e) => setRate(i, { price: e.target.value })} />
              <Field label={t('banquets.season')} value={rate.season} maxLength={60} onChange={(e) => setRate(i, { season: e.target.value })} />
              <Field type="date" label={t('banquets.seasonStart')} value={rate.starts_on} onChange={(e) => setRate(i, { starts_on: e.target.value })} />
              <Field type="date" label={t('banquets.seasonEnd')} value={rate.ends_on} min={rate.starts_on} onChange={(e) => setRate(i, { ends_on: e.target.value })} />
            </div>
            <div className="flex flex-wrap gap-x-4">{[1, 2, 3, 4, 5, 6, 7].map((d) => <Tick key={d} label={t(`banquets.weekdays.${d}`)} checked={rate.weekdays.includes(d)} onChange={(on) => setRate(i, { weekdays: on ? [...rate.weekdays, d] : rate.weekdays.filter((x) => x !== d) })} />)}</div>
            <Button aria-label={t('banquets.removeRate', { rank: i + 1 })} onClick={() => setRates(rates.filter((_, x) => x !== i))}>{t('banquets.remove')}</Button>
          </div>
        ))}
        <Button onClick={() => setRates([...rates, { unit: 'journee', season: '', starts_on: '', ends_on: '', weekdays: [], price: '' }])}>{t('banquets.addRate')}</Button>
      </fieldset>
    </Form>
  )
}

function Resources() {
  const { t } = useTranslation()
  const [archived, setArchived] = useState(false)
  const [open, setOpen] = useState('')
  const list = useHereQuery<Resource[]>(`events/resources${archived ? '?archived=1' : ''}`)
  if (!list.data) return list.error ? <ErrorMessage error={list.error} /> : <Loading />
  return (
    <section className="space-y-4">
      <CardTitle action={<Button variant="primary" onClick={() => setOpen(open === 'new' ? '' : 'new')}>{t(open === 'new' ? 'common.cancel' : 'banquets.newResource')}</Button>}>{t('banquets.setupTabs.materiel')}</CardTitle>
      <p className="text-sm text-neutral-600">{t('banquets.resourcesHelp')}</p>
      {open === 'new' && <ResourceForm onDone={() => setOpen('')} />}
      <Tick label={t('banquets.showArchived')} checked={archived} onChange={setArchived} />
      {list.data.length === 0 && <p>{t('banquets.noResource')}</p>}
      <ul className="divide-y">
        {list.data.map((row) => (
          <li key={row.id} className="space-y-2 py-3">
            <p className="flex flex-wrap items-center gap-3">
              <strong>{row.name}</strong> {row.quantity} {row.status === 'archive' && <Badge>{t('banquets.spaceStatuses.archive')}</Badge>}
              <Button aria-label={t('banquets.editNamed', { name: row.name })} onClick={() => setOpen(open === row.id ? '' : row.id)}>{t(open === row.id ? 'common.cancel' : 'banquets.edit')}</Button>
            </p>
            {open === row.id && <ResourceForm row={row} onDone={() => setOpen('')} />}
          </li>
        ))}
      </ul>
    </section>
  )
}

function ResourceForm({ row, onDone }: { row?: Resource; onDone: () => void }) {
  const { t } = useTranslation()
  const [archived, setArchived] = useState(row?.status === 'archive')
  const save = useWrite(row ? `resources/${row.id}` : 'resources', onDone)
  return (
    <Form pending={save.isPending} error={save.error} submit={t(row ? 'banquets.save' : 'banquets.create')} onSubmit={(v) => save.mutate({ method: row ? 'PUT' : 'POST', body: { name: v.name, quantity: Number(v.quantity), ...(row ? { version: row.version, archived } : {}) } })}>
      <Field name="name" label={t('banquets.resourceName')} defaultValue={row?.name} maxLength={80} required />
      <Field name="quantity" type="number" min={0} label={t('banquets.quantity')} defaultValue={row?.quantity ?? ''} required />
      {row && <Tick label={t('banquets.archivedResource')} checked={archived} onChange={setArchived} />}
    </Form>
  )
}
