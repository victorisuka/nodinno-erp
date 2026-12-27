import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Badge, Button, CardTitle, ErrorMessage, Field } from '@/components/ui'
import { useOrgMutation } from '@/features/admin/api'
import { Select } from '@/features/admin/shared'
import { decimal, figure, usePrograms, useSupply, type LaundryProgram, type LinenSupply } from './model'

type Unit = LaundryProgram['products'][number]['unit']
type Draft = { item_id: string; name: string; unit: Unit; dose: string }
const UNITS: Unit[] = ['kg', 'g', 'l', 'cl', 'ml', 'piece']

/** Programmes de lavage et doses de produits (6.5). */
export function Programs() {
  const { t } = useTranslation()
  const [editing, setEditing] = useState('')
  const list = usePrograms(true)
  const supply = useSupply()
  const archive = useOrgMutation<LaundryProgram, LaundryProgram>((row) => ({ path: `laundry/programs/${row.id}/archive`, here: true, body: { version: row.version, archived: row.status === 'actif' } }))
  return (
    <section className="space-y-4">
      <CardTitle action={<Button onClick={() => setEditing(editing === 'new' ? '' : 'new')}>{t(editing === 'new' ? 'common.cancel' : 'laundry.programs.new')}</Button>}>{t('laundry.programs.title')}</CardTitle>
      <p className="text-sm text-neutral-600">{t('laundry.programs.help')}</p>
      <ErrorMessage error={list.error ?? supply.error ?? archive.error} />
      {editing === 'new' && supply.data && <ProgramForm supply={supply.data} onDone={() => setEditing('')} />}
      {list.data?.length === 0 && editing !== 'new' && <p>{t('laundry.programs.none')}</p>}
      {!!list.data?.length && (
        <ul className="divide-y">
          {list.data.map((row) => (
            <li key={row.id} className="space-y-3 py-3">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <p className="flex flex-wrap items-center gap-2"><strong>{row.name}</strong> <Badge>{t(`laundry.programs.bases.${row.basis}`)}</Badge>{row.status === 'archive' && <Badge>{t('laundry.archived')}</Badge>}</p>
                  <p className="text-sm text-neutral-600">{row.products.map((p) => t(`laundry.programs.line.${row.basis}`, { name: p.name, dose: figure(p.dose), unit: t(`laundry.units_.${p.unit}`) })).join(' · ')}</p>
                </div>
                <span className="flex gap-2">
                  {row.status === 'actif' && <Button aria-label={t('laundry.editNamed', { name: row.name })} onClick={() => setEditing(editing === row.id ? '' : row.id)}>{t(editing === row.id ? 'common.cancel' : 'laundry.edit')}</Button>}
                  <Button aria-label={t(row.status === 'actif' ? 'laundry.archiveNamed' : 'laundry.reactivateNamed', { name: row.name })} disabled={archive.isPending} onClick={() => archive.mutate(row)}>{t(row.status === 'actif' ? 'laundry.archive' : 'laundry.reactivate')}</Button>
                </span>
              </div>
              {editing === row.id && supply.data && <ProgramForm row={row} supply={supply.data} onDone={() => setEditing('')} />}
            </li>
          ))}
        </ul>
      )}
    </section>
  )
}

function ProgramForm({ row, supply, onDone }: { row?: LaundryProgram; supply: LinenSupply; onDone: () => void }) {
  const { t } = useTranslation()
  const [name, setName] = useState(row?.name ?? '')
  const [basis, setBasis] = useState<LaundryProgram['basis']>(row?.basis ?? 'kilo')
  const [rows, setRows] = useState<Draft[]>(row?.products.map((p) => ({ item_id: p.item_id ?? '', name: p.name, unit: p.unit, dose: p.dose.replace('.', ',') })) ?? [{ item_id: '', name: '', unit: 'g', dose: '' }])
  const change = (index: number, part: Partial<Draft>) => setRows(rows.map((r, i) => (i === index ? { ...r, ...part } : r)))
  const save = useOrgMutation<LaundryProgram>(() => ({
    path: `laundry/programs${row ? `/${row.id}` : ''}`, method: row ? 'PUT' : 'POST', here: true,
    body: { ...(row && { version: row.version }), name, basis, products: rows.map((r) => ({ item_id: r.item_id || null, name: r.name, unit: r.unit, dose: decimal(r.dose) })) },
  }), onDone)
  // Un article archivé, ou le Stock arrêté : le programme garde son produit.
  const items = (r: Draft) => (!r.item_id || supply.items.some((i) => i.id === r.item_id) ? supply.items : [{ id: r.item_id, name: r.name, unit: r.unit, units: [r.unit], places: [] }, ...supply.items])
  return (
    <form aria-label={row?.name ?? t('laundry.programs.new')} className="card space-y-4" onSubmit={(e) => { e.preventDefault(); save.mutate(undefined) }}>
      <div className="grid gap-4 sm:grid-cols-2">
        <Field label={t('laundry.name')} required maxLength={60} value={name} onChange={(e) => setName(e.target.value)} />
        <Select label={t('laundry.programs.basis')} value={basis} onChange={(e) => setBasis(e.target.value as typeof basis)}>
          {(['kilo', 'cycle'] as const).map((b) => <option key={b} value={b}>{t(`laundry.programs.bases.${b}`)}</option>)}
        </Select>
      </div>
      {rows.map((r, i) => {
        const units = r.item_id ? items(r).find((x) => x.id === r.item_id)!.units as Unit[] : UNITS
        return (
          <div key={i} role="group" aria-label={t('laundry.programs.product', { number: i + 1 })} className="flex flex-wrap items-end gap-3 border-t pt-3">
            {(supply.stock || r.item_id) && (
              <Select label={t('laundry.programs.item')} value={r.item_id} onChange={(e) => { const item = supply.items.find((x) => x.id === e.target.value); change(i, { item_id: e.target.value, name: '', unit: item ? item.units[item.units.length > 1 ? 1 : 0] as Unit : r.unit }) }}>
                <option value="">{t('laundry.programs.unstocked')}</option>
                {items(r).map((x) => <option key={x.id} value={x.id}>{x.name}</option>)}
              </Select>
            )}
            {!r.item_id && <Field label={t('laundry.programs.productName')} required maxLength={100} value={r.name} onChange={(e) => change(i, { name: e.target.value })} />}
            <Field label={t(`laundry.programs.dose.${basis}`)} className="w-32" required inputMode="decimal" pattern="[0-9]+([.,][0-9]{1,4})?" value={r.dose} onChange={(e) => change(i, { dose: e.target.value })} />
            <Select label={t('laundry.programs.unit')} value={r.unit} onChange={(e) => change(i, { unit: e.target.value as Unit })}>
              {units.map((u) => <option key={u} value={u}>{t(`laundry.units_.${u}`)}</option>)}
            </Select>
            <Button aria-label={t('laundry.programs.remove', { number: i + 1 })} onClick={() => setRows(rows.filter((_, n) => n !== i))}>{t('laundry.remove')}</Button>
          </div>
        )
      })}
      <ErrorMessage error={save.error} />
      <div className="flex flex-wrap gap-2">
        <Button type="submit" variant="primary" disabled={!rows.length || save.isPending}>{t(row ? 'profile.save' : 'laundry.programs.create')}</Button>
        <Button onClick={() => setRows([...rows, { item_id: '', name: '', unit: 'g', dose: '' }])}>{t('laundry.programs.add')}</Button>
      </div>
    </form>
  )
}
