import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Badge, Button, CardTitle, ErrorMessage, Field, Loading } from '@/components/ui'
import { useHereQuery, useOrgMutation } from '@/features/admin/api'
import { Select } from '@/features/admin/shared'
import { amount } from '@/features/socle/billing'
import { STATES, TARGETS, count, pieces, useOptions, useTypes, type LinenOptions, type LinenPlace, type LinenType } from './model'
import { LinenPage } from './shared'

type Allotment = LinenType['allotments'][number]
type Draft = { target: Allotment['target']; target_ref: string; target_name: string; units: string; quantity: string; sets: string }

/** Types de linge, dotations et lieux. */
export function LinenConfigPage() {
  const { t } = useTranslation()
  const options = useOptions()
  return (
    <LinenPage title={t('menu.laundry.config')} subtitle={t('laundry.configHelp')} loading={options.isPending} error={options.error}>
      {options.data && <Types options={options.data} />}
      <Places />
    </LinenPage>
  )
}

function Types({ options }: { options: LinenOptions }) {
  const { t } = useTranslation()
  const [archived, setArchived] = useState(false)
  const [editing, setEditing] = useState('')
  const list = useTypes(archived)
  const archive = useOrgMutation<LinenType, LinenType>((row) => ({ path: `laundry/linen-types/${row.id}/archive`, here: true, body: { version: row.version, archived: row.status === 'actif' } }))
  const describe = (a: Allotment) => {
    const target = a.target_name || t(`laundry.targets.${a.target}`)
    const words = t('laundry.allotmentLine', { quantity: a.quantity, target, sets: a.sets ?? options.sets })
    return a.units === null ? words : `${words} (${t('laundry.units', { count: a.units })})`
  }
  return (
    <section className="space-y-4">
      <CardTitle action={<Button variant="primary" onClick={() => setEditing(editing === 'new' ? '' : 'new')}>{t(editing === 'new' ? 'common.cancel' : 'laundry.newType')}</Button>}>{t('laundry.types')}</CardTitle>
      {editing === 'new' && <TypeForm options={options} onDone={() => setEditing('')} />}
      <label className="flex gap-2"><input type="checkbox" checked={archived} onChange={(e) => setArchived(e.target.checked)} /> {t('laundry.showArchived')}</label>
      <ErrorMessage error={list.error ?? archive.error} />
      {list.isPending && <Loading />}
      {list.data?.length === 0 && editing !== 'new' && <p>{t('laundry.noType')}</p>}
      <ul className="divide-y">
        {list.data?.map((row) => (
          <li key={row.id} className="space-y-3 py-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div>
                <p><strong>{row.label}</strong> {row.status === 'archive' && <Badge>{t('laundry.archived')}</Badge>}</p>
                <p className="text-sm text-neutral-600">
                  {[row.need === null ? t('laundry.noNeed') : t('laundry.needOf', { count: row.need }),
                    row.replacement_cost && t('laundry.costOf', { cost: amount(row.replacement_cost, options.currency) }),
                    row.life_washes && t('laundry.washes', { count: row.life_washes })].filter(Boolean).join(' · ')}
                </p>
                {row.allotments.map((a, i) => <p key={i} className="text-sm text-neutral-600">{describe(a)}</p>)}
              </div>
              <span className="flex gap-2">
                {row.status === 'actif' && <Button aria-label={t('laundry.editNamed', { name: row.label })} onClick={() => setEditing(editing === row.id ? '' : row.id)}>{t(editing === row.id ? 'common.cancel' : 'laundry.edit')}</Button>}
                <Button aria-label={t(row.status === 'actif' ? 'laundry.archiveNamed' : 'laundry.reactivateNamed', { name: row.label })} disabled={archive.isPending} onClick={() => archive.mutate(row)}>{t(row.status === 'actif' ? 'laundry.archive' : 'laundry.reactivate')}</Button>
              </span>
            </div>
            {editing === row.id && <TypeForm row={row} options={options} onDone={() => setEditing('')} />}
          </li>
        ))}
      </ul>
    </section>
  )
}

const draftOf = (a: Allotment): Draft => ({
  target: a.target, target_ref: a.target_ref ?? '', target_name: a.target_name, units: a.units === null ? '' : String(a.units), quantity: String(a.quantity), sets: a.sets === null ? '' : String(a.sets),
})

