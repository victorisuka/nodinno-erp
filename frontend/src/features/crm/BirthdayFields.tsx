import { useTranslation } from 'react-i18next'
import { Select } from '@/features/admin/shared'
import { monthName, type Birthday } from './model'

/** 2000 est bissextile : le 29 février se choisit. */
const lengthOf = (month: number) => new Date(2000, month, 0).getDate()

/** Jour et mois seulement : l'année ne sert pas à souhaiter un anniversaire. */
export function BirthdayFields({ value, onChange, required }: { value: Partial<Birthday>; onChange: (value: Partial<Birthday>) => void; required?: boolean }) {
  const { t, i18n } = useTranslation()
  const days = value.month ? lengthOf(value.month) : 31
  return (
    <div className="grid grid-cols-2 gap-3">
      <Select label={t('preferences.day')} required={required} value={value.day ?? ''} onChange={(e) => onChange({ ...value, day: Number(e.target.value) || undefined })}>
        <option value="">–</option>
        {Array.from({ length: days }, (_, i) => <option key={i} value={i + 1}>{i + 1}</option>)}
      </Select>
      <Select label={t('preferences.month')} required={required} value={value.month ?? ''} onChange={(e) => {
        const month = Number(e.target.value) || undefined
        onChange({ month, day: month && value.day && value.day > lengthOf(month) ? undefined : value.day })
      }}>
        <option value="">–</option>
        {Array.from({ length: 12 }, (_, i) => <option key={i} value={i + 1}>{monthName(i + 1, i18n.language)}</option>)}
      </Select>
    </div>
  )
}
