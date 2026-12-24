import { useState, type FormEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { Button, ErrorMessage, Field } from '@/components/ui'
import { useOrgMutation } from '@/features/admin/api'
import { Select } from '@/features/admin/shared'
import { read } from './draft'
import { isComputed, KEY_BASES, useDepartments, type AllocationKey, type Situation } from './model'

/** Une clé : à qui la charge revient, et pour quel poids. */
export function KeyEditor({ row, places, onDone }: { row?: AllocationKey; places: Situation['places']; onDone: () => void }) {
  const { t } = useTranslation()
  const departments = useDepartments()
  const [label, setLabel] = useState(row?.label ?? '')
  const [basis, setBasis] = useState<string>(row?.basis ?? 'pourcentage')
  const [shares, setShares] = useState(() => row
    ? row.shares.map((s) => ({ place: s.establishment_id, department: s.department_id ?? '', value: s.value === null ? '' : String(Number(s.value)).replace('.', ',') }))
    : places.map((p) => ({ place: p.id, department: '', value: '' })))
  const save = useOrgMutation<unknown, unknown>((body) => ({ path: row ? `accounting/allocation-keys/${row.id}` : 'accounting/allocation-keys', method: row ? 'PATCH' : 'POST', here: true, body }), onDone)
  const computed = isComputed(basis)
  const change = (i: number, part: Partial<(typeof shares)[number]>) => setShares(shares.map((s, k) => (k === i ? { ...s, ...part } : s)))
  const total = shares.reduce((sum, s) => sum + (read(s.value) || 0), 0)
  function submit(event: FormEvent) {
    event.preventDefault()
    save.mutate({
      label, basis, ...(row ? { version: row.version } : {}),
      shares: shares.map((s) => ({ establishment_id: s.place, department_id: s.department || null, value: computed || !s.value.trim() ? null : String(read(s.value)) })),
    })
  }
  return (
    <form className="space-y-4" onSubmit={submit}>
      <div className="grid gap-3 sm:grid-cols-2">
        <Field label={t('accounting.analytic.keyName')} value={label} maxLength={100} onChange={(e) => setLabel(e.target.value)} required />
        <Select label={t('accounting.analytic.basis')} value={basis} onChange={(e) => setBasis(e.target.value)}>
          {KEY_BASES.map((b) => <option key={b} value={b}>{t(`accounting.analytic.bases.${b}`)}</option>)}
        </Select>
      </div>
      <p className="text-sm text-neutral-600">{t(`accounting.analytic.basisHelp.${basis}`)}</p>
      {shares.map((s, i) => (
        <div key={i} className="grid items-end gap-3 sm:grid-cols-4">
          <Select label={t('accounting.analytic.sharePlace')} value={s.place} onChange={(e) => change(i, { place: e.target.value })}>
            {places.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
          </Select>
          <Select label={t('accounting.analytic.shareDepartment')} value={s.department} onChange={(e) => change(i, { department: e.target.value })}>
            <option value="">{t('accounting.analytic.sameDepartment')}</option>
            {departments.data?.filter((d) => d.status === 'actif' || d.id === s.department).map((d) => <option key={d.id} value={d.id}>{d.label}</option>)}
          </Select>
          {!computed && <Field label={t(basis === 'pourcentage' ? 'accounting.analytic.percent' : 'accounting.analytic.value')} inputMode="decimal" value={s.value} onChange={(e) => change(i, { value: e.target.value })} required />}
          {shares.length > 1 && <Button aria-label={t('accounting.analytic.removeShare', { rank: i + 1 })} onClick={() => setShares(shares.filter((_, k) => k !== i))}>{t('accounting.entry.remove')}</Button>}
        </div>
      ))}
      <div className="flex flex-wrap items-center gap-3">
        <Button onClick={() => setShares([...shares, { place: places[0].id, department: '', value: '' }])}>{t('accounting.analytic.addShare')}</Button>
        {basis === 'pourcentage' && <span className="text-sm tabular-nums">{t('accounting.analytic.total', { total: total.toLocaleString('fr-FR') })}</span>}
      </div>
      <ErrorMessage error={save.error} />
      <Button type="submit" disabled={save.isPending}>{t('accounting.save')}</Button>
    </form>
  )
}
