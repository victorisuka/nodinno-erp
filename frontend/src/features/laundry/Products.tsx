import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { CardTitle, ErrorMessage, Field } from '@/components/ui'
import { Select } from '@/features/admin/shared'
import { decimal, figure, only, pieces, usePrograms, useSupply } from './model'

type Values = { program: string; weight: string; cycles: string; warehouse: string | null; used: Record<string, string> }

/** Produits d'un lavage fait à l'hôtel : la dose prévue s'affiche, la quantité versée se corrige (6.5). */
export function Products({ weight, onChange }: { weight: string | null; onChange: (body: object | null) => void }) {
  const { t } = useTranslation()
  const programs = usePrograms()
  const supply = useSupply()
  const [values, setValues] = useState<Values>({ program: '', weight: '', cycles: '1', warehouse: null, used: {} })
  const program = programs.data?.find((p) => p.id === values.program)
  const byKilo = program?.basis === 'kilo'
  const base = Number(byKilo ? weight ?? decimal(values.weight) : pieces(values.cycles)) || 0
  const planned = (dose: string) => String(Math.round(Number(dose) * base * 10_000) / 10_000)
  const stocked = !!supply.data?.stock && !!program?.products.some((p) => p.item_id)
  const depots = [...new Map(supply.data?.items.filter((i) => program?.products.some((p) => p.item_id === i.id)).flatMap((i) => i.places).map((p) => [p.warehouse_id, { id: p.warehouse_id, name: p.name }])).values()]
  const warehouse = values.warehouse ?? only(depots)
  const set = (part: Partial<Values>) => setValues({ ...values, ...part })
  const read = (id: string, dose: string) => (values.used[id] === undefined ? planned(dose) : decimal(values.used[id]))
  const rows = program?.products.map((p) => ({ product_id: p.id, used: read(p.id, p.dose) })) ?? []
  const ready = !program || (base > 0 && (!stocked || !!warehouse) && rows.every((r) => r.used !== null))
  const body = !ready ? null : !program ? {} : {
    program_id: program.id, warehouse_id: stocked ? warehouse : null, products: rows, ...(byKilo ? !weight && { weight: decimal(values.weight) } : { cycles: pieces(values.cycles) }),
  }
  const key = JSON.stringify(body)
  useEffect(() => onChange(JSON.parse(key)), [key, onChange])
  if (!programs.data?.length) return <ErrorMessage error={programs.error} />
  return (
    <fieldset className="card space-y-3">
      <CardTitle>{t('laundry.products.title')}</CardTitle>
      <div className="grid gap-4 sm:grid-cols-2">
        <Select label={t('laundry.products.pick')} value={values.program} onChange={(e) => set({ program: e.target.value, used: {}, warehouse: null })}>
          <option value="">{t('laundry.products.none')}</option>
          {programs.data.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
        </Select>
        {program && !byKilo && <Field label={t('laundry.products.cycles')} required inputMode="numeric" pattern="[1-9][0-9]*" value={values.cycles} onChange={(e) => set({ cycles: e.target.value })} />}
        {byKilo && (weight ? <p className="self-end pb-2">{t('laundry.batches.weightOf', { weight: figure(weight) })}</p>
          : <Field label={t('laundry.products.weight')} required inputMode="decimal" pattern="[0-9]+([.,][0-9]{1,2})?" value={values.weight} onChange={(e) => set({ weight: e.target.value })} />)}
        {stocked && (
          <Select label={t('laundry.products.warehouse')} required value={warehouse} onChange={(e) => set({ warehouse: e.target.value })}>
            <option value="">{t('laundry.choose')}</option>
            {depots.map((d) => <option key={d.id} value={d.id}>{d.name}</option>)}
          </Select>
        )}
      </div>
      {stocked && depots.length === 0 && <p role="alert">{t('laundry.products.empty')}</p>}
      {program && base > 0 && (
        <ul className="space-y-3">
          {program.products.map((p) => (
            <li key={p.id} className="flex flex-wrap items-end gap-3">
              <div className="min-w-40 flex-1 self-center"><p className="font-semibold">{p.name}</p><p className="text-sm text-neutral-600">{t('laundry.products.dose', { planned: figure(planned(p.dose)), unit: t(`laundry.units_.${p.unit}`) })}</p></div>
              <Field label={t('laundry.products.used', { unit: t(`laundry.units_.${p.unit}`) })} aria-label={t('laundry.products.usedNamed', { name: p.name })} className="w-32" inputMode="decimal" pattern="[0-9]+([.,][0-9]{1,4})?" value={values.used[p.id] ?? planned(p.dose).replace('.', ',')} onChange={(e) => set({ used: { ...values.used, [p.id]: e.target.value } })} />
            </li>
          ))}
        </ul>
      )}
      <ErrorMessage error={supply.error} />
    </fieldset>
  )
}
