import { useState, type FormEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { Button, CardTitle, ErrorMessage, Field } from '@/components/ui'
import { useOrgMutation } from '@/features/admin/api'
import { Select } from '@/features/admin/shared'
import { amount } from '@/features/socle/billing'
import { showDates } from '@/lib/dates'
import { read } from './draft'
import type { Asset, AssetControl, AssetFamily, AssetSetup } from './model'

type Candidate = AssetControl['candidates'][number]
type Cost = { key: number; kind: string; label: string; amount: string; lineId: string }
type Part = { key: number; label: string; cost: string; residual: string; months: string; method: string; opening: string; depreciation: string | null; charge: string | null }
let last = 0
const typed = (value: string) => String(Number(value)).replace('.', ',')
const plain = (value: string) => String(read(value))

/** Une fiche : ce que le bien a coûté, puis comment sa valeur se répartit et s'amortit. */
export function AssetEditor({ row, setup, families, candidates, from, onDone }: {
  row?: Asset; setup: AssetSetup; families: AssetFamily[]; candidates: Candidate[]; from?: Candidate; onDone: (asset: Asset) => void
}) {
  const { t } = useTranslation()
  const usable = families.filter((f) => f.status === 'actif' || f.id === row?.family_id)
  const first = usable.find((f) => f.id === row?.family_id) ?? usable.find((f) => f.asset_account_id === from?.account_id) ?? usable[0]
  const planOf = (f?: AssetFamily) => ({ months: f?.months ? String(f.months) : '', method: f?.method ?? 'lineaire', depreciation: f?.depreciation_account_id ?? null, charge: f?.charge_account_id ?? null })
  const [form, setForm] = useState({
    family: first?.id ?? '', label: row?.label ?? from?.label ?? '', code: row?.code ?? '', place: row?.establishment_id ?? from?.establishment_id ?? setup.places[0]?.id ?? '',
    department: row?.department_id ?? '', location: row?.location ?? '', serial: row?.serial_number ?? '', note: row?.note ?? '', acquired: row?.acquired_on ?? from?.day ?? setup.today, service: row ? row.in_service_on ?? '' : from?.day ?? setup.today,
  })
  const set = (part: Partial<typeof form>) => setForm({ ...form, ...part })
  const fromLine = (c: Candidate): Cost => ({ key: ++last, kind: 'achat', label: c.label, amount: typed(c.amount), lineId: c.line_id })
  const [costs, setCosts] = useState<Cost[]>(() => row
    ? row.costs.map((c) => ({ key: ++last, kind: c.kind, label: c.label, amount: typed(c.amount), lineId: c.line_id ?? '' }))
    : from ? [fromLine(from)] : [{ key: ++last, kind: 'achat', label: '', amount: '', lineId: '' }])
  const [parts, setParts] = useState<Part[]>(() => row
    ? row.components.map((c) => ({ key: ++last, label: c.label, cost: typed(c.cost), residual: Number(c.residual) ? typed(c.residual) : '', months: c.months ? String(c.months) : '', method: c.method, opening: Number(c.opening) ? typed(c.opening) : '', depreciation: c.depreciation_account_id, charge: c.charge_account_id }))
    : [{ key: ++last, label: '', cost: '', residual: '', opening: '', ...planOf(first) }])
  const save = useOrgMutation<Asset>((body) => ({ path: row ? `accounting/fixed-assets/${row.id}` : 'accounting/fixed-assets', method: row ? 'PUT' : 'POST', here: true, body }), onDone)
  const family = usable.find((f) => f.id === form.family)
  const cents = (value: string) => Math.round((read(value) || 0) * 10000)
  const total = costs.reduce((sum, c) => sum + cents(c.amount), 0) / 10000
  const single = parts.length === 1
  const split = single ? total : parts.reduce((sum, p) => sum + cents(p.cost), 0) / 10000
  // Déjà en service avant la tenue dans Nodinno : ce qui était amorti ailleurs se saisit.
  const earlier = !!form.service && !!setup.kept_from && form.service < setup.kept_from
  // La dépense décide du compte : tant que le bien est en cours, il reste sur le sien.
  const lines = new Map(candidates.map((c) => [c.line_id, c]))
  const lineAccount = costs.map((c) => lines.get(c.lineId)?.account_id).find(Boolean) ?? row?.account_id
  const change = (key: number, part: Partial<Cost>) => setCosts(costs.map((c) => (c.key === key ? { ...c, ...part } : c)))
  const alter = (key: number, part: Partial<Part>) => setParts(parts.map((p) => (p.key === key ? { ...p, ...part } : p)))
  const offered = candidates.filter((c) => c.establishment_id === form.place && (!lineAccount || c.account_id === lineAccount) && !costs.some((k) => k.lineId === c.line_id))
  function pickFamily(id: string) {
    set({ family: id })
    const next = usable.find((f) => f.id === id)
    setParts(parts.map((p) => ({ ...p, ...planOf(next) })))
  }
  function submit(event: FormEvent) {
    event.preventDefault()
    const linked = costs.some((c) => c.lineId)
    save.mutate({
      code: form.code, family_id: form.family, label: form.label, establishment_id: form.place, department_id: form.department, location: form.location, serial_number: form.serial, note: form.note,
      acquired_on: form.acquired, in_service_on: form.service || null, account_id: linked ? lineAccount ?? null : null,
      costs: costs.map((c) => ({ kind: c.kind, label: c.label, amount: plain(c.amount), line_id: c.lineId || null })),
      components: parts.map((p) => ({
        label: p.label, cost: single ? String(total) : plain(p.cost), residual: p.residual ? plain(p.residual) : null, method: p.method, months: p.method === 'lineaire' ? Number(p.months) : null,
        depreciation_account_id: p.depreciation, charge_account_id: p.charge, opening: earlier && p.method === 'lineaire' && p.opening.trim() ? plain(p.opening) : null,
      })),
      ...(row ? { version: row.version } : {}),
    })
  }
  return (
    <form className="space-y-6" onSubmit={submit}>
      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
        <Field label={t('accounting.asset.label')} value={form.label} maxLength={200} onChange={(e) => set({ label: e.target.value })} required />
        <Select label={t('accounting.asset.family')} value={form.family} onChange={(e) => pickFamily(e.target.value)} required>
          {usable.map((f) => <option key={f.id} value={f.id}>{f.label}</option>)}
        </Select>
        {!row && <Field label={t('accounting.asset.code')} value={form.code} maxLength={40} onChange={(e) => set({ code: e.target.value })} />}
        <Select label={t('accounting.entry.place')} value={form.place} onChange={(e) => set({ place: e.target.value })} required>
          {setup.places.map((p) => <option key={p.id} value={p.id}>{p.label}</option>)}
        </Select>
        <Select label={t('accounting.asset.department')} value={form.department} onChange={(e) => set({ department: e.target.value })} required>
          <option value="">{t('accounting.choose')}</option>
          {setup.departments.map((d) => <option key={d.id} value={d.id}>{d.label}</option>)}
        </Select>
        <Field label={t('accounting.asset.location')} value={form.location} maxLength={100} onChange={(e) => set({ location: e.target.value })} />
        <Field type="date" label={t('accounting.asset.acquiredOn')} value={form.acquired} max={setup.today} onChange={(e) => set({ acquired: e.target.value })} required />
        <Field type="date" label={t('accounting.asset.serviceOn')} value={form.service} max={setup.today} onChange={(e) => set({ service: e.target.value })} />
        <Field label={t('accounting.asset.serial')} value={form.serial} maxLength={100} onChange={(e) => set({ serial: e.target.value })} />
      </div>
      {!form.service && <p className="text-sm text-neutral-600">{t('accounting.asset.pendingHelp')}</p>}
      <section className="space-y-3">
        <CardTitle>{t('accounting.asset.costs')}</CardTitle>
        {costs.map((c, i) => (
          <div key={c.key} className="grid items-end gap-3 sm:grid-cols-4">
            <Select label={t('accounting.asset.costKind')} value={c.kind} onChange={(e) => change(c.key, { kind: e.target.value })}>
              {(['achat', 'frais'] as const).map((k) => <option key={k} value={k}>{t(`accounting.asset.costKinds.${k}`)}</option>)}
            </Select>
            <Field label={t('accounting.asset.costLabel')} value={c.label} maxLength={200} onChange={(e) => change(c.key, { label: e.target.value })} />
            <Field label={t('accounting.asset.amount', { currency: setup.currency })} inputMode="decimal" value={c.amount} onChange={(e) => change(c.key, { amount: e.target.value })} required />
            <div className="flex items-center gap-2 text-sm">
              {c.lineId && <span>{t('accounting.asset.linked')}</span>}
              {costs.length > 1 && <Button aria-label={t('accounting.asset.removeCost', { rank: i + 1 })} onClick={() => setCosts(costs.filter((k) => k.key !== c.key))}>{t('accounting.entry.remove')}</Button>}
            </div>
          </div>
        ))}
        <div className="flex flex-wrap items-end gap-3">
          <Button onClick={() => setCosts([...costs, { key: ++last, kind: 'frais', label: '', amount: '', lineId: '' }])}>{t('accounting.asset.addCost')}</Button>
          {offered.length > 0 && (
            <Select label={t('accounting.asset.addLine')} value="" onChange={(e) => { const c = lines.get(e.target.value); if (c) setCosts([...costs.filter((k) => k.amount || k.lineId), { ...fromLine(c), kind: costs.some((k) => k.amount || k.lineId) ? 'frais' : 'achat' }]) }}>
              <option value="">{t('accounting.choose')}</option>
              {offered.map((c) => <option key={c.line_id} value={c.line_id}>{showDates(`${c.day} ${c.label} ${amount(c.amount, setup.currency)}`)}</option>)}
            </Select>
          )}
        </div>
        <p className="font-semibold">{t('accounting.asset.totalCost', { amount: amount(total, setup.currency) })}</p>
      </section>
      <section className="space-y-3">
        <CardTitle>{t('accounting.asset.plan')}</CardTitle>
        <p className="text-sm text-neutral-600">{t('accounting.asset.planHelp')}</p>
        {parts.map((p, i) => (
          <div key={p.key} className="grid items-end gap-3 sm:grid-cols-3 lg:grid-cols-6">
            {!single && <Field label={t('accounting.asset.component')} value={p.label} maxLength={200} onChange={(e) => alter(p.key, { label: e.target.value })} required />}
            {!single && <Field label={t('accounting.asset.amount', { currency: setup.currency })} inputMode="decimal" value={p.cost} onChange={(e) => alter(p.key, { cost: e.target.value })} required />}
            {p.method === 'lineaire'
              ? (
                <>
                  <Field label={t('accounting.asset.months')} type="number" min={1} max={1200} value={p.months} onChange={(e) => alter(p.key, { months: e.target.value })} required />
                  <Field label={t('accounting.asset.residual')} inputMode="decimal" value={p.residual} onChange={(e) => alter(p.key, { residual: e.target.value })} />
                  {earlier && <Field label={showDates(t('accounting.asset.openingField', { day: setup.kept_from }))} inputMode="decimal" value={p.opening} onChange={(e) => alter(p.key, { opening: e.target.value })} required />}
                </>
              )
              : <p className="self-center text-sm">{t('accounting.asset.methods.non_amortissable')}</p>}
            {!single && <Button aria-label={t('accounting.asset.removePart', { rank: i + 1 })} onClick={() => setParts(parts.filter((k) => k.key !== p.key))}>{t('accounting.entry.remove')}</Button>}
          </div>
        ))}
        <Button onClick={() => setParts([...(single && !parts[0].cost ? [{ ...parts[0], cost: total ? typed(String(total)) : '', label: parts[0].label || form.label }] : parts), { key: ++last, label: '', cost: '', residual: '', opening: '', ...planOf(family) }])}>{t('accounting.asset.addPart')}</Button>
        {!single && cents(String(split)) !== cents(String(total)) && <p role="status" className="text-sm text-red-700">{t('accounting.asset.splitGap', { split: amount(split, setup.currency), total: amount(total, setup.currency) })}</p>}
      </section>
      <Field label={t('accounting.asset.note')} value={form.note} maxLength={500} onChange={(e) => set({ note: e.target.value })} />
      <ErrorMessage error={save.error} />
      <Button type="submit" disabled={save.isPending || !form.family}>{t('accounting.save')}</Button>
    </form>
  )
}
