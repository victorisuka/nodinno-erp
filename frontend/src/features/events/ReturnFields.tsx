import { useTranslation } from 'react-i18next'
import { Field } from '@/components/ui'
import { Tick } from '@/features/maintenance/shared'

export type Returned = { returned: boolean; note: string }

/** Matériel compté à la fin : sans cela, la facture ne part pas (10.6). */
export function ReturnFields({ value, onChange }: { value: Returned; onChange: (value: Returned) => void }) {
  const { t } = useTranslation()
  return (
    <>
      <Tick label={t('banquets.dayJ.returned')} checked={value.returned} onChange={(returned) => onChange({ ...value, returned })} />
      <Field label={t('banquets.dayJ.returnNote')} maxLength={500} value={value.note} onChange={(e) => onChange({ ...value, note: e.target.value })} />
    </>
  )
}