function TypeForm({ row, options, onDone }: { row?: LinenType; options: LinenOptions; onDone: () => void }) {
  const { t } = useTranslation()
  const [values, setValues] = useState({ name: row?.name ?? '', size: row?.size ?? '', colour: row?.colour ?? '', life_washes: row?.life_washes ? String(row.life_washes) : '', replacement_cost: row?.replacement_cost ?? '' })
  const [rows, setRows] = useState<Draft[]>(row?.allotments.map(draftOf) ?? [])
  const set = (part: Partial<typeof values>) => setValues({ ...values, ...part })
  const change = (index: number, part: Partial<Draft>) => setRows(rows.map((r, i) => (i === index ? { ...r, ...part } : r)))
  // Sans l'hébergement, un type de chambre ne se choisit pas ; il reste sur une dotation existante.
  const targets = TARGETS.filter((x) => x !== 'type_chambre' || options.lodging || rows.some((r) => r.target === x))
  const counted = (r: Draft) => r.target === 'type_chambre' || (r.target === 'chambre' && options.lodging)
  const save = useOrgMutation<LinenType>(() => ({
    path: `laundry/linen-types${row ? `/${row.id}` : ''}`, method: row ? 'PUT' : 'POST', here: true,
    body: {
      ...(row && { version: row.version }), ...values, life_washes: pieces(values.life_washes), replacement_cost: values.replacement_cost.trim().replace(',', '.') || null,
      allotments: rows.map((r) => ({ target: r.target, target_ref: r.target_ref || null, target_name: r.target_name, units: counted(r) ? null : pieces(r.units), quantity: pieces(r.quantity), sets: pieces(r.sets) })),
    },
  }), onDone)
  const roomTypes = (r: Draft) => (options.room_types.some((x) => x.id === r.target_ref) || !r.target_ref ? options.room_types : [...options.room_types, { id: r.target_ref, name: r.target_name, rooms: 0 }])
  return (
    <form aria-label={row?.label ?? t('laundry.newType')} className="card space-y-4" onSubmit={(e) => { e.preventDefault(); save.mutate(undefined) }}>
      <div className="grid gap-4 sm:grid-cols-3">
        <Field label={t('laundry.name')} required maxLength={60} value={values.name} onChange={(e) => set({ name: e.target.value })} />
        <Field label={t('laundry.size')} maxLength={30} value={values.size} onChange={(e) => set({ size: e.target.value })} />
        <Field label={t('laundry.colour')} maxLength={30} value={values.colour} onChange={(e) => set({ colour: e.target.value })} />
        <Field label={t('laundry.cost', { currency: options.currency })} inputMode="decimal" pattern="[0-9]+([.,][0-9]+)?" value={values.replacement_cost} onChange={(e) => set({ replacement_cost: e.target.value })} />
        <Field label={t('laundry.life')} inputMode="numeric" pattern="[1-9][0-9]*" value={values.life_washes} onChange={(e) => set({ life_washes: e.target.value })} />
      </div>
      <fieldset className="space-y-3">
        <legend className="font-semibold">{t('laundry.allotments')}</legend>
        <p className="text-sm text-neutral-600">{t('laundry.allotmentsHelp', { count: options.sets })}</p>
        {rows.map((r, i) => (
          <div key={i} role="group" aria-label={t('laundry.allotmentNumber', { number: i + 1 })} className="flex flex-wrap items-end gap-3 border-t pt-3">
            <Field label={t('laundry.quantity')} className="w-24" required inputMode="numeric" pattern="[1-9][0-9]*" value={r.quantity} onChange={(e) => change(i, { quantity: e.target.value })} />
            <Select label={t('laundry.per')} value={r.target} onChange={(e) => change(i, { target: e.target.value as Draft['target'], target_ref: '', target_name: '', units: '' })}>
              {targets.map((x) => <option key={x} value={x}>{t(`laundry.targets.${x}`)}</option>)}
            </Select>
            {r.target === 'type_chambre' && (
              <Select label={t('laundry.roomType')} required value={r.target_ref} onChange={(e) => change(i, { target_ref: e.target.value })}>
                <option value="">{t('laundry.choose')}</option>
                {roomTypes(r).map((x) => <option key={x.id} value={x.id}>{t('laundry.roomTypeOption', { name: x.name, rooms: count(x.rooms) })}</option>)}
              </Select>
            )}
            {r.target === 'autre' && <Field label={t('laundry.otherTarget')} required maxLength={100} value={r.target_name} onChange={(e) => change(i, { target_name: e.target.value })} />}
            {counted(r) ? <p className="pb-2 text-sm text-neutral-600">{t('laundry.countedRooms')}</p>
              : <Field label={t('laundry.unitsLabel')} className="w-28" required inputMode="numeric" pattern="[0-9]+" value={r.units} onChange={(e) => change(i, { units: e.target.value })} />}
            <Field label={t('laundry.sets')} className="w-24" inputMode="numeric" pattern="([1-9]|10)" placeholder={String(options.sets)} value={r.sets} onChange={(e) => change(i, { sets: e.target.value })} />
            <Button aria-label={t('laundry.removeAllotment', { number: i + 1 })} onClick={() => setRows(rows.filter((_, n) => n !== i))}>{t('laundry.remove')}</Button>
          </div>
        ))}
        <Button onClick={() => setRows([...rows, { target: 'chambre', target_ref: '', target_name: '', units: '', quantity: '', sets: '' }])}>{t('laundry.addAllotment')}</Button>
      </fieldset>
      <ErrorMessage error={save.error} />
      <Button type="submit" variant="primary" disabled={save.isPending}>{t(row ? 'profile.save' : 'laundry.createType')}</Button>
    </form>
  )
}

