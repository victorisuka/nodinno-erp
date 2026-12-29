import { useState, type FormEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { Button, ErrorMessage, Field } from '@/components/ui'
import { useOrgMutation } from '@/features/admin/api'
import { emptyLevel, MAX_LEVELS, whole, type Level, type Program, type Rules } from './loyalty'

const swap = <T,>(rows: T[], index: number, row: T) => rows.map((old, i) => (i === index ? row : old))
/** « 0.05 » : la case ne montre pas les zéros de la base. */
const plain = (value: string) => String(Number(value))
const has = (rows: string[], value: string, on: boolean) => (on ? [...rows, value] : rows.filter((v) => v !== value))

function Tick({ label, checked, onChange }: { label: string; checked: boolean; onChange: (on: boolean) => void }) {
  return <label className="flex min-h-11 items-center gap-2"><input type="checkbox" className="size-5" checked={checked} onChange={(e) => onChange(e.target.checked)} /> {label}</label>
}

function Area({ label, value, rows, maxLength, onChange }: { label: string; value: string; rows: number; maxLength: number; onChange: (text: string) => void }) {
  return <label className="block space-y-1.5 text-sm font-medium text-neutral-700"><span>{label}</span><textarea className="control font-normal" rows={rows} maxLength={maxLength} value={value} onChange={(e) => onChange(e.target.value)} /></label>
}

/** Le brouillon : rien n'est refusé avant la publication, sauf un nombre illisible. */
export function LoyaltyDraftForm({ program, draft, onDirty }: { program: Program; draft: Rules; onDirty: () => void }) {
  const { t } = useTranslation()
  const [name, setName] = useState(program.name)
  const [data, setData] = useState({ ...draft, base_rate: plain(draft.base_rate), point_value: plain(draft.point_value), levels: draft.levels.map((l) => ({ ...l, multiplier: plain(l.multiplier) })) })
  const save = useOrgMutation<Program, void>(() => ({ path: 'crm/loyalty/program/draft', method: 'PUT', here: true, body: { ...data, name, version: draft.version } }))
  const set = (more: Partial<Rules>) => { setData({ ...data, ...more }); onDirty() }
  const setLevel = (index: number, more: Partial<Level>) => set({ levels: swap(data.levels, index, { ...data.levels[index], ...more }) })
  const submit = (event: FormEvent) => { event.preventDefault(); save.mutate() }
  return (
    <form onSubmit={submit} className="space-y-6">
      <div className="grid grid-cols-1 items-end gap-4 sm:grid-cols-2">
        <Field label={t('loyaltyProgram.name')} maxLength={80} required value={name} onChange={(e) => { setName(e.target.value); onDirty() }} />
        <Field label={t('loyaltyProgram.baseRate', { currency: program.currency })} type="number" min={0} step="0.0001" required value={data.base_rate} onChange={(e) => set({ base_rate: e.target.value })} />
        <Field label={t('loyaltyProgram.pointValue', { currency: program.currency })} type="number" min={0} step="0.0001" required value={data.point_value} onChange={(e) => set({ point_value: e.target.value })} />
        <Field label={t('loyaltyProgram.expiryMonths')} type="number" min={1} max={120} required value={data.expiry_months} onChange={(e) => set({ expiry_months: Number(e.target.value) })} />
        <Field label={t('loyaltyProgram.approvalOver')} type="number" min={0} max={1000000} required value={data.approval_over} onChange={(e) => set({ approval_over: Number(e.target.value) })} />
      </div>
      <fieldset>
        <legend className="font-semibold">{t('loyaltyProgram.families')}</legend>
        <div className="flex flex-wrap gap-x-5">{program.families.map((f) => <Tick key={f.code} label={f.name} checked={data.families.includes(f.code)} onChange={(on) => set({ families: has(data.families, f.code, on) })} />)}</div>
      </fieldset>
      <fieldset>
        <legend className="font-semibold">{t('loyaltyProgram.excluded')}</legend>
        <Tick label={t('loyaltyProgram.eventsTick')} checked={data.exclude_events} onChange={(on) => set({ exclude_events: on })} />
        {program.sources.map((s) => <Tick key={s} label={t('loyaltyProgram.nightsTick', { source: t(`segments.values.sources.${s}`) })} checked={data.excluded_sources.includes(s)} onChange={(on) => set({ excluded_sources: has(data.excluded_sources, s, on) })} />)}
      </fieldset>
      {data.levels.map((level, i) => (
        <fieldset key={i} className="space-y-4 rounded border border-neutral-300 p-4">
          <legend className="px-1 font-semibold">{t('loyaltyProgram.levelRank', { rank: i + 1 })}</legend>
          <div className="grid grid-cols-1 items-end gap-4 sm:grid-cols-2">
            <Field label={t('loyaltyProgram.nameFr')} maxLength={60} required value={level.name.fr} onChange={(e) => setLevel(i, { name: { ...level.name, fr: e.target.value } })} />
            <Field label={t('loyaltyProgram.nameEn')} maxLength={60} value={level.name.en ?? ''} onChange={(e) => setLevel(i, { name: { ...level.name, en: e.target.value } })} />
            {i > 0 && <Field label={t('loyaltyProgram.fromNights')} type="number" min={0} max={366} value={level.nights ?? ''} onChange={(e) => setLevel(i, { nights: whole(e.target.value) })} />}
            {i > 0 && <Field label={t('loyaltyProgram.fromPoints')} type="number" min={0} value={level.points ?? ''} onChange={(e) => setLevel(i, { points: whole(e.target.value) })} />}
            <Field label={t('loyaltyProgram.multiplier')} type="number" min={1} max={10} step="0.01" required value={level.multiplier} onChange={(e) => setLevel(i, { multiplier: e.target.value })} />
          </div>
          {i === 0 && <p className="text-sm text-neutral-600">{t('loyaltyProgram.onJoining')}</p>}
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
            {(['fr', 'en'] as const).map((code) => <Area key={code} label={t(`loyaltyProgram.benefits.${code}`)} rows={3} maxLength={960} value={(level.benefits[code] ?? []).join('\n')} onChange={(text) => setLevel(i, { benefits: { ...level.benefits, [code]: text ? text.split('\n') : [] } })} />)}
          </div>
          <Tick label={t('loyaltyProgram.upgrade')} checked={!!level.upgrade} onChange={(on) => setLevel(i, { upgrade: on })} />
          {!level.key && <Button onClick={() => set({ levels: data.levels.filter((_, n) => n !== i) })}>{t('loyaltyProgram.removeLevel')}</Button>}
        </fieldset>
      ))}
      {data.levels.length < MAX_LEVELS && <Button onClick={() => set({ levels: [...data.levels, emptyLevel()] })}>{t('loyaltyProgram.addLevel')}</Button>}
      <div className="space-y-4">
        <p className="text-sm">{t('loyaltyProgram.termsHelp')}</p>
        {(['fr', 'en'] as const).map((code) => <Area key={code} label={t(`loyaltyProgram.terms.${code}`)} rows={8} maxLength={20000} value={data.terms[code] ?? ''} onChange={(text) => set({ terms: { ...data.terms, [code]: text } })} />)}
      </div>
      <ErrorMessage error={save.error} />
      <Button type="submit" disabled={save.isPending}>{t('loyaltyProgram.save')}</Button>
    </form>
  )
}
