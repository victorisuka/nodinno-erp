import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Button, CardTitle, Field } from '@/components/ui'
import { Select } from '@/features/admin/shared'
import { ChoiceField } from '@/features/maintenance/shared'
import { CustomerChooser } from '@/features/pms/ReservationsPages'
import { FAMILIES, emptyGroup, fresh, nameOf, operatorsOf, type Criterion, type Group, type Labels, type Options, type Rule, type Shape } from './segments'

type Props = { options: Options; labels: Labels; onLabel: (id: string, name: string) => void }
const swap = <T,>(rows: T[], index: number, row: T | null) => rows.flatMap((old, i) => (i !== index ? [old] : row === null ? [] : [row]))
/** Au-delà, les cases à cocher prennent trop de place. */
const TICKS = 12
const MAX_GROUPS = 5
const MAX_CRITERIA = 8

/** Groupes de critères : « et », « ou », « sauf » (6.1). */
export function SegmentRuleEditor({ rule, onChange, ...props }: Props & { rule: Rule; onChange: (rule: Rule) => void }) {
  const { t } = useTranslation()
  const several = rule.groups.filter((g) => !g.exclude).length > 1
  const add = (exclude: boolean) => onChange({ ...rule, groups: [...rule.groups, emptyGroup(exclude)] })
  return (
    <div className="space-y-4">
      {several && (
        <Select label={t('segments.between')} value={rule.match} onChange={(e) => onChange({ ...rule, match: e.target.value as Rule['match'] })}>
          <option value="all">{t('segments.allGroups')}</option><option value="any">{t('segments.anyGroup')}</option>
        </Select>
      )}
      {rule.groups.map((group, i) => (
        <GroupEditor key={i} {...props} group={group} rank={i + 1} onChange={(next) => onChange({ ...rule, groups: swap(rule.groups, i, next) })}
          onRemove={rule.groups.length > 1 ? () => onChange({ ...rule, groups: swap(rule.groups, i, null) }) : undefined} />
      ))}
      {rule.groups.length < MAX_GROUPS && (
        <div className="flex flex-wrap gap-2">
          <Button onClick={() => add(false)}>{t('segments.addGroup')}</Button>
          <Button onClick={() => add(true)}>{t('segments.addExcept')}</Button>
        </div>
      )}
    </div>
  )
}

function GroupEditor({ group, rank, onChange, onRemove, options, ...props }: Props & { group: Group; rank: number; onChange: (group: Group) => void; onRemove?: () => void }) {
  const { t } = useTranslation()
  const shapes = new Map(options.criteria.map((s) => [s.code, s]))
  const title = t(group.exclude ? 'segments.exceptGroup' : 'segments.group', { rank })
  return (
    <section className="card space-y-4" aria-label={title}>
      <CardTitle action={onRemove && <Button onClick={onRemove}>{t('segments.removeGroup')}</Button>}>{title}</CardTitle>
      {group.criteria.length > 1 && (
        <Select label={t('segments.inside')} value={group.match} onChange={(e) => onChange({ ...group, match: e.target.value as Group['match'] })}>
          <option value="all">{t('segments.allCriteria')}</option><option value="any">{t('segments.anyCriterion')}</option>
        </Select>
      )}
      <ul className="divide-y">
        {group.criteria.map((row, i) => {
          const shape = shapes.get(row.criterion)
          const remove = () => onChange({ ...group, criteria: swap(group.criteria, i, null) })
          return (
            <li key={i} className="space-y-3 py-3">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <strong>{t(`segments.criteria.${row.criterion}`)}</strong>
                <button type="button" className="text-sm underline" aria-label={t('segments.removeOne', { name: t(`segments.criteria.${row.criterion}`) })} onClick={remove}>{t('segments.remove')}</button>
              </div>
              {shape && <CriterionEditor {...props} options={options} shape={shape} row={row} onChange={(next) => onChange({ ...group, criteria: swap(group.criteria, i, next) })} />}
            </li>
          )
        })}
      </ul>
      {group.criteria.length < MAX_CRITERIA && (
        <Select label={t('segments.addCriterion')} value="" onChange={(e) => {
          const shape = shapes.get(e.target.value)
          if (shape) onChange({ ...group, criteria: [...group.criteria, fresh(shape)] })
        }}>
          <option value="">{t('segments.pickCriterion')}</option>
          {FAMILIES.map((family) => {
            const mine = options.criteria.filter((s) => s.family === family)
            return mine.length > 0 && <optgroup key={family} label={t(`segments.families.${family}`)}>{mine.map((s) => <option key={s.code} value={s.code}>{t(`segments.criteria.${s.code}`)}</option>)}</optgroup>
          })}
        </Select>
      )}
    </section>
  )
}

