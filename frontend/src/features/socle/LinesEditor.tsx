import { useTranslation } from 'react-i18next'
import type { components } from '@/api/schema'
import { Button } from '@/components/ui'
import { useHereQuery } from '@/features/admin/api'

type Family = components['schemas']['Family']

export type EditableLine = {
  label: string
  quantity: string
  unit_price: string
  family: string
  discount_percent?: string
}

/** Saisie des lignes d'une facture en brouillon ; les taxes sont calculées par le serveur. */
export function LinesEditor({
  lines,
  onChange,
  disabled = false,
}: {
  lines: EditableLine[]
  onChange: (lines: EditableLine[]) => void
  disabled?: boolean
}) {
  const { t } = useTranslation()
  const families = useHereQuery<Family[]>('socle/sales-families')
  const set = (index: number, patch: Partial<EditableLine>) =>
    onChange(lines.map((line, i) => (i === index ? { ...line, ...patch } : line)))
  const input = 'rounded border border-neutral-400 px-2 py-1'
  return (
    <fieldset disabled={disabled} className="space-y-2">
      <legend className="font-medium">{t('invoices.lines')}</legend>
      {lines.map((line, index) => (
        <div key={index} className="grid grid-cols-12 gap-1">
          <input aria-label={t('invoices.label')} placeholder={t('invoices.label')} value={line.label}
            onChange={(e) => set(index, { label: e.target.value })} className={`col-span-4 ${input}`} />
          <input aria-label={t('taxes.quantity')} type="number" min={0} step="0.01" value={line.quantity}
            onChange={(e) => set(index, { quantity: e.target.value })} className={`col-span-1 ${input}`} />
          <input aria-label={t('taxes.unitPrice')} placeholder={t('taxes.unitPrice')} type="number" min={0} step="0.01"
            value={line.unit_price} onChange={(e) => set(index, { unit_price: e.target.value })} className={`col-span-2 ${input}`} />
          <input aria-label={t('invoices.discountPercent')} placeholder="% remise" type="number" min={0} max={100} step="0.01"
            value={line.discount_percent ?? ''} onChange={(e) => set(index, { discount_percent: e.target.value || undefined })}
            className={`col-span-2 ${input}`} />
          <select aria-label={t('taxes.family')} value={line.family} onChange={(e) => set(index, { family: e.target.value })}
            className={`col-span-2 ${input}`}>
            <option value="">—</option>
            {families.data?.map((f) => <option key={f.code} value={f.code}>{f.name}</option>)}
          </select>
          <button type="button" className="col-span-1 underline" onClick={() => onChange(lines.filter((_, i) => i !== index))}>
            ✕
          </button>
        </div>
      ))}
      <Button onClick={() => onChange([...lines, { label: '', quantity: '1', unit_price: '', family: '' }])}>
        {t('invoices.addLine')}
      </Button>
    </fieldset>
  )
}
