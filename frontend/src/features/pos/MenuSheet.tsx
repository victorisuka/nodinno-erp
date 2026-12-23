import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Badge, Button, Field } from '@/components/ui'
import { amount } from '@/features/socle/billing'
import { groupsOf, missing, type Item, type OptionGroup } from './model'
import { Choice, Options } from './Options'
import type { MenuChoice } from './orders'
import { Stepper } from './Reason'
import { Sheet } from './Sheet'

type Picked = { item: string; options: string[]; note: string }

/** Composer un menu : un article par étape, avec ses options (3.4). */
export function MenuSheet({ menu, groups, currency, onSave, onClose }: {
  menu: Item
  groups: OptionGroup[]
  currency: string
  onSave: (choices: MenuChoice[], quantity: number) => void
  onClose: () => void
}) {
  const { t } = useTranslation()
  // Une étape sans choix réel est déjà faite.
  const [picked, setPicked] = useState<Record<string, Picked>>(() => Object.fromEntries(
    menu.steps.filter((s) => s.choices.length === 1 && !s.choices[0].sold_out).map((s) => [s.id, { item: s.choices[0].item_id, options: [], note: '' }])))
  const [quantity, setQuantity] = useState(1)
  const [allergy, setAllergy] = useState('')
  const offered = (stepId: string) => groupsOf(menu.steps.find((s) => s.id === stepId)?.choices.find((c) => c.item_id === picked[stepId]?.item)?.group_ids, groups)
  const todo = menu.steps.map((s) => (picked[s.id] ? missing(offered(s.id), picked[s.id].options)?.name : s.name)).find(Boolean)
  const change = (id: string, values: Partial<Picked>) => setPicked({ ...picked, [id]: { ...picked[id], ...values } })
  return (
    <Sheet title={menu.name} onClose={onClose}>
      <form className="space-y-5" onSubmit={(e) => {
        e.preventDefault()
        onSave(menu.steps.map((s) => ({ step_id: s.id, item_id: picked[s.id].item, option_ids: picked[s.id].options, note: picked[s.id].note, allergy })), quantity)
      }}>
        {menu.steps.map((step) => (
          <section key={step.id} aria-label={step.name} className="space-y-3">
            <h3 className="font-semibold">{step.name}</h3>
            <div className="flex flex-wrap gap-2">
              {step.choices.map((c) => (
                <Choice key={c.item_id} active={picked[step.id]?.item === c.item_id} disabled={c.sold_out} onClick={() => setPicked({ ...picked, [step.id]: { item: c.item_id, options: [], note: '' } })}>
                  {c.name}{Number(c.supplement) > 0 && ` +${amount(c.supplement, currency)}`} {c.sold_out && <Badge tone="warning">{t('pos.blockers.epuise')}</Badge>}
                </Choice>
              ))}
            </div>
            {picked[step.id] && (
              <>
                <Options groups={offered(step.id)} picked={picked[step.id].options} currency={currency} onChange={(options) => change(step.id, { options })} />
                <Field label={t('pos.menus.noteFor', { name: step.name })} maxLength={140} value={picked[step.id].note} onChange={(e) => change(step.id, { note: e.target.value })} />
              </>
            )}
          </section>
        ))}
        <Field label={t('pos.order.allergy')} maxLength={140} value={allergy} placeholder={t('pos.order.allergyExample')} onChange={(e) => setAllergy(e.target.value)} />
        <Stepper value={quantity} onChange={setQuantity} />
        <Button type="submit" variant="primary" className="min-h-12 w-full" disabled={!!todo}>{todo ? t('pos.order.choose', { name: todo }) : t('pos.order.add')}</Button>
      </form>
    </Sheet>
  )
}