function CriterionEditor({ row, shape, onChange, options, ...props }: Props & { row: Criterion; shape: Shape; onChange: (row: Criterion) => void }) {
  const { t } = useTranslation()
  const money = shape.family === 'amounts'
  const said = money ? t('segments.amountIn', { currency: options.currency }) : t(`segments.counts.${shape.code}`, { defaultValue: t('segments.number') })
  return (
    <div className="space-y-3">
      {(shape.count || shape.since || shape.period) && (
        <div className="grid grid-cols-1 items-end gap-4 sm:grid-cols-2">
          {(shape.count || shape.since) && (
            <>
              <Select label={t('segments.compare')} value={row.op} onChange={(e) => onChange({ ...row, op: e.target.value as Criterion['op'] })}>
                {operatorsOf(shape).map((op) => <option key={op} value={op}>{t(`segments.opNames.${op}`)}</option>)}
              </Select>
              <Field label={said} type="number" inputMode={money ? 'decimal' : 'numeric'} min={0} step={money ? '0.01' : 1} value={row.value ?? ''} onChange={(e) => onChange({ ...row, value: e.target.value })} />
            </>
          )}
          {shape.since && (
            <Select label={t('segments.unit')} value={row.unit} onChange={(e) => onChange({ ...row, unit: e.target.value as Criterion['unit'] })}>
              {(['days', 'months'] as const).map((u) => <option key={u} value={u}>{t(`segments.unitNames.${u}`)}</option>)}
            </Select>
          )}
          {shape.period && (
            <Field label={t('segments.months')} type="number" inputMode="numeric" min={1} max={120} value={row.months ?? ''}
              onChange={(e) => onChange({ ...row, months: e.target.value ? Number(e.target.value) : undefined })} />
          )}
        </div>
      )}
      {shape.choices && <Choices {...props} options={options} shape={shape} row={row} onChange={onChange} />}
    </div>
  )
}

function Choices({ row, shape, onChange, options, labels, onLabel }: Props & { row: Criterion; shape: Shape; onChange: (row: Criterion) => void }) {
  const { t } = useTranslation()
  const [picked, setPicked] = useState(0)
  const chosen = row.choices ?? []
  const set = (choices: string[]) => onChange({ ...row, choices })
  const name = (value: string) => nameOf(row.criterion, value, labels, t)
  const add = (value: string) => { if (value && !chosen.includes(value)) set([...chosen, value]); setPicked(picked + 1) }
  const offered = Object.keys(options.choices[shape.choices] ?? {})
  const company = shape.choices === 'companies'
  if (!company && offered.length <= TICKS) {
    // Une valeur retirée depuis reste montrée tant que la règle la cite.
    const all = [...offered, ...chosen.filter((v) => !offered.includes(v))].sort((a, b) => (shape.choices === 'days' ? Number(a) - Number(b) : 0))
    if (!all.length) return <p className="text-sm">{t('segments.nothingToChoose')}</p>
    return (
      <fieldset>
        <legend className="mb-1 text-sm font-medium text-neutral-700">{t(shape.optional ? 'segments.chooseOrAll' : 'segments.choose')}</legend>
        <div className="flex flex-wrap gap-x-5 gap-y-1">
          {all.map((v) => (
            <label key={v} className="flex min-h-11 items-center gap-2">
              <input type="checkbox" className="size-5" checked={chosen.includes(v)} onChange={(e) => set(e.target.checked ? [...chosen, v] : chosen.filter((c) => c !== v))} /> {name(v)}
            </label>
          ))}
        </div>
      </fieldset>
    )
  }
  return (
    <div className="space-y-2">
      <ul className="flex flex-wrap gap-2">
        {chosen.map((v) => <li key={v}><Button aria-label={t('segments.removeOne', { name: name(v) })} onClick={() => set(chosen.filter((c) => c !== v))}>{name(v)} ✕</Button></li>)}
      </ul>
      {company
        ? <CustomerChooser key={picked} label={t('segments.addCompany')} chosen={null} onChoose={(found) => { if (found) { onLabel(found.id, found.name); add(found.id) } }} />
        : <ChoiceField key={picked} label={t('segments.addValue')} value="" choices={offered.filter((v) => !chosen.includes(v)).map((id) => ({ id, label: name(id) }))} onChange={add} />}
    </div>
  )
}
