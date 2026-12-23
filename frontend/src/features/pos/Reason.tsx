import { useTranslation } from 'react-i18next'
import { Button, Field } from '@/components/ui'

/** Motif obligatoire : un geste pour les plus courants, ou un texte libre. */
export function Reason({ base, names, value, onChange }: { base: string; names: string[]; value: string; onChange: (value: string) => void }) {
  const { t } = useTranslation()
  return (
    <div className="space-y-2">
      <div role="group" aria-label={t('pos.order.reason')} className="flex flex-wrap gap-2">
        {names.map((name) => {
          const text = t(`${base}.${name}`)
          return <Button key={name} className="min-h-11" aria-pressed={value === text} onClick={() => onChange(text)}>{text}</Button>
        })}
      </div>
      <Field label={t('pos.order.reason')} required maxLength={300} value={value} onChange={(e) => onChange(e.target.value)} />
    </div>
  )
}

/** Quantité entre 1 et ce qu'il y a. */
export function Stepper({ value, total, onChange }: { value: number; total?: number; onChange: (value: number) => void }) {
  const { t } = useTranslation()
  return (
    <div className="flex items-center gap-3">
      <span className="font-medium">{t('pos.quantity')}</span>
      <Button className="min-h-11 min-w-11" aria-label={t('pos.order.lessOne')} disabled={value <= 1} onClick={() => onChange(value - 1)}>−</Button>
      <output className="w-14 text-center text-lg font-semibold tabular-nums">{total ? t('pos.voiding.of', { count: value, total }) : value}</output>
      <Button className="min-h-11 min-w-11" aria-label={t('pos.order.moreOne')} disabled={!!total && value >= total} onClick={() => onChange(value + 1)}>+</Button>
    </div>
  )
}