function Places() {
  const { t } = useTranslation()
  const list = useHereQuery<LinenPlace[]>('laundry/places?archived=true')
  const [editing, setEditing] = useState('')
  const archive = useOrgMutation<LinenPlace, LinenPlace>((row) => ({ path: `laundry/places/${row.id}/archive`, here: true, body: { version: row.version, archived: row.status === 'actif' } }))
  return (
    <section className="space-y-4">
      <CardTitle action={<Button onClick={() => setEditing(editing === 'new' ? '' : 'new')}>{t(editing === 'new' ? 'common.cancel' : 'laundry.newPlace')}</Button>}>{t('laundry.places')}</CardTitle>
      <p className="text-sm text-neutral-600">{t('laundry.placesHelp')}</p>
      {editing === 'new' && <PlaceForm onDone={() => setEditing('')} />}
      <ErrorMessage error={list.error ?? archive.error} />
      <ul className="divide-y">
        {list.data?.map((row) => (
          <li key={row.id} className="space-y-2 py-2">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <span className="flex flex-wrap items-center gap-2"><strong>{row.name}</strong> <Badge>{t(`laundry.states.${row.state}`)}</Badge>{row.status === 'archive' && <Badge>{t('laundry.archived')}</Badge>}</span>
              <span className="flex gap-2">
                {row.status === 'actif' && <Button aria-label={t('laundry.editNamed', { name: row.name })} onClick={() => setEditing(editing === row.id ? '' : row.id)}>{t(editing === row.id ? 'common.cancel' : 'laundry.edit')}</Button>}
                <Button aria-label={t(row.status === 'actif' ? 'laundry.archiveNamed' : 'laundry.reactivateNamed', { name: row.name })} disabled={archive.isPending} onClick={() => archive.mutate(row)}>{t(row.status === 'actif' ? 'laundry.archive' : 'laundry.reactivate')}</Button>
              </span>
            </div>
            {editing === row.id && <PlaceForm row={row} onDone={() => setEditing('')} />}
          </li>
        ))}
      </ul>
    </section>
  )
}

function PlaceForm({ row, onDone }: { row?: LinenPlace; onDone: () => void }) {
  const { t } = useTranslation()
  const [name, setName] = useState(row?.name ?? '')
  const [state, setState] = useState<LinenPlace['state']>(row?.state ?? 'propre')
  const save = useOrgMutation<LinenPlace>(() => ({ path: `laundry/places${row ? `/${row.id}` : ''}`, method: row ? 'PUT' : 'POST', here: true, body: { name, state, ...(row && { version: row.version }) } }), onDone)
  return (
    <form aria-label={row?.name ?? t('laundry.newPlace')} className="flex flex-wrap items-end gap-3" onSubmit={(e) => { e.preventDefault(); save.mutate(undefined) }}>
      <Field label={t('laundry.name')} required maxLength={60} value={name} onChange={(e) => setName(e.target.value)} />
      <Select label={t('laundry.placeState')} value={state} onChange={(e) => setState(e.target.value as typeof state)}>
        {STATES.map((s) => <option key={s} value={s}>{t(`laundry.states.${s}`)}</option>)}
      </Select>
      <Button type="submit" variant="primary" disabled={save.isPending}>{t(row ? 'profile.save' : 'laundry.createPlace')}</Button>
      <ErrorMessage error={save.error} />
    </form>
  )
}
