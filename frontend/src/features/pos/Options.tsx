import { useTranslation } from 'react-i18next'
import { amount } from '@/features/socle/billing'
import { cn } from '@/lib/utils'
import type { OptionGroup } from './model'

function toggled(group: OptionGroup, picked: string[], id: string) {
  if (picked.includes(id)) return picked.filter((p) => p !== id)
  const inGroup = group.options.map((o) => o.id)
  if (group.maximum === 1) return [...picked.filter((p) => !inGroup.includes(p)), id]
  const count = picked.filter((p) => inGroup.includes(p)).length
  return group.maximum === null || count < group.maximum ? [...picked, id] : picked
}

/** Bouton d'un choix, retenu ou non. */
export function Choice({ active, disabled, onClick, children }: { active: boolean; disabled?: boolean; onClick: () => void; children: React.ReactNode }) {
  return (
    <button type="button" aria-pressed={active} disabled={disabled} onClick={onClick}
      className={cn('min-h-11 rounded-lg border-2 px-3 disabled:bg-neutral-100 disabled:text-neutral-500', active ? 'border-brand-700 bg-brand-100 font-semibold text-brand-900' : 'border-neutral-300 bg-white')}>
      {children}
    </button>
  )
}

/** Options d'un article, groupe par groupe, avec leur règle (3.3). */
export function Options({ groups, picked, currency, onChange }: { groups: OptionGroup[]; picked: string[]; currency: string; onChange: (picked: string[]) => void }) {
  return groups.map((group) => (
    <fieldset key={group.id} className="space-y-2">
      <legend className="font-medium">{group.name} <span className="text-sm font-normal text-neutral-600"><Rule group={group} /></span></legend>
      <div className="flex flex-wrap gap-2">
        {group.options.map((o) => (
          <Choice key={o.id} active={picked.includes(o.id)} onClick={() => onChange(toggled(group, picked, o.id))}>
            {o.name}{Number(o.price) > 0 && ` +${amount(o.price, currency)}`}
          </Choice>
        ))}
      </div>
    </fieldset>
  ))
}

function Rule({ group }: { group: OptionGroup }) {
  const { t } = useTranslation()
  if (group.minimum && group.minimum === group.maximum) return t('pos.order.exactly', { count: group.minimum })
  return [group.minimum ? t('pos.order.atLeast', { count: group.minimum }) : t('pos.order.optional'),
    group.maximum !== null ? t('pos.order.atMost', { count: group.maximum }) : ''].filter(Boolean).join(', ')
}
